from datetime import UTC, datetime, timedelta, timezone

import pytest


def test_health(client):
    r = client.get("/health/live")
    assert r.status_code == 200
    r = client.get("/health/ready")
    assert r.status_code == 200


def test_requires_api_key(client):
    r = client.get("/lines", headers={"X-API-Key": ""})
    assert r.status_code == 401


def test_line_machine_crud_and_oee_flow(client):
    r = client.post("/lines", json={"name": "line-a", "description": "demo"})
    assert r.status_code == 201, r.text
    line_id = r.json()["id"]

    r = client.post(f"/lines/{line_id}/machines", json={"name": "m1", "ideal_cycle_time_s": 5.0})
    assert r.status_code == 201, r.text
    machine_id = r.json()["id"]

    r = client.get(f"/lines/{line_id}/machines")
    assert r.status_code == 200
    assert len(r.json()) == 1

    start = datetime(2026, 1, 5, 0, 0, tzinfo=UTC)
    r = client.post(
        f"/machines/{machine_id}/state-events",
        json={"state": "RUNNING", "ts": start.isoformat()},
    )
    assert r.status_code == 201, r.text

    mid = start + timedelta(hours=1)
    r = client.post(
        f"/machines/{machine_id}/count-events",
        json={"good_count": 500, "reject_count": 20, "ts": mid.isoformat()},
    )
    assert r.status_code == 201, r.text

    end = start + timedelta(hours=2)
    r = client.get(
        f"/oee/machines/{machine_id}",
        params={"start": start.isoformat(), "end": end.isoformat()},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["availability"] == 1.0
    assert 0.0 <= body["oee"] <= 1.0
    assert body["good_count"] == 500
    assert body["total_count"] == 520

    r = client.get(
        f"/oee/lines/{line_id}", params={"start": start.isoformat(), "end": end.isoformat()}
    )
    assert r.status_code == 200
    assert r.json()["scope"] == "line"


def test_downtime_and_reliability_endpoints(client):
    r = client.post("/lines", json={"name": "line-b"})
    line_id = r.json()["id"]
    r = client.post(f"/lines/{line_id}/machines", json={"name": "m1", "ideal_cycle_time_s": 5.0})
    machine_id = r.json()["id"]

    start = datetime(2026, 1, 5, 0, 0, tzinfo=UTC)
    client.post(
        f"/machines/{machine_id}/state-events", json={"state": "RUNNING", "ts": start.isoformat()}
    )
    down_at = start + timedelta(hours=1)
    client.post(
        f"/machines/{machine_id}/state-events",
        json={"state": "DOWN", "reason_code": "breakdown", "ts": down_at.isoformat()},
    )
    resume_at = down_at + timedelta(minutes=30)
    client.post(
        f"/machines/{machine_id}/state-events",
        json={"state": "RUNNING", "ts": resume_at.isoformat()},
    )

    end = resume_at + timedelta(hours=1)
    r = client.get(
        f"/downtime/machines/{machine_id}/pareto",
        params={"start": start.isoformat(), "end": end.isoformat()},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["total_downtime_s"] == 1800.0
    assert body["reasons"][0]["reason_code"] == "breakdown"

    r = client.get(
        f"/reliability/machines/{machine_id}/mtbf-mttr",
        params={"start": start.isoformat(), "end": end.isoformat()},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["failure_count"] == 1
    assert body["mttr_s"] == 1800.0


def test_threshold_rule_and_findings_flow(client):
    r = client.post("/lines", json={"name": "line-c"})
    line_id = r.json()["id"]
    r = client.post(f"/lines/{line_id}/machines", json={"name": "m1", "ideal_cycle_time_s": 5.0})
    machine_id = r.json()["id"]

    r = client.post(
        "/threshold-rules",
        json={
            "machine_id": machine_id,
            "metric": "availability",
            "threshold": 0.7,
            "window_hours": 1.0,
        },
    )
    assert r.status_code == 201, r.text

    start = datetime(2026, 1, 5, 0, 0, tzinfo=UTC)
    client.post(
        f"/machines/{machine_id}/state-events",
        json={"state": "DOWN", "reason_code": "breakdown", "ts": start.isoformat()},
    )

    r = client.post("/findings/evaluate")
    assert r.status_code == 200, r.text
    findings = r.json()
    assert len(findings) == 1
    assert findings[0]["status"] == "open"

    r = client.get("/findings", params={"machine_id": machine_id})
    assert r.status_code == 200
    assert len(r.json()) == 1


def test_shift_pattern_and_planned_window_crud(client):
    r = client.post("/lines", json={"name": "line-d"})
    line_id = r.json()["id"]

    r = client.post(
        f"/lines/{line_id}/shift-patterns",
        json={
            "name": "A",
            "weekdays": "0,1,2,3,4",
            "start_time": "06:00:00",
            "end_time": "14:00:00",
        },
    )
    assert r.status_code == 201, r.text

    r = client.post(
        f"/lines/{line_id}/planned-windows",
        json={
            "kind": "break",
            "label": "lunch",
            "recurrence": "daily",
            "weekdays": "0,1,2,3,4",
            "start_time": "10:00:00",
            "end_time": "10:30:00",
        },
    )
    assert r.status_code == 201, r.text

    r = client.get(f"/lines/{line_id}/shift-patterns")
    assert len(r.json()) == 1
    r = client.get(f"/lines/{line_id}/planned-windows")
    assert len(r.json()) == 1


def _running_machine(client, since):
    line_id = client.post("/lines", json={"name": "line-t"}).json()["id"]
    machine = {"name": "m1", "ideal_cycle_time_s": 1.0}
    machine_id = client.post(f"/lines/{line_id}/machines", json=machine).json()["id"]
    event = {"state": "RUNNING", "ts": since.isoformat()}
    assert client.post(f"/machines/{machine_id}/state-events", json=event).status_code == 201
    return line_id, machine_id


@pytest.mark.parametrize("offset_hours", [0, 5.5])
def test_one_off_maintenance_window(client, offset_hours):
    start = datetime(2026, 1, 5, 0, 0, tzinfo=UTC)
    line_id, machine_id = _running_machine(client, start)
    zone = timezone(timedelta(hours=offset_hours))
    window = {
        "kind": "maintenance",
        "label": "lubrication",
        "recurrence": "once",
        "start_at": (start + timedelta(hours=1)).astimezone(zone).isoformat(),
        "end_at": (start + timedelta(hours=2)).astimezone(zone).isoformat(),
    }
    assert client.post(f"/lines/{line_id}/planned-windows", json=window).status_code == 201

    period = {"start": start.isoformat(), "end": (start + timedelta(hours=4)).isoformat()}
    r = client.get(f"/oee/machines/{machine_id}", params=period)
    assert r.status_code == 200, r.text
    assert r.json()["planned_time_s"] == 3 * 3600


def test_shift_times_are_utc_whatever_offset_the_query_uses(client):
    start = datetime(2026, 1, 5, 0, 0, tzinfo=UTC)
    line_id, machine_id = _running_machine(client, start)
    shift = {"name": "A", "start_time": "06:00:00", "end_time": "14:00:00"}
    client.post(f"/lines/{line_id}/shift-patterns", json=shift)
    ist = timezone(timedelta(hours=5.5))
    period = {
        "start": start.astimezone(ist).isoformat(),
        "end": (start + timedelta(hours=10)).astimezone(ist).isoformat(),
    }
    body = client.get(f"/oee/machines/{machine_id}", params=period).json()
    assert body["planned_time_s"] == 4 * 3600  # 06:00 to 10:00 UTC


def test_hours_that_have_not_happened_are_not_counted(client):
    now = datetime.now(UTC)
    _, machine_id = _running_machine(client, now - timedelta(hours=1))
    period = {
        "start": (now - timedelta(hours=1)).isoformat(),
        "end": (now + timedelta(hours=9)).isoformat(),
    }
    body = client.get(f"/oee/machines/{machine_id}", params=period).json()
    assert body["run_time_s"] == pytest.approx(3600, abs=5)
    assert body["planned_time_s"] == pytest.approx(3600, abs=5)
    assert datetime.fromisoformat(body["period_end"]) < now + timedelta(minutes=1)

    path = f"/reliability/machines/{machine_id}/mtbf-mttr"
    assert client.get(path, params=period).json()["total_uptime_s"] == pytest.approx(3600, abs=5)

    future = {
        "start": (now + timedelta(hours=1)).isoformat(),
        "end": (now + timedelta(hours=2)).isoformat(),
    }
    body = client.get(f"/oee/machines/{machine_id}", params=future).json()
    assert (body["planned_time_s"], body["run_time_s"], body["oee"]) == (0, 0, 0)


def test_line_time_zone_decides_where_a_day_begins(client):
    line = client.post("/lines", json={"name": "z", "timezone": "Asia/Kolkata"}).json()
    machine = client.post(
        f"/lines/{line['id']}/machines", json={"name": "m", "ideal_cycle_time_s": 1}
    ).json()
    url = f"/oee/machines/{machine['id']}"
    result = client.get(url, params={"day": "2026-01-05"}).json()
    assert result["period_start"].startswith("2026-01-04T18:30:00")
    assert result["planned_time_s"] == 24 * 3600

    updated = client.patch(f"/lines/{line['id']}", json={"timezone": "Europe/Berlin"}).json()
    assert updated == line | {"timezone": "Europe/Berlin"}
    result = client.get(url, params={"day": "2026-03-29"}).json()
    assert result["planned_time_s"] == 23 * 3600  # clocks go forward


def test_unknown_time_zone_is_rejected(client):
    for name in ("IST+5", "../etc/passwd", "", None):
        body = {"name": "z", "timezone": name}
        assert client.post("/lines", json=body).status_code == 422
