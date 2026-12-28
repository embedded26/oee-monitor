import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from oee_monitor.explain.attribution import EXACT_LIMIT, split_loss
from oee_monitor.explain.model import Cause, Kind


def causes(n):
    return [Cause(f"c{i}", Kind.STOP, "m", ()) for i in range(n)]


def table(values):
    """Output function that looks the result up by the set of removed causes."""
    values = np.asarray(values, dtype=float)

    def output(removed):
        return values[(removed @ (1 << np.arange(removed.shape[1]))).astype(int)]

    return output


def shares(split):
    return {a.cause.key: a.parts for a in split.attributions}


@given(
    st.integers(1, 5).flatmap(lambda n: st.lists(st.floats(0, 1e4), min_size=2**n, max_size=2**n))
)
def test_shares_add_up_to_the_loss(values):
    n = len(values).bit_length() - 1
    split = split_loss(causes(n), table(values))
    assert sum(shares(split).values()) == pytest.approx(values[-1] - values[0], abs=1e-6)


def test_two_stops_that_hide_each_other_share_the_loss():
    # Removing one of them changes nothing, because the other still blocks the line.
    split = split_loss(causes(2), table([900, 900, 900, 1000]))
    assert shares(split) == {"c0": 50, "c1": 50}
    assert all(a.alone == 0 for a in split.attributions)
    assert {a.cause.key: a.masked_by for a in split.attributions} == {"c0": "c1", "c1": "c0"}


def test_a_harmless_cause_gets_nothing():
    split = split_loss(causes(2), table([900, 1000, 900, 1000]))
    assert shares(split) == {"c0": 100, "c1": 0}


@settings(max_examples=10, deadline=None)
@given(st.integers(0, 1000))
def test_sampling_agrees_with_the_exact_result(seed):
    n = EXACT_LIMIT + 2
    rng = np.random.default_rng(seed)
    effect, pair = rng.uniform(0, 100, n), rng.uniform(0, 50)

    def output(removed):  # additive, but the first two causes hide each other
        return removed @ effect + pair * (removed[:, 0] & removed[:, 1])

    split = split_loss(causes(n), output)
    exact = effect + np.array([pair / 2, pair / 2] + [0] * (n - 2))
    assert split.outcomes is None
    for a in split.attributions:
        i = int(a.cause.key[1:])
        assert abs(a.parts - exact[i]) <= 5 * a.std_error + 1e-6
    assert sum(shares(split).values()) == pytest.approx(exact.sum())
