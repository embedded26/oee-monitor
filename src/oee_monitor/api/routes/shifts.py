"""Shift calendar: shift patterns and planned (break / maintenance) windows."""

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from oee_monitor.api.deps import DbSession
from oee_monitor.db.models import Line, PlannedWindow, ShiftPattern
from oee_monitor.schemas import (
    PlannedWindowCreate,
    PlannedWindowOut,
    ShiftPatternCreate,
    ShiftPatternOut,
)

router = APIRouter(prefix="/lines", tags=["shift-calendar"])


def _get_line_or_404(db: Session, line_id: int) -> Line:
    line = db.get(Line, line_id)
    if line is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "line not found")
    return line


@router.post(
    "/{line_id}/shift-patterns", response_model=ShiftPatternOut, status_code=status.HTTP_201_CREATED
)
def create_shift_pattern(line_id: int, payload: ShiftPatternCreate, db: Session = DbSession):
    _get_line_or_404(db, line_id)
    pattern = ShiftPattern(line_id=line_id, **payload.model_dump())
    db.add(pattern)
    db.commit()
    db.refresh(pattern)
    return pattern


@router.get("/{line_id}/shift-patterns", response_model=list[ShiftPatternOut])
def list_shift_patterns(line_id: int, db: Session = DbSession):
    _get_line_or_404(db, line_id)
    return db.execute(select(ShiftPattern).where(ShiftPattern.line_id == line_id)).scalars().all()


@router.delete("/shift-patterns/{pattern_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_shift_pattern(pattern_id: int, db: Session = DbSession):
    pattern = db.get(ShiftPattern, pattern_id)
    if pattern is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "shift pattern not found")
    db.delete(pattern)
    db.commit()


@router.post(
    "/{line_id}/planned-windows",
    response_model=PlannedWindowOut,
    status_code=status.HTTP_201_CREATED,
)
def create_planned_window(line_id: int, payload: PlannedWindowCreate, db: Session = DbSession):
    _get_line_or_404(db, line_id)
    window = PlannedWindow(line_id=line_id, **payload.model_dump())
    db.add(window)
    db.commit()
    db.refresh(window)
    return window


@router.get("/{line_id}/planned-windows", response_model=list[PlannedWindowOut])
def list_planned_windows(line_id: int, db: Session = DbSession):
    _get_line_or_404(db, line_id)
    return db.execute(select(PlannedWindow).where(PlannedWindow.line_id == line_id)).scalars().all()


@router.delete("/planned-windows/{window_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_planned_window(window_id: int, db: Session = DbSession):
    window = db.get(PlannedWindow, window_id)
    if window is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "planned window not found")
    db.delete(window)
    db.commit()
