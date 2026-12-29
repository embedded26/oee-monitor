"""Stores raw signals and derives the state and count events of the other reports from them."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime, timedelta
from typing import cast

from sqlalchemy import CursorResult, delete, func, select
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.orm import Session

from oee_monitor.db.models import CountEvent, Line, Machine, SignalSample, StateEvent
from oee_monitor.explain.model import MACHINE_SIGNALS, Ledger, Sample, Series
from oee_monitor.explain.signals import decode_step, value_at
from oee_monitor.explain.timeline import Activity, activity_of
from oee_monitor.timeutil import as_utc

_CHUNK = 1000  # rows per statement; SQLite limits the number of parameters
_COUNT_EVERY = timedelta(minutes=1)

Row = tuple[str, datetime, float]


class UnknownSignal(ValueError):
    pass


def known_signals(line: Line) -> list[str]:
    names = [f"{m.name}.{signal}" for m in line.machines for signal in MACHINE_SIGNALS]
    return names + [c.signal for c in line.conditions]


def store_samples(db: Session, line: Line, rows: Sequence[Row]) -> int:
    """Store the samples that are not stored yet and return their number.

    Sending the same samples again is harmless, so a sender that is unsure may simply repeat them.
    The first value stored for a signal and time is kept. A sample for a time from which events were
    already derived makes them be derived again.
    """
    unknown = {signal for signal, _, _ in rows} - set(known_signals(line))
    if unknown:
        raise UnknownSignal(f"signals not configured for this line: {sorted(unknown)[:5]}")
    _lock(db, line)
    db.refresh(line, ["samples_since"])
    if line.samples_since:
        oldest = as_utc(line.samples_since)
        rows = [row for row in rows if as_utc(row[1]) >= oldest]
    dialect = db.get_bind().dialect.name
    insert = postgresql.insert if dialect == "postgresql" else sqlite.insert
    stored = 0
    earliest: dict[str, datetime] = {}  # per machine
    for i in range(0, len(rows), _CHUNK):
        values = [
            {"line_id": line.id, "signal": signal, "ts": as_utc(ts), "value": value}
            for signal, ts, value in rows[i : i + _CHUNK]
        ]
        statement = (
            insert(SignalSample)
            .values(values)
            .on_conflict_do_nothing()
            .returning(SignalSample.signal, SignalSample.ts)
        )
        for signal, ts in db.execute(statement).all():
            stored += 1
            name, ts = signal.rpartition(".")[0], as_utc(ts)
            earliest[name] = min(ts, earliest.get(name, ts))
    for machine in line.machines:
        if machine.name in earliest:
            _derive_again(db, line, machine, earliest[machine.name])
    return stored


def _derive_again(db: Session, line: Line, machine: Machine, changed: datetime) -> None:
    """Replace the derived events from ``changed`` on, if there are any."""
    db.refresh(machine, ["projected_until"])
    done = as_utc(machine.projected_until) if machine.projected_until else None
    if done is None or changed > done:
        return
    # A count event covers one minute, so begin at a full one.
    begin = _full_minute(changed)
    for model in (StateEvent, CountEvent):
        db.execute(
            delete(model).where(
                model.machine_id == machine.id, model.derived.is_(True), model.ts >= begin
            )
        )
    machine.projected_until = begin - timedelta(microseconds=1)
    db.flush()
    _project_machine(db, line, machine, done)


def _full_minute(ts: datetime) -> datetime:
    return datetime.fromtimestamp(ts.timestamp() // 60 * 60, tz=ts.tzinfo)


def purge_samples(db: Session, line: Line, before: datetime) -> int:
    """Delete raw signals before this time and return their number.

    The last one of each signal stays, because it is still the value at that time.
    """
    before = _full_minute(as_utc(before))
    _lock(db, line)
    db.refresh(line, ["samples_since"])
    deleted = 0
    for signal in known_signals(line):
        mine = (SignalSample.line_id == line.id, SignalSample.signal == signal)
        last = db.scalar(select(func.max(SignalSample.ts)).where(*mine, SignalSample.ts <= before))
        if last is not None:
            gone = delete(SignalSample).where(*mine, SignalSample.ts < last)
            deleted += cast(CursorResult, db.execute(gone)).rowcount
    if line.samples_since is None or as_utc(line.samples_since) < before:
        line.samples_since = before
    return deleted


def _lock(db: Session, line: Line) -> None:
    """Let one writer at a time store signals of this line, until the transaction ends.

    Several API processes and the sync may work on the same line. SQLite ignores the lock, but there
    the first write of a transaction already keeps other writers out.
    """
    db.execute(select(Line.id).where(Line.id == line.id).with_for_update(key_share=True))


def load_ledger(db: Session, line: Line, start: datetime, end: datetime) -> Ledger:
    """All samples of the period, and for each signal the last one before it."""
    columns = SignalSample.signal, SignalSample.ts, SignalSample.value
    rows: list[tuple[str, datetime, float]] = []
    for signal in known_signals(line):
        mine = (SignalSample.line_id == line.id, SignalSample.signal == signal)
        before = select(*columns).where(*mine, SignalSample.ts <= start)
        latest = before.order_by(SignalSample.ts.desc()).limit(1)
        rows += db.execute(latest).all()
        inside = select(*columns).where(*mine, SignalSample.ts > start, SignalSample.ts <= end)
        rows += db.execute(inside).all()
    return Ledger(Sample(signal, as_utc(ts).timestamp(), value) for signal, ts, value in rows)


def project_events(db: Session, line: Line, until: Mapping[str, datetime]) -> None:
    """Derive state and count events, so that the existing OEE reports work with the same data.

    ``until`` holds, per machine name, the time up to which its signals are complete.
    Each machine remembers how far this has been done.
    """
    _lock(db, line)
    for machine in line.machines:
        if machine.name in until:
            _project_machine(db, line, machine, until[machine.name])


def _project_machine(db: Session, line: Line, machine: Machine, until: datetime) -> None:
    # Another process may have moved the mark since this object was loaded.
    db.refresh(machine, ["projected_until"])
    since = as_utc(machine.projected_until) if machine.projected_until else None
    if since and until <= since:
        return
    start = since or datetime.fromtimestamp(0, tz=until.tzinfo)
    names = [f"{machine.name}.{s}" for s in ("state", "fault_code", "good_total", "reject_total")]
    found: list[Sample] = []
    for name in names:
        mine = (SignalSample.line_id == line.id, SignalSample.signal == name)
        columns = select(SignalSample.ts, SignalSample.value).where(*mine)
        before = db.execute(
            columns.where(SignalSample.ts <= start).order_by(SignalSample.ts.desc()).limit(1)
        )
        inside = db.execute(
            columns.where(SignalSample.ts > start, SignalSample.ts <= until).order_by(
                SignalSample.ts
            )
        )
        found += [Sample(name, as_utc(t).timestamp(), v) for t, v in [*before, *inside]]
    states, codes, good, reject = (Ledger(found).series(n) for n in names)
    origin = start.timestamp()
    for ts, state, reason in _state_changes(states, codes):
        if ts > origin:
            when = datetime.fromtimestamp(ts, tz=until.tzinfo)
            note = "derived from PLC signals"
            db.add(
                StateEvent(
                    machine_id=machine.id,
                    ts=when,
                    state=state,
                    reason_code=reason,
                    note=note,
                    derived=True,
                )
            )
    for ts, made, rejected in _count_reports(good, reject, machine.ideal_cycle_time_s, until):
        db.add(
            CountEvent(
                machine_id=machine.id,
                ts=datetime.fromtimestamp(ts, tz=until.tzinfo),
                good_count=made,
                reject_count=rejected,
                derived=True,
            )
        )
    if found:
        # Not `until`: a value that is stored late would be skipped if the mark were ahead of it.
        newest = datetime.fromtimestamp(max(s.ts for s in found), tz=until.tzinfo)
        machine.projected_until = max(newest, start)


def _state_changes(states: Series, codes: Series) -> Iterable[tuple[float, str, str | None]]:
    previous = None
    for ts in sorted({*states.times, *codes.times}):
        state, code = value_at(states, ts), value_at(codes, ts)
        if state is None:
            continue
        match activity_of(state.value):
            case Activity.RUN:
                current: tuple[str, str | None] = ("RUNNING", None)
            case Activity.WAIT:
                current = ("IDLE", None)
            case _:
                current = ("DOWN", "breakdown" if code and code.value else "other")
        if current != previous:
            yield ts, *current
            previous = current


def _count_reports(
    good: Series, reject: Series, cycle_s: float, until: datetime
) -> list[tuple[float, int, int]]:
    """Parts per minute, each reported at the time of its last sample."""
    buckets: dict[int, list[float]] = {}
    for column, series in enumerate((good, reject)):
        for a, b in zip(series.samples, series.samples[1:], strict=False):
            made = decode_step(a, b, 0.8 * cycle_s).low
            if made:
                bucket = buckets.setdefault(int(b.ts // _COUNT_EVERY.total_seconds()), [0, 0, 0])
                bucket[column] += made
                bucket[2] = max(bucket[2], b.ts)
    return [(ts, int(g), int(r)) for g, r, ts in (buckets[k] for k in sorted(buckets))]
