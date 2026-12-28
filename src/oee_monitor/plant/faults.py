"""Faults that can be injected into the simulated line.

Times are seconds from the start of the simulation. Every fault has a ``key`` that names its cause
the way the explanation engine does, so that answers can be compared with the truth.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Breakdown:
    """The machine stops and reports a fault code."""

    machine: str
    start: float
    duration: float
    code: int

    @property
    def key(self) -> str:
        return f"stop:{self.machine}:{self.code}"


@dataclass(frozen=True)
class MicroStops:
    """Short jams that keep coming back. Each one is easy to overlook."""

    machine: str
    start: float
    end: float
    every: float
    duration: float
    code: int

    @property
    def key(self) -> str:
        return f"stop:{self.machine}:{self.code}"


@dataclass(frozen=True)
class SlowRunning:
    """Each part takes ``factor`` times as long. No code is reported."""

    machine: str
    start: float
    end: float
    factor: float

    @property
    def key(self) -> str:
        return f"slow:{self.machine}"


@dataclass(frozen=True)
class ScrapBurst:
    machine: str
    start: float
    end: float
    probability: float

    @property
    def key(self) -> str:
        return f"scrap:{self.machine}"


@dataclass(frozen=True)
class MaterialShortage:
    """Nothing arrives at the first machine."""

    start: float
    duration: float

    key = "supply"


@dataclass(frozen=True)
class OutfeedBlocked:
    """Nothing can leave the last machine."""

    start: float
    duration: float

    key = "outfeed"


@dataclass(frozen=True)
class FalseWaiting:
    """A blocked sensor makes the machine wait although material is there."""

    machine: str
    start: float
    duration: float

    @property
    def key(self) -> str:
        return f"false_wait:{self.machine}"


@dataclass(frozen=True)
class UtilityDrop:
    """A shared supply falls below its limit and slows down every machine in ``slows``.

    With no machines in ``slows`` it is a decoy: visible in the data, but harmless.
    """

    signal: str
    start: float
    end: float
    level: float
    slows: tuple[str, ...] = ()
    factor: float = 1.0

    @property
    def key(self) -> str:
        return f"condition:{self.signal}"


@dataclass(frozen=True)
class TelemetryGap:
    """The gateway loses the machine (or all of them). Production is not affected."""

    start: float
    duration: float
    machine: str | None = None

    key = "none:telemetry"


@dataclass(frozen=True)
class CounterReset:
    """The PLC restarts its counters at zero. Production is not affected."""

    machine: str
    at: float

    key = "none:counter"


Fault = (
    Breakdown
    | MicroStops
    | SlowRunning
    | ScrapBurst
    | MaterialShortage
    | OutfeedBlocked
    | FalseWaiting
    | UtilityDrop
    | TelemetryGap
    | CounterReset
)
