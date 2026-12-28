import csv
import io
from datetime import UTC, datetime, timedelta

import pytest

from oee_monitor.explain.verify import verify
from oee_monitor.plant.faults import Breakdown, UtilityDrop
from tests.explain.shifts import HOUR, PLANT, recorded

FAULTS = (
    Breakdown("packer", 1500, 900, 42),
    UtilityDrop("air_pressure", 3000, 6000, 4.4, ("filler", "capper"), 1.6),
)
# Two hours that have already passed, starting on a full hour.
START = (datetime.now(UTC) - timedelta(hours=5)).replace(minute=0, second=0, microsecond=0)
END = START + timedelta(hours=2)
PERIOD = {"start": START.isoformat(), "end": END.isoformat()}


def at(seconds):
    return (START + timedelta(seconds=seconds)).isoformat()


@pytest.fixture
def line(client):
    line_id = client.post("/lines", json={"name": "line-1"}).json()["id"]
    for position, m in enumerate(PLANT.machines, start=1):
        body = {
            "name": m.name,
            "ideal_cycle_time_s": m.cycle_s,
            "position": position,
            "buffer_after": m.buffer_after,
        }
        assert client.post(f"/lines/{line_id}/machines", json=body).status_code == 201
    condition = {"signal": "air_pressure", "low": 5.0, "affects": ["filler", "capper"]}
    assert client.post(f"/lines/{line_id}/conditions", json=condition).status_code == 201
    return line_id


def send(client, line_id, samples):
    body = {"samples": [{"signal": s, "ts": at(t), "value": v} for s, t, v in samples]}
    return client.post(f"/lines/{line_id}/samples", json=body)


@pytest.fixture
def filled(client, line):
    samples = recorded(*FAULTS).samples
    for i in range(0, len(samples), 5000):
        assert send(client, line, samples[i : i + 5000]).status_code == 200
    return line


def test_explanation_certificate_and_trace(client, filled):
    found = client.get(f"/lines/{filled}/explanation", params=PERIOD)
    assert found.status_code == 200
    body = found.json()
    assert body["ideal_parts"] == 2 * HOUR / 4.0
    assert body["good_parts"] == recorded(*FAULTS).good_out
    assert {c["key"] for c in body["causes"][:2]} == {"condition:air_pressure", "stop:packer:42"}
    total = sum(c["parts"] for c in body["causes"]) + body["structural"] + body["model_error"]
    assert total == pytest.approx(body["lost_parts"])
    assert len(body["what_if"]["parts"]) == 2 ** len(body["causes"])

    certificate = client.get(f"/lines/{filled}/explanation/certificate", params=PERIOD).json()
    exported = client.get(f"/lines/{filled}/samples.csv", params=PERIOD).text
    samples = [
        (r["signal"], float(r["ts"]), float(r["value"]))
        for r in csv.DictReader(io.StringIO(exported))
    ]
    assert verify(certificate, samples) == []

    query = {**PERIOD, "machine": "filler", "at": at(2300)}
    steps = client.get(f"/lines/{filled}/explanation/trace", params=query).json()
    assert steps[0]["machine"] == "filler"
    assert steps[-1]["cause"] == "stop:packer:42"
    query["machine"] = "nobody"
    assert client.get(f"/lines/{filled}/explanation/trace", params=query).status_code == 422


def test_late_samples_change_the_answer(client, line):
    samples = recorded(*FAULTS).samples
    early, late = [s for s in samples if s[1] < 5000], [s for s in samples if s[1] >= 5000]
    send(client, line, early)
    before = client.get(f"/lines/{line}/explanation", params=PERIOD).json()
    assert before["unobserved_s"]["packer"] > 2000
    send(client, line, late)
    after = client.get(f"/lines/{line}/explanation", params=PERIOD).json()
    assert after["good_parts"] == recorded(*FAULTS).good_out
    assert after["unobserved_s"]["packer"] < 5  # until the first reading


def test_samples_feed_the_other_reports(client, filled):
    """The same signals give state and count events, so the OEE per machine works as before."""
    machines = client.get(f"/lines/{filled}/machines").json()
    packer = next(m["id"] for m in machines if m["name"] == "packer")
    report = client.get(f"/oee/machines/{packer}", params=PERIOD)
    assert report.status_code == 200, report.text
    body = report.json()
    waited = 7200 - body["run_time_s"] - 900
    assert waited > 60  # the slow filler starved it, which this report does not tell from a stop
    pareto = client.get(f"/downtime/machines/{packer}/pareto", params=PERIOD).json()
    assert pareto["reasons"][0]["reason_code"] == "breakdown"
    assert pareto["reasons"][0]["total_seconds"] == pytest.approx(900, abs=5)
    assert body["good_count"] == pytest.approx(recorded(*FAULTS).good_out, abs=3)


def test_sending_again_stores_nothing_twice(client, line):
    samples = recorded(*FAULTS).samples[:400]
    first, second = send(client, line, samples).json(), send(client, line, samples).json()
    assert first == {"received": 400, "stored": 400}
    assert second == {"received": 400, "stored": 0}


@pytest.mark.parametrize(
    "samples",
    [
        [("filler.temperature", 0, 1.0)],
        [("grinder.state", 0, 6.0)],
        [("filler.state", 9 * HOUR, 6.0)],  # in the future
        [],
    ],
)
def test_bad_samples_are_refused(client, line, samples):
    assert send(client, line, samples).status_code == 422


def test_bad_values_are_refused(client, line):
    sample = f'{{"signal": "filler.state", "ts": "{at(0)}", "value": NaN}}'
    body = f'{{"samples": [{sample}]}}'
    assert client.post(f"/lines/{line}/samples", content=body).status_code == 422


def test_conditions_are_checked(client, line):
    url = f"/lines/{line}/conditions"
    good = {"signal": "coolant", "low": 5.0, "affects": ["filler"]}
    assert client.post(url, json={**good, "affects": ["grinder"]}).status_code == 422
    assert client.post(url, json={"signal": "coolant", "affects": ["filler"]}).status_code == 422
    assert client.post(url, json={**good, "high": 4.0}).status_code == 422
    assert client.post(url, json={**good, "signal": "air_pressure"}).status_code == 409
    assert [c["signal"] for c in client.get(url).json()] == ["air_pressure"]


def test_what_cannot_be_explained(client, line):
    url = f"/lines/{line}/explanation"
    assert client.get(url, params=PERIOD).status_code == 409  # no signals yet
    long = {"start": at(-30 * HOUR), "end": at(0)}
    assert client.get(url, params=long).status_code == 422
    assert client.get("/lines/999/explanation", params=PERIOD).status_code == 404
    other = client.post("/lines", json={"name": "line-2"}).json()["id"]
    client.post(f"/lines/{other}/machines", json={"name": "saw", "ideal_cycle_time_s": 3})
    assert client.get(f"/lines/{other}/explanation", params=PERIOD).status_code == 409


def test_the_key_is_required_for_data_but_not_for_the_empty_page(client, line):
    client.headers.pop("X-API-Key")
    for path in ("explanation", "explanation/certificate", "samples.csv", "conditions"):
        assert client.get(f"/lines/{line}/{path}", params=PERIOD).status_code == 401
    page = client.get("/explain")
    assert page.status_code == 200
    assert "default-src 'none'" in page.headers["Content-Security-Policy"]
    assert "http://" not in page.text.replace("http://www.w3.org/2000/svg", "")
