from datetime import UTC, datetime, timedelta

import pytest

from oee_monitor.db.models import Line, Machine, StateEvent
from oee_monitor.services.downtime import downtime_pareto

START = datetime(2026, 1, 5, 0, 0, tzinfo=UTC)


def test_pareto_breakdown_sums_to_total_and_sorts_descending(db):
    """Three DOWN intervals with different reason codes:
    breakdown: 2 occurrences, 30 min + 20 min = 50 min = 3000 s
    changeover: 1 occurrence, 15 min = 900 s
    no_material: 1 occurrence, 45 min = 2700 s
    total_downtime = 3000 + 900 + 2700 = 6600 s
    Expected order (descending by seconds): breakdown, no_material, changeover.
    """
    line = Line(name="l1")
    db.add(line)
    db.flush()
    machine = Machine(line_id=line.id, name="m1", ideal_cycle_time_s=5.0)
    db.add(machine)
    db.flush()

    t = START
    db.add(StateEvent(machine_id=machine.id, ts=t, state="RUNNING"))
    t += timedelta(hours=1)
    db.add(StateEvent(machine_id=machine.id, ts=t, state="DOWN", reason_code="breakdown"))
    t += timedelta(minutes=30)
    db.add(StateEvent(machine_id=machine.id, ts=t, state="RUNNING"))
    t += timedelta(hours=1)
    db.add(StateEvent(machine_id=machine.id, ts=t, state="DOWN", reason_code="changeover"))
    t += timedelta(minutes=15)
    db.add(StateEvent(machine_id=machine.id, ts=t, state="RUNNING"))
    t += timedelta(hours=1)
    db.add(StateEvent(machine_id=machine.id, ts=t, state="DOWN", reason_code="no_material"))
    t += timedelta(minutes=45)
    db.add(StateEvent(machine_id=machine.id, ts=t, state="RUNNING"))
    t += timedelta(hours=1)
    db.add(StateEvent(machine_id=machine.id, ts=t, state="DOWN", reason_code="breakdown"))
    t += timedelta(minutes=20)
    db.add(StateEvent(machine_id=machine.id, ts=t, state="RUNNING"))
    db.commit()

    end = t + timedelta(hours=1)
    result = downtime_pareto(db, machine.id, START, end)

    assert result.total_downtime_s == pytest.approx(6600.0)
    assert [r.reason_code for r in result.reasons] == ["breakdown", "no_material", "changeover"]
    breakdown = next(r for r in result.reasons if r.reason_code == "breakdown")
    assert breakdown.total_seconds == pytest.approx(3000.0)
    assert breakdown.occurrences == 2
    # shares must sum to 1.0
    assert sum(r.share for r in result.reasons) == pytest.approx(1.0)


def test_pareto_top_n_limits_results(db):
    line = Line(name="l1")
    db.add(line)
    db.flush()
    machine = Machine(line_id=line.id, name="m1", ideal_cycle_time_s=5.0)
    db.add(machine)
    db.flush()

    t = START
    db.add(StateEvent(machine_id=machine.id, ts=t, state="RUNNING"))
    for reason, minutes in [("breakdown", 30), ("changeover", 20), ("no_material", 10)]:
        t += timedelta(hours=1)
        db.add(StateEvent(machine_id=machine.id, ts=t, state="DOWN", reason_code=reason))
        t += timedelta(minutes=minutes)
        db.add(StateEvent(machine_id=machine.id, ts=t, state="RUNNING"))
    db.commit()

    end = t + timedelta(hours=1)
    result = downtime_pareto(db, machine.id, START, end, top_n=2)
    assert len(result.reasons) == 2
    assert result.reasons[0].reason_code == "breakdown"
