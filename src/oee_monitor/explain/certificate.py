"""Writes an explanation down so that somebody else can check it.

A certificate is plain JSON. It names every claim, the samples each claim rests on, and the output
of the line for every set of removed causes. :mod:`oee_monitor.explain.verify` checks it without
using any code of the engine.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable
from typing import Any

from oee_monitor.explain.engine import Explanation
from oee_monitor.explain.model import MACHINE_SIGNALS, Interval, Ledger, LineSpec, Sample
from oee_monitor.explain.signals import in_window

FORMAT = "oee-certificate/1"


def input_samples(spec: LineSpec, ledger: Ledger, window: Interval) -> list[Sample]:
    """Every sample that can influence the result, in a fixed order."""
    names = [f"{m.name}.{signal}" for m in spec.machines for signal in MACHINE_SIGNALS]
    names += [c.signal for c in spec.conditions]
    return [s for name in sorted(names) for s in in_window(ledger.series(name), window)]


def digest(samples: Iterable[Sample]) -> str:
    text = "".join(f"{s.signal}\t{s.ts:.6f}\t{s.value!r}\n" for s in samples)
    return hashlib.sha256(text.encode()).hexdigest()


class _Evidence:
    """Gives each cited sample one number."""

    def __init__(self) -> None:
        self.numbers: dict[Sample, int] = {}

    def cite(self, samples: Iterable[Sample]) -> list[int]:
        return [self.numbers.setdefault(s, len(self.numbers)) for s in samples]

    def listed(self) -> list[list[Any]]:
        return [[s.signal, s.ts, s.value] for s in self.numbers]


def build_certificate(result: Explanation) -> dict[str, Any]:
    shift, split = result.shift, result.split
    spec, window = shift.spec, shift.window
    evidence = _Evidence()
    points = 100 / result.ideal_parts if result.ideal_parts else 0.0
    used = input_samples(spec, shift.ledger, window)
    # The table of outcomes uses the order in which the twin knew the causes.
    order = [c.key for c in split.causes]
    causes = [
        {
            "key": a.cause.key,
            "kind": a.cause.kind.value,
            "machine": a.cause.machine,
            "code": a.cause.code,
            "signal": a.cause.signal,
            "parts": a.parts,
            "oee_points": a.parts * points,
            "alone": a.alone,
            "std_error": a.std_error,
            "masked_by": a.masked_by,
            "seconds": a.cause.seconds,
            "evidence": evidence.cite(a.cause.evidence),
            "episodes": [
                {
                    "machine": e.machine,
                    "start": e.start,
                    "end": e.end,
                    "capability": e.factor,
                    "scrap": e.scrap,
                    "detail": e.detail,
                    "evidence": evidence.cite(e.evidence),
                }
                for e in a.cause.episodes
            ],
        }
        for a in result.causes
    ]
    return {
        "format": FORMAT,
        "line": {
            "name": spec.name,
            "liveness_s": spec.liveness_s,
            "machines": [
                {
                    "name": m.name,
                    "ideal_cycle_s": m.ideal_cycle_s,
                    "buffer_after": m.buffer_after,
                    "travel_s": m.travel_s,
                }
                for m in spec.machines
            ],
            "conditions": [
                {"signal": c.signal, "affects": list(c.affects), "low": c.low, "high": c.high}
                for c in spec.conditions
            ],
        },
        "window": list(window),
        "planned": [list(p) for p in shift.planned],
        "input": {"samples": len(used), "sha256": digest(used)},
        "result": {
            "planned_s": result.planned_s,
            "ideal_parts": result.ideal_parts,
            "good_parts": result.good_parts,
            "good_parts_high": result.good_parts_high,
            "oee": result.oee,
            "oee_high": result.oee_high,
        },
        "output": [
            {
                "planned": list(p),
                "readings": evidence.cite(_output_readings(result, p)),
            }
            for p in shift.planned
        ],
        "account": {
            "lost_parts": result.lost_parts,
            "structural": result.structural,
            "model_error": result.model_error,
            "as_happened": split.as_happened,
            "undisturbed": split.undisturbed,
        },
        "causes": causes,
        "outcomes": None if split.outcomes is None else {"order": order, "parts": split.outcomes},
        "diagnostics": {
            "low_confidence": result.diagnostics.low_confidence,
            "model_error_share": result.diagnostics.model_error_share,
            "unobserved_s": dict(result.diagnostics.unobserved_s),
            "warnings": list(result.diagnostics.warnings),
        },
        "evidence": evidence.listed(),
    }


def _output_readings(result: Explanation, planned: Interval) -> list[Sample]:
    """First and last reading of the final counter, and both sides of every break in it."""
    counter = result.shift.good[-1]
    inside = [s for s in counter.steps if planned.start < s.after.ts <= planned.end]
    if not inside:
        return []
    readings = [inside[0].before]
    for step in inside:
        if step.after.value < step.before.value or step.high > step.low:
            readings += [step.before, step.after]
    readings.append(inside[-1].after)
    return list(dict.fromkeys(readings))
