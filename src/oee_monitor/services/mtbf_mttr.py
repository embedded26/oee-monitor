"""Mean Time Between Failures / Mean Time To Repair, computed from DOWN-state
intervals tagged with the "breakdown" reason code (unplanned stoppages).

Planned stoppages -- changeover, no_material, planned_maintenance -- are
scheduled or logistics-driven, not equipment failures, so they are excluded by
default. Callers may widen ``failure_reasons`` if a different convention is
wanted (e.g. including no_material as a "failure" in a lean-manufacturing
sense).

    MTBF = total uptime / number of failures
    MTTR = total downtime (from those failures) / number of failures

"Total uptime" here is the machine's RUNNING time over the period, which is
the standard convention: MTBF measures the average running time between one
failure's end and the next failure's start, approximated here as RUNNING time
divided by failure count. Both values are ``None`` (not zero) when there are
no failures in the period, since a rate is undefined without at least one
event; a bare 0.0 would misleadingly read as "failures every 0 seconds".
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy.orm import Session

from oee_monitor.schemas import ReliabilityResult
from oee_monitor.services.state_intervals import machine_state_intervals

DEFAULT_FAILURE_REASONS = ("breakdown",)


def compute_mtbf_mttr(
    db: Session,
    machine_id: int,
    start: datetime,
    end: datetime,
    failure_reasons: tuple[str, ...] = DEFAULT_FAILURE_REASONS,
) -> ReliabilityResult:
    intervals = machine_state_intervals(db, machine_id, start, end)

    total_uptime_s = sum(iv.seconds for iv in intervals if iv.state == "RUNNING")
    failures = [iv for iv in intervals if iv.state == "DOWN" and iv.reason_code in failure_reasons]
    total_downtime_s = sum(iv.seconds for iv in failures)
    failure_count = len(failures)

    mtbf_s = (total_uptime_s / failure_count) if failure_count > 0 else None
    mttr_s = (total_downtime_s / failure_count) if failure_count > 0 else None

    return ReliabilityResult(
        machine_id=machine_id,
        period_start=start,
        period_end=end,
        failure_count=failure_count,
        total_uptime_s=total_uptime_s,
        total_downtime_s=total_downtime_s,
        mtbf_s=mtbf_s,
        mttr_s=mttr_s,
    )


__all__ = ["compute_mtbf_mttr", "DEFAULT_FAILURE_REASONS"]
