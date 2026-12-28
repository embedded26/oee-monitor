"""Shifts that once got a wrong answer, and one of each kind. The benchmark measures many more."""

import pytest

from benchmarks.attribution import evaluate, false_blame, main_cause_found
from oee_monitor.plant.scenarios import FAMILIES

HARD = [
    ("false waiting", 403, None),  # an empty buffer was taken for a full one
    ("false waiting", 404, None),  # both machines began to wait in the same second
    ("overlapping stops", 406, None),
    ("supply or outfeed", 502, "poor polling"),  # a small buffer that never seemed empty
    ("shared condition", 401, "poor polling"),  # slow running was lost in the noise of polling
    ("harmless excursion", 400, "poor polling"),
    ("blind but fine", 401, "all"),  # a wrong cycle time was reported as slow running
    ("overlapping stops", 407, "all"),
]


@pytest.mark.parametrize(("family", "seed", "stress"), HARD)
def test_hard_shifts(family, seed, stress):
    case = evaluate(family, seed, stress)
    assert main_cause_found(case, "split") is not False
    assert not false_blame(case, "split")


@pytest.mark.parametrize("family", FAMILIES)
def test_each_situation(family):
    case = evaluate(family, 5)
    assert main_cause_found(case, "split") is not False
    assert not false_blame(case, "split")
    assert case.model_error < 0.01
