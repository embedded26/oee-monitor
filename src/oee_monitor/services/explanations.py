"""Connects the explanation engine to the stored line, calendar and signals."""

from __future__ import annotations

from collections import OrderedDict
from datetime import datetime
from threading import Lock

from sqlalchemy.orm import Session

from oee_monitor.db.models import Line
from oee_monitor.explain.certificate import digest, input_samples
from oee_monitor.explain.engine import Explanation, explain
from oee_monitor.explain.model import ConditionSpec, Interval, LineSpec, MachineSpec
from oee_monitor.services.calendar import planned_production_intervals
from oee_monitor.services.signals import load_ledger


class NotExplainable(ValueError):
    """The line lacks something that an explanation needs."""


def line_spec(line: Line) -> LineSpec:
    flow = sorted(
        (m for m in line.machines if m.enabled and m.position is not None),
        key=lambda m: m.position or 0,
    )
    if not flow:
        raise NotExplainable("no machine of this line has a position in the material flow")
    if len({m.position for m in flow}) != len(flow):
        raise NotExplainable("two machines of this line have the same position")
    names = {m.name for m in flow}
    conditions = []
    for c in line.conditions:
        affected = tuple(n for n in c.affects if n in names)
        if affected:
            conditions.append(
                ConditionSpec(c.signal, affected, c.low, c.high, tuple(c.fault_codes))
            )
    return LineSpec(
        line.name,
        tuple(MachineSpec(m.name, m.ideal_cycle_time_s, m.buffer_after, m.travel_s) for m in flow),
        tuple(conditions),
    )


class _Cache:
    """Keeps the last results. The key contains a digest of the samples, so a result can never be
    out of date: a late sample leads to a different key."""

    def __init__(self, size: int) -> None:
        self._size = size
        self._items: OrderedDict[tuple, Explanation] = OrderedDict()
        self._lock = Lock()

    def get(self, key: tuple) -> Explanation | None:
        with self._lock:
            if key in self._items:
                self._items.move_to_end(key)
            return self._items.get(key)

    def put(self, key: tuple, value: Explanation) -> None:
        with self._lock:
            self._items[key] = value
            while len(self._items) > self._size:
                self._items.popitem(last=False)


_cache = _Cache(8)


def explain_line(db: Session, line: Line, start: datetime, end: datetime) -> Explanation:
    spec = line_spec(line)
    window = Interval(start.timestamp(), end.timestamp())
    planned = tuple(
        Interval(p.start.timestamp(), p.end.timestamp())
        for p in planned_production_intervals(db, line, start, end)
    )
    ledger = load_ledger(db, line, start, end)
    if not len(ledger):
        raise NotExplainable("no signals are stored for this period")
    key = (spec, window, planned, digest(input_samples(spec, ledger, window)))
    result = _cache.get(key)
    if result is None:
        result = explain(spec, ledger, window, planned)
        _cache.put(key, result)
    return result
