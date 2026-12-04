"""Pareto-style downtime breakdown by reason code."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime

from sqlalchemy.orm import Session

from oee_monitor.schemas import DowntimeParetoResult, DowntimeReasonTotal
from oee_monitor.services.state_intervals import machine_state_intervals


def downtime_pareto(
    db: Session, machine_id: int, start: datetime, end: datetime, top_n: int | None = None
) -> DowntimeParetoResult:
    intervals = machine_state_intervals(db, machine_id, start, end)
    totals: dict[str, float] = defaultdict(float)
    counts: dict[str, int] = defaultdict(int)
    for iv in intervals:
        if iv.state != "DOWN":
            continue
        reason = iv.reason_code or "unspecified"
        totals[reason] += iv.seconds
        counts[reason] += 1

    total_downtime = sum(totals.values())
    reasons = [
        DowntimeReasonTotal(
            reason_code=reason,
            total_seconds=seconds,
            occurrences=counts[reason],
            share=(seconds / total_downtime) if total_downtime > 0 else 0.0,
        )
        for reason, seconds in totals.items()
    ]
    reasons.sort(key=lambda r: r.total_seconds, reverse=True)
    if top_n is not None:
        reasons = reasons[:top_n]

    return DowntimeParetoResult(
        machine_id=machine_id,
        period_start=start,
        period_end=end,
        total_downtime_s=total_downtime,
        reasons=reasons,
    )


__all__ = ["downtime_pareto"]
