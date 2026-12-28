"""Raw signals, and explanations of what a line lost and why."""

import csv
import io
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query, status
from fastapi.responses import HTMLResponse, StreamingResponse
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from oee_monitor.api.deps import DbSession
from oee_monitor.api.period import elapsed_period
from oee_monitor.db.models import Line, LineCondition
from oee_monitor.explain.certificate import build_certificate, input_samples
from oee_monitor.explain.engine import Explanation
from oee_monitor.explain.model import Interval
from oee_monitor.explain.narrative import describe_cause, summarize
from oee_monitor.explain.replay import shift_view, trace
from oee_monitor.schemas import (
    CauseOut,
    ConditionCreate,
    ConditionOut,
    ExplanationOut,
    IngestResult,
    SampleBatch,
    TraceStep,
    WhatIf,
)
from oee_monitor.services.explanations import NotExplainable, explain_line, line_spec
from oee_monitor.services.signals import (
    UnknownSignal,
    load_ledger,
    project_events,
    store_samples,
)

router = APIRouter(prefix="/lines", tags=["explanations"])
page_router = APIRouter(tags=["explanations"])

MAX_PERIOD = timedelta(hours=24)
_PAGE = Path(__file__).parents[2] / "web" / "explain.html"


def _line(db: Session, line_id: int) -> Line:
    line = db.get(Line, line_id)
    if line is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "line not found")
    return line


def _period(start: datetime, end: datetime) -> tuple[datetime, datetime]:
    start, end = elapsed_period(start, end)
    if end <= start:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "the period has not begun yet")
    if end - start > MAX_PERIOD:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, "a period of at most 24 hours can be explained"
        )
    return start, end


def _explain(db: Session, line_id: int, start: datetime, end: datetime) -> Explanation:
    line = _line(db, line_id)
    try:
        return explain_line(db, line, *_period(start, end))
    except NotExplainable as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc


@router.post(
    "/{line_id}/conditions", response_model=ConditionOut, status_code=status.HTTP_201_CREATED
)
def create_condition(line_id: int, payload: ConditionCreate, db: Session = DbSession):
    line = _line(db, line_id)
    unknown = set(payload.affects) - {m.name for m in line.machines}
    if unknown:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, f"unknown machines: {sorted(unknown)}"
        )
    condition = LineCondition(line_id=line_id, **payload.model_dump())
    db.add(condition)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT, "this line already has a condition for this signal"
        ) from exc
    db.refresh(condition)
    return condition


@router.get("/{line_id}/conditions", response_model=list[ConditionOut])
def list_conditions(line_id: int, db: Session = DbSession):
    return _line(db, line_id).conditions


@router.post("/{line_id}/samples", response_model=IngestResult)
def add_samples(line_id: int, payload: SampleBatch, db: Session = DbSession):
    """Store raw signals, oldest first. The same samples can be sent again without effect."""
    line = _line(db, line_id)
    rows = [(s.signal, s.ts, s.value) for s in payload.samples]
    if max(ts for _, ts, _ in rows) > datetime.now(UTC) + timedelta(minutes=5):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, "samples must not lie in the future"
        )
    try:
        stored = store_samples(db, line, rows)
    except UnknownSignal as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
    # A batch may hold only some of the machines. The others are not complete up to its end.
    until: dict[str, datetime] = {}
    for signal, ts, _ in rows:
        machine = signal.rpartition(".")[0]
        until[machine] = max(ts, until.get(machine, ts))
    project_events(db, line, until)
    db.commit()
    return IngestResult(received=len(rows), stored=stored)


@router.get("/{line_id}/samples.csv", response_class=StreamingResponse)
def export_samples(
    line_id: int, start: datetime = Query(), end: datetime = Query(), db: Session = DbSession
):
    """The samples behind an explanation of the same period, for the independent check."""
    line = _line(db, line_id)
    start, end = _period(start, end)
    try:
        spec = line_spec(line)
    except NotExplainable as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    ledger = load_ledger(db, line, start, end)
    samples = input_samples(spec, ledger, Interval(start.timestamp(), end.timestamp()))

    def lines() -> Iterator[str]:
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(["signal", "ts", "value"])
        for s in samples:
            writer.writerow([s.signal, f"{s.ts:.6f}", repr(s.value)])
            if buffer.tell() > 65_536:
                yield buffer.getvalue()
                buffer.seek(0)
                buffer.truncate()
        yield buffer.getvalue()

    return StreamingResponse(lines(), media_type="text/csv")


@router.get("/{line_id}/explanation", response_model=ExplanationOut)
def get_explanation(
    line_id: int, start: datetime = Query(), end: datetime = Query(), db: Session = DbSession
):
    """What the line lost in the period, split between the causes."""
    result = _explain(db, line_id, start, end)
    window, split = result.shift.window, result.split
    points = 100 / result.ideal_parts if result.ideal_parts else 0.0
    what_if = None
    if split.outcomes is not None:
        what_if = WhatIf(order=[c.key for c in split.causes], parts=list(split.outcomes))
    return ExplanationOut(
        line=result.shift.spec.name,
        period_start=datetime.fromtimestamp(window.start, UTC),
        period_end=datetime.fromtimestamp(window.end, UTC),
        summary=summarize(result),
        ideal_parts=result.ideal_parts,
        good_parts=result.good_parts,
        good_parts_high=result.good_parts_high,
        oee=result.oee,
        oee_high=result.oee_high,
        lost_parts=result.lost_parts,
        structural=result.structural,
        model_error=result.model_error,
        low_confidence=result.diagnostics.low_confidence,
        warnings=list(result.diagnostics.warnings),
        unobserved_s=dict(result.diagnostics.unobserved_s),
        causes=[
            CauseOut(
                key=a.cause.key,
                kind=a.cause.kind.value,
                machine=a.cause.machine,
                description=describe_cause(a),
                parts=a.parts,
                oee_points=a.parts * points,
                alone=a.alone,
                std_error=a.std_error,
                masked_by=a.masked_by,
                episodes=[(e.machine, e.start, e.end) for e in a.cause.episodes],
            )
            for a in result.causes
        ],
        what_if=what_if,
        shift=shift_view(result),
    )


@router.get("/{line_id}/explanation/certificate")
def get_certificate(
    line_id: int, start: datetime = Query(), end: datetime = Query(), db: Session = DbSession
) -> dict[str, Any]:
    """The explanation with its evidence, to be checked with ``oee_monitor.explain.verify``."""
    return build_certificate(_explain(db, line_id, start, end))


@router.get("/{line_id}/explanation/trace", response_model=list[TraceStep])
def get_trace(
    line_id: int,
    machine: str = Query(),
    at: datetime = Query(),
    start: datetime = Query(),
    end: datetime = Query(),
    db: Session = DbSession,
):
    """Why was this machine not producing at this moment? Follows the chain to its origin."""
    result = _explain(db, line_id, start, end)
    try:
        return trace(result, machine, at.timestamp())
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc


@lru_cache
def _page() -> str:
    return _PAGE.read_text(encoding="utf-8")


@page_router.get("/explain", response_class=HTMLResponse, include_in_schema=False)
def explain_page():
    """A page without data. It asks for the API key and then reads the endpoints above."""
    return HTMLResponse(
        _page(),
        headers={
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; "
            "script-src 'unsafe-inline'; connect-src 'self'; base-uri 'none'; "
            "form-action 'none'; frame-ancestors 'none'",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
        },
    )
