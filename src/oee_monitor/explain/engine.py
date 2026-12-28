"""Runs all steps and returns the explanation of one period on one line."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

import numpy as np

from oee_monitor.explain.attribution import Split, split_loss
from oee_monitor.explain.disturbances import Observed, find_causes
from oee_monitor.explain.flow import rebuild_flow
from oee_monitor.explain.model import Attribution, Diagnostics, Interval, Ledger, LineSpec, Sample
from oee_monitor.explain.signals import decode_counter
from oee_monitor.explain.timeline import Activity, machine_timeline
from oee_monitor.explain.twin import Twin

MAX_MODEL_ERROR = 0.03


@dataclass(frozen=True)
class Explanation:
    shift: Observed
    planned_s: float
    ideal_parts: float
    good_parts: int
    good_parts_high: int  # above good_parts only if a counter restarted
    split: Split
    diagnostics: Diagnostics

    @property
    def oee(self) -> float:
        return self.good_parts / self.ideal_parts if self.ideal_parts else 0.0

    @property
    def oee_high(self) -> float:
        return min(1.0, self.good_parts_high / self.ideal_parts) if self.ideal_parts else 0.0

    @property
    def lost_parts(self) -> float:
        return self.ideal_parts - self.good_parts

    @property
    def causes(self) -> tuple[Attribution, ...]:
        return self.split.attributions

    @property
    def structural(self) -> float:
        """What even the undisturbed twin does not reach. Negative if it could draw on stock."""
        return self.ideal_parts - self.split.undisturbed

    @property
    def model_error(self) -> float:
        return self.split.as_happened - self.good_parts


def explain(
    spec: LineSpec,
    samples: Iterable[Sample] | Ledger,
    window: Interval,
    planned: Sequence[Interval] | None = None,
) -> Explanation:
    """Explain the output of a line in ``window``.

    ``planned`` holds the planned production time, by default the whole window. The samples should
    include the last one before the window for each signal, because it holds the value at the start.
    """
    if window.seconds <= 0:
        raise ValueError("the window must have a positive length")
    ledger = samples if isinstance(samples, Ledger) else Ledger(samples)
    within = [window] if planned is None else planned
    clipped = [Interval(max(p.start, window.start), min(p.end, window.end)) for p in within]
    plan = tuple(sorted(p for p in clipped if p.seconds > 0))

    good, reject, timelines = [], [], []
    for i, m in enumerate(spec.machines):
        good.append(decode_counter(ledger.machine(m.name, "good_total"), window, m.ideal_cycle_s))
        reject.append(
            decode_counter(ledger.machine(m.name, "reject_total"), window, m.ideal_cycle_s)
        )
        timelines.append(machine_timeline(ledger, spec, i, window))
    flow = rebuild_flow(spec, window, good, reject, timelines)
    shift = Observed(spec, window, plan, ledger, timelines, good, reject, flow)

    causes = find_causes(shift)
    split = split_loss(causes, Twin(shift, causes).output)

    planned_s = sum(p.seconds for p in plan)
    ideal = planned_s / spec.constraint_cycle_s
    counted = sum(float(np.diff(good[-1].at(np.array(p)))[0]) for p in plan)
    highest = counted + good[-1].uncertainty
    # The twin is wrong only as far as it lies outside the range that the counter allows.
    miss = max(counted - split.as_happened, split.as_happened - highest, 0.0)
    error = miss / ideal if ideal else 0.0
    warnings = list(flow.warnings)
    for m, timeline in zip(spec.machines, timelines, strict=True):
        if all(s.activity is Activity.UNOBSERVED for s in timeline):
            warnings.append(f"no data from {m.name}")
    diagnostics = Diagnostics(
        model_error_share=error,
        low_confidence=error > MAX_MODEL_ERROR or bool(warnings),
        unobserved_s={
            m.name: sum(s.seconds for s in t if s.activity is Activity.UNOBSERVED)
            for m, t in zip(spec.machines, timelines, strict=True)
        },
        initial_stock=flow.initial,
        warnings=tuple(warnings),
    )
    return Explanation(
        shift, planned_s, ideal, round(counted), round(highest), split, diagnostics
    )
