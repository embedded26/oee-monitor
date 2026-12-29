from datetime import UTC, datetime, time, timedelta

import pytest

from oee_monitor.db.models import Line, PlannedWindow, ShiftPattern
from oee_monitor.services.calendar import planned_production_seconds


def test_no_shift_pattern_means_whole_period_is_planned(db):
    line = Line(name="l1")
    db.add(line)
    db.commit()
    db.refresh(line)

    start = datetime(2026, 1, 5, 0, 0, tzinfo=UTC)
    end = start + timedelta(days=1)
    assert planned_production_seconds(db, line, start, end) == 24 * 3600


def test_single_shift_with_a_break_reduces_planned_time(db):
    """An 8-hour shift (06:00-14:00) every day, with a 30-minute break
    06:00+4h=10:00-10:30. Planned time over exactly that shift window should
    be 8h - 0.5h = 7.5h."""
    line = Line(name="l1")
    db.add(line)
    db.flush()
    db.add(
        ShiftPattern(
            line_id=line.id,
            name="A",
            weekdays="0,1,2,3,4,5,6",
            start_time=time(6, 0),
            end_time=time(14, 0),
        )
    )
    db.add(
        PlannedWindow(
            line_id=line.id,
            kind="break",
            label="lunch",
            recurrence="daily",
            weekdays="0,1,2,3,4,5,6",
            start_time=time(10, 0),
            end_time=time(10, 30),
        )
    )
    db.commit()
    db.refresh(line)

    start = datetime(2026, 1, 5, 6, 0, tzinfo=UTC)  # Monday 06:00
    end = datetime(2026, 1, 5, 14, 0, tzinfo=UTC)  # Monday 14:00
    seconds = planned_production_seconds(db, line, start, end)
    assert seconds == 7.5 * 3600


def test_shift_outside_weekdays_contributes_nothing(db):
    """A weekday-only shift (Mon-Fri, 0-4) contributes no planned time on a
    Saturday (weekday 5)."""
    line = Line(name="l1")
    db.add(line)
    db.flush()
    db.add(
        ShiftPattern(
            line_id=line.id,
            name="A",
            weekdays="0,1,2,3,4",
            start_time=time(6, 0),
            end_time=time(14, 0),
        )
    )
    db.commit()
    db.refresh(line)

    saturday = datetime(2026, 1, 10, 0, 0, tzinfo=UTC)  # a Saturday
    end = saturday + timedelta(days=1)
    assert planned_production_seconds(db, line, saturday, end) == 0.0


def test_overnight_shift_crossing_midnight(db):
    """A shift from 22:00 to 06:00 (crosses midnight) contributes 8 hours
    when queried over a full day that starts before it."""
    line = Line(name="l1")
    db.add(line)
    db.flush()
    db.add(
        ShiftPattern(
            line_id=line.id,
            name="C",
            weekdays="0,1,2,3,4,5,6",
            start_time=time(22, 0),
            end_time=time(6, 0),
        )
    )
    db.commit()
    db.refresh(line)

    start = datetime(2026, 1, 5, 0, 0, tzinfo=UTC)
    end = start + timedelta(days=1)
    seconds = planned_production_seconds(db, line, start, end)
    # The tail of the shift that started the previous evening (Jan 4 22:00 ->
    # Jan 5 06:00), clipped to [00:00, 06:00) = 6h, plus the start of the next
    # occurrence (Jan 5 22:00 -> Jan 6 00:00, clipped at the period end) = 2h.
    assert seconds == 8 * 3600


@pytest.mark.parametrize(
    ("zone", "start", "hours"),
    [
        # 22:00 to 06:00 in Berlin; clocks go forward on 29 March 2026 and back on 25 October.
        ("Europe/Berlin", datetime(2026, 1, 10, 21, 0, tzinfo=UTC), 8),
        ("Europe/Berlin", datetime(2026, 3, 28, 21, 0, tzinfo=UTC), 7),
        ("Europe/Berlin", datetime(2026, 10, 24, 20, 0, tzinfo=UTC), 9),
        ("Asia/Kolkata", datetime(2026, 1, 10, 16, 30, tzinfo=UTC), 8),
    ],
)
def test_shift_times_are_local_to_the_line(db, zone, start, hours):
    line = Line(name="l1", timezone=zone)
    line.shift_patterns = [
        ShiftPattern(name="C", weekdays="5", start_time=time(22, 0), end_time=time(6, 0))
    ]
    db.add(line)
    db.commit()
    # The weekday is that of the plant, where the shift begins on a Saturday.
    day = timedelta(days=1)
    assert planned_production_seconds(db, line, start - day, start) == 0
    assert planned_production_seconds(db, line, start, start + timedelta(hours=hours)) == (
        hours * 3600
    )
    assert planned_production_seconds(db, line, start, start + day) == hours * 3600


def test_daily_break_is_local_to_the_line(db):
    line = Line(name="l1", timezone="Asia/Kolkata")
    line.planned_windows = [
        PlannedWindow(
            kind="break", label="x", recurrence="daily", start_time=time(1), end_time=time(2)
        )
    ]
    db.add(line)
    db.commit()
    start = datetime(2026, 1, 4, 19, 30, tzinfo=UTC)  # 01:00 in India
    assert planned_production_seconds(db, line, start, start + timedelta(hours=2)) == 3600
