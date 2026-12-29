"""Rolling-window threshold rule engine.

For every enabled ``ThresholdRule``, compute the relevant OEE metric for the
machine over the trailing ``window_hours`` (ending at ``now``). If the metric
is below the rule's threshold and there is no open finding for that rule yet,
create one. If it has recovered above threshold, resolve any open finding.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from oee_monitor.db.models import Finding, Machine, ThresholdRule
from oee_monitor.schemas import MAX_WINDOW_HOURS
from oee_monitor.services.oee import compute_machine_oee


def _metric_value(result, metric: str) -> float:
    return getattr(result, metric)


def evaluate_rule(
    db: Session, rule: ThresholdRule, machine: Machine, now: datetime
) -> Finding | None:
    window_start = now - timedelta(hours=min(rule.window_hours, MAX_WINDOW_HOURS))
    result = compute_machine_oee(db, machine, window_start, now)
    value = _metric_value(result, rule.metric)

    open_finding = db.scalars(
        select(Finding)
        .where(
            Finding.machine_id == machine.id,
            Finding.rule_id == rule.id,
            Finding.status == "open",
        )
        .order_by(Finding.id)
    ).first()

    if value < rule.threshold:
        if open_finding is not None:
            open_finding.actual_value = value
            open_finding.window_end = now
            return open_finding
        finding = Finding(
            machine_id=machine.id,
            rule_id=rule.id,
            metric=rule.metric,
            threshold=rule.threshold,
            actual_value=value,
            window_start=window_start,
            window_end=now,
            status="open",
        )
        db.add(finding)
        return finding

    if open_finding is not None:
        open_finding.status = "resolved"
        open_finding.resolved_at = now
    return None


def evaluate_all_rules(db: Session, now: datetime | None = None) -> list[Finding]:
    now = now or datetime.now(UTC)
    results: list[Finding] = []
    # Locked, so that two evaluations at the same time do not both open a finding.
    rules = db.scalars(
        select(ThresholdRule)
        .where(ThresholdRule.enabled.is_(True))
        .order_by(ThresholdRule.id)
        .with_for_update()
    ).all()
    for rule in rules:
        machine = db.get(Machine, rule.machine_id)
        if machine is None or not machine.enabled:
            continue
        finding = evaluate_rule(db, rule, machine, now)
        if finding is not None:
            results.append(finding)
    db.flush()
    return results


__all__ = ["evaluate_rule", "evaluate_all_rules"]
