import pytest
from fastapi.testclient import TestClient

from oee_monitor.main import create_app


def _value(client, line_start: str) -> float:
    for line in client.get("/metrics").text.splitlines():
        if line.startswith(line_start):
            return float(line.rsplit(" ", 1)[1])
    return 0.0


def test_metrics_need_the_api_key(client):
    assert client.get("/metrics", headers={"X-API-Key": "wrong"}).status_code == 401


def test_requests_are_counted_by_route(client):
    series = 'http_requests_total{method="GET",route="/health/live",status="200"}'
    before = _value(client, series)
    client.get("/health/live")
    assert _value(client, series) == before + 1


def test_unknown_paths_and_methods_share_one_series(client):
    client.get("/no/such/path-1")
    client.request("BREW", "/no/such/path-2")
    text = client.get("/metrics").text
    assert "path-1" not in text and "path-2" not in text and "BREW" not in text
    assert 'route="unmatched"' in text


def test_a_crash_is_logged_and_counted():
    app = create_app()

    @app.get("/crash")
    def crash():
        raise RuntimeError("boom")

    with TestClient(app, raise_server_exceptions=False) as c:
        c.headers.update({"X-API-Key": "test-key-123456"})
        series = 'http_requests_total{method="GET",route="/crash",status="500"}'
        before = _value(c, series)
        assert c.get("/crash").status_code == 500
        assert _value(c, series) == before + 1


@pytest.mark.parametrize("sent, kept", [("job-42.a_b", True), ("x" * 65, False), ("a b", False)])
def test_request_id_is_kept_only_if_short_and_plain(client, sent, kept):
    answer = client.get("/health/live", headers={"X-Request-ID": sent}).headers["X-Request-ID"]
    assert (answer == sent) is kept
