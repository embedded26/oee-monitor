"""Random lines with random faults, grouped by what makes them hard to diagnose."""

from __future__ import annotations

import random
from collections.abc import Callable
from dataclasses import dataclass
from itertools import product
from math import factorial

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
    TelemetryGap,
    UtilityDrop,
)
from oee_monitor.plant.line import MachineConfig, PlantConfig
from oee_monitor.plant.recorder import run

HOURS = 4
DURATION_S = HOURS * 3600.0
AIR = "air_pressure"
AIR_LIMIT = 5.0


@dataclass(frozen=True)
class Scenario:
    family: str
    config: PlantConfig
    faults: tuple[Fault, ...]
    air_users: tuple[str, ...]
    expected: str | None = None  # the right answer where it is not the fault itself


def _line(rng: random.Random, seed: int) -> PlantConfig:
    count = rng.randint(3, 6)
    base = rng.uniform(2.5, 5.0)
    machines = tuple(
        MachineConfig(
            f"m{i + 1}",
            round(base * rng.uniform(0.85, 1.0), 2),
            0 if i == count - 1 else rng.randint(4, 40),
            scrap=rng.uniform(0.0, 0.006),
            noise=rng.uniform(0.02, 0.08),
            counter_bits=rng.choice((16, 32)),
        )
        for i in range(count)
    )
    return PlantConfig(machines, {AIR: 6.0}, initial_fill=rng.uniform(0.2, 0.8), seed=seed)


def _start(rng: random.Random) -> float:
    return rng.uniform(0.1, 0.6) * DURATION_S


def _single_stop(rng: random.Random, names: list[str]) -> list[Fault]:
    return [Breakdown(rng.choice(names), _start(rng), rng.uniform(300, 2400), rng.randint(10, 99))]


def _micro_stops(rng: random.Random, names: list[str]) -> list[Fault]:
    a, every = _start(rng), rng.uniform(60, 180)
    end = a + rng.uniform(3600, 5400)
    length = rng.uniform(10, 0.3 * every)
    return [MicroStops(rng.choice(names), a, end, every, length, rng.randint(10, 99))]


def _slow(rng: random.Random, names: list[str]) -> list[Fault]:
    a = _start(rng)
    end = a + rng.uniform(2400, 5400)
    return [SlowRunning(rng.choice(names), a, end, rng.uniform(1.25, 2.0))]


def _scrap(rng: random.Random, names: list[str]) -> list[Fault]:
    a = _start(rng)
    end = a + rng.uniform(1800, 5400)
    return [ScrapBurst(rng.choice(names), a, end, rng.uniform(0.08, 0.3))]


def _outside(rng: random.Random, names: list[str]) -> list[Fault]:
    kind = rng.choice((MaterialShortage, OutfeedBlocked))
    return [kind(_start(rng), rng.uniform(400, 2000))]


def _false_wait(rng: random.Random, names: list[str]) -> list[Fault]:
    return [FalseWaiting(rng.choice(names[1:-1]), _start(rng), rng.uniform(300, 1500))]


def _shared(rng: random.Random, names: list[str]) -> list[Fault]:
    a = _start(rng)
    slows = tuple(sorted(rng.sample(names, 2)))
    end = a + rng.uniform(2400, 5400)
    return [UtilityDrop(AIR, a, end, 4.4, slows, rng.uniform(1.3, 1.9))]


def _overlapping(rng: random.Random, names: list[str]) -> list[Fault]:
    first, second = rng.sample(names, 2)
    a, length = _start(rng), rng.uniform(900, 2100)
    shift = rng.uniform(-0.3, 0.3) * length
    return [
        Breakdown(first, a, length, rng.randint(10, 49)),
        Breakdown(second, a + shift, length * rng.uniform(0.7, 1.4), rng.randint(50, 99)),
    ]


def _loud_and_quiet(rng: random.Random, names: list[str]) -> list[Fault]:
    """A long stop that a buffer mostly absorbs, and slow running that nobody reports."""
    loud, quiet = rng.sample(names, 2)
    a = rng.uniform(0.05, 0.2) * DURATION_S
    b = rng.uniform(0.4, 0.5) * DURATION_S
    return [
        Breakdown(loud, a, rng.uniform(300, 900), rng.randint(10, 99)),
        SlowRunning(quiet, b, b + rng.uniform(3600, 5400), rng.uniform(1.3, 1.8)),
    ]


def _three_faults(rng: random.Random, names: list[str]) -> list[Fault]:
    a, b, c = rng.sample(names, 3)
    return [
        Breakdown(a, _start(rng), rng.uniform(300, 1800), rng.randint(10, 99)),
        *_slow(rng, [b]),
        *_scrap(rng, [c]),
    ]


def _blind_but_fine(rng: random.Random, names: list[str]) -> list[Fault]:
    who = rng.choice([None, *names])
    return [
        TelemetryGap(_start(rng), rng.uniform(120, 1200), who),
        CounterReset(rng.choice(names), _start(rng)),
    ]


def _blind_loss(rng: random.Random, names: list[str]) -> list[Fault]:
    """The machine that sets the pace breaks down and is repaired while the gateway is offline."""
    a, length = _start(rng), rng.uniform(1200, 2400)
    return [
        TelemetryGap(a, length),
        Breakdown(names[-1], a + 0.1 * length, 0.6 * length, rng.randint(10, 99)),
    ]


def _decoy(rng: random.Random, names: list[str]) -> list[Fault]:
    a = _start(rng)
    return [UtilityDrop(AIR, a, a + rng.uniform(1200, 5400), 4.4)]


FAMILIES: dict[str, Callable[[random.Random, list[str]], list[Fault]]] = {
    "single stop": _single_stop,
    "micro-stops": _micro_stops,
    "slow running": _slow,
    "scrap": _scrap,
    "supply or outfeed": _outside,
    "false waiting": _false_wait,
    "shared condition": _shared,
    "overlapping stops": _overlapping,
    "loud and quiet": _loud_and_quiet,
    "three faults": _three_faults,
    "loss while blind": _blind_loss,
    "blind but fine": _blind_but_fine,
    "harmless excursion": _decoy,
    "no fault": lambda rng, names: [],
}


def scenario(family: str, seed: int) -> Scenario:
    rng = random.Random(f"{family}/{seed}")
    config = _line(rng, seed)
    names = [m.name for m in config.machines]
    faults = tuple(FAMILIES[family](rng, names))
    users: set[str] = set(rng.sample(names, 2))
    for f in faults:
        if isinstance(f, UtilityDrop) and f.slows:
            users = set(f.slows)
    expected = "unobserved" if family == "loss while blind" else None
    return Scenario(family, config, faults, tuple(sorted(users)), expected)


def true_losses(s: Scenario) -> dict[str, float]:
    """Parts lost to each fault: its Shapley value, measured by running the plant itself."""
    n = len(s.faults)
    output = {
        kept: run(s.config, [f for f, k in zip(s.faults, kept, strict=True) if k], DURATION_S)
        for kept in product((False, True), repeat=n)
    }
    losses: dict[str, float] = {}
    for i, fault in enumerate(s.faults):
        value = 0.0
        for kept, line in output.items():
            if kept[i]:
                without = (*kept[:i], False, *kept[i + 1 :])
                size = n - sum(kept)  # faults already removed
                weight = factorial(size) * factorial(n - size - 1) / factorial(n)
                value += weight * (output[without].good_out - line.good_out)
        key = s.expected if s.expected and value else fault.key
        losses[key] = losses.get(key, 0.0) + value
    return losses
