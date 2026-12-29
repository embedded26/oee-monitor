"""OEE query endpoints: per-machine, per-line, over a shift/day/custom range."""

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy.orm import Session

from oee_monitor.api.deps import DbSession
from oee_monitor.api.period import elapsed_period
from oee_monitor.db.models import Line, Machine
from oee_monitor.schemas import OeeResult
from oee_monitor.services.oee import compute_line_oee, compute_machine_oee

router = APIRouter(prefix="/oee", tags=["oee"])


def _resolve_period(
    line: Line, start: datetime | None, end: datetime | None, day: date | None
) -> tuple[datetime, datetime]:
    if day is not None:
        # From midnight to midnight at the plant, which is not always 24 hours.
        zone = ZoneInfo(line.timezone)
        start = datetime.combine(day, time.min, tzinfo=zone)
        next_day = day + timedelta(days=1) if day < date.max else day
        end = datetime.combine(next_day, time.min, tzinfo=zone)
    if start is None or end is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, "provide either 'day' or both 'start' and 'end'"
        )
    return elapsed_period(start, end)


@router.get("/machines/{machine_id}", response_model=OeeResult)
def get_machine_oee(
    machine_id: int,
    db: Session = DbSession,
    start: datetime | None = Query(default=None),
    end: datetime | None = Query(default=None),
    day: date | None = Query(default=None),
):
    machine = db.get(Machine, machine_id)
    if machine is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "machine not found")
    period_start, period_end = _resolve_period(machine.line, start, end, day)
    return compute_machine_oee(db, machine, period_start, period_end)


@router.get("/lines/{line_id}", response_model=OeeResult)
def get_line_oee(
    line_id: int,
    db: Session = DbSession,
    start: datetime | None = Query(default=None),
    end: datetime | None = Query(default=None),
    day: date | None = Query(default=None),
):
    line = db.get(Line, line_id)
    if line is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "line not found")
    period_start, period_end = _resolve_period(line, start, end, day)
    return compute_line_oee(db, line_id, line.machines, period_start, period_end)
