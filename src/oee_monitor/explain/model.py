"""Types shared by the explanation engine. Times are seconds on one clock, for example Unix time."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import NamedTuple

MACHINE_SIGNALS = ("state", "fault_code", "good_total", "reject_total", "heartbeat")


class Sample(NamedTuple):
    """One stored value. ``signal`` and ``ts`` identify it: a signal has one value at a time."""

    signal: str
    ts: float
    value: float


class Interval(NamedTuple):
    start: float
    end: float

    @property
    def seconds(self) -> float:
        return max(0.0, self.end - self.start)


@dataclass(frozen=True)
class MachineSpec:
    name: str
    ideal_cycle_s: float
    buffer_after: int = 0  # places for parts between this machine and the next one
    travel_s: float = 0.0  # time a part needs to get there


@dataclass(frozen=True)
class ConditionSpec:
    """A shared condition, such as compressed air pressure, that several machines depend on."""

    signal: str
    affects: tuple[str, ...]
    low: float | None = None
    high: float | None = None
    fault_codes: tuple[int, ...] = ()  # stops with these codes may be caused by the condition

    def violated(self, value: float) -> bool:
        return (self.low is not None and value < self.low) or (
            self.high is not None and value > self.high
        )


@dataclass(frozen=True)
class LineSpec:
    """The fixed facts about a line. ``machines`` is in the order of material flow."""

    name: str
    machines: tuple[MachineSpec, ...]
    conditions: tuple[ConditionSpec, ...] = ()
    liveness_s: float = 15.0  # a machine that is silent for longer is not observed

    def __post_init__(self) -> None:
        if not self.machines:
            raise ValueError("a line needs at least one machine")
        names = [m.name for m in self.machines]
        if len(set(names)) != len(names):
            raise ValueError("machine names must be unique on a line")
        for m in self.machines:
            if m.ideal_cycle_s <= 0 or m.buffer_after < 0 or m.travel_s < 0:
                raise ValueError(f"invalid cycle time, buffer size or travel time for {m.name}")
        for c in self.conditions:
            unknown = set(c.affects) - set(names)
            if unknown:
                raise ValueError(f"condition {c.signal} names unknown machines: {sorted(unknown)}")

    @property
    def constraint_cycle_s(self) -> float:
        """Ideal cycle time of the slowest machine, which sets the pace of the line."""
        return max(m.ideal_cycle_s for m in self.machines)


class Kind(StrEnum):
    STOP = "stop"
    SLOW = "slow"
    PACE = "pace"  # never as fast as the ideal cycle time says
    SCRAP = "scrap"
    SUPPLY = "supply"
    OUTFEED = "outfeed"
    FALSE_WAIT = "false_wait"
    CONDITION = "condition"
    UNOBSERVED = "unobserved"
    BACKGROUND = "background"


@dataclass(frozen=True)
class Series:
    """All samples of one signal in time order."""

    signal: str
    samples: tuple[Sample, ...]
    times: tuple[float, ...]


class Ledger:
    """Read-only set of samples, grouped by signal."""

    def __init__(self, samples: Iterable[Sample]) -> None:
        grouped: dict[str, dict[float, Sample]] = {}
        for s in samples:
            known = grouped.setdefault(s.signal, {})
            if s.ts in known and known[s.ts].value != s.value:
                raise ValueError(f"two different values for {s.signal} at {s.ts}")
            known[s.ts] = s
        self._series: dict[str, Series] = {}
        for signal, by_time in grouped.items():
            times = tuple(sorted(by_time))
            self._series[signal] = Series(signal, tuple(by_time[t] for t in times), times)

    def series(self, signal: str) -> Series:
        return self._series.get(signal) or Series(signal, (), ())

    def machine(self, machine: str, signal: str) -> Series:
        return self.series(f"{machine}.{signal}")

    def __iter__(self) -> Iterable[Sample]:  # type: ignore[override]
        for signal in sorted(self._series):
            yield from self._series[signal].samples

    def __len__(self) -> int:
        return sum(len(s.samples) for s in self._series.values())


@dataclass(frozen=True)
class Episode:
    """One stretch of time in which a machine (or the whole line) had a problem of its own."""

    machine: str | None
    start: float
    end: float
    factor: float  # capability that was left: 0 = stopped, 0.5 = half speed
    detail: str = ""
    evidence: tuple[Sample, ...] = ()
    scrap: float = 0.0  # share of parts rejected, for scrap episodes

    @property
    def seconds(self) -> float:
        return self.end - self.start


@dataclass(frozen=True)
class Cause:
    key: str
    kind: Kind
    machine: str | None
    episodes: tuple[Episode, ...]
    code: int | None = None
    signal: str | None = None
    evidence: tuple[Sample, ...] = ()

    @property
    def seconds(self) -> float:
        return sum(e.seconds for e in self.episodes)


@dataclass(frozen=True)
class Attribution:
    cause: Cause
    parts: float  # share of the lost parts; the shares add up
    alone: float  # parts recovered if only this cause had not happened
    std_error: float = 0.0
    masked_by: str | None = None  # key of the cause that hides this one


@dataclass(frozen=True)
class Diagnostics:
    """What the reader needs to know before trusting the result."""

    model_error_share: float  # |twin - counted output| / ideal output
    low_confidence: bool
    unobserved_s: Mapping[str, float]
    initial_stock: Sequence[tuple[float, float, float]]  # chosen, lowest and highest possible
    warnings: tuple[str, ...] = field(default=())
