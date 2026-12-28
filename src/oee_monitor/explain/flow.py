"""Rebuilds the number of parts between machines from their counters.

No level sensor is needed. The stock between two machines changes by what the first one delivers minus
what the second one takes. Only the stock at the start is unknown, and it is confined by the fact that
a buffer can hold neither fewer than zero parts nor more than its size.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from oee_monitor.explain.model import Interval, LineSpec
from oee_monitor.explain.signals import Counter
from oee_monitor.explain.timeline import Activity, Segment

# Two machines are not read at the same instant, so a difference of counters can be off by one part.
_SKEW = 1
_LONG = 0.1  # share of the time
_MARGIN_S = 3.0


@dataclass(frozen=True)
class Flow:
    grid: np.ndarray  # start of each time step
    step_s: float
    done: np.ndarray  # parts finished per machine, good and rejected [machine, time]
    good: np.ndarray
    stock: np.ndarray  # parts after machine i, including the one inside machine i+1
    capacity: np.ndarray
    waiting: np.ndarray  # does the machine report that it waits? [machine, time]
    initial: tuple[tuple[float, float, float], ...]
    warnings: tuple[str, ...]

    def slice(self, start: float, end: float) -> slice:
        a = int(np.searchsorted(self.grid, start - 1e-9, side="left"))
        b = int(np.searchsorted(self.grid, end - 1e-9, side="left"))
        a = min(a, len(self.grid) - 1)  # never empty, so that a mean over it is defined
        return slice(a, max(b, a + 1))

    def starved(self, i: int) -> np.ndarray:
        """Per time step: is there nothing for machine ``i`` to take?"""
        return self.stock[i - 1] <= (_SKEW if self.capacity[i - 1] >= 4 else 0)

    def blocked(self, i: int) -> np.ndarray:
        """Per time step: is there no room behind machine ``i``?"""
        if self.capacity[i] < 3:
            return self.stock[i] >= self.capacity[i]
        # The place inside the next machine is empty if that machine waits for another reason.
        return self.stock[i] >= self.capacity[i] - _SKEW - self.waiting[i + 1]


def rebuild_flow(
    spec: LineSpec,
    window: Interval,
    good: list[Counter],
    reject: list[Counter],
    timelines: list[list[Segment]],
) -> Flow:
    step = min(1.0, 0.5 * min(m.ideal_cycle_s for m in spec.machines))
    steps = max(1, int(np.ceil(window.seconds / step - 1e-9)))
    step = window.seconds / steps
    grid = window.start + step * np.arange(steps)
    good_at = np.array([c.at(grid) for c in good])
    done_at = good_at + np.array([c.at(grid) for c in reject])
    capacity = np.array([m.buffer_after + 1 for m in spec.machines[:-1]], dtype=float)
    seen = np.ones((len(spec.machines), steps), dtype=bool)
    waiting = np.zeros_like(seen)
    for i, timeline in enumerate(timelines):
        for s in timeline:
            if s.activity is Activity.WAIT:
                waiting[i, (grid >= s.start) & (grid < s.end)] = True
            elif s.activity is Activity.UNOBSERVED:
                # Machines come back one after the other, so leave a margin for the last one.
                seen[i, (grid >= s.start - _MARGIN_S) & (grid < s.end + _MARGIN_S)] = False

    stock = np.zeros((len(capacity), steps))
    initial, warnings = [], []
    for i, size in enumerate(capacity):
        relative = good_at[i] - done_at[i + 1]
        restarts = good[i].restarts + good[i + 1].restarts + reject[i + 1].restarts
        edges = [window.start, *sorted(set(restarts)), window.end]
        can_fill = np.ones(steps, dtype=bool)
        if i > 0:
            can_fill = stock[i - 1] > (_SKEW if capacity[i - 1] >= 4 else 0)
        # Parts are lost from the record at a restart, so the stock is fitted anew after each one.
        for a, b in zip(edges, edges[1:], strict=False):
            span = (grid >= a) & (grid < b)
            valid = span & seen[i] & seen[i + 1]
            if not valid.any():
                stock[i, span] = np.clip(relative[span] + size / 2, 0, size)
                if a == window.start:
                    initial.append((size / 2, 0.0, float(size)))
                continue
            low = max(0.0, float(-relative[valid].min()))
            high = float(size - relative[valid].max())
            if low - high > 2 * _SKEW:
                names = spec.machines[i].name, spec.machines[i + 1].name
                warnings.append(
                    f"counters of {names[0]} and {names[1]} do not fit a buffer of "
                    f"{int(size) - 1} places: {low - high:.0f} parts too many or too few"
                )
            level = _best_level(
                relative, size, low, high, valid, waiting[i + 1], waiting[i], can_fill
            )
            stock[i, span] = np.clip(relative[span] + level, 0, size)
            if a == window.start:
                initial.append((level, min(low, high), max(low, high)))
    return Flow(
        grid, step, done_at, good_at, stock, capacity, waiting, tuple(initial), tuple(warnings)
    )


def _best_level(
    relative: np.ndarray,
    size: float,
    low: float,
    high: float,
    valid: np.ndarray,
    next_waits: np.ndarray,
    this_waits: np.ndarray,
    can_fill: np.ndarray,
) -> float:
    """Choose the stock at the start among the possible ones.

    The best value explains the most seconds of two kinds. The next machine waits when the buffer is
    empty, and this one when it is full. And a level that stays at its highest or lowest value for a
    long time is held there by the end of the buffer, even if the waits are too short to be reported.
    A machine that is starved itself (``can_fill`` is false) cannot fill the buffer behind it.
    Without either sign the middle of the range is used.
    """
    if low > high:
        return (low + high) / 2
    candidates = np.arange(np.ceil(low), np.floor(high) + 1)
    if not len(candidates):
        return (low + high) / 2
    middle = (low + high) / 2
    levels, fillable = relative[valid], relative[valid & can_fill]
    empty, full = relative[valid & next_waits], relative[valid & can_fill & this_waits]

    def score(level: float) -> tuple[int, float]:
        explained = int((empty + level <= _SKEW).sum() + (full + level >= size - _SKEW).sum())
        at_bottom = int((levels + level <= _SKEW).sum())
        at_top = int((fillable + level >= size - _SKEW).sum())
        explained += sum(held for held in (at_bottom, at_top) if held >= _LONG * len(levels))
        return explained, -abs(level - middle)

    return float(max(candidates, key=score))
