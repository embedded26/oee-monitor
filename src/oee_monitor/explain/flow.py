"""Rebuilds the number of parts between machines from their counters.

No level sensor is needed. The stock between two machines changes by what the first one delivers
minus what the second one takes. Only the stock at the start is unknown, and it is confined by the
fact that a buffer can hold neither fewer than zero parts nor more than its size. If the record
shows the buffer both empty and full, it shows the size of the buffer as well, and a wrong setting
is corrected.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from oee_monitor.explain.model import Interval, LineSpec
from oee_monitor.explain.signals import Counter
from oee_monitor.explain.timeline import Activity, Segment

_LONG = 0.1  # share of the time
_MARGIN_S = 3.0
_MAX_STEPS = 28_800  # eight hours in seconds
_CERTAIN_S = 60  # steps at an end of the buffer before its size is taken from the counters
_DOUBT = 2  # parts
_LEAD = 4  # steps by which one machine must wait before the other to be the origin
_WAIT_WEIGHT = 30  # a step with a reported wait says more about the stock than one without


@dataclass(frozen=True)
class Flow:
    grid: np.ndarray  # start of each time step
    step_s: float
    done: np.ndarray  # parts finished per machine, good and rejected [machine, time]
    good: np.ndarray
    stock: np.ndarray  # parts after machine i, including the one inside machine i+1
    ready: np.ndarray  # the same without the parts that still travel to machine i+1
    below: np.ndarray  # by how much the true stock may be lower than `stock` [buffer, time]
    above: np.ndarray  # and by how much it may be higher
    capacity: np.ndarray  # as observed, where the counters show it, or else as configured
    skew: np.ndarray  # by how many parts the counters of two machines can disagree
    waiting: np.ndarray  # does the machine report that it waits? [machine, time]
    initial: tuple[tuple[float, float, float], ...]
    warnings: tuple[str, ...]

    def slice(self, start: float, end: float) -> slice:
        a = int(np.searchsorted(self.grid, start - 1e-9, side="left"))
        b = int(np.searchsorted(self.grid, end - 1e-9, side="left"))
        a = min(a, len(self.grid) - 1)  # never empty, so that a mean over it is defined
        return slice(a, max(b, a + 1))

    def starved(self, i: int, possibly: bool = False) -> np.ndarray:
        """Per time step: is there nothing for machine ``i`` to take?

        With ``possibly``, the lowest stock that the counters allow is used, and two parts of
        doubt are granted for readings that are late on either side.
        """
        ready = self.ready[i - 1] - (self.below[i - 1] + _DOUBT if possibly else 0)
        return ready <= self._tolerance(i - 1)

    def blocked(self, i: int, possibly: bool = False) -> np.ndarray:
        """Per time step: is there no room behind machine ``i``?"""
        stock = self.stock[i] + (self.above[i] + _DOUBT if possibly else 0)
        if self.capacity[i] < 3:
            return stock >= self.capacity[i]
        # The place inside the next machine is empty if that machine waits for another reason.
        return self.capacity[i] - stock - self.waiting[i + 1] <= self._tolerance(i)

    def _tolerance(self, buffer: int) -> float:
        """How close to an end counts as the end when a machine reports that it waits.

        The wait itself is strong evidence that a neighbour is the reason, so this is generous.
        """
        size = self.capacity[buffer]
        return 0.0 if size < 3 else min(max(self.skew[buffer], 0.15 * size), 0.4 * size)

    def unhindered(self, i: int) -> np.ndarray:
        """Per time step: is it certain that no neighbour limits machine ``i``?"""
        free = np.ones(len(self.grid), dtype=bool)
        if i > 0:
            free &= self.ready[i - 1] >= self._distance(i - 1)
        if i < len(self.capacity):
            free &= self.capacity[i] - self.stock[i] >= self._distance(i)
        return free

    def _distance(self, buffer: int) -> float:
        size = self.capacity[buffer]
        return 1.0 if size < 4 else float(self.skew[buffer]) + 1


def rebuild_flow(
    spec: LineSpec,
    window: Interval,
    good: list[Counter],
    reject: list[Counter],
    timelines: list[list[Segment]],
) -> Flow:
    # One second, or more for a period longer than a shift, but never more than half a cycle.
    step = min(
        max(1.0, window.seconds / _MAX_STEPS), 0.5 * min(m.ideal_cycle_s for m in spec.machines)
    )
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

    jumps = [_largest_jump(c) for c in good]
    skew = np.array([max(a, b) for a, b in zip(jumps, jumps[1:], strict=False)], dtype=float)
    stock, ready = np.zeros((len(capacity), steps)), np.zeros((len(capacity), steps))
    below, above = np.zeros_like(stock), np.zeros_like(stock)
    initial, warnings = [], []
    cycles = [m.ideal_cycle_s for m in spec.machines]
    for i in range(len(capacity)):
        relative = good_at[i] - done_at[i + 1]
        travelling = good_at[i] - good[i].at(grid - spec.machines[i].travel_s)
        can_fill = np.ones(steps, dtype=bool)
        if i > 0:
            can_fill = ready[i - 1] > (skew[i - 1] if capacity[i - 1] >= 4 else 0)
        drains = max(cycles[: i + 1]) > max(cycles[i + 1 :])
        restarts = good[i].restarts + good[i + 1].restarts + reject[i + 1].restarts
        edges = [window.start, *sorted(set(restarts)), window.end]
        # Parts are lost from the record at a restart, so the stock is fitted anew after each one.
        spans = [
            (grid >= a) & (grid < b) & seen[i] & seen[i + 1]
            for a, b in zip(edges, edges[1:], strict=False)
        ]
        configured = capacity[i]
        views = [
            _View(
                relative, travelling, valid, waiting[i + 1], waiting[i], can_fill, skew[i], drains
            )
            for valid in spans
            if valid.any()
        ]
        capacity[i] = max([v.capacity(configured) for v in views], default=configured)
        if capacity[i] - configured > max(2 * skew[i], 0.3 * configured):
            names = spec.machines[i].name, spec.machines[i + 1].name
            warnings.append(
                f"counters of {names[0]} and {names[1]} do not fit a buffer of "
                f"{int(configured) - 1} places: they need {capacity[i] - 1:.0f}"
            )
        remaining = iter(views)
        for a, b, valid in zip(edges, edges[1:], spans, strict=False):
            span = (grid >= a) & (grid < b)
            if valid.any():
                level, low, high = next(remaining).level(capacity[i])
            else:
                level, low, high = capacity[i] / 2, 0.0, capacity[i]
            stock[i, span] = np.clip(relative[span] + level, 0, capacity[i])
            below[i, span], above[i, span] = level - low, high - level
            ready[i, span] = np.clip(relative[span] - travelling[span] + level, 0, capacity[i])
            if a == window.start:
                initial.append((level, low, high))
    return Flow(
        grid,
        step,
        done_at,
        good_at,
        stock,
        ready,
        below,
        above,
        capacity,
        skew,
        waiting,
        tuple(initial),
        tuple(warnings),
    )


def _run_start(mask: np.ndarray) -> np.ndarray:
    """For each step inside a run of true values, the step at which that run began."""
    steps = np.arange(len(mask))
    begins = mask & ~np.concatenate([[False], mask[:-1]])
    return np.maximum.accumulate(np.where(begins, steps, 0))


def _largest_jump(counter: Counter) -> float:
    """Usual upper limit of the parts between two readings, which is how late a reading can be."""
    steps = [s.high for s in counter.steps if s.high > 0]
    return max(1.0, float(np.quantile(steps, 0.98))) if steps else 1.0


@dataclass(frozen=True)
class _View:
    """One buffer in one stretch of time without a counter restart.

    ``relative`` is its stock up to an unknown constant. The next machine waits when nothing is
    ready for it, and this one when the buffer is full. A machine that is starved itself
    (``can_fill`` is false) cannot fill the buffer behind it.
    """

    relative: np.ndarray
    travelling: np.ndarray
    valid: np.ndarray
    next_waits: np.ndarray
    this_waits: np.ndarray
    can_fill: np.ndarray
    skew: float
    drains: bool  # is the line slower in front of the buffer than behind it?

    def _range(self) -> tuple[float, float]:
        """Lowest and highest value, without the short spikes that late readings cause."""
        ready = (self.relative - self.travelling)[self.valid]
        full = self.relative[self.valid]
        return float(np.quantile(ready, 0.005)), float(np.quantile(full, 0.995))

    def _held(self, bottom: float, top: float, weight: int = 1) -> tuple[int, int]:
        """Steps at the lowest and at the highest level that show a real end of the buffer.

        A step with a reported wait counts ``weight`` times. If both machines wait, the one that
        began first is the origin: the buffer ran empty if it was this one, and full if it was the
        next one.
        """
        lead = _run_start(self.next_waits) - _run_start(self.this_waits)
        both = self.next_waits & self.this_waits
        not_empty, not_full = both & (lead < -_LEAD), both & (lead > _LEAD)
        ready = self.relative - self.travelling
        at_bottom = self.valid & (ready <= bottom + self.skew) & ~not_empty
        if bottom > self.skew:
            at_bottom = np.zeros_like(at_bottom)  # the stock at the start rules an empty buffer out
        # A next machine that waits is empty, which leaves one place free.
        full = self.relative + self.next_waits >= top - self.skew
        at_top = self.valid & self.can_fill & full & ~not_full
        return tuple(  # type: ignore[return-value]
            weight * int((where & waits).sum()) + (int(where.sum()) if self._long(where) else 0)
            for where, waits in ((at_bottom, self.next_waits), (at_top, self.this_waits))
        )

    def _long(self, where: np.ndarray) -> bool:
        """A level that stays at its extreme for long is held there, even if no wait is reported."""
        return bool(where.sum() >= _LONG * self.valid.sum())

    def capacity(self, configured: float) -> float:
        """The size that the counters show. The configured one is kept unless they contradict it."""
        bottom, top = self._range()
        span = top - bottom
        if span > configured:
            return round(span)
        at_bottom, at_top = self._held(bottom, top)
        apart = span > 2 * self.skew  # otherwise both ends are the same readings
        if apart and min(at_bottom, at_top) >= _CERTAIN_S and span >= 0.6 * configured >= 3:
            return max(round(span), 1)
        return configured

    def level(self, size: float) -> tuple[float, float, float]:
        """Stock at the start of the window: best, lowest and highest possible value."""
        bottom, top = self._range()
        low, high = max(0.0, -bottom), max(0.0, size - top)
        at_bottom, at_top = self._held(bottom, top, _WAIT_WEIGHT)
        if high - low <= 1 and max(at_bottom, at_top) < _WAIT_WEIGHT * _CERTAIN_S:
            return (low + high) / 2, min(low, high), max(low, high)
        if at_bottom == at_top == 0:
            return (low + high) / 2, low, high
        if top - bottom <= 2 * self.skew and max(at_bottom, at_top) < _WAIT_WEIGHT * _CERTAIN_S:
            # The stock hardly moved and nobody waited long enough to say so. It is at the end to
            # which the slower side drives it.
            return (low if self.drains else high), low, high
        return (low if at_bottom >= at_top else high), min(low, high), max(low, high)
