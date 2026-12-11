"""Application factory and lifespan management."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import structlog
from botocore.client import BaseClient
from fastapi import FastAPI, HTTPException
from fastapi.openapi.utils import get_openapi
from fastapi.responses import Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine

from hocwacht import __version__
from hocwacht.api.v1.endpoints import health
from hocwacht.api.v1.router import router as api_v1_router
from hocwacht.core.backpressure import OverloadGuard
from hocwacht.core.config import Settings, get_settings
from hocwacht.core.exceptions import register_exception_handlers
from hocwacht.core.logging import configure_logging
from hocwacht.core.request_context import RequestContextMiddleware
from hocwacht.db.session import build_engine, build_session_factory
from hocwacht.schemas.errors import ErrorEnvelope, ValidationErrorEnvelope
from hocwacht.services.storage.backend import StorageBackend
from hocwacht.services.storage.factory import build_storage_backend
from hocwacht.services.storage.s3 import build_s3_client

logger = structlog.get_logger(__name__)


def _build_s3_client(settings: Settings) -> BaseClient:
    """Create a boto3 client with short timeouts suitable for readiness."""
    return build_s3_client(
        settings,
        timeout_seconds=settings.readiness_timeout_seconds,
        max_attempts=0,
    )


async def _close_quietly(name: str, closer: Any) -> None:
    """Close a resource during shutdown without hiding other cleanup steps."""
    try:
        result = closer()
        if hasattr(result, "__await__"):
            await result
    except Exception as exc:  # noqa: BLE001 - shutdown must continue for other resources
        logger.warning(
            "resource_close_failed",
            resource=name,
            error_type=type(exc).__name__,
        )


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Create and tear down process-scoped resources."""
    settings: Settings = app.state.settings

    logger.info(
        "application_starting",
        version=__version__,
        environment=settings.environment,
        debug=settings.debug,
    )

    engine: AsyncEngine = build_engine(settings)
    app.state.db_engine = engine
    app.state.db_session_factory = build_session_factory(engine)
    app.state.ingest_guard = OverloadGuard(settings.ingest_max_inflight)

    redis_client = Redis.from_url(
        settings.redis_url,
        encoding="utf-8",
        decode_responses=True,
        socket_connect_timeout=settings.redis_connect_timeout_seconds,
        socket_timeout=settings.redis_socket_timeout_seconds,
        health_check_interval=30,
    )
    app.state.redis = redis_client

    s3_client = _build_s3_client(settings)
    app.state.s3_client = s3_client

    storage_backend: StorageBackend = getattr(
        app.state, "storage_backend_override", None
    ) or build_storage_backend(settings)
    app.state.storage_backend = storage_backend

    logger.info("application_started")

    try:
        yield
    finally:
        logger.info("application_stopping")
        # Close in dependency order.  Each step is isolated so one bad resource
        # cannot prevent the rest of the process from shutting down.
        close_redis = getattr(redis_client, "aclose", None) or getattr(
            redis_client, "close", None
        )
        if close_redis is not None:
            await _close_quietly("redis", close_redis)
        await _close_quietly("postgres", engine.dispose)
        await _close_quietly("storage", storage_backend.close)
        close_s3 = getattr(s3_client, "close", None)
        if close_s3 is not None:
            await _close_quietly("s3", close_s3)
        logger.info("application_stopped")


_HTTP_METHODS = frozenset(
    {"get", "put", "post", "delete", "patch", "head", "options", "trace"}
)


def _install_error_envelopes(app: FastAPI) -> None:
    """Describe the real 422 body in the OpenAPI schema.

    FastAPI documents ``HTTPValidationError`` by default, but this application
    installs a handler that returns its own envelope.  Rewriting the exported
    schema keeps ``/openapi.json`` aligned with what clients actually receive.
    """

    def openapi() -> dict[str, Any]:
        if app.openapi_schema is not None:
            return app.openapi_schema

        schema = get_openapi(
            title=app.title,
            version=app.version,
            description=app.description,
            routes=app.routes,
        )
        components = schema.setdefault("components", {}).setdefault("schemas", {})
        for name, model in (
            ("ErrorEnvelope", ErrorEnvelope),
            ("ValidationErrorEnvelope", ValidationErrorEnvelope),
        ):
            component = model.model_json_schema(
                ref_template="#/components/schemas/{model}"
            )
            # Nested models are emitted under ``$defs``; move them next to the
            # parent so local ``$ref`` values resolve against the document.
            for definition, definition_schema in component.pop("$defs", {}).items():
                components.setdefault(definition, definition_schema)
            components[name] = component

        validation_ref = {
            "application/json": {
                "schema": {"$ref": "#/components/schemas/ValidationErrorEnvelope"}
            }
        }
        for path_item in schema.get("paths", {}).values():
            for method, operation in path_item.items():
                if method.lower() not in _HTTP_METHODS:
                    continue
                response = (operation.get("responses") or {}).get("422")
                if response is not None:
                    response["description"] = "Request validation failed"
                    response["content"] = validation_ref

        app.openapi_schema = schema
        return schema

    app.openapi = openapi  # type: ignore[method-assign]


def create_app(
    settings: Settings | None = None,
    *,
    storage_backend: StorageBackend | None = None,
) -> FastAPI:
    """Build an isolated FastAPI application.

    Tests can pass explicit settings and a storage backend; production calls
    ``create_app()`` and lets the process-wide settings cache load
    ``HOCWACHT_*`` values and builds the configured backend.
    """
    resolved_settings = settings or get_settings()
    configure_logging(resolved_settings)

    app = FastAPI(
        title="Hocwacht",
        description="Webhook relay, replay, and observability platform.",
        version=__version__,
        debug=resolved_settings.debug,
        lifespan=lifespan,
    )
    app.state.settings = resolved_settings
    app.state.storage_backend_override = storage_backend

    app.add_middleware(RequestContextMiddleware)
    register_exception_handlers(app)

    @app.get("/metrics", include_in_schema=False)
    async def prometheus_metrics() -> Response:
        """Expose Prometheus metrics outside the versioned API."""
        if not resolved_settings.metrics_enabled:
            raise HTTPException(status_code=404, detail="Not Found")
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    app.include_router(health.router)
    app.include_router(api_v1_router, prefix=resolved_settings.api_v1_prefix)
    _install_error_envelopes(app)

    return app


def __getattr__(name: str) -> Any:
    """Lazily provide the conventional ``hocwacht.main:app`` entrypoint."""
    if name == "app":
        application = create_app()
        globals()["app"] = application
        return application
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
