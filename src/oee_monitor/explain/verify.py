"""Checks a certificate without the engine that wrote it.

Only the standard library is used and nothing is imported from this package, so an error in the
engine cannot hide itself here. Run it as a program:

    python -m oee_monitor.explain.verify certificate.json [samples.csv]

Without samples it checks that the claims follow from the evidence in the certificate. With the
samples it also checks that the evidence is what was recorded and that nothing was left out. What it
cannot check is listed by :func:`unchecked` and printed with the result.
"""

from __future__ import annotations

import csv
import hashlib
import json
import sys
from collections.abc import Iterable
from math import factorial, isclose
from typing import Any

_STOPPED_EXCEPT = {4, 5, 6, 13, 14}  # PackML numbers for idle, suspended and running states
_WIDTHS = (1 << 16, 1 << 32)
_TABLE_LIMIT = 10  # up to this many causes a certificate must hold the table of outcomes
_MAX_MODEL_ERROR = 0.03
_MEASURED = ("slow", "pace", "scrap")

Reading = tuple[str, float, float]


def verify(certificate: dict[str, Any], samples: Iterable[Reading] | None = None) -> list[str]:
    """Return every problem found. An empty list means that the certificate holds."""
    check = _Check(certificate)
    try:
        check.result()
        check.account()
        check.confidence()
        check.shares()
        check.episodes()
        if samples is not None:
            check.record(list(samples))
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        check.problems.append(f"the certificate is malformed: {type(exc).__name__}: {exc}")
    return check.problems


def unchecked(certificate: dict[str, Any], samples: bool) -> list[str]:
    """What a certificate without problems still leaves to trust."""
    open_points = ["that the line model fits the real line; the certificate states its error"]
    if certificate["outcomes"] is None:
        open_points.append(
            "how the loss is shared between the causes: there are too many for a table of "
            "outcomes, so only the sum was checked"
        )
    else:
        open_points.append("the outputs in the table of outcomes, which come from the line model")
    if any(c["kind"] in _MEASURED for c in certificate["causes"]):
        open_points.append("the measured speed and scrap of slow, pace and scrap episodes")
    if not samples:
        open_points.append("that the evidence was really recorded, because no samples were given")
    return open_points


class _Check:
    def __init__(self, certificate: dict[str, Any]) -> None:
        self.c = certificate
        self.problems: list[str] = []

    def equal(self, what: str, claimed: float, found: float, tolerance: float = 1e-6) -> None:
        if not isclose(claimed, found, rel_tol=1e-9, abs_tol=tolerance):
            self.problems.append(f"{what}: claimed {claimed:g}, found {found:g}")

    def expect(self, holds: bool, problem: str) -> None:
        if not holds:
            self.problems.append(problem)

    def cited(self, numbers: list[int]) -> list[Reading]:
        if any(n < 0 for n in numbers):
            raise ValueError("negative evidence number")
        return [tuple(self.c["evidence"][n]) for n in numbers]  # type: ignore[misc]

    def result(self) -> None:
        """Good parts and OEE, from the readings of the last counter."""
        result, line = self.c["result"], self.c["line"]
        planned = sum(end - start for start, end in self.c["planned"])
        pace = max(m["ideal_cycle_s"] for m in line["machines"])
        counter = f"{line['machines'][-1]['name']}.good_total"
        low = high = 0.0
        for part in self.c["output"]:
            readings = self.cited(part["readings"])
            start, end = part["planned"]
            self.expect(
                all(r[0] == counter for r in readings), "output is proven with a foreign counter"
            )
            self.expect(
                all(r[1] <= end for r in readings)
                and all(r[1] > start for r in readings[1:])
                and all(a[1] < b[1] for a, b in zip(readings, readings[1:], strict=False)),
                "output readings are out of order or outside planned time",
            )
            for before, after in zip(readings, readings[1:], strict=False):
                made, most = _parts(before, after, 0.8 * line["machines"][-1]["ideal_cycle_s"])
                low, high = low + made, high + most
        self.expect(
            [p["planned"] for p in self.c["output"]] == self.c["planned"],
            "output is not proven for all planned time",
        )
        self.equal("planned time", result["planned_s"], planned)
        self.equal("ideal parts", result["ideal_parts"], planned / pace)
        self.equal("good parts", result["good_parts"], low)
        self.expect(result["good_parts_high"] >= high, "upper limit of good parts is too low")
        if planned > 0:
            self.equal("OEE", result["oee"], low / (planned / pace))

    def account(self) -> None:
        """Do the causes, the structural part and the model error add up to the loss?"""
        account, result = self.c["account"], self.c["result"]
        lost = result["ideal_parts"] - result["good_parts"]
        self.equal("lost parts", account["lost_parts"], lost)
        self.equal(
            "structural", account["structural"], result["ideal_parts"] - account["undisturbed"]
        )
        self.equal(
            "model error", account["model_error"], account["as_happened"] - result["good_parts"]
        )
        total = sum(c["parts"] for c in self.c["causes"])
        self.equal(
            "sum of all losses", lost, total + account["structural"] + account["model_error"], 1e-4
        )

    def confidence(self) -> None:
        """The model error is what lies outside the range that the counter allows."""
        account, result, stated = self.c["account"], self.c["result"], self.c["diagnostics"]
        twin, ideal = account["as_happened"], result["ideal_parts"]
        miss = max(result["good_parts"] - twin, twin - result["good_parts_high"], 0.0)
        share = miss / ideal if ideal else 0.0
        self.equal("share of the model error", stated["model_error_share"], share)
        low = share > _MAX_MODEL_ERROR or bool(stated["warnings"])
        self.expect(stated["low_confidence"] == low, "the stated confidence is wrong")
        for c in self.c["causes"]:
            points = 100 * c["parts"] / ideal if ideal else 0.0
            self.equal(f"OEE points of {c['key']}", c["oee_points"], points)

    def shares(self) -> None:
        """Compute the shares again from the table of outcomes."""
        table = self.c["outcomes"]
        if table is None:
            few = len(self.c["causes"]) <= _TABLE_LIMIT
            self.expect(not few, "the table of outcomes is missing, so no share is proven")
            return
        order, parts = table["order"], table["parts"]
        n = len(order)
        claimed = {c["key"]: c for c in self.c["causes"]}
        self.expect(sorted(order) == sorted(claimed), "outcomes do not cover the causes")
        self.expect(len(parts) == 2**n, "the table of outcomes is incomplete")
        self.equal("output as it happened", self.c["account"]["as_happened"], parts[0])
        self.equal("undisturbed output", self.c["account"]["undisturbed"], parts[2**n - 1])
        for i, key in enumerate(order):
            share = 0.0
            for others in range(2**n):
                if not others >> i & 1:
                    size = bin(others).count("1")
                    weight = factorial(size) * factorial(n - size - 1) / factorial(n)
                    share += weight * (parts[others | 1 << i] - parts[others])
            self.equal(f"share of {key}", claimed[key]["parts"], share, 1e-4)
            self.equal(
                f"effect of {key} alone", claimed[key]["alone"], parts[1 << i] - parts[0], 1e-4
            )

    def episodes(self) -> None:
        limits = {c["signal"]: c for c in self.c["line"]["conditions"]}
        start, end = self.c["window"]
        for cause in self.c["causes"]:
            for e in cause["episodes"]:
                self.expect(
                    start <= e["start"] < e["end"] <= end, f"{cause['key']}: episode out of range"
                )
                if cause["kind"] == "stop":
                    self._stop(cause, e)
                if cause["kind"] in _MEASURED:
                    own = [
                        r for r in self.cited(e["evidence"]) if r[0].startswith(f"{e['machine']}.")
                    ]
                    self.expect(
                        bool(own) and e["machine"] == cause["machine"],
                        f"{cause['key']}: no reading of {cause['machine']} is cited",
                    )
            if cause["kind"] == "condition":
                readings = self.cited(cause["evidence"])
                limit = limits[cause["signal"]]
                outside = [
                    r for r in readings if r[0] == cause["signal"] and _violates(limit, r[2])
                ]
                self.expect(
                    bool(outside), f"{cause['key']}: no reading outside the limits is cited"
                )

    def _stop(self, cause: dict[str, Any], episode: dict[str, Any]) -> None:
        name = cause["machine"]
        readings = [r for r in self.cited(episode["evidence"]) if r[1] <= episode["start"]]
        states = [r for r in readings if r[0] == f"{name}.state"]
        codes = [r for r in readings if r[0] == f"{name}.fault_code"]
        stopped = any(round(r[2]) not in _STOPPED_EXCEPT for r in states)
        coded = any(round(r[2]) == cause["code"] and cause["code"] for r in codes)
        self.expect(stopped or coded, f"{cause['key']}: the cited readings do not show a stop")

    def record(self, samples: list[Reading]) -> None:
        """Compare the certificate with the recorded samples."""
        known = {(s, round(t, 6)): v for s, t, v in samples}
        for signal, ts, value in map(tuple, self.c["evidence"]):
            found = known.get((signal, round(ts, 6)))
            self.expect(found == value, f"{signal} at {ts}: cited {value}, recorded {found}")
        used = self._input(samples)
        self.equal("number of samples", self.c["input"]["samples"], len(used))
        text = "".join(f"{s}\t{t:.6f}\t{v!r}\n" for s, t, v in used)
        same = hashlib.sha256(text.encode()).hexdigest() == self.c["input"]["sha256"]
        self.expect(same, "the recorded samples are not the ones that were analysed")

        counter = f"{self.c['line']['machines'][-1]['name']}.good_total"
        readings = [s for s in used if s[0] == counter]
        fastest = 0.8 * self.c["line"]["machines"][-1]["ideal_cycle_s"]
        breaks = set()
        for a, b in zip(readings, readings[1:], strict=False):
            least, most = _parts(a, b, fastest)
            if b[2] < a[2] or most > least:
                breaks.add(b[1])
        for part in self.c["output"]:
            start, end = part["planned"]
            cited = {r[1] for r in self.cited(part["readings"])}
            inside = {t for t in breaks if start < t <= end}
            self.expect(inside <= cited, "a restart of the final counter is not cited")
            last = max((r[1] for r in readings if start < r[1] <= end), default=None)
            self.expect(
                last is None or last in cited, "the last reading of the output is not cited"
            )

    def _input(self, samples: list[Reading]) -> list[Reading]:
        start, end = self.c["window"]
        kinds = ("state", "fault_code", "good_total", "reject_total", "heartbeat")
        names = [f"{m['name']}.{k}" for m in self.c["line"]["machines"] for k in kinds]
        names += [c["signal"] for c in self.c["line"]["conditions"]]
        by_signal: dict[str, list[Reading]] = {n: [] for n in names}
        for s in samples:
            if s[0] in by_signal and s[1] <= end:
                by_signal[s[0]].append(s)
        used = []
        for name in sorted(by_signal):
            ordered = sorted(by_signal[name], key=lambda r: r[1])
            before = [r for r in ordered if r[1] <= start]
            used += before[-1:] + [r for r in ordered if r[1] > start]
        return used


def _parts(before: Reading, after: Reading, fastest_s: float) -> tuple[float, float]:
    """Parts between two readings of a counter: at least and at most."""
    delta = after[2] - before[2]
    possible = int((after[1] - before[1]) / fastest_s) + 2
    plausible = 10 * possible + 100
    if 0 <= delta <= plausible:
        return delta, delta
    for width in _WIDTHS:
        if before[2] < width and delta + width <= possible:
            return delta + width, delta + width
    least = after[2] if delta < 0 and after[2] <= plausible else 0
    return least, max(least, possible)


def _violates(limit: dict[str, Any], value: float) -> bool:
    low, high = limit["low"], limit["high"]
    return (low is not None and value < low) or (high is not None and value > high)


def main(arguments: list[str]) -> int:
    if not 1 <= len(arguments) <= 2:
        print(__doc__, file=sys.stderr)
        return 2
    with open(arguments[0], encoding="utf-8") as f:
        certificate = json.load(f)
    samples = None
    if len(arguments) == 2:
        with open(arguments[1], newline="", encoding="utf-8") as f:
            samples = [(r["signal"], float(r["ts"]), float(r["value"])) for r in csv.DictReader(f)]
    problems = verify(certificate, samples)
    for problem in problems:
        print("FAIL", problem)
    if not problems:
        cited, total = len(certificate["evidence"]), certificate["input"]["samples"]
        checked = "the evidence and the recorded samples" if samples else "the evidence"
        print(f"OK. The claims follow from {checked} ({cited} of {total} samples cited).")
        print("Not checked:")
        for point in unchecked(certificate, samples is not None):
            print(f"- {point}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
