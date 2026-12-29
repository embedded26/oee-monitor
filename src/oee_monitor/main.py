"""FastAPI application factory."""

import logging
import time
import uuid

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse

from oee_monitor import __version__
from oee_monitor.api.deps import require_api_key
from oee_monitor.api.routes import (
    events,
    explain,
    findings,
    health,
    lines,
    oee,
    products,
    reliability,
    shifts,
)
from oee_monitor.config import get_settings
from oee_monitor.logging_config import configure_logging, log_extra

log = logging.getLogger("oee_monitor.api")


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level)
    app = FastAPI(
        title="OEE Monitor",
        version=__version__,
        description="Overall Equipment Effectiveness monitoring for manufacturing lines.",
    )

    @app.middleware("http")
    async def request_log(request: Request, call_next):
        request_id = request.headers.get("X-Request-ID", uuid.uuid4().hex)
        start = time.perf_counter()
        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        log.info(
            "request",
            extra=log_extra(
                method=request.method,
                path=request.url.path,
                status=response.status_code,
                ms=round((time.perf_counter() - start) * 1000, 2),
                request_id=request_id,
            ),
        )
        return response

    @app.exception_handler(Exception)
    async def unhandled(request: Request, exc: Exception):
        log.exception("unhandled error", extra=log_extra(path=request.url.path))
        return JSONResponse({"detail": "internal server error"}, status_code=500)

    app.include_router(health.router)
    app.include_router(explain.page_router)
    secured = [Depends(require_api_key)]
    app.include_router(lines.router, dependencies=secured)
    app.include_router(products.router, dependencies=secured)
    app.include_router(shifts.router, dependencies=secured)
    app.include_router(events.router, dependencies=secured)
    app.include_router(explain.router, dependencies=secured)
    app.include_router(oee.router, dependencies=secured)
    app.include_router(reliability.router, dependencies=secured)
    app.include_router(findings.router, dependencies=secured)
    return app


app = create_app()
