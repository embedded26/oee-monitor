"""Unit tests for the OEE calculation engine with hand-computed expected
values. Each test states the arithmetic in a comment so the expected numbers
can be checked by inspection, independent of the implementation."""

from datetime import UTC, datetime, timedelta

import pytest

from oee_monitor.db.models import CountEvent, Line, Machine, StateEvent
from oee_monitor.services.oee import compute_line_oee, compute_machine_oee

START = datetime(2026, 1, 5, 8, 0, tzinfo=UTC)  # a Monday


def _line(db, name="line-1"):
    line = Line(name=name)
    db.add(line)
    db.flush()
    return line


def test_oee_continuous_run_no_shift_no_downtime(db):
    """No shift pattern -> the whole queried period is planned. The machine
    runs continuously for 2 hours with no stoppage.

    planned_time = run_time = 7200 s            -> Availability = 1.0
    ideal_cycle_time = 10 s, total_count = 600   -> Performance = 10*600/7200 = 0.833333...
    good = 570, reject = 30, total = 600         -> Quality = 570/600 = 0.95
    OEE = 1.0 * 0.833333... * 0.95 = 0.791666...
    """
    line = _line(db)
    machine = Machine(line_id=line.id, name="m1", ideal_cycle_time_s=10.0)
    db.add(machine)
    db.flush()

    end = START + timedelta(hours=2)
    db.add(StateEvent(machine_id=machine.id, ts=START, state="RUNNING"))
    db.add(CountEvent(machine_id=machine.id, ts=end, good_count=570, reject_count=30))
    db.commit()
    db.refresh(machine)

    result = compute_machine_oee(db, machine, START, end)

    assert result.planned_time_s == pytest.approx(7200.0)
    assert result.run_time_s == pytest.approx(7200.0)
    assert result.down_time_s == pytest.approx(0.0)
    assert result.availability == pytest.approx(1.0)
    assert result.performance == pytest.approx(10 * 600 / 7200)
    assert result.quality == pytest.approx(570 / 600)
    expected_oee = 1.0 * (10 * 600 / 7200) * (570 / 600)
    assert result.oee == pytest.approx(expected_oee)
    assert result.oee == pytest.approx(0.7916666666666666)


def test_oee_with_a_breakdown_interval(db):
    """An 8-hour period (used directly as the planned window, no shift
    pattern configured) with one 1-hour breakdown in the middle.

    planned_time = 28800 s
    run_time = 4h + 3h = 25200 s                   -> Availability = 25200/28800 = 0.875
    ideal_cycle_time = 5 s, total_count = 4536      -> Performance = 5*4536/25200 = 0.9
    good = 4300, reject = 236, total = 4536         -> Quality = 4300/4536 = 0.94800...
    OEE = 0.875 * 0.9 * (4300/4536) = 0.746...
    """
    line = _line(db)
    machine = Machine(line_id=line.id, name="m1", ideal_cycle_time_s=5.0)
    db.add(machine)
    db.flush()

    end = START + timedelta(hours=8)
    down_start = START + timedelta(hours=4)
    down_end = down_start + timedelta(hours=1)

    db.add(StateEvent(machine_id=machine.id, ts=START, state="RUNNING"))
    db.add(StateEvent(machine_id=machine.id, ts=down_start, state="DOWN", reason_code="breakdown"))
    db.add(StateEvent(machine_id=machine.id, ts=down_end, state="RUNNING"))
    db.add(CountEvent(machine_id=machine.id, ts=end, good_count=4300, reject_count=236))
    db.commit()
    db.refresh(machine)

    result = compute_machine_oee(db, machine, START, end)

    assert result.planned_time_s == pytest.approx(28800.0)
    assert result.run_time_s == pytest.approx(25200.0)
    assert result.down_time_s == pytest.approx(3600.0)
    assert result.availability == pytest.approx(0.875)
    assert result.performance == pytest.approx(0.9)
    assert result.quality == pytest.approx(4300 / 4536)
    expected_oee = 0.875 * 0.9 * (4300 / 4536)
    assert result.oee == pytest.approx(expected_oee)


def test_performance_is_capped_at_one(db):
    """If a machine out-produces its theoretical ideal rate (e.g. an
    optimistic ideal cycle time was configured), Performance is capped at
    100% rather than reporting over 100%, which is not physically meaningful
    for this ratio in a correctly-tuned line."""
    line = _line(db)
    machine = Machine(line_id=line.id, name="m1", ideal_cycle_time_s=1.0)
    db.add(machine)
    db.flush()

    end = START + timedelta(hours=1)
    db.add(StateEvent(machine_id=machine.id, ts=START, state="RUNNING"))
    # 1 hour = 3600 s of run time; ideal cycle 1 s -> ideal count is 3600.
    # Report far more than that.
    db.add(CountEvent(machine_id=machine.id, ts=end, good_count=5000, reject_count=0))
    db.commit()
    db.refresh(machine)

    result = compute_machine_oee(db, machine, START, end)
    assert result.performance == pytest.approx(1.0)


def test_zero_planned_time_and_zero_total_count_are_safe(db):
    """A machine with no state events and no count events in the period
    reports all-zero ratios rather than raising a division error."""
    line = _line(db)
    machine = Machine(line_id=line.id, name="m1", ideal_cycle_time_s=5.0)
    db.add(machine)
    db.commit()
    db.refresh(machine)

    end = START + timedelta(hours=1)
    result = compute_machine_oee(db, machine, START, end)
    assert result.planned_time_s == pytest.approx(3600.0)  # no shift -> whole period planned
    assert result.run_time_s == pytest.approx(0.0)
    assert result.availability == pytest.approx(0.0)
    assert result.performance == pytest.approx(0.0)
    assert result.quality == pytest.approx(0.0)
    assert result.oee == pytest.approx(0.0)


def test_line_rollup_equals_weighted_aggregate_of_machines(db):
    """Two machines on the same line, each running the full 1-hour period
    with no downtime, different ideal cycle times and counts. The line
    rollup's Availability/Quality are the pooled ratios, and OEE still equals
    Availability * Performance * Quality at line level.

    m1: ideal=2s, run=3600s, good=1700, reject=100 (total=1800)
        -> performance = 2*1800/3600 = 1.0, quality = 1700/1800
    m2: ideal=4s, run=3600s, good=800,  reject=100 (total=900)
        -> performance = 4*900/3600 = 1.0, quality = 800/900

    Pooled: run_time=7200, planned_time=7200 -> availability=1.0
    total_count = 2700, weighted ideal = (2*1800 + 4*900)/2700 = 2.666...
    performance = 2.666...*2700/7200 = 1.0 (both machines were at 100%)
    quality = (1700+800)/2700 = 2500/2700 = 0.9259259...
    OEE = 1.0 * 1.0 * 0.9259259...
    """
    line = _line(db)
    m1 = Machine(line_id=line.id, name="m1", ideal_cycle_time_s=2.0)
    m2 = Machine(line_id=line.id, name="m2", ideal_cycle_time_s=4.0)
    db.add_all([m1, m2])
    db.flush()

    end = START + timedelta(hours=1)
    for m in (m1, m2):
        db.add(StateEvent(machine_id=m.id, ts=START, state="RUNNING"))
    db.add(CountEvent(machine_id=m1.id, ts=end, good_count=1700, reject_count=100))
    db.add(CountEvent(machine_id=m2.id, ts=end, good_count=800, reject_count=100))
    db.commit()
    db.refresh(line)

    result = compute_line_oee(db, line.id, line.machines, START, end)

    assert result.planned_time_s == pytest.approx(7200.0)
    assert result.run_time_s == pytest.approx(7200.0)
    assert result.availability == pytest.approx(1.0)
    assert result.quality == pytest.approx(2500 / 2700)
    assert result.performance == pytest.approx(1.0)
    assert result.oee == pytest.approx(result.availability * result.performance * result.quality)
    assert result.oee == pytest.approx(2500 / 2700)
