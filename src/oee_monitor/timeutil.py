"""Timezone helpers.

SQLite has no native timezone-aware datetime type: SQLAlchemy's
``DateTime(timezone=True)`` round-trips values through it as naive
datetimes. PostgreSQL preserves the timezone. To keep interval arithmetic
correct under both backends, every datetime coming out of the ORM is passed
through :func:`as_utc`, which assumes naive datetimes are already UTC (true
for everything this service writes) and simply attaches the zone.
"""

from __future__ import annotations

from datetime import UTC, datetime


def as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    try:
        return dt.astimezone(UTC)
    except OverflowError:  # the first or last hours that a datetime can hold
        raise ValueError("timestamp is out of range") from None
