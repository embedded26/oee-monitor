"""Shares the lost parts between the causes with the Shapley value.

Removing one cause at a time is not enough. If two machines stopped at the same time, removing either
stop recovers nothing, and both would look harmless. The Shapley value averages what a cause adds over
every order in which the causes could be removed. The shares always add up to the whole loss.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from math import factorial

import numpy as np

from oee_monitor.explain.model import Attribution, Cause

EXACT_LIMIT = 10
_PERMUTATIONS = 200

Output = Callable[[np.ndarray], np.ndarray]


@dataclass(frozen=True)
class Split:
    causes: tuple[Cause, ...]  # in the order of the bits in `outcomes`
    attributions: tuple[Attribution, ...]
    as_happened: float  # output of the twin with every disturbance
    undisturbed: float
    outcomes: tuple[float, ...] | None  # output for every set of removed causes, as a bit mask


def split_loss(causes: Sequence[Cause], output: Output, seed: int = 0) -> Split:
    n = len(causes)
    if n == 0:
        value = float(output(np.zeros((1, 0), dtype=bool))[0])
        return Split((), (), value, value, (value,))
    if n <= EXACT_LIMIT:
        masks = np.arange(1 << n)
        values = output((masks[:, None] >> np.arange(n)) & 1 == 1)
        shares, errors = _exact(values, n), np.zeros(n)
        outcomes: tuple[float, ...] | None = tuple(float(v) for v in values)
        lookup = {int(m): float(v) for m, v in zip(masks, values, strict=True)}
    else:
        lookup, shares, errors = _sampled(output, n, seed)
        outcomes = None
    base = lookup[0]
    alone = np.array([lookup[1 << i] - base for i in range(n)])
    result = []
    for i, cause in enumerate(causes):
        masked_by = None
        if shares[i] > 1.0 and alone[i] < 0.5 * shares[i]:
            # The partner with which this cause recovers the most beyond their separate effects.
            joint = [
                lookup.get(1 << i | 1 << j, base) - base - alone[i] - alone[j] if j != i else -1.0
                for j in range(n)
            ]
            if max(joint) > 0.25 * shares[i]:
                masked_by = causes[int(np.argmax(joint))].key
        result.append(
            Attribution(cause, float(shares[i]), float(alone[i]), float(errors[i]), masked_by)
        )
    result.sort(key=lambda a: -a.parts)
    return Split(tuple(causes), tuple(result), base, lookup[(1 << n) - 1], outcomes)


def _exact(values: np.ndarray, n: int) -> np.ndarray:
    masks = np.arange(1 << n)
    sizes = np.array([int(m).bit_count() for m in masks])
    weight = np.array([factorial(s) * factorial(n - s - 1) / factorial(n) for s in range(n)])
    shares = np.zeros(n)
    for i in range(n):
        without = masks[(masks >> i) & 1 == 0]
        gain = values[without | (1 << i)] - values[without]
        shares[i] = float((weight[sizes[without]] * gain).sum())
    return shares


def _sampled(output: Output, n: int, seed: int) -> tuple[dict[int, float], np.ndarray, np.ndarray]:
    """Average over random orders, each used forwards and backwards to reduce the variance."""
    rng = np.random.default_rng(seed)
    orders = []
    for _ in range(_PERMUTATIONS // 2):
        order = [int(x) for x in rng.permutation(n)]
        orders += [order, order[::-1]]
    wanted = {0, (1 << n) - 1} | {1 << i for i in range(n)}
    wanted |= {1 << i | 1 << j for i in range(n) for j in range(i)}
    for order in orders:
        mask = 0
        for i in order:
            mask |= 1 << i
            wanted.add(mask)
    masks = sorted(wanted)
    removed = np.array([[(m >> i) & 1 == 1 for i in range(n)] for m in masks])
    lookup = dict(zip(masks, (float(v) for v in output(removed)), strict=True))
    gains = np.zeros((len(orders), n))
    for row, order in enumerate(orders):
        mask = 0
        for i in order:
            gains[row, i] = lookup[mask | 1 << i] - lookup[mask]
            mask |= 1 << i
    pairs = (gains[0::2] + gains[1::2]) / 2
    return lookup, pairs.mean(axis=0), pairs.std(axis=0, ddof=1) / np.sqrt(len(pairs))
