"""Shift calendar: turns shift patterns and planned windows into concrete
planned-production intervals for a line over a given period.

Planned production time = time covered by the line's shift patterns, minus
any recurring break windows or one-off maintenance windows that overlap.
If a line has no shift patterns configured, the whole period is considered
planned (continuous operation), still reduced by any planned windows.

Shift and break times are wall clock times in the time zone of the line, so a shift that spans a
change to or from daylight saving time is an hour shorter or longer.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta, tzinfo
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from oee_monitor.db.models import Line
from oee_monitor.timeutil import as_utc


@dataclass(frozen=True)
class Interval:
    start: datetime
    end: datetime

    @property
    def seconds(self) -> float:
        return max(0.0, (self.end - self.start).total_seconds())


def _weekdays_set(weekdays: str) -> set[int]:
    return {int(p) for p in weekdays.split(",") if p.strip() != ""}


def _daily_occurrences(
    start: datetime,
    end: datetime,
    weekdays: set[int],
    start_time: time,
    end_time: time,
    zone: tzinfo,
) -> list[Interval]:
    """Expand a recurring daily window (optionally crossing midnight) into
    concrete intervals overlapping [start, end)."""
    out: list[Interval] = []
    day = start.astimezone(zone).date() - timedelta(days=1)
    last_day = end.astimezone(zone).date()
    crosses_midnight = end_time <= start_time
    while day <= last_day:
        if day.weekday() in weekdays:
            # Converted to UTC, because differences within one zone ignore clock changes.
            day_start = datetime.combine(day, start_time, tzinfo=zone).astimezone(UTC)
            day_end_date = day + timedelta(days=1) if crosses_midnight else day
            day_end = datetime.combine(day_end_date, end_time, tzinfo=zone).astimezone(UTC)
            if day_end > day_start:
                iv = _clip(Interval(day_start, day_end), start, end)
                if iv is not None:
                    out.append(iv)
        day += timedelta(days=1)
    return out


def _clip(interval: Interval, start: datetime, end: datetime) -> Interval | None:
    s = max(interval.start, start)
    e = min(interval.end, end)
    return Interval(s, e) if e > s else None


def _merge(intervals: list[Interval]) -> list[Interval]:
    if not intervals:
        return []
    ordered = sorted(intervals, key=lambda i: i.start)
    merged = [ordered[0]]
    for iv in ordered[1:]:
        last = merged[-1]
        if iv.start <= last.end:
            if iv.end > last.end:
                merged[-1] = Interval(last.start, iv.end)
        else:
            merged.append(iv)
    return merged


def _subtract(base: list[Interval], holes: list[Interval]) -> list[Interval]:
    """Subtract (possibly overlapping) hole intervals from a list of base intervals."""
    holes = _merge(holes)
    result: list[Interval] = []
    for b in base:
        pieces = [b]
        for h in holes:
            next_pieces: list[Interval] = []
            for p in pieces:
                if h.end <= p.start or h.start >= p.end:
                    next_pieces.append(p)
                    continue
                if h.start > p.start:
                    next_pieces.append(Interval(p.start, h.start))
                if h.end < p.end:
                    next_pieces.append(Interval(h.end, p.end))
            pieces = next_pieces
        result.extend(p for p in pieces if p.seconds > 0)
    return result


def shift_intervals(line: Line, start: datetime, end: datetime) -> list[Interval]:
    """Concrete shift intervals (before subtracting breaks/maintenance)."""
    patterns = [p for p in line.shift_patterns if p.enabled]
    if not patterns:
        return [Interval(start, end)]
    zone = ZoneInfo(line.timezone)
    out: list[Interval] = []
    for p in patterns:
        out.extend(
            _daily_occurrences(
                start, end, _weekdays_set(p.weekdays), p.start_time, p.end_time, zone
            )
        )
    return _merge(out)


def planned_window_intervals(line: Line, start: datetime, end: datetime) -> list[Interval]:
    zone = ZoneInfo(line.timezone)
    out: list[Interval] = []
    for w in line.planned_windows:
        if w.recurrence == "daily":
            weekdays = _weekdays_set(w.weekdays) if w.weekdays else set(range(7))
            if w.start_time is not None and w.end_time is not None:
                out.extend(_daily_occurrences(start, end, weekdays, w.start_time, w.end_time, zone))
        else:
            if w.start_at is not None and w.end_at is not None:
                iv = _clip(Interval(as_utc(w.start_at), as_utc(w.end_at)), start, end)
                if iv is not None:
                    out.append(iv)
    return _merge(out)


def planned_production_intervals(
    db: Session, line: Line, start: datetime, end: datetime
) -> list[Interval]:
    """The intervals within [start, end) during which the line is planned to
    produce: shift time minus breaks and planned maintenance."""
    shifts = shift_intervals(line, start, end)
    holes = planned_window_intervals(line, start, end)
    return _subtract(shifts, holes)


def planned_production_seconds(db: Session, line: Line, start: datetime, end: datetime) -> float:
    return sum(iv.seconds for iv in planned_production_intervals(db, line, start, end))


__all__ = [
    "Interval",
    "shift_intervals",
    "planned_window_intervals",
    "planned_production_intervals",
    "planned_production_seconds",
]
