"""Delivery Celery tasks.

``execute_delivery`` performs one HTTP attempt.  ``scan_deliveries`` is the
Beat-driven retry scanner.  Both create their own engine/session because Celery
workers are separate processes from the API.
"""

from __future__ import annotations

import asyncio
from typing import Any
from uuid import UUID

import httpx
import structlog
from redis.asyncio import Redis

from hocwacht.core.config import get_settings
from hocwacht.core.encryption import encryption_service_for_key
from hocwacht.db.session import build_engine, build_session_factory
from hocwacht.services.delivery.delivery_executor import (
    execute_delivery as run_delivery,
)
from hocwacht.services.delivery.delivery_scheduler import enqueue_due_deliveries
from hocwacht.services.delivery.outbox_dispatcher import dispatch_backlog
from hocwacht.services.storage.factory import build_storage_backend
from hocwacht.services.stream import RedisStreamPublisher
from hocwacht.workers.celery_app import celery

logger = structlog.get_logger(__name__)


@celery.task(name="hocwacht.dispatch_outbox")
def dispatch_outbox() -> dict[str, int]:
    """Drain a batch of pending outbox rows and enqueue delivery tasks."""
    return asyncio.run(_dispatch_outbox())


@celery.task(name="hocwacht.scan_deliveries")
def scan_deliveries() -> dict[str, int]:
    """Enqueue deliveries whose retry time is due."""
    return asyncio.run(_scan_deliveries())


@celery.task(name="hocwacht.execute_delivery")
def execute_delivery(delivery_id: str) -> dict[str, str]:
    """Deliver one event and record the attempt.

    The periodic retry scanner and the outbox dispatcher may enqueue the same
    delivery more than once.  The executor's row lock and state guard make the
    duplicate a no-op.
    """
    return asyncio.run(_execute_delivery(delivery_id))


async def _dispatch_outbox() -> dict[str, int]:
    settings = get_settings()
    engine = build_engine(settings)
    redis_client = _stream_redis(settings)
    try:
        session_factory = build_session_factory(engine)
        publisher = RedisStreamPublisher(redis_client)
        async with session_factory() as session:
            # Drain the outbox instead of enqueueing a single page per Beat
            # tick.  A fixed page on a slow cadence caps throughput regardless
            # of worker count; looping until the backlog is empty lets workers
            # actually scale.
            total, batches = await dispatch_backlog(
                session,
                limit=settings.outbox_batch_size,
                max_batches=settings.outbox_max_batches_per_run,
                publisher=publisher,
            )
        return {"dispatched": total, "batches": batches}
    finally:
        await redis_client.aclose()
        await engine.dispose()


async def _scan_deliveries() -> dict[str, int]:
    settings = get_settings()
    engine = build_engine(settings)
    redis_client = _stream_redis(settings)
    try:
        session_factory = build_session_factory(engine)
        async with session_factory() as session:
            enqueued = await enqueue_due_deliveries(
                session,
                settings=settings,
                publisher=RedisStreamPublisher(redis_client),
            )
            return {"enqueued": enqueued}
    finally:
        await redis_client.aclose()
        await engine.dispose()


async def _execute_delivery(delivery_id: str) -> dict[str, str]:
    try:
        parsed = UUID(delivery_id)
    except (AttributeError, TypeError, ValueError):
        # No delivery row exists to dead-letter; ack the poison task so it does
        # not loop forever.
        logger.warning("delivery_task_poison", delivery_id=delivery_id)
        return {"status": "poison"}

    settings = get_settings()
    encryption = encryption_service_for_key(settings.encryption_key.get_secret_value())
    storage = build_storage_backend(settings)
    engine = build_engine(settings)
    redis_client = _stream_redis(settings)
    try:
        session_factory = build_session_factory(engine)
        async with (
            session_factory() as session,
            httpx.AsyncClient(follow_redirects=False) as client,
        ):
            result = await run_delivery(
                session,
                delivery_id=parsed,
                settings=settings,
                encryption=encryption,
                client=client,
                storage=storage,
                publisher=RedisStreamPublisher(redis_client),
            )
            return {
                "status": result.status,
                "attempt": str(result.attempt_number or ""),
                "outcome": result.outcome or "",
            }
    finally:
        await redis_client.aclose()
        await storage.close()
        await engine.dispose()


def _stream_redis(settings: Any) -> Redis:
    """Build a dedicated Redis client for stream publishing."""
    return Redis.from_url(
        settings.redis_url,
        encoding="utf-8",
        decode_responses=True,
        socket_connect_timeout=settings.redis_connect_timeout_seconds,
        socket_timeout=settings.redis_socket_timeout_seconds,
    )
