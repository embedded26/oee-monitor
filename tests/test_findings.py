from datetime import UTC, datetime, timedelta

from oee_monitor.db.models import CountEvent, Line, Machine, StateEvent, ThresholdRule
from oee_monitor.services.findings import evaluate_all_rules

START = datetime(2026, 1, 5, 0, 0, tzinfo=UTC)


def _setup_machine(db):
    line = Line(name="l1")
    db.add(line)
    db.flush()
    machine = Machine(line_id=line.id, name="m1", ideal_cycle_time_s=5.0)
    db.add(machine)
    db.commit()
    db.refresh(machine)
    return machine


def test_rule_creates_finding_when_availability_breaches_threshold(db):
    machine = _setup_machine(db)
    now = START + timedelta(hours=8)
    # Only 2 of the last 8 hours were RUNNING -> availability = 0.25, well
    # below an 0.70 threshold.
    db.add(StateEvent(machine_id=machine.id, ts=START, state="DOWN", reason_code="breakdown"))
    db.add(StateEvent(machine_id=machine.id, ts=now - timedelta(hours=2), state="RUNNING"))
    rule = ThresholdRule(
        machine_id=machine.id, metric="availability", threshold=0.70, window_hours=8.0
    )
    db.add(rule)
    db.commit()

    findings = evaluate_all_rules(db, now=now)
    db.commit()

    assert len(findings) == 1
    assert findings[0].metric == "availability"
    assert findings[0].status == "open"
    assert findings[0].actual_value < 0.70


def test_rule_does_not_fire_when_above_threshold(db):
    machine = _setup_machine(db)
    now = START + timedelta(hours=8)
    db.add(StateEvent(machine_id=machine.id, ts=START, state="RUNNING"))
    rule = ThresholdRule(
        machine_id=machine.id, metric="availability", threshold=0.70, window_hours=8.0
    )
    db.add(rule)
    db.commit()

    findings = evaluate_all_rules(db, now=now)
    db.commit()
    assert findings == []


def test_finding_resolves_once_metric_recovers(db):
    machine = _setup_machine(db)
    breach_time = START + timedelta(hours=8)
    db.add(StateEvent(machine_id=machine.id, ts=START, state="DOWN", reason_code="breakdown"))
    rule = ThresholdRule(
        machine_id=machine.id, metric="availability", threshold=0.70, window_hours=8.0
    )
    db.add(rule)
    db.commit()

    opened = evaluate_all_rules(db, now=breach_time)
    db.commit()
    assert len(opened) == 1
    assert opened[0].status == "open"

    # Machine starts running and stays up for the whole next window.
    recovery_time = breach_time + timedelta(hours=8)
    db.add(StateEvent(machine_id=machine.id, ts=breach_time, state="RUNNING"))
    db.commit()

    evaluate_all_rules(db, now=recovery_time)
    db.commit()

    db.refresh(opened[0])
    assert opened[0].status == "resolved"
    assert opened[0].resolved_at is not None


def test_quality_rule_uses_count_events(db):
    machine = _setup_machine(db)
    now = START + timedelta(hours=1)
    db.add(StateEvent(machine_id=machine.id, ts=START, state="RUNNING"))
    db.add(CountEvent(machine_id=machine.id, ts=now, good_count=50, reject_count=50))
    rule = ThresholdRule(machine_id=machine.id, metric="quality", threshold=0.9, window_hours=1.0)
    db.add(rule)
    db.commit()

    findings = evaluate_all_rules(db, now=now)
    db.commit()
    assert len(findings) == 1
    assert findings[0].metric == "quality"
    assert findings[0].actual_value == 0.5
