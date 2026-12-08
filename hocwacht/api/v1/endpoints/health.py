"""Liveness and readiness endpoints."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from typing import Any

import structlog
from botocore.client import BaseClient
from fastapi import APIRouter, Request, Response
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

logger = structlog.get_logger(__name__)

router = APIRouter(tags=["health"])


async def _postgres_check(engine: AsyncEngine) -> None:
    async with engine.connect() as connection:
        await connection.execute(text("SELECT 1"))


async def _redis_check(client: Redis) -> None:
    await client.ping()


async def _s3_check(client: BaseClient, bucket: str) -> None:
    await asyncio.to_thread(client.head_bucket, Bucket=bucket)


async def _run_check(
    name: str,
    check: Callable[[], Awaitable[None]],
    timeout: float,
) -> dict[str, Any]:
    started_at = time.perf_counter()
    try:
        await asyncio.wait_for(check(), timeout=timeout)
    except Exception as exc:  # noqa: BLE001 - any dependency failure means not ready
        logger.warning(
            "readiness_check_failed",
            dependency=name,
            error_type=type(exc).__name__,
        )
        return {
            "status": "error",
            "error_type": type(exc).__name__,
            "latency_ms": round((time.perf_counter() - started_at) * 1000, 2),
        }

    return {
        "status": "ok",
        "latency_ms": round((time.perf_counter() - started_at) * 1000, 2),
    }


@router.get("/health", summary="Liveness probe")
async def liveness(request: Request) -> dict[str, str]:
    """Return 200 whenever the process is able to serve requests.

    This endpoint intentionally does not touch Postgres, Redis or S3: a
    dependency outage should remove an instance from the readiness pool, not
    cause the orchestrator to kill an otherwise healthy process.
    """
    settings = request.app.state.settings
    return {
        "status": "ok",
        "service": settings.service_name,
        "environment": settings.environment,
    }


@router.get("/health/ready", summary="Readiness probe")
async def readiness(request: Request, response: Response) -> dict[str, Any]:
    """Verify all external dependencies needed to serve business traffic."""
    settings = request.app.state.settings
    timeout = settings.readiness_timeout_seconds

    engine = getattr(request.app.state, "db_engine", None)
    redis_client = getattr(request.app.state, "redis", None)
    s3_client = getattr(request.app.state, "s3_client", None)

    async def missing_dependency(name: str) -> None:
        raise RuntimeError(f"{name} client was not initialised")

    checks = await asyncio.gather(
        _run_check(
            "postgres",
            (lambda: _postgres_check(engine))
            if engine is not None
            else (lambda: missing_dependency("postgres")),
            timeout,
        ),
        _run_check(
            "redis",
            (lambda: _redis_check(redis_client))
            if redis_client is not None
            else (lambda: missing_dependency("redis")),
            timeout,
        ),
        _run_check(
            "s3",
            (lambda: _s3_check(s3_client, settings.s3_bucket_payloads))
            if s3_client is not None
            else (lambda: missing_dependency("s3")),
            timeout,
        ),
    )

    ready = all(check["status"] == "ok" for check in checks)
    if not ready:
        response.status_code = 503

    return {
        "status": "ready" if ready else "not_ready",
        "service": settings.service_name,
        "environment": settings.environment,
        "checks": {
            "postgres": checks[0],
            "redis": checks[1],
            "s3": checks[2],
        },
    }
