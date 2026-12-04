"""Turns a machine's raw StateEvent rows into concrete, clipped state
intervals over a period: [ts_i, ts_(i+1)) for each event, with the last event
extending to the period end."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from oee_monitor.db.models import StateEvent
from oee_monitor.timeutil import as_utc


@dataclass(frozen=True)
class StateInterval:
    state: str
    reason_code: str | None
    start: datetime
    end: datetime

    @property
    def seconds(self) -> float:
        return max(0.0, (self.end - self.start).total_seconds())


def machine_state_intervals(
    db: Session, machine_id: int, start: datetime, end: datetime
) -> list[StateInterval]:
    """Return state intervals overlapping [start, end), clipped to it.

    Looks at the most recent event at or before ``start`` (to know the state
    the machine was already in) plus every event inside the window.
    """
    prior = db.execute(
        select(StateEvent)
        .where(StateEvent.machine_id == machine_id, StateEvent.ts <= start)
        .order_by(StateEvent.ts.desc())
        .limit(1)
    ).scalar_one_or_none()

    in_window = (
        db.execute(
            select(StateEvent)
            .where(
                StateEvent.machine_id == machine_id,
                StateEvent.ts > start,
                StateEvent.ts < end,
            )
            .order_by(StateEvent.ts)
        )
        .scalars()
        .all()
    )

    events: list[StateEvent] = ([prior] if prior is not None else []) + list(in_window)
    if not events:
        return []

    intervals: list[StateInterval] = []
    for i, ev in enumerate(events):
        seg_start = max(as_utc(ev.ts), start)
        seg_end = as_utc(events[i + 1].ts) if i + 1 < len(events) else end
        seg_end = min(seg_end, end)
        if seg_end > seg_start:
            intervals.append(StateInterval(ev.state, ev.reason_code, seg_start, seg_end))
    return intervals


__all__ = ["StateInterval", "machine_state_intervals"]
