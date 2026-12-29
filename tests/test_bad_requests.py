"""Requests that a client gets wrong are refused; they never crash the service."""

import pytest

BIG_ID = 2**40  # does not fit into the 32-bit column of PostgreSQL


@pytest.mark.parametrize("key", ["schlüssel", "\xff" * 20, ""])
def test_key_that_is_not_ascii_is_refused(client, key):
    r = client.get("/lines", headers={"X-API-Key": key.encode("latin-1")})
    assert r.status_code == 401


def test_id_out_of_range_is_a_client_error(client):
    assert client.get(f"/lines/{BIG_ID}").status_code in (404, 422)


def test_rejected_infinity_is_reported(client):
    r = client.post(
        "/lines", content='{"name": Infinity}', headers={"Content-Type": "application/json"}
    )
    assert r.status_code == 422


@pytest.mark.parametrize("sent", ["length", "chunks"])
def test_large_body_without_the_key_is_refused(client, sent):
    body = b" " * (1024 * 1024 + 1)
    content = body if sent == "length" else iter([body[:1000], body[1000:]])
    r = client.post("/lines", content=content, headers={"X-API-Key": "wrong"})
    assert r.status_code == 413


@pytest.fixture
def machine(client):
    line = client.post("/lines", json={"name": "l"}).json()
    body = {"name": "m", "ideal_cycle_time_s": 5}
    return client.post(f"/lines/{line['id']}/machines", json=body).json()


@pytest.mark.parametrize("field", ["ideal_cycle_time_s", "enabled", "buffer_after", "travel_s"])
def test_machine_fields_cannot_be_emptied(client, machine, field):
    r = client.patch(f"/lines/machines/{machine['id']}", json={field: None, "position": None})
    assert r.status_code == 422
    assert field in r.json()["detail"][0]["msg"]


def test_position_can_be_emptied(client, machine):
    url = f"/lines/machines/{machine['id']}"
    assert client.patch(url, json={"position": 3}).json()["position"] == 3
    assert client.patch(url, json={"position": None}).json()["position"] is None


@pytest.mark.parametrize(
    "body",
    [
        '{"name": "x", "ideal_cycle_time_s": Infinity}',
        '{"name": "x", "ideal_cycle_time_s": 1e300}',
    ],
)
def test_impossible_cycle_time_is_refused(client, machine, body):
    r = client.post(
        f"/lines/{machine['line_id']}/machines",
        content=body,
        headers={"Content-Type": "application/json"},
    )
    assert r.status_code == 422


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("state-events", {"state": "RUNNING", "ts": "2999-01-01T00:00:00Z"}),
        ("count-events", {"good_count": 1, "ts": "2999-01-01T00:00:00Z"}),
        ("state-events", {"state": "RUNNING", "ts": "0001-01-01T00:00:00+14:00"}),
        ("count-events", {"good_count": 2**31}),
    ],
)
def test_impossible_event_is_refused(client, machine, path, body):
    assert client.post(f"/machines/{machine['id']}/{path}", json=body).status_code == 422


@pytest.mark.parametrize("path", ["shift-patterns", "planned-windows"])
def test_shift_times_have_no_offset(client, machine, path):
    body = {
        "name": "early",
        "label": "lunch",
        "kind": "break",
        "recurrence": "daily",
        "start_time": "06:00:00+02:00",
        "end_time": "14:00:00",
    }
    assert client.post(f"/lines/{machine['line_id']}/{path}", json=body).status_code == 422


def test_repeated_weekdays_are_stored_once(client, machine):
    body = {
        "name": "early",
        "weekdays": ",".join(["1", "01", " 3"] * 20),
        "start_time": "06:00",
        "end_time": "14:00",
    }
    r = client.post(f"/lines/{machine['line_id']}/shift-patterns", json=body)
    assert r.status_code == 201
    assert r.json()["weekdays"] == "1,3"


@pytest.mark.parametrize(
    "period",
    [
        {"day": "0001-01-01"},
        {"day": "9999-12-31"},
        {"start": "0001-01-01T00:00:00+14:00", "end": "2026-01-01T00:00:00Z"},
        {"start": "0001-01-01T00:00:00Z", "end": "2026-01-01T00:00:00Z"},
    ],
)
def test_impossible_period_is_refused(client, machine, period):
    r = client.get(f"/oee/machines/{machine['id']}", params=period)
    assert r.status_code == 422


def test_rule_with_an_endless_window_is_refused(client, machine):
    body = {
        "machine_id": machine["id"],
        "metric": "oee",
        "threshold": 0.5,
        "window_hours": 1e12,
    }
    assert client.post("/threshold-rules", json=body).status_code == 422
