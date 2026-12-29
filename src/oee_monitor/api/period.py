"""Shared handling of the query period for the reporting endpoints."""

from datetime import UTC, datetime

from fastapi import HTTPException, status

from oee_monitor.timeutil import as_utc

EARLIEST = datetime(1970, 1, 1, tzinfo=UTC)


def elapsed_period(start: datetime, end: datetime) -> tuple[datetime, datetime]:
    """Return the period in UTC, cut off at the current time.

    The last reported state is taken to last until the period ends, so hours that have not
    happened yet would otherwise be reported as run time or downtime. A period that lies
    wholly in the future has zero length.
    """
    try:
        start, end = as_utc(start), as_utc(end)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
    if start < EARLIEST:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "start must not be before 1970")
    if end <= start:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "end must be after start")
    return start, max(start, min(end, datetime.now(UTC)))
