import os
import urllib.error
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select

from oee_monitor import gateway_sync
from oee_monitor.db.models import CountEvent, Line, LineCondition, Machine, SignalSample, StateEvent
from oee_monitor.db.session import session_factory
from oee_monitor.gateway_sync import Gateway, http_fetch, match_tags, sync

NOW = datetime(2026, 5, 4, 12, 0, tzinfo=UTC)


class FakeGateway:
    """Answers like the gateway: newest rows first, cut off at the limit."""

    def __init__(self, tags):
        self.tags = tags  # (device, tag) -> list of (time, value, quality)
        self.requests = 0

    def __call__(self, path, query):
        self.requests += 1
        devices = sorted({device for device, _ in self.tags})
        numbers = {key: i for i, key in enumerate(sorted(self.tags))}
        parts = path.split("/")
        if parts[-1] == "devices":
            return [{"id": i, "name": name} for i, name in enumerate(devices)]
        if parts[-1] == "tags":
            device = devices[int(parts[-2])]
            return [{"id": n, "name": t} for (d, t), n in numbers.items() if d == device]
        rows = self.tags[next(k for k, n in numbers.items() if n == int(parts[-2]))]
        start, end = (datetime.fromisoformat(query[k]) for k in ("start", "end"))
        inside = [r for r in rows if start <= r[0] <= end]
        newest = sorted(inside, reverse=True)[: int(query["limit"])]
        return [{"ts": t.isoformat(), "value": v, "quality": q} for t, v, q in newest]


def counting(seconds, until=NOW):
    return [(until - timedelta(seconds=seconds - n), float(n), "good") for n in range(seconds)]


@pytest.fixture
def line(db):
    line = Line(name="line-1", machines=[Machine(name="filler", ideal_cycle_time_s=2, position=1)])
    db.add(line)
    db.commit()
    return line


def stored(db):
    return db.scalar(select(func.count()).select_from(SignalSample))


def test_everything_is_copied_once(db, line, monkeypatch):
    monkeypatch.setattr(gateway_sync, "LIMIT", 100)  # so that the time has to be split
    fake = FakeGateway({("filler", "good_total"): counting(900)})
    assert sync(db, Gateway(fake), NOW + timedelta(minutes=1)) == 900
    assert fake.requests > 9
    assert sync(db, Gateway(fake), NOW + timedelta(minutes=2)) == 0
    assert stored(db) == 900


def test_it_continues_after_a_break(db, line):
    rows = counting(900)
    fake = FakeGateway({("filler", "good_total"): rows[:300], ("filler", "state"): []})
    sync(db, Gateway(fake), rows[299][0] + timedelta(seconds=10))
    fake.tags[("filler", "good_total")] = rows
    fake.tags[("filler", "state")] = [(rows[0][0], 6.0, "good")]
    assert sync(db, Gateway(fake), NOW + timedelta(minutes=1)) == 601
    counted = db.scalar(select(func.sum(CountEvent.good_count)))
    assert counted == 899  # every part once, although the counter was read in two rounds


def totals(db):
    db.expire_all()
    states = db.scalar(select(func.count()).select_from(StateEvent))
    return db.scalar(select(func.sum(CountEvent.good_count))), states


def test_a_second_sync_that_overtakes_the_first(db, line):
    """The other one runs completely while this one waits for the gateway."""
    began = [(NOW - timedelta(seconds=900), 6.0, "good")]
    fake = FakeGateway({("filler", "good_total"): counting(900), ("filler", "state"): began})
    overtaken = []

    def slow(path, query):
        if path.endswith("measurements") and not overtaken:
            overtaken.append(True)
            with session_factory()() as other:
                sync(other, Gateway(fake), NOW + timedelta(minutes=1))
        return fake(path, query)

    sync(db, Gateway(slow), NOW + timedelta(minutes=1))
    assert overtaken
    assert totals(db) == (899, 1)


@pytest.mark.skipif(os.environ["DATABASE_URL"].startswith("sqlite"), reason="needs row locks")
def test_many_syncs_at_once(db, line):
    began = [(NOW - timedelta(seconds=900), 6.0, "good")]
    fake = FakeGateway({("filler", "good_total"): counting(900), ("filler", "state"): began})

    def work(n):
        with session_factory()() as other:
            for step in range(5):  # each round sees more of the history
                sync(other, Gateway(fake), NOW - timedelta(seconds=800 - 200 * step + n))

    with ThreadPoolExecutor(4) as pool:
        list(pool.map(work, range(4)))
    sync(db, Gateway(fake), NOW + timedelta(minutes=1))
    assert totals(db) == (899, 1)


def test_values_that_may_be_incomplete_wait_for_the_next_round(db, line):
    fake = FakeGateway({("filler", "good_total"): counting(60)})
    assert sync(db, Gateway(fake), NOW) == 58  # the last three seconds are left out


def test_bad_readings_are_not_used(db, line):
    fake = FakeGateway({("filler", "state"): [(NOW, 6.0, "good"), (NOW, 0.0, "bad")]})
    sync(db, Gateway(fake), NOW + timedelta(minutes=1))
    assert stored(db) == 1
    assert [e.state for e in db.scalars(select(StateEvent))] == ["RUNNING"]


def test_a_new_plc_does_not_count_its_old_parts(db, line):
    """The counter jumps by billions. That did not fit into the count event, and never happened."""
    rows = [(NOW, 5.0, "good"), (NOW + timedelta(seconds=30), 3_000_000_000.0, "good")]
    sync(db, Gateway(FakeGateway({("filler", "good_total"): rows})), NOW + timedelta(minutes=1))
    assert db.scalar(select(func.sum(CountEvent.good_count))) is None


def test_devices_are_matched_to_their_own_line():
    def line(number, name, *machines):
        return Line(
            id=number,
            name=name,
            machines=[Machine(name=m) for m in machines],
            conditions=[LineCondition(signal="air", affects=[])],
        )

    a, b = line(1, "a", "filler", "packer"), line(2, "b", "filler")
    tags = [
        ("filler", "state", 1),  # both lines have a filler, so this one is not used
        ("a.filler", "state", 2),
        ("b.filler", "state", 3),
        ("packer", "state", 4),
        ("packer", "temperature", 5),
        ("a.utilities", "air", 6),
        ("compressor", "speed", 7),
    ]
    assert match_tags(a, [a, b], tags) == {"filler.state": 2, "packer.state": 4, "air": 6}
    assert match_tags(b, [a, b], tags) == {"filler.state": 3}


def test_only_http_addresses(monkeypatch):
    with pytest.raises(ValueError, match="GATEWAY_URL"):
        http_fetch("file:///etc", "key")


def test_an_unreachable_gateway_does_not_end_the_program(monkeypatch, caplog):
    rounds = []

    class Stop:
        def is_set(self):
            return len(rounds) >= 3

        def wait(self, seconds):
            rounds.append(seconds)

    def refuse(*args):
        raise urllib.error.URLError("refused")

    monkeypatch.setenv("GATEWAY_URL", "http://gateway")
    monkeypatch.setenv("GATEWAY_API_KEY", "gateway-key-123456")
    gateway_sync.get_settings.cache_clear()
    monkeypatch.setattr(gateway_sync, "sync", refuse)
    gateway_sync.run(Stop())
    messages = [r.message for r in caplog.records if r.name == "oee_monitor.gateway_sync"]
    assert messages == ["gateway is not reachable"]  # once, not in every round
