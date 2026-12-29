"""Upper limit for request bodies.

A body is read into memory before a route checks who is calling. Without a limit here, anyone
who can reach the port could use up the memory.
"""

import hmac

from starlette.datastructures import Headers
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from oee_monitor.config import get_settings

SMALL_BODY = 1024 * 1024
_TOO_LARGE = "request body too large"


def _limit(headers: Headers) -> int:
    key = headers.get("x-api-key", "")
    # latin-1 is how the header was decoded. compare_digest refuses other text than ASCII.
    if hmac.compare_digest(key.encode("latin-1"), get_settings().api_key.encode()):
        return 8 * 1024 * 1024  # more than the largest batch of samples
    return SMALL_BODY


class BodyLimitMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        limit = _limit(headers)
        declared = headers.get("content-length", "")
        if declared.isdecimal() and int(declared) > limit:
            await JSONResponse({"detail": _TOO_LARGE}, status_code=413)(scope, receive, send)
            return

        received = 0

        async def limited() -> Message:
            nonlocal received
            message = await receive()
            received += len(message.get("body", b""))
            if received > limit:  # sent in chunks, without a length
                raise HTTPException(413, _TOO_LARGE)
            return message

        await self.app(scope, limited, send)
