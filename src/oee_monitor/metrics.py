"""Request metrics in the Prometheus text format."""

from fastapi import APIRouter, Request, Response
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    ProcessCollector,
    generate_latest,
)

from oee_monitor import __version__

registry = CollectorRegistry()
ProcessCollector(registry=registry)
Gauge("oee_monitor_build_info", "Running version", ["version"], registry=registry).labels(
    __version__
).set(1)
requests_total = Counter(
    "http_requests_total", "Requests answered", ["method", "route", "status"], registry=registry
)
request_seconds = Histogram(
    "http_request_duration_seconds",
    "Time until the response starts",
    ["method", "route"],
    registry=registry,
)

METHODS = {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"}
router = APIRouter(tags=["metrics"])


def observe(request: Request, status: int, seconds: float) -> None:
    """Count one request. Clients choose the path and the method, so neither is used as it is:
    each new value would add a time series that is never removed."""
    route = getattr(request.scope.get("route"), "path", "unmatched")
    method = request.method if request.method in METHODS else "other"
    requests_total.labels(method, route, str(status)).inc()
    request_seconds.labels(method, route).observe(seconds)


@router.get("/metrics", response_class=Response)
def metrics() -> Response:
    return Response(generate_latest(registry), media_type=CONTENT_TYPE_LATEST)
