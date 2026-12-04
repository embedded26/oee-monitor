from datetime import UTC, datetime, timedelta

import pytest

from oee_monitor.db.models import Line, Machine, StateEvent
from oee_monitor.services.mtbf_mttr import compute_mtbf_mttr

START = datetime(2026, 1, 5, 0, 0, tzinfo=UTC)


def test_mtbf_mttr_from_two_breakdowns(db):
    """RUNNING 0-2h, BREAKDOWN 2-2.5h (30 min), RUNNING 2.5-6h, BREAKDOWN
    6-6.25h (15 min), RUNNING 6.25-10h.

    total_uptime = 2h + 3.5h + 3.75h = 9.25h = 33300 s
    total_downtime (breakdowns) = 30min + 15min = 45min = 2700 s
    failure_count = 2
    MTBF = 33300 / 2 = 16650 s
    MTTR = 2700 / 2 = 1350 s
    """
    line = Line(name="l1")
    db.add(line)
    db.flush()
    machine = Machine(line_id=line.id, name="m1", ideal_cycle_time_s=5.0)
    db.add(machine)
    db.flush()

    db.add(StateEvent(machine_id=machine.id, ts=START, state="RUNNING"))
    t1 = START + timedelta(hours=2)
    db.add(StateEvent(machine_id=machine.id, ts=t1, state="DOWN", reason_code="breakdown"))
    t2 = t1 + timedelta(minutes=30)
    db.add(StateEvent(machine_id=machine.id, ts=t2, state="RUNNING"))
    t3 = t2 + timedelta(hours=3.5)
    db.add(StateEvent(machine_id=machine.id, ts=t3, state="DOWN", reason_code="breakdown"))
    t4 = t3 + timedelta(minutes=15)
    db.add(StateEvent(machine_id=machine.id, ts=t4, state="RUNNING"))
    db.commit()

    end = t4 + timedelta(hours=3.75)
    result = compute_mtbf_mttr(db, machine.id, START, end)

    assert result.failure_count == 2
    assert result.total_uptime_s == pytest.approx(33300.0)
    assert result.total_downtime_s == pytest.approx(2700.0)
    assert result.mtbf_s == pytest.approx(16650.0)
    assert result.mttr_s == pytest.approx(1350.0)


def test_mtbf_mttr_undefined_with_no_failures(db):
    line = Line(name="l1")
    db.add(line)
    db.flush()
    machine = Machine(line_id=line.id, name="m1", ideal_cycle_time_s=5.0)
    db.add(machine)
    db.flush()

    db.add(StateEvent(machine_id=machine.id, ts=START, state="RUNNING"))
    db.commit()

    end = START + timedelta(hours=4)
    result = compute_mtbf_mttr(db, machine.id, START, end)
    assert result.failure_count == 0
    assert result.mtbf_s is None
    assert result.mttr_s is None


def test_non_breakdown_reasons_excluded_by_default(db):
    """changeover and no_material are planned/logistics stoppages, not
    failures, so they must not be counted as failures by default."""
    line = Line(name="l1")
    db.add(line)
    db.flush()
    machine = Machine(line_id=line.id, name="m1", ideal_cycle_time_s=5.0)
    db.add(machine)
    db.flush()

    db.add(StateEvent(machine_id=machine.id, ts=START, state="RUNNING"))
    t1 = START + timedelta(hours=1)
    db.add(StateEvent(machine_id=machine.id, ts=t1, state="DOWN", reason_code="changeover"))
    t2 = t1 + timedelta(minutes=20)
    db.add(StateEvent(machine_id=machine.id, ts=t2, state="RUNNING"))
    db.commit()

    end = t2 + timedelta(hours=1)
    result = compute_mtbf_mttr(db, machine.id, START, end)
    assert result.failure_count == 0
    assert result.mtbf_s is None
