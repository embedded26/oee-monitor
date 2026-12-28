"""One test for each kind of fault: inject it, record the signals, and look for it."""

import pytest

from oee_monitor.explain.engine import explain
from oee_monitor.explain.model import Interval, Sample
from oee_monitor.plant.faults import (
    Breakdown,
    CounterReset,
    FalseWaiting,
    MaterialShortage,
    MicroStops,
    OutfeedBlocked,
    ScrapBurst,
    SlowRunning,
    TelemetryGap,
    UtilityDrop,
)
from oee_monitor.plant.recorder import run
from tests.explain.shifts import HOUR, LINE, PLANT, explained, parts_by_cause, recorded, samples_of

FAULTS = {
    "stop:labeller:42": Breakdown("labeller", 2000, 900, 42),
    "stop:capper:7": MicroStops("capper", 1500, 6000, 90, 25, 7),
    "slow:labeller": SlowRunning("labeller", 1500, 6000, 1.4),
    "scrap:labeller": ScrapBurst("labeller", 1500, 6000, 0.2),
    "supply": MaterialShortage(2000, 1200),
    "outfeed": OutfeedBlocked(2000, 1200),
    "false_wait:labeller": FalseWaiting("labeller", 2000, 900),
    "condition:air_pressure": UtilityDrop(
        "air_pressure", 1500, 6000, 4.4, ("filler", "capper"), 1.6
    ),
}


@pytest.mark.parametrize("key", FAULTS)
def test_an_injected_fault_is_the_largest_cause(key):
    fault = FAULTS[key]
    result = explained(fault)
    lost = run(PLANT, (), 2 * HOUR).good_out - run(PLANT, (fault,), 2 * HOUR).good_out
    named = [a for a in result.causes if a.cause.kind != "background"]
    assert named[0].cause.key == key
    # The size of the loss is compared with a second run of the plant without the fault.
    assert named[0].parts == pytest.approx(lost, abs=max(8, 0.05 * lost))
    assert not result.diagnostics.low_confidence


def test_nothing_is_blamed_when_nothing_happened():
    assert set(parts_by_cause(explained())) <= {"background"}


def test_all_losses_add_up():
    result = explained(*FAULTS.values())
    total = sum(a.parts for a in result.causes) + result.structural + result.model_error
    assert total == pytest.approx(result.ideal_parts - result.good_parts)


def test_a_stop_that_the_buffer_absorbs_costs_little():
    causes = parts_by_cause(explained(Breakdown("filler", 2000, 45, 21)))
    assert causes["stop:filler:21"] < 3


def test_stops_at_the_same_time_share_the_loss():
    a, b = Breakdown("capper", 2000, 1500, 7), Breakdown("packer", 2000, 1500, 9)
    result = explained(a, b)
    found = {x.cause.key: x for x in result.causes}
    first, second = found["stop:capper:7"], found["stop:packer:9"]
    assert first.parts > 100 and second.parts > 100
    # Alone, either looks far less important than it is.
    assert min(first.alone, second.alone) < 0.5 * min(first.parts, second.parts)
    assert first.masked_by == "stop:packer:9" or second.masked_by == "stop:capper:7"


def test_missing_data_without_a_loss_is_not_blamed():
    result = explained(TelemetryGap(2000, 600), CounterReset("packer", 4000))
    assert not {k: v for k, v in parts_by_cause(result).items() if k != "background" and v > 3}
    assert result.diagnostics.unobserved_s["filler"] > 500


def test_a_loss_without_data_is_called_unobserved():
    result = explained(TelemetryGap(2000, 2000), Breakdown("packer", 2200, 1500, 33))
    causes = parts_by_cause(result)
    assert causes["unobserved"] > 300
    assert not any(k.startswith("stop:") for k in causes)


def test_a_bad_reading_outside_the_limits_blames_nobody_without_a_slow_machine():
    causes = parts_by_cause(explained(UtilityDrop("air_pressure", 1500, 6000, 4.4)))
    assert causes.get("condition:air_pressure", 0.0) < 3


def test_breaks_are_not_losses():
    faults = (Breakdown("labeller", 2000, 900, 42),)
    samples = samples_of(recorded(*faults))
    planned = [Interval(0.0, 1990.0), Interval(2910.0, 2 * HOUR)]
    result = explain(LINE, samples, Interval(0.0, 2 * HOUR), planned)
    assert result.planned_s == pytest.approx(2 * HOUR - 920)
    assert parts_by_cause(result).get("stop:labeller:42", 0.0) < 3


def test_a_window_without_samples_is_not_trusted():
    result = explain(LINE, [Sample("filler.state", 0.0, 6.0)], Interval(0.0, HOUR))
    assert result.good_parts == 0
    assert result.diagnostics.low_confidence


def test_order_of_samples_does_not_matter():
    fault = FAULTS["stop:labeller:42"]
    backwards = explain(LINE, samples_of(recorded(fault))[::-1], Interval(0.0, 2 * HOUR))
    assert parts_by_cause(backwards) == parts_by_cause(explained(fault))
