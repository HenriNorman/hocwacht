"""Per-request context and request-id middleware."""

from __future__ import annotations

import re
import time
from contextvars import ContextVar, Token
from uuid import uuid4

import structlog
from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

REQUEST_ID_HEADER = "X-Request-ID"
_REQUEST_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")

_request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)

logger = structlog.get_logger(__name__)


def get_request_id() -> str | None:
    """Return the request id bound to the current context, if any."""
    return _request_id_var.get()


def _request_id_from_headers(headers: Headers) -> str:
    candidate = headers.get(REQUEST_ID_HEADER)
    if candidate and _REQUEST_ID_PATTERN.fullmatch(candidate):
        return candidate
    return uuid4().hex


class RequestContextMiddleware:
    """Bind request metadata to contextvars and guarantee a response header.

    Implemented as raw ASGI middleware so the response header is also present
    for streaming responses and for unexpected exceptions.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = _request_id_from_headers(Headers(scope=scope))
        scope.setdefault("state", {})["request_id"] = request_id

        token: Token[str | None] = _request_id_var.set(request_id)
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(request_id=request_id)

        method = scope.get("method", "")
        path = scope.get("path", "")
        started_at = time.perf_counter()
        response_started = False
        response_status = 500

        async def send_with_request_id(message: Message) -> None:
            nonlocal response_started, response_status
            if message["type"] == "http.response.start":
                response_started = True
                response_status = int(message["status"])
                headers = MutableHeaders(scope=message)
                headers[REQUEST_ID_HEADER] = request_id
            await send(message)

        try:
            await self.app(scope, receive, send_with_request_id)
        except Exception:
            logger.exception("unhandled_request_exception", method=method, path=path)
            if not response_started:
                response_status = 500
                response = JSONResponse(
                    status_code=500,
                    content={
                        "detail": "Internal Server Error",
                        "request_id": request_id,
                    },
                )
                await response(scope, receive, send_with_request_id)
            else:
                # The response has already begun; the connection must be
                # aborted by the server rather than replaced.
                raise
        finally:
            duration_ms = round((time.perf_counter() - started_at) * 1000, 2)
            logger.info(
                "http_request_completed",
                method=method,
                path=path,
                status_code=response_status,
                duration_ms=duration_ms,
            )
            _request_id_var.reset(token)
            structlog.contextvars.clear_contextvars()


def request_id_from_scope(scope: Scope) -> str | None:
    """Read the request id from a raw ASGI scope."""
    state = scope.get("state") or {}
    request_id = state.get("request_id")
    return request_id if isinstance(request_id, str) else None
