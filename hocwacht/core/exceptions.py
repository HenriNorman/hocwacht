"""Application exceptions and FastAPI exception handlers."""

from __future__ import annotations

from typing import Any

import structlog
from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from hocwacht.core.request_context import get_request_id

logger = structlog.get_logger(__name__)


class HocwachtError(Exception):
    """Base class for expected, domain-level application errors."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "application_error",
        status_code: int = 400,
        details: Any | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code
        self.details = details
        self.headers = headers or {}


class NotFoundError(HocwachtError):
    def __init__(self, message: str = "Resource not found", **kwargs: Any) -> None:
        super().__init__(message, code="not_found", status_code=404, **kwargs)


class ConflictError(HocwachtError):
    def __init__(self, message: str = "Resource conflict", **kwargs: Any) -> None:
        super().__init__(message, code="conflict", status_code=409, **kwargs)


class AuthenticationError(HocwachtError):
    def __init__(self, message: str = "Authentication required", **kwargs: Any) -> None:
        super().__init__(message, code="unauthenticated", status_code=401, **kwargs)


class PermissionDeniedError(HocwachtError):
    def __init__(self, message: str = "Permission denied", **kwargs: Any) -> None:
        super().__init__(message, code="permission_denied", status_code=403, **kwargs)


class PreconditionRequiredError(HocwachtError):
    def __init__(
        self, message: str = "If-Match header is required", **kwargs: Any
    ) -> None:
        super().__init__(
            message, code="precondition_required", status_code=428, **kwargs
        )


class PreconditionFailedError(HocwachtError):
    def __init__(
        self, message: str = "Resource version does not match If-Match", **kwargs: Any
    ) -> None:
        super().__init__(message, code="precondition_failed", status_code=412, **kwargs)


class UnsafeDestinationUrlError(HocwachtError):
    def __init__(
        self, message: str = "Destination URL is not allowed", **kwargs: Any
    ) -> None:
        super().__init__(
            message, code="unsafe_destination_url", status_code=422, **kwargs
        )


class PayloadTooLargeError(HocwachtError):
    def __init__(
        self, message: str = "Request payload is too large", **kwargs: Any
    ) -> None:
        super().__init__(message, code="payload_too_large", status_code=413, **kwargs)


class UnsupportedMediaTypeError(HocwachtError):
    def __init__(
        self, message: str = "Content-Type must be application/json", **kwargs: Any
    ) -> None:
        super().__init__(
            message, code="unsupported_media_type", status_code=415, **kwargs
        )


class InvalidWebhookPayloadError(HocwachtError):
    def __init__(
        self, message: str = "Request body must be valid JSON", **kwargs: Any
    ) -> None:
        super().__init__(message, code="invalid_payload", status_code=400, **kwargs)


class TooManyRequestsError(HocwachtError):
    """The process is at its admission limit and shed this request."""

    def __init__(
        self,
        message: str = "Too many concurrent requests",
        *,
        retry_after_seconds: int = 5,
        **kwargs: Any,
    ) -> None:
        headers = dict(kwargs.pop("headers", {}) or {})
        headers.setdefault("Retry-After", str(max(1, retry_after_seconds)))
        super().__init__(
            message,
            code="too_many_requests",
            status_code=429,
            headers=headers,
            **kwargs,
        )


class StorageUnavailableError(HocwachtError):
    """Object storage could not complete an operation the request depends on."""

    def __init__(
        self,
        message: str = "Object storage is unavailable",
        **kwargs: Any,
    ) -> None:
        super().__init__(message, code="storage_unavailable", status_code=503, **kwargs)


class PayloadUnavailableError(HocwachtError):
    """The stored payload was purged or no longer matches its checksum."""

    def __init__(
        self,
        message: str = "Event payload is no longer available",
        **kwargs: Any,
    ) -> None:
        super().__init__(message, code="payload_unavailable", status_code=410, **kwargs)


class DownloadTokenError(HocwachtError):
    """A payload download token is missing, invalid, or expired."""

    def __init__(
        self,
        message: str = "Download link is invalid or expired",
        *,
        code: str = "invalid_download_token",
        **kwargs: Any,
    ) -> None:
        super().__init__(message, code=code, status_code=403, **kwargs)


class StreamTokenError(HocwachtError):
    """A live-stream token is missing, invalid, or expired."""

    def __init__(
        self,
        message: str = "Stream token is invalid or expired",
        *,
        code: str = "invalid_stream_token",
        **kwargs: Any,
    ) -> None:
        super().__init__(message, code=code, status_code=403, **kwargs)


def _error_payload(request: Request, detail: Any, code: str) -> dict[str, Any]:
    return {
        "detail": detail,
        "code": code,
        "request_id": get_request_id() or getattr(request.state, "request_id", None),
    }


async def hocwacht_error_handler(request: Request, exc: HocwachtError) -> JSONResponse:
    payload = _error_payload(request, exc.message, exc.code)
    if exc.details is not None:
        payload["details"] = exc.details
    return JSONResponse(
        status_code=exc.status_code,
        content=jsonable_encoder(payload),
        headers=exc.headers,
    )


async def http_exception_handler(
    request: Request, exc: StarletteHTTPException
) -> JSONResponse:
    code = "http_error"
    if exc.status_code == 404:
        code = "not_found"
    elif exc.status_code == 401:
        code = "unauthenticated"
    elif exc.status_code == 403:
        code = "permission_denied"
    return JSONResponse(
        status_code=exc.status_code,
        content=jsonable_encoder(_error_payload(request, exc.detail, code)),
        headers=exc.headers,
    )


async def validation_exception_handler(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    errors = [
        {
            "type": error.get("type"),
            "loc": error.get("loc"),
            "msg": error.get("msg"),
        }
        for error in exc.errors()
    ]
    return JSONResponse(
        status_code=422,
        content=jsonable_encoder(
            _error_payload(request, "Request validation failed", "validation_error")
            | {"errors": errors}
        ),
    )


def register_exception_handlers(app: FastAPI) -> None:
    # Starlette's handler protocol is wider than our concrete exception types;
    # FastAPI dispatches by the registered class, so these are safe.
    app.add_exception_handler(HocwachtError, hocwacht_error_handler)  # type: ignore[arg-type]
    app.add_exception_handler(
        StarletteHTTPException,
        http_exception_handler,  # type: ignore[arg-type]
    )
    app.add_exception_handler(
        RequestValidationError,
        validation_exception_handler,  # type: ignore[arg-type]
    )
