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
timestamp falls in the period, for the parts made in planned time only. Run Time
excludes overtime, so counting overtime parts would inflate Performance. A count
report covers the time since the previous report; if that spans planned and
unplanned running time, its parts are split in proportion (see
``_planned_share``). Parts made outside planned time are reported separately as
``unplanned_count``. The ideal cycle time used is the machine's
default unless count events reference a product with its own, in which case
a weighted-average ideal cycle time (weighted by each product's total count)
is used -- this keeps Performance correct when a machine runs more than one
product in the period.

A state lasts until the next one is reported, so a machine that falls silent while RUNNING
keeps gaining Run Time. Its parts are missing, so OEE is right, but the loss shows up as
Performance. ``unconfirmed_run_time_s`` is the Run Time after the last report of any kind.

All durations are in seconds. When Planned Production Time is zero (e.g. no
shift scheduled) or Run Time is zero, the corresponding ratios are returned as
0.0 rather than raising, since "no planned time" / "never ran" are valid,
reportable states rather than errors.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from itertools import groupby

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from oee_monitor.db.models import CountEvent, Machine, Product, StateEvent
from oee_monitor.schemas import OeeResult
from oee_monitor.services.calendar import Interval, planned_production_intervals
from oee_monitor.services.state_intervals import StateInterval, machine_state_intervals
from oee_monitor.timeutil import as_utc


@dataclass(frozen=True)
class _Counts:
    good: int
    reject: int
    unplanned: int
    ideal_cycle_time_s: float


def _running_within_planned(
    running: list[StateInterval], planned: list[Interval]
) -> list[Interval]:
    """RUNNING-state time that overlaps the planned-production calendar. Time a
    machine happens to run outside its planned window (e.g. unplanned overtime
    during a scheduled break) is real production but does not count toward the
    official ratios, which are always taken over Planned Production Time."""
    overlaps = (
        Interval(max(iv.start, p.start), min(iv.end, p.end)) for iv in running for p in planned
    )
    return [iv for iv in overlaps if iv.seconds > 0]


def _seconds_within(
    intervals: Sequence[Interval | StateInterval], start: datetime, end: datetime
) -> float:
    return sum(Interval(max(iv.start, start), min(iv.end, end)).seconds for iv in intervals)


def _planned_share(
    start: datetime,
    end: datetime,
    running: list[StateInterval],
    productive: list[Interval],
    planned: list[Interval],
) -> float:
    """Fraction of the parts reported for (start, end] that was made in planned time.

    Parts are assumed to be made evenly while the machine is RUNNING. Without any
    RUNNING time to go by, the report's own timestamp decides.
    """
    running_s = _seconds_within(running, start, end)
    if running_s > 0:
        return _seconds_within(productive, start, end) / running_s
    return 1.0 if any(p.start < end <= p.end for p in planned) else 0.0


def _count_parts(
    db: Session,
    machine: Machine,
    start: datetime,
    end: datetime,
    running: list[StateInterval],
    productive: list[Interval],
    planned: list[Interval],
) -> _Counts:
    # A count event's timestamp marks the end of the accumulation window it
    # reports (e.g. "500 good parts since the last report, as of 14:00"), so
    # it belongs to the period it closes: (start, end].
    rows = (
        db.execute(
            select(CountEvent)
            .where(
                CountEvent.machine_id == machine.id,
                CountEvent.ts > start,
                CountEvent.ts <= end,
            )
            .order_by(CountEvent.ts)
        )
        .scalars()
        .all()
    )
    product_ids = {r.product_id for r in rows if r.product_id is not None}
    products = {
        p.id: p
        for p in db.execute(select(Product).where(Product.id.in_(product_ids))).scalars().all()
    }

    good = reject = unplanned = weighted_cycle = 0.0
    window_start = start
    # Reports with the same timestamp (one per product) cover the same window.
    for ts, group in groupby(rows, key=lambda r: as_utc(r.ts)):
        share = _planned_share(window_start, ts, running, productive, planned)
        window_start = ts
        for r in group:
            count = r.good_count + r.reject_count
            product = products.get(r.product_id) if r.product_id is not None else None
            cycle = product.ideal_cycle_time_s if product else machine.ideal_cycle_time_s
            good += share * r.good_count
            reject += share * r.reject_count
            unplanned += (1 - share) * count
            weighted_cycle += cycle * share * count

    total = good + reject
    return _Counts(
        good=round(good),
        reject=round(reject),
        unplanned=round(unplanned),
        ideal_cycle_time_s=weighted_cycle / total if total > 0 else machine.ideal_cycle_time_s,
    )


def _last_report(db: Session, machine: Machine, end: datetime) -> datetime | None:
    """When the machine was last heard of, up to ``end``."""
    times = [
        db.scalar(select(func.max(model.ts)).where(model.machine_id == machine.id, model.ts <= end))
        for model in (StateEvent, CountEvent)
    ]
    if machine.projected_until:  # its raw signals are known up to here
        times.append(min(as_utc(machine.projected_until), end))
    return max((as_utc(ts) for ts in times if ts), default=None)


def compute_machine_oee(db: Session, machine: Machine, start: datetime, end: datetime) -> OeeResult:
    planned = planned_production_intervals(db, machine.line, start, end)
    planned_time_s = sum(p.seconds for p in planned)

    intervals = machine_state_intervals(db, machine.id, start, end)
    running = [iv for iv in intervals if iv.state == "RUNNING"]
    productive = _running_within_planned(running, planned)
    run_time_s = sum(iv.seconds for iv in productive)
    down_time_s = max(0.0, planned_time_s - run_time_s)
    last_report = _last_report(db, machine, end) if productive else None
    unconfirmed_s = _seconds_within(productive, max(last_report or start, start), end)

    counts = _count_parts(db, machine, start, end, running, productive, planned)
    good, reject, ideal_cycle_time_s = counts.good, counts.reject, counts.ideal_cycle_time_s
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
        unconfirmed_run_time_s=unconfirmed_s,
        down_time_s=down_time_s,
        good_count=good,
        reject_count=reject,
        total_count=total,
        unplanned_count=counts.unplanned,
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
            unplanned_count=0,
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
        unconfirmed_run_time_s=sum(r.unconfirmed_run_time_s for r in results),
        down_time_s=down_time_s,
        good_count=good,
        reject_count=reject,
        total_count=total,
        unplanned_count=sum(r.unplanned_count for r in results),
        ideal_cycle_time_s=ideal_cycle_time_s,
        availability=availability,
        performance=performance,
        quality=quality,
        oee=oee,
    )


__all__ = ["compute_machine_oee", "compute_line_oee"]
