"""Splits a noisy sequence where its mean changes."""

from __future__ import annotations

import numpy as np


def split_by_mean(
    values: np.ndarray, variance: float, min_size: int, penalty: float = 4.0
) -> list[tuple[int, int]]:
    """Binary segmentation: return [start, end) ranges with a constant mean.

    A split is kept if it lowers the squared error by more than ``penalty * variance * log(n)``, so
    noise alone does not produce one.
    """
    n = len(values)
    if n < 2 * min_size:
        return [(0, n)] if n else []
    sums = np.concatenate([[0.0], np.cumsum(values)])
    threshold = penalty * variance * np.log(n)
    done: list[tuple[int, int]] = []
    todo = [(0, n)]
    while todo:
        a, b = todo.pop()
        cut = np.arange(a + min_size, b - min_size + 1)
        if len(cut):
            left, right = cut - a, b - cut
            gap = (sums[cut] - sums[a]) / left - (sums[b] - sums[cut]) / right
            gain = gap**2 * left * right / (b - a)
            best = int(np.argmax(gain))
            if gain[best] > threshold:
                todo += [(a, int(cut[best])), (int(cut[best]), b)]
                continue
        done.append((a, b))
    return sorted(done)


def noise_variance(values: np.ndarray) -> float:
    """Variance estimated from neighbours, which steps in the mean hardly affect."""
    if len(values) < 3:
        return 0.0
    spread = float(np.median(np.abs(np.diff(values)))) / 0.6745
    return max(spread**2 / 2, 1e-6)
