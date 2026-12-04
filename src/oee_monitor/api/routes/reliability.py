"""Downtime Pareto breakdown and MTBF/MTTR reliability endpoints."""

from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy.orm import Session

from oee_monitor.api.deps import DbSession
from oee_monitor.db.models import Machine
from oee_monitor.schemas import DowntimeParetoResult, ReliabilityResult
from oee_monitor.services.downtime import downtime_pareto
from oee_monitor.services.mtbf_mttr import DEFAULT_FAILURE_REASONS, compute_mtbf_mttr

router = APIRouter(tags=["reliability"])


def _parse_period(start: datetime, end: datetime) -> tuple[datetime, datetime]:
    if start.tzinfo is None:
        start = start.replace(tzinfo=UTC)
    if end.tzinfo is None:
        end = end.replace(tzinfo=UTC)
    if end <= start:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "end must be after start")
    return start, end


@router.get("/downtime/machines/{machine_id}/pareto", response_model=DowntimeParetoResult)
def get_downtime_pareto(
    machine_id: int,
    start: datetime,
    end: datetime,
    top_n: int | None = Query(default=None, gt=0),
    db: Session = DbSession,
):
    if db.get(Machine, machine_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "machine not found")
    period_start, period_end = _parse_period(start, end)
    return downtime_pareto(db, machine_id, period_start, period_end, top_n=top_n)


@router.get("/reliability/machines/{machine_id}/mtbf-mttr", response_model=ReliabilityResult)
def get_mtbf_mttr(
    machine_id: int,
    start: datetime,
    end: datetime,
    failure_reasons: str | None = Query(
        default=None, description="comma-separated reason codes counted as failures"
    ),
    db: Session = DbSession,
):
    if db.get(Machine, machine_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "machine not found")
    period_start, period_end = _parse_period(start, end)
    reasons = tuple(failure_reasons.split(",")) if failure_reasons else DEFAULT_FAILURE_REASONS
    return compute_mtbf_mttr(db, machine_id, period_start, period_end, failure_reasons=reasons)
