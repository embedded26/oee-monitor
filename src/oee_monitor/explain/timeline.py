"""Turns state samples into segments. The segments of a machine partition the window exactly."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from oee_monitor.explain.model import Interval, Ledger, LineSpec, Sample
from oee_monitor.explain.signals import silent_intervals, value_at


class Activity(StrEnum):
    RUN = "run"
    WAIT = "wait"
    STOP = "stop"
    UNOBSERVED = "unobserved"


# PackML state numbers, ISA-TR88.00.02. Every other number counts as stopped.
_ACTIVITY = {
    6: Activity.RUN,
    4: Activity.WAIT,  # Idle
    5: Activity.WAIT,  # Suspended: held up by a neighbour
    13: Activity.WAIT,  # Suspending
    14: Activity.WAIT,  # Unsuspending
}


def activity_of(state: float) -> Activity:
    return _ACTIVITY.get(round(state), Activity.STOP)


@dataclass(frozen=True)
class Segment:
    machine: int
    activity: Activity
    start: float
    end: float
    code: int = 0
    opened_by: Sample | None = None
    closed_by: Sample | None = None

    @property
    def seconds(self) -> float:
        return self.end - self.start


def machine_timeline(
    ledger: Ledger, spec: LineSpec, machine: int, window: Interval
) -> list[Segment]:
    name = spec.machines[machine].name
    states, codes = ledger.machine(name, "state"), ledger.machine(name, "fault_code")
    silent = silent_intervals(ledger, name, window, spec.liveness_s)
    cuts = {window.start, window.end}
    cuts.update(t for t in states.times + codes.times if window.start < t < window.end)
    cuts.update(t for gap in silent for t in gap)
    ordered = sorted(cuts)

    segments: list[Segment] = []
    gap_starts = {gap.start: gap for gap in silent}
    blind_until = window.start
    for start, end in zip(ordered, ordered[1:], strict=False):
        if start in gap_starts:
            blind_until = gap_starts[start].end
        state = value_at(states, start)
        code = value_at(codes, start)
        if start < blind_until or state is None:
            activity, number, opened = Activity.UNOBSERVED, 0, state
        else:
            activity = activity_of(state.value)
            number = round(code.value) if code and activity is Activity.STOP else 0
            opened = code if number and code and code.ts > state.ts else state
        previous = segments[-1] if segments else None
        if previous and previous.activity is activity and previous.code == number:
            segments[-1] = Segment(
                machine, activity, previous.start, end, number, previous.opened_by
            )
        else:
            segments.append(Segment(machine, activity, start, end, number, opened))
    return [_close(s, value_at(states, s.end), window) for s in segments]


def _close(segment: Segment, sample: Sample | None, window: Interval) -> Segment:
    closed = sample if sample and sample.ts == segment.end and segment.end < window.end else None
    return Segment(
        segment.machine,
        segment.activity,
        segment.start,
        segment.end,
        segment.code,
        segment.opened_by,
        closed,
    )
