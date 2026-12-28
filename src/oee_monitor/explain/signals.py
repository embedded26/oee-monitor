"""Decoding of raw signals: counters that wrap or restart, and gaps in the record."""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass

import numpy as np

from oee_monitor.explain.model import MACHINE_SIGNALS, Interval, Ledger, Sample, Series

_WIDTHS = (1 << 16, 1 << 32)


@dataclass(frozen=True)
class CounterStep:
    """The counter moved from ``before`` to ``after``; between ``low`` and ``high`` parts were made."""

    before: Sample
    after: Sample
    low: int
    high: int


@dataclass(frozen=True)
class Counter:
    """Parts counted since the start of the window, free of wraps and restarts."""

    times: np.ndarray
    totals: np.ndarray  # lower bound, cumulative; totals[i] holds from times[i] on
    steps: tuple[CounterStep, ...]
    restarts: tuple[float, ...]

    def at(self, t: np.ndarray | float) -> np.ndarray:
        index = np.searchsorted(self.times, t, side="right") - 1
        return np.where(index >= 0, self.totals[np.maximum(index, 0)], 0)

    @property
    def uncertainty(self) -> int:
        return sum(s.high - s.low for s in self.steps)


def value_at(series: Series, t: float) -> Sample | None:
    """The sample that was valid at ``t``."""
    i = bisect_right(series.times, t)
    return series.samples[i - 1] if i else None


def in_window(series: Series, window: Interval) -> list[Sample]:
    """The sample valid at the start, if there is one, and all later ones inside the window."""
    first = max(bisect_right(series.times, window.start) - 1, 0)
    last = bisect_right(series.times, window.end)
    return list(series.samples[first:last])


def decode_step(before: Sample, after: Sample, min_cycle_s: float) -> CounterStep:
    """Work out how many parts lie between two readings of a counter.

    A smaller value means that the counter wrapped or that the PLC started again from zero. It wrapped
    if that gives a number of parts the machine could have made in the time. Otherwise it restarted:
    the new value is a lower bound, and the time since the previous reading gives the upper one.
    """
    delta = round(after.value) - round(before.value)
    if delta >= 0:
        return CounterStep(before, after, delta, delta)
    possible = int((after.ts - before.ts) / min_cycle_s) + 2
    for width in _WIDTHS:
        if before.value < width and delta + width <= possible:
            return CounterStep(before, after, delta + width, delta + width)
    low = round(after.value)
    return CounterStep(before, after, low, max(low, possible))


def decode_counter(series: Series, window: Interval, ideal_cycle_s: float) -> Counter:
    samples = in_window(series, window)
    steps = [
        decode_step(a, b, 0.8 * ideal_cycle_s) for a, b in zip(samples, samples[1:], strict=False)
    ]
    times = np.array([s.ts for s in samples], dtype=float)
    totals = np.concatenate([[0], np.cumsum([s.low for s in steps])]) if samples else np.zeros(1)
    if not samples:
        times = np.array([window.start])
    restarts = tuple(s.after.ts for s in steps if s.after.value < s.before.value and s.high > s.low)
    return Counter(times, totals.astype(float), tuple(steps), restarts)


def silent_intervals(
    ledger: Ledger, machine: str, window: Interval, liveness_s: float
) -> list[Interval]:
    """Times in which the machine sent nothing at all for longer than ``liveness_s``."""
    seen = {window.start, window.end}
    for signal in MACHINE_SIGNALS:
        series = ledger.machine(machine, signal)
        seen.update(t for t in series.times if window.start <= t <= window.end)
    ordered = sorted(seen)
    return [
        Interval(a, b) for a, b in zip(ordered, ordered[1:], strict=False) if b - a > liveness_s
    ]
