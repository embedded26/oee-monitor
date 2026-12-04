"""The OEE calculation engine.

Formulas (standard SEMI E10 / TPM definitions)
-----------------------------------------------
Planned Production Time (PPT): total scheduled time, excluding recurring
breaks and planned-maintenance windows (see ``services.calendar``).

Run Time: the portion of PPT during which the machine reported state RUNNING.

Down Time: PPT - Run Time (i.e. any IDLE or DOWN time that falls inside a
planned-production window counts against availability).

    Availability = Run Time / Planned Production Time

    Performance = (Ideal Cycle Time x Total Count) / Run Time

    Quality = Good Count / Total Count

    OEE = Availability x Performance x Quality

Total Count = Good Count + Reject Count, summed from CountEvent rows whose
timestamp falls in the period. The ideal cycle time used is the machine's
default unless count events reference a product with its own, in which case
a weighted-average ideal cycle time (weighted by each product's total count)
is used -- this keeps Performance correct when a machine runs more than one
product in the period.

All durations are in seconds. When Planned Production Time is zero (e.g. no
shift scheduled) or Run Time is zero, the corresponding ratios are returned as
0.0 rather than raising, since "no planned time" / "never ran" are valid,
reportable states rather than errors.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from oee_monitor.db.models import CountEvent, Machine, Product
from oee_monitor.schemas import OeeResult
from oee_monitor.services.calendar import Interval, planned_production_intervals
from oee_monitor.services.state_intervals import machine_state_intervals


def _overlap_seconds(a_start: datetime, a_end: datetime, b: Interval) -> float:
    s = max(a_start, b.start)
    e = min(a_end, b.end)
    return max(0.0, (e - s).total_seconds())


def _running_time_within_planned(running_intervals: list, planned: list[Interval]) -> float:
    """Sum of RUNNING-state time that overlaps the planned-production
    calendar. Time a machine happens to run outside its planned window (e.g.
    unplanned overtime during a scheduled break) is real production but does
    not count toward the official Availability ratio, which is always taken
    over Planned Production Time."""
    return sum(_overlap_seconds(iv.start, iv.end, p) for iv in running_intervals for p in planned)


def _counts_and_ideal_cycle(
    db: Session, machine: Machine, start: datetime, end: datetime
) -> tuple[int, int, float]:
    # A count event's timestamp marks the end of the accumulation window it
    # reports (e.g. "500 good parts since the last report, as of 14:00"), so
    # it belongs to the period it closes: (start, end].
    rows = (
        db.execute(
            select(CountEvent).where(
                CountEvent.machine_id == machine.id,
                CountEvent.ts > start,
                CountEvent.ts <= end,
            )
        )
        .scalars()
        .all()
    )
    good = sum(r.good_count for r in rows)
    reject = sum(r.reject_count for r in rows)
    total = good + reject
    if total == 0:
        return good, reject, machine.ideal_cycle_time_s

    product_ids = {r.product_id for r in rows if r.product_id is not None}
    if not product_ids:
        return good, reject, machine.ideal_cycle_time_s

    products = {
        p.id: p
        for p in db.execute(select(Product).where(Product.id.in_(product_ids))).scalars().all()
    }
    weighted_sum = 0.0
    weighted_count = 0
    for r in rows:
        count = r.good_count + r.reject_count
        cycle = (
            products[r.product_id].ideal_cycle_time_s
            if r.product_id in products
            else machine.ideal_cycle_time_s
        )
        weighted_sum += cycle * count
        weighted_count += count
    ideal_cycle_time = (
        weighted_sum / weighted_count if weighted_count else machine.ideal_cycle_time_s
    )
    return good, reject, ideal_cycle_time


def compute_machine_oee(db: Session, machine: Machine, start: datetime, end: datetime) -> OeeResult:
    planned = planned_production_intervals(db, machine.line, start, end)
    planned_time_s = sum(p.seconds for p in planned)

    intervals = machine_state_intervals(db, machine.id, start, end)
    running = [iv for iv in intervals if iv.state == "RUNNING"]
    run_time_s = _running_time_within_planned(running, planned)
    down_time_s = max(0.0, planned_time_s - run_time_s)

    good, reject, ideal_cycle_time_s = _counts_and_ideal_cycle(db, machine, start, end)
    total = good + reject

    availability = (run_time_s / planned_time_s) if planned_time_s > 0 else 0.0
    performance = (ideal_cycle_time_s * total / run_time_s) if run_time_s > 0 else 0.0
    performance = min(performance, 1.0) if run_time_s > 0 else 0.0
    quality = (good / total) if total > 0 else 0.0
    oee = availability * performance * quality

    return OeeResult(
        scope="machine",
        scope_id=machine.id,
        period_start=start,
        period_end=end,
        planned_time_s=planned_time_s,
        run_time_s=run_time_s,
        down_time_s=down_time_s,
        good_count=good,
        reject_count=reject,
        total_count=total,
        ideal_cycle_time_s=ideal_cycle_time_s,
        availability=availability,
        performance=performance,
        quality=quality,
        oee=oee,
    )


def compute_line_oee(
    db: Session, line_id: int, machines: list[Machine], start: datetime, end: datetime
) -> OeeResult:
    """Roll up OEE across every enabled machine on a line.

    Availability and Quality are rolled up as simple ratios of the summed
    numerators/denominators (time-weighted and count-weighted respectively).
    Performance is derived from the rolled-up Run Time and Total Count so that
    ``OEE == Availability * Performance * Quality`` still holds at line level.
    """
    results = [compute_machine_oee(db, m, start, end) for m in machines if m.enabled]
    if not results:
        return OeeResult(
            scope="line",
            scope_id=line_id,
            period_start=start,
            period_end=end,
            planned_time_s=0.0,
            run_time_s=0.0,
            down_time_s=0.0,
            good_count=0,
            reject_count=0,
            total_count=0,
            ideal_cycle_time_s=0.0,
            availability=0.0,
            performance=0.0,
            quality=0.0,
            oee=0.0,
        )

    planned_time_s = sum(r.planned_time_s for r in results)
    run_time_s = sum(r.run_time_s for r in results)
    down_time_s = sum(r.down_time_s for r in results)
    good = sum(r.good_count for r in results)
    reject = sum(r.reject_count for r in results)
    total = good + reject

    availability = (run_time_s / planned_time_s) if planned_time_s > 0 else 0.0
    weighted_ideal = sum(r.ideal_cycle_time_s * r.total_count for r in results)
    ideal_cycle_time_s = (weighted_ideal / total) if total > 0 else 0.0
    performance = (ideal_cycle_time_s * total / run_time_s) if run_time_s > 0 else 0.0
    performance = min(performance, 1.0) if run_time_s > 0 else 0.0
    quality = (good / total) if total > 0 else 0.0
    oee = availability * performance * quality

    return OeeResult(
        scope="line",
        scope_id=line_id,
        period_start=start,
        period_end=end,
        planned_time_s=planned_time_s,
        run_time_s=run_time_s,
        down_time_s=down_time_s,
        good_count=good,
        reject_count=reject,
        total_count=total,
        ideal_cycle_time_s=ideal_cycle_time_s,
        availability=availability,
        performance=performance,
        quality=quality,
        oee=oee,
    )


__all__ = ["compute_machine_oee", "compute_line_oee"]
