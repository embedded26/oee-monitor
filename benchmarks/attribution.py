"""Measures how well causes are found, against losses measured by re-running the simulated plant.

    PYTHONPATH=src python benchmarks/attribution.py --seeds 40 --first-seed 10000

Three methods see the same samples:

- pareto: the usual downtime chart, reported stops ranked by duration
- single: the twin of this project, but each cause removed on its own
- split:  the twin with the Shapley split, which is what the service uses

Seeds below 10000 were used during development. Published results use seeds from 10000 on.
"""

from __future__ import annotations

import argparse
import json
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass
from statistics import mean, median

from oee_monitor.explain.engine import explain
from oee_monitor.explain.model import ConditionSpec, Interval, Kind, LineSpec, MachineSpec, Sample
from oee_monitor.plant.recorder import record
from oee_monitor.plant.scenarios import (
    AIR,
    AIR_LIMIT,
    DURATION_S,
    FAMILIES,
    Scenario,
    scenario,
    true_losses,
)

METHODS = ("pareto", "single", "split")
RELEVANT = 0.01  # losses below 1 % of the ideal output do not count as a cause to be found
TIE = 0.9


@dataclass
class Case:
    family: str
    seed: int
    ideal: float
    truth: dict[str, float]
    found: dict[str, dict[str, float]]
    model_error: float
    low_confidence: bool


def spec_of(s: Scenario) -> LineSpec:
    machines = tuple(MachineSpec(m.name, m.cycle_s, m.buffer_after) for m in s.config.machines)
    return LineSpec("line", machines, (ConditionSpec(AIR, s.air_users, low=AIR_LIMIT),))


def evaluate(family: str, seed: int) -> Case:
    s = scenario(family, seed)
    samples = [Sample(*x) for x in record(s.config, s.faults, DURATION_S).samples]
    result = explain(spec_of(s), samples, Interval(0.0, DURATION_S))
    pace = result.shift.spec.constraint_cycle_s
    named = [a for a in result.causes if a.cause.kind is not Kind.BACKGROUND]
    # The chart gets the benefit of the doubt: stops only, not the waiting they cause elsewhere.
    pareto: dict[str, float] = {}
    for i, timeline in enumerate(result.shift.timelines):
        for x in timeline:
            if x.activity == "stop" and x.code:
                key = f"stop:{result.shift.spec.machines[i].name}:{x.code}"
                pareto[key] = pareto.get(key, 0.0) + x.seconds / pace
    return Case(
        family,
        seed,
        result.ideal_parts,
        true_losses(s),
        {
            "pareto": pareto,
            "single": {a.cause.key: a.alone for a in named},
            "split": {a.cause.key: a.parts for a in named},
        },
        result.diagnostics.model_error_share,
        result.diagnostics.low_confidence,
    )


def main_cause_found(case: Case, method: str) -> bool | None:
    """Is the largest cause named the one that really cost the most? None if nothing was lost."""
    top = max(case.truth.values(), default=0.0)
    if top < RELEVANT * case.ideal:
        return None
    right = {k for k, v in case.truth.items() if v >= TIE * top}
    found = case.found[method]
    return bool(found) and max(found, key=lambda k: found[k]) in right


def false_blame(case: Case, method: str) -> bool:
    """Is a cause blamed for a relevant loss although it did not cost anything relevant?"""
    limit = RELEVANT * case.ideal
    return any(
        v >= 2 * limit and case.truth.get(k, 0.0) < 0.5 * limit
        for k, v in case.found[method].items()
    )


def size_error(case: Case, method: str) -> float:
    """Mean error of the loss per cause, in percent of the ideal output (points of OEE)."""
    keys = {k for k in case.truth if not k.startswith("none")} | set(case.found[method])
    gaps = [abs(case.truth.get(k, 0.0) - case.found[method].get(k, 0.0)) for k in keys]
    return 100 * mean(gaps) / case.ideal if gaps else 0.0


def report(cases: list[Case]) -> str:
    lines = [
        "| Situation | Shifts | Main cause found: chart | single | split "
        "| Wrongly blamed: chart | single | split | Size error (OEE points): chart | single | split |",
        "|---|--:|--:|--:|--:|--:|--:|--:|--:|--:|--:|",
    ]
    for name in [*FAMILIES, "all"]:
        group = [c for c in cases if name in (c.family, "all")]
        if not group:
            continue
        row = [name, str(len(group))]
        for m in METHODS:
            hits = [h for c in group if (h := main_cause_found(c, m)) is not None]
            row.append(f"{sum(hits)}/{len(hits)}" if hits else "-")
        row += [str(sum(false_blame(c, m) for c in group)) for m in METHODS]
        row += [f"{mean(size_error(c, m) for c in group):.2f}" for m in METHODS]
        lines.append("| " + " | ".join(row) + " |")
    errors = [100 * c.model_error for c in cases]
    lines += [
        "",
        f"Twin against counted output: median {median(errors):.2f} %, worst {max(errors):.2f} %, "
        f"{sum(c.low_confidence for c in cases)} of {len(cases)} shifts marked low confidence.",
    ]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seeds", type=int, default=20, help="shifts per situation")
    parser.add_argument("--first-seed", type=int, default=0)
    parser.add_argument("--family", action="append", choices=list(FAMILIES))
    parser.add_argument("--json", help="write every case to this file")
    parser.add_argument("--misses", action="store_true", help="list the shifts that went wrong")
    args = parser.parse_args()
    jobs = [
        (family, seed)
        for family in args.family or FAMILIES
        for seed in range(args.first_seed, args.first_seed + args.seeds)
    ]
    with ProcessPoolExecutor() as pool:
        cases = list(pool.map(evaluate, *zip(*jobs, strict=True), chunksize=4))
    print(report(cases))
    if args.misses:
        for c in cases:
            if main_cause_found(c, "split") is False or false_blame(c, "split"):
                truth = {k: round(v) for k, v in c.truth.items()}
                found = {k: round(v) for k, v in c.found["split"].items() if v >= 1}
                print(f"{c.family} {c.seed}: ideal {c.ideal:.0f} truth {truth} found {found}")
    if args.json:
        with open(args.json, "w") as f:
            json.dump([asdict(c) for c in cases], f, indent=1)


if __name__ == "__main__":
    main()
