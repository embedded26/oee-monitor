"""A model of the line that can be replayed without some of its disturbances.

The line is a fluid: machine ``i`` can process ``capability / ideal cycle`` parts per second, it
needs stock in front and room behind, and rejected parts disappear. All combinations of causes are
advanced together, one array element per combination, which makes an exact split affordable.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Sequence

import numpy as np

from oee_monitor.explain.disturbances import Observed
from oee_monitor.explain.model import Cause
from oee_monitor.explain.timeline import Activity


class Twin:
    def __init__(self, shift: Observed, causes: Sequence[Cause]) -> None:
        self.causes = causes
        flow = shift.flow
        self.step_s = flow.step_s
        self.steps = len(flow.grid)
        self.capacity = flow.capacity
        self.initial = np.array([level for level, _, _ in flow.initial])
        self.potential = np.array([flow.step_s / m.ideal_cycle_s for m in shift.spec.machines])
        self.delay = [round(m.travel_s / flow.step_s) for m in shift.spec.machines[:-1]]
        self.counts = np.zeros(self.steps, dtype=bool)
        for iv in shift.planned:
            self.counts[flow.slice(iv.start, iv.end)] = True

        # Each machine's window is cut where its set of disturbances changes. `changes[i]` maps the
        # step of a cut to the disturbances from there on: (cause, capability left, share rejected).
        names = {m.name: i for i, m in enumerate(shift.spec.machines)}
        active: list[list[tuple[int, int, int, float, float]]] = [[] for _ in names]
        for number, cause in enumerate(causes):
            for e in cause.episodes:
                if e.machine is not None:
                    where = flow.slice(e.start, e.end)
                    active[names[e.machine]].append(
                        (where.start, where.stop, number, e.factor, e.scrap)
                    )
        # Outside planned time a machine that did not run is left as it was. That is no loss.
        for i, timeline in enumerate(shift.timelines):
            for s in timeline:
                if s.activity in (Activity.STOP, Activity.WAIT):
                    where = flow.slice(s.start, s.end)
                    idle = np.flatnonzero(~self.counts[where]) + where.start
                    if len(idle):
                        active[i].append((int(idle[0]), int(idle[-1]) + 1, -1, 0.0, 0.0))
        self.changes: list[dict[int, list[tuple[int, float, float]]]] = []
        for episodes in active:
            cuts = sorted({0, *(a for a, *_ in episodes), *(b for _, b, *_ in episodes)})
            self.changes.append(
                {
                    c: [(n, f, r) for a, b, n, f, r in episodes if a <= c < b]
                    for c in cuts
                    if c < self.steps
                }
            )

    def output(self, removed: np.ndarray) -> np.ndarray:
        """Good parts in planned time for each row of ``removed`` [combination, cause]."""
        combinations = len(removed)
        machines = len(self.potential)
        stock = [np.full(combinations, level) for level in self.initial]
        # Parts on their way to the next machine: they need a place but cannot be taken yet.
        travelling = [deque([np.zeros(combinations)] * d) for d in self.delay]
        ready = list(stock)
        speed = [np.zeros(combinations)] * machines
        passed = [np.ones(combinations)] * machines
        total = np.zeros(combinations)
        for k in range(self.steps):
            for i in range(machines - 1, -1, -1):
                now = self.changes[i].get(k)
                if now is not None:
                    speed[i], passed[i] = self._capability(i, now, removed)
                flow = speed[i]
                if i > 0:
                    flow = np.minimum(flow, ready[i - 1])
                if i < machines - 1:
                    flow = np.minimum(flow, (self.capacity[i] - stock[i]) / passed[i])
                if i > 0:
                    stock[i - 1] = stock[i - 1] - flow
                    ready[i - 1] = ready[i - 1] - flow
                if i < machines - 1:
                    delivered = flow * passed[i]
                    stock[i] = stock[i] + delivered
                    travelling[i].append(delivered)
                    ready[i] = ready[i] + travelling[i].popleft()
                elif self.counts[k]:
                    total += flow * passed[i]
        return total

    def _capability(
        self, i: int, active: list[tuple[int, float, float]], removed: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray]:
        speed = np.full(len(removed), self.potential[i])
        passed = np.ones(len(removed))
        for number, factor, scrap in active:
            off = removed[:, number] if number >= 0 else np.zeros(len(removed), dtype=bool)
            speed = speed * np.where(off, 1.0, factor)
            passed = passed * np.where(off, 1.0, max(1.0 - scrap, 1e-6))
        return speed, passed
