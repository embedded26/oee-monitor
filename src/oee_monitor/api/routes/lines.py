"""Line and machine registration."""

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from oee_monitor.api.deps import DbSession
from oee_monitor.db.models import Line, Machine
from oee_monitor.schemas import (
    LineCreate,
    LineOut,
    LineUpdate,
    MachineCreate,
    MachineOut,
    MachineUpdate,
)

router = APIRouter(prefix="/lines", tags=["lines"])


@router.post("", response_model=LineOut, status_code=status.HTTP_201_CREATED)
def create_line(payload: LineCreate, db: Session = DbSession):
    line = Line(**payload.model_dump())
    db.add(line)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "line name already exists") from exc
    db.refresh(line)
    return line


@router.get("", response_model=list[LineOut])
def list_lines(db: Session = DbSession):
    return db.execute(select(Line).order_by(Line.name)).scalars().all()


def _get_line_or_404(db: Session, line_id: int) -> Line:
    line = db.get(Line, line_id)
    if line is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "line not found")
    return line


@router.get("/{line_id}", response_model=LineOut)
def get_line(line_id: int, db: Session = DbSession):
    return _get_line_or_404(db, line_id)


@router.patch("/{line_id}", response_model=LineOut)
def update_line(line_id: int, payload: LineUpdate, db: Session = DbSession):
    line = _get_line_or_404(db, line_id)
    for key, value in payload.model_dump(exclude_none=True).items():
        setattr(line, key, value)
    db.commit()
    db.refresh(line)
    return line


@router.delete("/{line_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_line(line_id: int, db: Session = DbSession):
    line = _get_line_or_404(db, line_id)
    db.delete(line)
    db.commit()


@router.post("/{line_id}/machines", response_model=MachineOut, status_code=status.HTTP_201_CREATED)
def create_machine(line_id: int, payload: MachineCreate, db: Session = DbSession):
    _get_line_or_404(db, line_id)
    machine = Machine(line_id=line_id, **payload.model_dump())
    db.add(machine)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT, "machine name already exists on this line"
        ) from exc
    db.refresh(machine)
    return machine


@router.get("/{line_id}/machines", response_model=list[MachineOut])
def list_machines(line_id: int, db: Session = DbSession):
    _get_line_or_404(db, line_id)
    return (
        db.execute(select(Machine).where(Machine.line_id == line_id).order_by(Machine.name))
        .scalars()
        .all()
    )


@router.get("/machines/{machine_id}", response_model=MachineOut)
def get_machine(machine_id: int, db: Session = DbSession):
    return _get_machine_or_404(db, machine_id)


def _get_machine_or_404(db: Session, machine_id: int) -> Machine:
    machine = db.get(Machine, machine_id)
    if machine is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "machine not found")
    return machine


@router.patch("/machines/{machine_id}", response_model=MachineOut)
def update_machine(machine_id: int, payload: MachineUpdate, db: Session = DbSession):
    machine = _get_machine_or_404(db, machine_id)
    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(machine, key, value)
    db.commit()
    db.refresh(machine)
    return machine


@router.delete("/machines/{machine_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_machine(machine_id: int, db: Session = DbSession):
    machine = _get_machine_or_404(db, machine_id)
    db.delete(machine)
    db.commit()
