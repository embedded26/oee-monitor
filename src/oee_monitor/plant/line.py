"""Discrete simulation of a serial line, one part and one time step at a time.

The behaviour a PLC would show is modelled on purpose, including what makes diagnosis hard: a
machine only reports that it waits, not for whom; it reports waiting only after a delay; and slow
running or scrap raise no code at all.

All randomness is drawn per machine and part number. Two runs with the same seed therefore make the
same parts with the same cycle times, and the difference between a run with a fault and a run
without it is the effect of that fault and not of luck.
"""

from __future__ import annotations

import random
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass, field

from oee_monitor.plant.faults import (
    Breakdown,
    CounterReset,
    FalseWaiting,
    Fault,
    MaterialShortage,
    MicroStops,
    OutfeedBlocked,
    ScrapBurst,
    SlowRunning,
    UtilityDrop,
)

# PackML state numbers (ISA-TR88.00.02) that the simulated PLCs report.
STOPPED, SUSPENDED, EXECUTE, ABORTED, HELD = 2, 5, 6, 9, 11

WAIT_REPORT_DELAY_S = 2.0
HEARTBEAT_S = 5.0
_BLOCK = 4096
_JAM_HORIZON_S = 24 * 3600.0


@dataclass(frozen=True)
class MachineConfig:
    name: str
    cycle_s: float
    buffer_after: int = 0  # places between this machine and the next one
    scrap: float = 0.002
    noise: float = 0.05  # relative standard deviation of the cycle time
    counter_bits: int = 32
    transit_s: float = 0.0  # travel time of a part to the next machine
    jams_per_hour: float = 0.0  # short stops without a code that every real line has


@dataclass(frozen=True)
class PlantConfig:
    machines: tuple[MachineConfig, ...]
    utilities: dict[str, float] = field(default_factory=dict)  # signal -> normal level
    breaks: tuple[tuple[float, float], ...] = ()
    initial_fill: float = 0.5
    seed: int = 1


class _Draws:
    """Random numbers addressed by part number."""

    def __init__(self, seed: str) -> None:
        self._rng = random.Random(seed)
        self._gauss: list[float] = []
        self._uniform: list[float] = []

    def get(self, i: int) -> tuple[float, float]:
        while i >= len(self._gauss):
            self._gauss.extend(self._rng.gauss(0.0, 1.0) for _ in range(_BLOCK))
            self._uniform.extend(self._rng.random() for _ in range(_BLOCK))
        return self._gauss[i], self._uniform[i]


class _Machine:
    def __init__(self, config: MachineConfig, seed: int) -> None:
        rng = random.Random(f"{seed}/{config.name}/start")
        self.config = config
        self.draws = _Draws(f"{seed}/{config.name}")
        self.modulus = 1 << config.counter_bits
        self.good_total = rng.randrange(self.modulus)
        self.reject_total = rng.randrange(5_000)
        self.good = 0  # true counts since the start, which no PLC reset touches
        self.reject = 0
        self.made = 0
        self.remaining: float | None = None  # work left on the part inside, None when empty
        self.finished = False  # the part inside is done and waits for a free place
        self.waited = 0.0
        self.state = EXECUTE
        self.code = 0
        # Schedules, filled from the faults.
        self.stops: list[tuple[float, float, int, int]] = []
        self.slow: list[tuple[float, float, float]] = []
        self.scrap: list[tuple[float, float, float]] = []
        self.false_wait: list[tuple[float, float]] = []
        self.resets: list[float] = []
        if config.jams_per_hour > 0:
            t = rng.expovariate(config.jams_per_hour / 3600)
            while t < _JAM_HORIZON_S:
                end = t + rng.uniform(4.0, 15.0)
                self.stops.append((t, end, HELD, 0))
                t = end + rng.expovariate(config.jams_per_hour / 3600)


def _active(windows: Sequence[tuple[float, float]], t: float) -> bool:
    return any(a <= t < b for a, b in windows)


class PlantLine:
    """The running line. Call :meth:`step` to advance it and read the registers in between."""

    def __init__(
        self, config: PlantConfig, faults: Sequence[Fault] = (), step_s: float = 0.25
    ) -> None:
        self.config = config
        self.dt = step_s
        self.now = 0.0
        self.machines = [_Machine(m, config.seed) for m in config.machines]
        # Each buffer holds the times from which its parts can be taken.
        self.buffers = [
            deque([0.0] * round(m.buffer_after * config.initial_fill)) for m in config.machines[:-1]
        ]
        self.supply_out: list[tuple[float, float]] = []
        self.outfeed_blocked: list[tuple[float, float]] = []
        self.utility_drops: list[UtilityDrop] = []
        self._load(faults)

    def _load(self, faults: Sequence[Fault]) -> None:
        by_name = {m.config.name: m for m in self.machines}
        for f in faults:
            match f:
                case Breakdown():
                    window = (f.start, f.start + f.duration, ABORTED, f.code)
                    by_name[f.machine].stops.append(window)
                case MicroStops():
                    t = f.start
                    while t < f.end:
                        by_name[f.machine].stops.append((t, t + f.duration, HELD, f.code))
                        t += f.every
                case SlowRunning():
                    by_name[f.machine].slow.append((f.start, f.end, f.factor))
                case ScrapBurst():
                    by_name[f.machine].scrap.append((f.start, f.end, f.probability))
                case FalseWaiting():
                    by_name[f.machine].false_wait.append((f.start, f.start + f.duration))
                case MaterialShortage():
                    self.supply_out.append((f.start, f.start + f.duration))
                case OutfeedBlocked():
                    self.outfeed_blocked.append((f.start, f.start + f.duration))
                case UtilityDrop():
                    self.utility_drops.append(f)
                    for name in f.slows:
                        by_name[name].slow.append((f.start, f.end, f.factor))
                case CounterReset():
                    by_name[f.machine].resets.append(f.at)

    @property
    def good_out(self) -> int:
        return self.machines[-1].good

    def utility(self, signal: str) -> float:
        for drop in self.utility_drops:
            if drop.signal == signal and drop.start <= self.now < drop.end:
                return drop.level
        return self.config.utilities[signal]

    def step(self) -> None:
        t = self.now
        on_break = _active(self.config.breaks, t)
        # From the end of the line to its start, so that a freed place is used in the same step.
        for i in range(len(self.machines) - 1, -1, -1):
            self._step_machine(i, t, on_break)
        self.now = t + self.dt

    def _step_machine(self, i: int, t: float, on_break: bool) -> None:
        m = self.machines[i]
        while m.resets and m.resets[0] <= t:
            m.resets.pop(0)
            m.good_total = m.reject_total = 0
        if on_break:
            m.state, m.code, m.waited = STOPPED, 0, 0.0
            return
        for start, end, state, code in m.stops:
            if start <= t < end:
                m.state, m.code, m.waited = state, code, 0.0
                return
        m.code = 0

        budget = self.dt
        waiting = False
        while budget > 1e-9:
            if m.finished:
                if not self._discharge(i, t):
                    waiting = True
                    break
            if m.remaining is None and not self._take(i, t):
                waiting = True
                break
            assert m.remaining is not None
            used = min(budget, m.remaining)
            m.remaining -= used
            budget -= used
            if m.remaining <= 1e-9:
                self._finish(i, t)
        if waiting:
            m.waited += self.dt
        else:
            m.waited = 0.0
        m.state = SUSPENDED if m.waited > WAIT_REPORT_DELAY_S else EXECUTE

    def _take(self, i: int, t: float) -> bool:
        m = self.machines[i]
        if _active(m.false_wait, t):
            return False
        if i == 0:
            if _active(self.supply_out, t):
                return False
        elif not self.buffers[i - 1] or self.buffers[i - 1][0] > t:
            return False
        else:
            self.buffers[i - 1].popleft()
        gauss, _ = m.draws.get(m.made)
        # The configured cycle time is the ideal one, so real cycles are never much faster.
        work = m.config.cycle_s * max(0.98, 1.0 + m.config.noise * (gauss + 0.2))
        for start, end, factor in m.slow:
            if start <= t < end:
                work *= factor
        m.remaining = work
        return True

    def _finish(self, i: int, t: float) -> None:
        m = self.machines[i]
        _, uniform = m.draws.get(m.made)
        m.made += 1
        probability = m.config.scrap
        for start, end, p in m.scrap:
            if start <= t < end:
                probability = max(probability, p)
        m.remaining = None
        if uniform < probability:
            m.reject += 1
            m.reject_total = (m.reject_total + 1) % m.modulus
        else:
            m.finished = True
            self._discharge(i, t)

    def _discharge(self, i: int, t: float) -> bool:
        m = self.machines[i]
        if i == len(self.machines) - 1:
            if _active(self.outfeed_blocked, t):
                return False
        elif len(self.buffers[i]) >= m.config.buffer_after:
            return False
        else:
            self.buffers[i].append(t + m.config.transit_s)
        m.finished = False
        m.good += 1
        m.good_total = (m.good_total + 1) % m.modulus
        return True

    def registers(self, i: int) -> dict[str, float]:
        """What the PLC of machine ``i`` shows right now."""
        m = self.machines[i]
        return {
            "state": m.state,
            "fault_code": m.code,
            "good_total": m.good_total,
            "reject_total": m.reject_total,
            "heartbeat": int(self.now / HEARTBEAT_S) % 65_536,
        }
