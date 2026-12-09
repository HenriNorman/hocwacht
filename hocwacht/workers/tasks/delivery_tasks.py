"""Delivery Celery tasks.

Feature 5 only schedules work through the outbox; the actual HTTP delivery is
implemented in a later feature.  The task is already idempotent: re-running it
for a delivery that has been queued or finished is a no-op.
"""

from __future__ import annotations

import asyncio
from uuid import UUID

from hocwacht.core.config import get_settings
from hocwacht.db.session import build_engine, build_session_factory
from hocwacht.models.delivery import (
    DELIVERY_STATUS_DEAD_LETTERED,
    DELIVERY_STATUS_DELIVERED,
    DELIVERY_STATUS_QUEUED,
    Delivery,
)
from hocwacht.services.delivery.outbox_dispatcher import dispatch_pending
from hocwacht.workers.celery_app import celery


@celery.task(name="hocwacht.dispatch_outbox")
def dispatch_outbox() -> dict[str, int]:
    """Drain a batch of pending outbox rows and enqueue delivery tasks."""
    return asyncio.run(_dispatch_outbox())


@celery.task(name="hocwacht.execute_delivery")
def execute_delivery(delivery_id: str) -> dict[str, str]:
    """Claim a delivery for execution.

    Idempotent by design: a duplicate enqueue (for example after a dispatcher
    crash) cannot restart an already queued or completed delivery.
    """
    return asyncio.run(_claim_delivery(UUID(delivery_id)))


async def _dispatch_outbox() -> dict[str, int]:
    settings = get_settings()
    engine = build_engine(settings)
    try:
        session_factory = build_session_factory(engine)
        async with session_factory() as session:
            dispatched = await dispatch_pending(
                session, limit=settings.outbox_batch_size
            )
            return {"dispatched": dispatched}
    finally:
        await engine.dispose()


async def _claim_delivery(delivery_id: UUID) -> dict[str, str]:
    settings = get_settings()
    engine = build_engine(settings)
    try:
        session_factory = build_session_factory(engine)
        async with session_factory() as session:
            delivery = await session.get(Delivery, delivery_id)
            if delivery is None:
                return {"status": "missing"}
            if delivery.status in {
                DELIVERY_STATUS_DELIVERED,
                DELIVERY_STATUS_DEAD_LETTERED,
            }:
                return {"status": delivery.status}
            if delivery.status == DELIVERY_STATUS_QUEUED:
                return {"status": DELIVERY_STATUS_QUEUED}

            delivery.status = DELIVERY_STATUS_QUEUED
            await session.commit()
            return {"status": DELIVERY_STATUS_QUEUED}
    finally:
        await engine.dispose()
