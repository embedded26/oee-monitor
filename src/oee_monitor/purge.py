"""Deletes raw signals that are older than SIGNAL_RETENTION_DAYS.

    python -m oee_monitor.purge

The gateway sync does this once an hour. Without the sync, run it from a scheduler. State and
count events stay, so only explanations of that time are no longer possible.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from oee_monitor.config import get_settings
from oee_monitor.db.models import Line
from oee_monitor.db.session import session_factory
from oee_monitor.logging_config import configure_logging, log_extra
from oee_monitor.services.signals import purge_samples

log = logging.getLogger("oee_monitor.purge")


def purge(days: int, now: datetime | None = None) -> int:
    if days <= 0:
        return 0
    before = (now or datetime.now(UTC)) - timedelta(days=days)
    deleted = 0
    with session_factory()() as db:
        for line in db.scalars(select(Line)).all():
            deleted += purge_samples(db, line, before)
            db.commit()  # one line at a time, so that others can store signals meanwhile
    log.info("old signals deleted", extra=log_extra(count=deleted, before=before.isoformat()))
    return deleted


def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    if settings.signal_retention_days <= 0:
        raise SystemExit("set SIGNAL_RETENTION_DAYS")
    purge(settings.signal_retention_days)


if __name__ == "__main__":
    main()
