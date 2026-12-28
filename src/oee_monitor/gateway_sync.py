"""Copies signals from the industrial telemetry gateway into this service.

    python -m oee_monitor.gateway_sync

The gateway stores every value it reads from the PLCs. This program reads that history again and
again and stores what is new. It keeps no position of its own: it continues from the newest sample
in the database, so it can be stopped, restarted or run twice without losing or doubling anything.

A device of the gateway belongs to the machine with the same name, and its tags must be named like
the signals: ``state``, ``fault_code``, ``good_total``, ``reject_total`` and ``heartbeat``. A tag
that is named like a condition of the line is used for that condition, whatever its device.
"""

from __future__ import annotations

import json
import logging
import signal
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from oee_monitor.config import get_settings
from oee_monitor.db.models import Line, SignalSample
from oee_monitor.db.session import session_factory
from oee_monitor.explain.model import MACHINE_SIGNALS
from oee_monitor.logging_config import configure_logging, log_extra
from oee_monitor.services.signals import project_events, store_samples
from oee_monitor.timeutil import as_utc

log = logging.getLogger("oee_monitor.gateway_sync")

# The gateway stamps a value when it reads it and stores it a moment later. Values younger than this
# may still be missing, so they are left for the next round.
SETTLE = timedelta(seconds=3)
OVERLAP = timedelta(seconds=30)
LIMIT = 10_000  # most rows the gateway returns at once
FIRST_SPAN = timedelta(hours=24)  # how far to look back for a signal that is new here

Fetch = Callable[[str, dict[str, str]], Any]


class Gateway:
    def __init__(self, fetch: Fetch) -> None:
        self._fetch = fetch

    def tags(self) -> list[tuple[str, str, int]]:
        """(device, tag, id) of every tag."""
        found = []
        for device in self._fetch("/api/v1/devices", {}):
            for tag in self._fetch(f"/api/v1/devices/{device['id']}/tags", {}):
                found.append((device["name"], tag["name"], tag["id"]))
        return found

    def history(self, tag_id: int, start: datetime, end: datetime) -> list[tuple[datetime, float]]:
        """All values in [start, end].

        The gateway returns the newest rows first and drops the rest above its limit. If the limit
        is reached, the time is split in half, so nothing is left out.
        """
        query = {"start": start.isoformat(), "end": end.isoformat(), "limit": str(LIMIT)}
        rows = self._fetch(f"/api/v1/tags/{tag_id}/measurements", query)
        if len(rows) >= LIMIT and end - start > timedelta(seconds=1):
            middle = start + (end - start) / 2
            first = self.history(tag_id, start, middle)
            second = self.history(tag_id, middle, end)
            return first + [r for r in second if not first or r[0] > first[-1][0]]
        values = [
            (as_utc(datetime.fromisoformat(r["ts"])), float(r["value"]))
            for r in rows
            if r["quality"] == "good"
        ]
        return sorted(values)


def http_fetch(base_url: str, api_key: str, timeout_s: float = 10.0) -> Fetch:
    if not base_url.startswith(("http://", "https://")):
        raise ValueError("GATEWAY_URL must start with http:// or https://")

    def fetch(path: str, query: dict[str, str]) -> Any:
        url = base_url.rstrip("/") + path + ("?" + urllib.parse.urlencode(query) if query else "")
        request = urllib.request.Request(url, headers={"X-API-Key": api_key})
        with urllib.request.urlopen(request, timeout=timeout_s) as response:
            return json.load(response)

    return fetch


def match_tags(line: Line, tags: list[tuple[str, str, int]]) -> dict[str, int]:
    """Signal name -> tag id, for the signals of this line that the gateway has."""
    machines = {m.name for m in line.machines}
    conditions = {c.signal for c in line.conditions}
    matched = {}
    for device, tag, tag_id in tags:
        if device in machines and tag in MACHINE_SIGNALS:
            matched[f"{device}.{tag}"] = tag_id
        elif tag in conditions:
            matched[tag] = tag_id
    return matched


def sync_line(db: Session, line: Line, gateway: Gateway, now: datetime) -> int:
    """Copy what is new for one line and return the number of stored samples."""
    until = now - SETTLE
    newest = dict(
        db.execute(
            select(SignalSample.signal, func.max(SignalSample.ts))
            .where(SignalSample.line_id == line.id)
            .group_by(SignalSample.signal)
        )
        .tuples()
        .all()
    )
    rows = []
    for name, tag_id in match_tags(line, gateway.tags()).items():
        start = as_utc(newest[name]) - OVERLAP if name in newest else until - FIRST_SPAN
        rows += [(name, ts, value) for ts, value in gateway.history(tag_id, start, until)]
    stored = store_samples(db, line, rows) if rows else 0
    project_events(db, line, {m.name: until for m in line.machines})
    db.commit()
    return stored


def run(stop: threading.Event) -> None:
    settings = get_settings()
    if not settings.gateway_url or not settings.gateway_api_key:
        raise SystemExit("set GATEWAY_URL and GATEWAY_API_KEY")
    gateway = Gateway(http_fetch(settings.gateway_url, settings.gateway_api_key))
    failing = False
    while not stop.is_set():
        started = time.monotonic()
        try:
            with session_factory()() as db:
                for line in db.scalars(select(Line)).all():
                    stored = sync_line(db, line, gateway, datetime.now(UTC))
                    log.debug("synced", extra=log_extra(line=line.name, stored=stored))
            if failing:
                log.info("gateway is reachable again")
            failing = False
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            # The gateway keeps its history, so nothing is lost. Log the change, not every attempt.
            if not failing:
                log.warning("gateway is not reachable", extra=log_extra(error=str(exc)))
            failing = True
        except Exception:
            log.exception("sync failed")
        stop.wait(max(0.0, settings.gateway_interval_s - (time.monotonic() - started)))


def main() -> None:
    configure_logging(get_settings().log_level)
    stop = threading.Event()
    for number in (signal.SIGINT, signal.SIGTERM):
        signal.signal(number, lambda *_: stop.set())
    log.info("gateway sync started")
    run(stop)


if __name__ == "__main__":
    main()
