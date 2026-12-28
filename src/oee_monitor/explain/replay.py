"""Answers questions about any moment of the shift: what was each machine doing, and because of what?"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from oee_monitor.explain.disturbances import Observed
from oee_monitor.explain.engine import Explanation
from oee_monitor.explain.model import Kind
from oee_monitor.explain.timeline import Activity, Segment

_POINTS = 480


@dataclass(frozen=True)
class Step:
    """One link of the chain from a waiting machine back to the origin."""

    machine: str
    activity: str
    start: float
    end: float
    reason: str
    cause: str | None = None  # key of the cause; only the last step has one


def trace(result: Explanation, machine: str, t: float) -> list[Step]:
    """Follow the waiting of a machine at time ``t`` from neighbour to neighbour to its origin."""
    shift = result.shift
    names = [m.name for m in shift.spec.machines]
    if machine not in names:
        raise ValueError(f"unknown machine: {machine}")
    if not shift.window.start <= t < shift.window.end:
        raise ValueError("the time lies outside the window")
    i = names.index(machine)
    segment = next(s for s in shift.timelines[i] if s.start <= t < s.end)
    steps: list[Step] = []
    direction = 0
    while True:
        cause = _cause_of(result, segment)
        if cause or segment.activity is not Activity.WAIT:
            reason = _reason(segment, cause, bool(steps))
            steps.append(_step(names, segment, reason, cause))
            return steps
        # Keep the direction once it is known, so that the walk always ends.
        towards = direction or _direction(shift, segment)
        i = segment.machine + towards
        if towards == 0 or not 0 <= i < len(names):
            steps.append(_step(names, segment, "waits, and no neighbour explains it", None))
            return steps
        direction = towards
        side = "nothing arrives from" if towards < 0 else "no room is left before"
        steps.append(_step(names, segment, f"waits: {side} {names[i]}", None))
        segment = _origin(shift, i, segment)


def _step(names: list[str], s: Segment, reason: str, cause: str | None) -> Step:
    return Step(names[s.machine], s.activity.value, s.start, s.end, reason, cause)


def _reason(segment: Segment, cause: str | None, inside_chain: bool) -> str:
    match segment.activity:
        case Activity.STOP:
            return f"stopped with code {segment.code}" if segment.code else "stopped without a code"
        case Activity.UNOBSERVED:
            return "not observed: the gateway received nothing"
        case Activity.WAIT:
            return "waits for a reason of its own"
        case Activity.RUN if cause:
            return "runs slower than its ideal cycle"
        case _:
            return "runs, but does not deliver fast enough" if inside_chain else "runs"


def _direction(shift: Observed, s: Segment) -> int:
    i, last = s.machine, len(shift.spec.machines) - 1
    before = shift.share(shift.flow.starved(i), s.start, s.end) if i > 0 else 0.0
    after = shift.share(shift.flow.blocked(i), s.start, s.end) if i < last else 0.0
    if max(before, after) == 0:
        return 0
    return -1 if before >= after else 1


def _origin(shift: Observed, i: int, waiting: Segment) -> Segment:
    """The segment of machine ``i`` that best explains why its neighbour waits."""
    lead = 10 * shift.spec.machines[i].ideal_cycle_s + max(m.travel_s for m in shift.spec.machines)

    def overlap(s: Segment) -> float:
        return min(s.end, waiting.end) - max(s.start, waiting.start - lead)

    near = [s for s in shift.timelines[i] if overlap(s) > 0]
    halted = [s for s in near if s.activity is not Activity.RUN]
    longest = max(halted, key=overlap, default=None)
    if longest and overlap(longest) >= 0.3 * waiting.seconds:
        return longest
    return max(near, key=overlap)


def _cause_of(result: Explanation, s: Segment) -> str | None:
    """The cause with an episode on this machine that covers most of the segment, if there is one."""
    name = result.shift.spec.machines[s.machine].name
    best, key = 0.0, None
    for a in result.causes:
        if a.cause.kind in (Kind.BACKGROUND, Kind.SCRAP):
            continue
        for e in a.cause.episodes:
            covered = min(e.end, s.end) - max(e.start, s.start)
            halted = e.factor == 0.0
            fits = halted == (s.activity in (Activity.STOP, Activity.WAIT))
            if e.machine == name and fits and covered > best:
                best, key = covered, a.cause.key
    return key if best > 0 else None


def shift_view(result: Explanation) -> dict[str, Any]:
    """Everything needed to draw and replay the shift, reduced to a few hundred points in time."""
    shift = result.shift
    flow, spec = shift.flow, shift.spec
    at = np.unique(np.linspace(0, len(flow.grid) - 1, _POINTS).astype(int))
    steps = np.diff(flow.good[-1], prepend=0.0)
    planned = np.zeros(len(flow.grid), dtype=bool)
    for p in shift.planned:
        planned[flow.slice(p.start, p.end)] = True
    return {
        "times": [float(t) for t in flow.grid[at]],
        "ideal": [
            float(x) for x in (np.cumsum(planned) * flow.step_s / spec.constraint_cycle_s)[at]
        ],
        "good": [float(x) for x in np.cumsum(steps * planned)[at]],
        "stock": [
            {
                "after": spec.machines[i].name,
                "capacity": float(flow.capacity[i]),
                "configured": spec.machines[i].buffer_after + 1,
                "parts": [round(float(x), 1) for x in flow.stock[i][at]],
            }
            for i in range(len(flow.capacity))
        ],
        "machines": [
            {
                "name": m.name,
                "segments": [
                    [s.start, s.end, s.activity.value, s.code] for s in shift.timelines[i]
                ],
            }
            for i, m in enumerate(spec.machines)
        ],
        "conditions": [
            {
                "signal": c.signal,
                "low": c.low,
                "high": c.high,
                "readings": [
                    [s.ts, s.value]
                    for s in shift.ledger.series(c.signal).samples
                    if shift.window.start <= s.ts <= shift.window.end
                ],
            }
            for c in spec.conditions
        ],
    }
