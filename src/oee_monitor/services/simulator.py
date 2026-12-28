"""Full-day production simulator.

Generates a realistic day of StateEvent/CountEvent data for a demo line with
three shifts and three machines, including changeovers, a couple of
breakdowns, scheduled meal breaks, and some reject parts -- then prints a
human-readable OEE report (per-machine and line rollup) so the OEE math can be
sanity-checked end to end without any real PLC/SCADA integration.

Running this module directly seeds its own fresh SQLite database (or
``DATABASE_URL`` if set) and prints the report.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from oee_monitor.db.base import Base
from oee_monitor.db.models import (
    CountEvent,
    Line,
    Machine,
    PlannedWindow,
    Product,
    ShiftPattern,
    StateEvent,
)
from oee_monitor.services.calendar import planned_production_intervals
from oee_monitor.services.oee import compute_line_oee, compute_machine_oee

LINE_NAME = "demo-line-1"
MACHINE_NAMES = ["press-1", "press-2", "welder-1"]
IDEAL_CYCLE_TIME_S = {"press-1": 4.0, "press-2": 4.5, "welder-1": 6.0}
PRODUCT_CODE = "WIDGET-100"

# One changeover + one breakdown per machine, staggered through the day.
DOWNTIME_PLAN = {
    "press-1": [
        (timedelta(hours=1), "changeover", timedelta(minutes=20)),
        (timedelta(hours=9), "breakdown", timedelta(minutes=45)),
    ],
    "press-2": [
        (timedelta(hours=3), "changeover", timedelta(minutes=15)),
        (timedelta(hours=16), "breakdown", timedelta(minutes=90)),
    ],
    "welder-1": [
        (timedelta(hours=5), "no_material", timedelta(minutes=30)),
        (timedelta(hours=20), "breakdown", timedelta(minutes=25)),
    ],
}
REJECT_RATE = {"press-1": 0.02, "press-2": 0.05, "welder-1": 0.03}


@dataclass
class _Cursor:
    state: str
    reason_code: str | None


def build_demo_line(db: Session) -> Line:
    """Create the demo line: three machines, a 3-shift calendar with a meal
    break per shift, and one product."""
    line = Line(name=LINE_NAME, description="Simulated stamping & welding line")
    db.add(line)
    db.flush()

    for name in MACHINE_NAMES:
        db.add(Machine(line_id=line.id, name=name, ideal_cycle_time_s=IDEAL_CYCLE_TIME_S[name]))

    shift_defs = [
        ("Shift A", time(6, 0), time(14, 0)),
        ("Shift B", time(14, 0), time(22, 0)),
        ("Shift C", time(22, 0), time(6, 0)),
    ]
    for name, start_t, end_t in shift_defs:
        db.add(
            ShiftPattern(
                line_id=line.id,
                name=name,
                weekdays="0,1,2,3,4,5,6",
                start_time=start_t,
                end_time=end_t,
            )
        )

    for label, start_t, end_t in [
        ("Shift A meal break", time(10, 0), time(10, 30)),
        ("Shift B meal break", time(18, 0), time(18, 30)),
        ("Shift C meal break", time(2, 0), time(2, 30)),
    ]:
        db.add(
            PlannedWindow(
                line_id=line.id,
                kind="break",
                label=label,
                recurrence="daily",
                weekdays="0,1,2,3,4,5,6",
                start_time=start_t,
                end_time=end_t,
            )
        )

    db.add(Product(code=PRODUCT_CODE, name="Widget 100", ideal_cycle_time_s=4.0))
    db.flush()
    return line


def _set_state(
    db: Session,
    machine_id: int,
    cursor: _Cursor,
    new_state: str,
    at: datetime,
    reason: str | None = None,
) -> None:
    db.add(StateEvent(machine_id=machine_id, ts=at, state=new_state, reason_code=reason))
    cursor.state, cursor.reason_code = new_state, reason


def _run_and_count(
    db: Session,
    machine_id: int,
    product_id: int,
    start: datetime,
    end: datetime,
    cycle_s: float,
    reject_rate: float,
    rng: random.Random,
    planned: list | None = None,
    report_every: timedelta = timedelta(hours=1),
) -> None:
    """Report part counts in hourly buckets across [start, end), as a real
    part counter would be polled periodically rather than per-part.

    If ``planned`` (a list of planned-production ``Interval``s) is given, the
    segment is first clipped to it and the machine reports IDLE during the
    gaps: operators are off the line in a break, so nothing is made."""
    segments = [(start, end)]
    if planned is not None:
        segments = []
        for p in planned:
            s, e = max(start, p.start), min(end, p.end)
            if e > s:
                segments.append((s, e))
                if s > start:
                    db.add(StateEvent(machine_id=machine_id, ts=s, state="RUNNING"))
                if e < end:
                    db.add(StateEvent(machine_id=machine_id, ts=e, state="IDLE"))

    for seg_start, seg_end in segments:
        _run_and_count_segment(
            db, machine_id, product_id, seg_start, seg_end, cycle_s, reject_rate, rng, report_every
        )


def _run_and_count_segment(
    db: Session,
    machine_id: int,
    product_id: int,
    start: datetime,
    end: datetime,
    cycle_s: float,
    reject_rate: float,
    rng: random.Random,
    report_every: timedelta,
) -> None:
    t = start
    while t < end:
        bucket_end = min(t + report_every, end)
        seconds = (bucket_end - t).total_seconds()
        if seconds <= 0:
            break
        # Minor stoppages/variability: the machine effectively produces at
        # ~90-98.5% of its theoretical rate even while "RUNNING", which
        # Performance is designed to capture.
        efficiency = rng.uniform(0.90, 0.985)
        parts = int((seconds / cycle_s) * efficiency)
        rejects = sum(1 for _ in range(parts) if rng.random() < reject_rate)
        good = parts - rejects
        if good or rejects:
            db.add(
                CountEvent(
                    machine_id=machine_id,
                    product_id=product_id,
                    ts=bucket_end,
                    good_count=good,
                    reject_count=rejects,
                )
            )
        t = bucket_end


def simulate_day(db: Session, rng: random.Random, day_start: datetime) -> Line:
    """Build the demo line and populate a full day of events on it."""
    line = build_demo_line(db)
    product = db.execute(select(Product).where(Product.code == PRODUCT_CODE)).scalar_one()
    day_end = day_start + timedelta(days=1)
    planned = planned_production_intervals(db, line, day_start, day_end)

    for machine in line.machines:
        cursor = _Cursor(state="DOWN", reason_code=None)
        _set_state(db, machine.id, cursor, "RUNNING", day_start)

        t = day_start
        for offset, reason, duration in sorted(DOWNTIME_PLAN[machine.name], key=lambda s: s[0]):
            stop_at = day_start + offset
            _run_and_count(
                db,
                machine.id,
                product.id,
                t,
                stop_at,
                machine.ideal_cycle_time_s,
                REJECT_RATE[machine.name],
                rng,
                planned=planned,
            )
            _set_state(db, machine.id, cursor, "DOWN", stop_at, reason)
            resume_at = stop_at + duration
            _set_state(db, machine.id, cursor, "RUNNING", resume_at)
            t = resume_at

        _run_and_count(
            db,
            machine.id,
            product.id,
            t,
            day_end,
            machine.ideal_cycle_time_s,
            REJECT_RATE[machine.name],
            rng,
            planned=planned,
        )

    db.commit()
    db.refresh(line)
    return line


def print_report(db: Session, line: Line, day_start: datetime) -> None:
    day_end = day_start + timedelta(days=1)
    print(f"\n=== OEE report for '{line.name}' : {day_start.date()} ===\n")
    for machine in line.machines:
        r = compute_machine_oee(db, machine, day_start, day_end)
        print(f"-- {machine.name} (ideal cycle {machine.ideal_cycle_time_s:.1f}s) --")
        print(f"   Planned time : {r.planned_time_s / 3600:6.2f} h")
        print(f"   Run time     : {r.run_time_s / 3600:6.2f} h")
        print(f"   Down time    : {r.down_time_s / 3600:6.2f} h")
        print(f"   Good / Total : {r.good_count} / {r.total_count}")
        print(f"   Availability : {r.availability * 100:5.1f} %")
        print(f"   Performance  : {r.performance * 100:5.1f} %")
        print(f"   Quality      : {r.quality * 100:5.1f} %")
        print(f"   OEE          : {r.oee * 100:5.1f} %\n")

    rollup = compute_line_oee(db, line.id, line.machines, day_start, day_end)
    print("-- Line rollup --")
    print(f"   Planned time : {rollup.planned_time_s / 3600:6.2f} h")
    print(f"   Run time     : {rollup.run_time_s / 3600:6.2f} h")
    print(f"   Good / Total : {rollup.good_count} / {rollup.total_count}")
    print(f"   Availability : {rollup.availability * 100:5.1f} %")
    print(f"   Performance  : {rollup.performance * 100:5.1f} %")
    print(f"   Quality      : {rollup.quality * 100:5.1f} %")
    print(f"   OEE          : {rollup.oee * 100:5.1f} %")


def main() -> None:
    from oee_monitor.db.session import get_engine, reset_engine, session_factory

    reset_engine()
    engine = get_engine()
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)

    rng = random.Random(42)
    day_start = datetime(2026, 11, 2, 0, 0, tzinfo=UTC)  # a Monday

    with session_factory()() as db:
        line = simulate_day(db, rng, day_start)
        print_report(db, line, day_start)


if __name__ == "__main__":
    main()
