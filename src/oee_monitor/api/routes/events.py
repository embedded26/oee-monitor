"""Machine state-change and part-count ingestion."""

from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, status
from sqlalchemy.orm import Session

from oee_monitor.api.deps import DbSession
from oee_monitor.db.models import CountEvent, Machine, Product, StateEvent
from oee_monitor.schemas import CountEventCreate, CountEventOut, StateEventCreate, StateEventOut

router = APIRouter(prefix="/machines", tags=["ingest"])


def _get_machine_or_404(db: Session, machine_id: int) -> Machine:
    machine = db.get(Machine, machine_id)
    if machine is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "machine not found")
    return machine


@router.post(
    "/{machine_id}/state-events", response_model=StateEventOut, status_code=status.HTTP_201_CREATED
)
def report_state_event(machine_id: int, payload: StateEventCreate, db: Session = DbSession):
    _get_machine_or_404(db, machine_id)
    event = StateEvent(
        machine_id=machine_id,
        state=payload.state,
        reason_code=payload.reason_code,
        note=payload.note,
        ts=payload.ts or datetime.now(UTC),
    )
    db.add(event)
    db.commit()
    db.refresh(event)
    return event


@router.post(
    "/{machine_id}/count-events", response_model=CountEventOut, status_code=status.HTTP_201_CREATED
)
def report_count_event(machine_id: int, payload: CountEventCreate, db: Session = DbSession):
    _get_machine_or_404(db, machine_id)
    if payload.product_id is not None and db.get(Product, payload.product_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "product not found")
    event = CountEvent(
        machine_id=machine_id,
        product_id=payload.product_id,
        good_count=payload.good_count,
        reject_count=payload.reject_count,
        ts=payload.ts or datetime.now(UTC),
    )
    db.add(event)
    db.commit()
    db.refresh(event)
    return event
