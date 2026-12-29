import pytest

from oee_monitor.explain.model import Attribution, Cause, Episode, Kind
from oee_monitor.explain.narrative import describe_cause, summarize
from oee_monitor.explain.replay import shift_view, trace
from oee_monitor.plant.faults import Breakdown, MaterialShortage
from tests.explain.shifts import explained


@pytest.fixture(scope="module")
def result():
    return explained(Breakdown("packer", 2000, 1500, 42), MaterialShortage(5000, 1500))


def test_waiting_is_followed_to_the_machine_that_stopped(result):
    steps = trace(result, "filler", 3400.0)
    assert [s.machine for s in steps] == ["filler", "capper", "labeller", "packer"]
    assert [s.activity for s in steps] == ["wait", "wait", "wait", "stop"]
    assert [s.cause for s in steps] == [None, None, None, "stop:packer:42"]


def test_waiting_for_material_is_followed_upstream(result):
    steps = trace(result, "packer", 6400.0)
    assert steps[-1].machine == "filler"
    assert steps[-1].cause == "supply"


def test_unknown_machine_and_time(result):
    with pytest.raises(ValueError, match="nobody"):
        trace(result, "nobody", 3400.0)
    with pytest.raises(ValueError):
        trace(result, "filler", 1e9)


def test_view_and_summary(result):
    view = shift_view(result)
    assert [m["name"] for m in view["machines"]] == ["filler", "capper", "labeller", "packer"]
    text = summarize(result)
    assert f"{100 * result.oee:.1f} %" in text
    assert "packer stopped with code 42" in text


@pytest.mark.parametrize("kind", Kind)
def test_every_kind_of_cause_has_a_sentence(kind):
    episode = Episode("packer", 0.0, 600.0, 0.5, "4.00 s per part instead of 3 s")
    cause = Cause(kind.value, kind, "packer", (episode,), 7, "air_pressure")
    text = describe_cause(Attribution(cause, 10.0, 10.0))
    assert text[0].isupper() or text.startswith(("packer", "air_pressure"))
    if kind is not Kind.BACKGROUND:
        assert text != describe_cause(Attribution(Cause("b", Kind.BACKGROUND, None, ()), 1.0, 1.0))
