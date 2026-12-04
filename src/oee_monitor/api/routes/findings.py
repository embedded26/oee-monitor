"""Threshold rule CRUD and findings (alerts) listing/evaluation."""

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from oee_monitor.api.deps import DbSession
from oee_monitor.db.models import Finding, Machine, ThresholdRule
from oee_monitor.schemas import FindingOut, ThresholdRuleCreate, ThresholdRuleOut
from oee_monitor.services.findings import evaluate_all_rules

router = APIRouter(tags=["findings"])


@router.post(
    "/threshold-rules", response_model=ThresholdRuleOut, status_code=status.HTTP_201_CREATED
)
def create_threshold_rule(payload: ThresholdRuleCreate, db: Session = DbSession):
    if db.get(Machine, payload.machine_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "machine not found")
    rule = ThresholdRule(**payload.model_dump())
    db.add(rule)
    db.commit()
    db.refresh(rule)
    return rule


@router.get("/threshold-rules", response_model=list[ThresholdRuleOut])
def list_threshold_rules(machine_id: int | None = Query(default=None), db: Session = DbSession):
    stmt = select(ThresholdRule)
    if machine_id is not None:
        stmt = stmt.where(ThresholdRule.machine_id == machine_id)
    return db.execute(stmt).scalars().all()


@router.delete("/threshold-rules/{rule_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_threshold_rule(rule_id: int, db: Session = DbSession):
    rule = db.get(ThresholdRule, rule_id)
    if rule is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "threshold rule not found")
    db.delete(rule)
    db.commit()


@router.post("/findings/evaluate", response_model=list[FindingOut])
def evaluate_findings(db: Session = DbSession):
    """Run the rolling-window rule engine now, creating/resolving findings."""
    findings = evaluate_all_rules(db)
    db.commit()
    for f in findings:
        db.refresh(f)
    return findings


@router.get("/findings", response_model=list[FindingOut])
def list_findings(
    machine_id: int | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    db: Session = DbSession,
):
    stmt = select(Finding)
    if machine_id is not None:
        stmt = stmt.where(Finding.machine_id == machine_id)
    if status_filter is not None:
        stmt = stmt.where(Finding.status == status_filter)
    return db.execute(stmt.order_by(Finding.created_at.desc())).scalars().all()
