"""Events derived from raw signals must not depend on the order in which the signals arrive."""

import random
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select

from oee_monitor.db.models import CountEvent, Line, Machine, SignalSample, StateEvent
from oee_monitor.purge import purge
from oee_monitor.services.signals import project_events, store_samples
from oee_monitor.timeutil import as_utc

T0 = datetime(2026, 5, 4, 6, 0, 7, tzinfo=UTC)


@pytest.fixture
def line(db):
    line = Line(name="line-1", machines=[Machine(name="m", ideal_cycle_time_s=2, position=1)])
    db.add(line)
    db.commit()
    return line


def shift(minutes=30):
    """One part every 3 seconds, except for a breakdown from minute 10 to 13."""
    rows, parts = [], 0
    for second in range(0, minutes * 60, 3):
        ts, down = T0 + timedelta(seconds=second), 600 <= second < 780
        parts += not down
        rows += [("m.good_total", ts, float(parts)), ("m.reject_total", ts, float(parts // 50))]
        if second in (0, 600, 780):
            rows += [("m.state", ts, 2.0 if down else 6.0), ("m.fault_code", ts, float(down) * 7)]
    return rows


def send(db, line, rows):
    store_samples(db, line, rows)
    project_events(db, line, {"m": max(ts for _, ts, _ in rows)})
    db.commit()


def events(db):
    states = db.scalars(select(StateEvent).order_by(StateEvent.ts, StateEvent.id))
    counts = db.execute(select(func.sum(CountEvent.good_count), func.sum(CountEvent.reject_count)))
    return [(as_utc(e.ts), e.state, e.reason_code) for e in states], counts.one()


def expected(db, line):
    send(db, line, shift())
    found = events(db)
    for model in (StateEvent, CountEvent, SignalSample):
        db.query(model).delete()
    line.machines[0].projected_until = None
    db.commit()
    return found


@pytest.mark.parametrize("seed", range(8))
def test_order_of_arrival_does_not_matter(db, line, seed):
    want = expected(db, line)
    assert [e[1] for e in want[0]] == ["RUNNING", "DOWN", "RUNNING"]
    rng = random.Random(seed)
    rows = shift()
    if seed % 2:
        rng.shuffle(rows)  # single samples are late
    parts = [rows[i : i + 150] for i in range(0, len(rows), 150)]
    rng.shuffle(parts)  # whole batches are late
    for part in parts:
        send(db, line, part)
    assert events(db) == want


def test_events_reported_by_hand_are_kept(db, line):
    db.add(StateEvent(machine_id=line.machines[0].id, ts=T0, state="IDLE"))
    rows = shift()
    send(db, line, rows[200:])
    send(db, line, rows[:200])
    states = db.scalars(select(StateEvent.state).where(StateEvent.derived.is_(False))).all()
    assert states == ["IDLE"]


def test_purge_keeps_events_and_the_last_value(db, line):
    rows = shift()
    send(db, line, rows)
    before = events(db)
    cut = T0 + timedelta(minutes=20)

    deleted = purge(1, now=cut + timedelta(days=1))

    db.expire_all()
    left = db.scalars(select(SignalSample)).all()
    assert deleted and len(left) == len(rows) - deleted
    assert {s.signal for s in left} == {"m.good_total", "m.reject_total", "m.state", "m.fault_code"}
    assert events(db) == before

    # Signals of the deleted time are no longer accepted, or its events would be derived from them.
    late = T0 + timedelta(minutes=5, seconds=1)
    assert store_samples(db, line, [("m.good_total", late, 100.0)]) == 0
    # Later ones are, and nothing is lost where the deleted part ends.
    late = cut + timedelta(seconds=1)
    assert store_samples(db, line, [("m.fault_code", late, 0.0)]) == 1
    db.commit()
    assert events(db) == before
    assert purge(0) == 0
