"""Retry scanner.

Celery Beat calls :func:`enqueue_due_deliveries` on a short interval.  It
claims due deliveries with ``FOR UPDATE SKIP LOCKED`` so concurrent scanners
cannot enqueue the same row, then hands each one to the broker.

The scanner also reclaims ``delivering`` rows whose worker lease expired, which
is how a worker killed mid-delivery recovers.  Enqueue happens before the
transaction commits; if the process dies in between, the row is simply
enqueued again and the delivery task's claim guard makes the duplicate safe.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from hocwacht.core.config import Settings
from hocwacht.core.metrics import set_retry_queue_depth
from hocwacht.models.delivery import (
    DELIVERY_STATUS_DELIVERING,
    DELIVERY_STATUS_PENDING,
    DELIVERY_STATUS_QUEUED,
    Delivery,
)
from hocwacht.services.stream import (
    StreamEventType,
    StreamPublisher,
    publish_stream_event,
)
from hocwacht.utils.time import utcnow

logger = structlog.get_logger(__name__)

Enqueue = Callable[[UUID], Any]


async def claim_due_deliveries(
    session: AsyncSession,
    *,
    limit: int,
    now: datetime,
    lock_timeout_seconds: int,
) -> list[Delivery]:
    """Lock and return deliveries that are due for a retry.

    ``next_attempt_at`` is intentionally required to be non-null.  Initial
    deliveries have no retry time and are enqueued by the outbox dispatcher,
    not by the scanner.
    """
    stale_before = now - timedelta(seconds=lock_timeout_seconds)
    result = await session.scalars(
        select(Delivery)
        .where(
            or_(
                and_(
                    Delivery.status.in_(
                        [DELIVERY_STATUS_PENDING, DELIVERY_STATUS_QUEUED]
                    ),
                    Delivery.next_attempt_at.is_not(None),
                    Delivery.next_attempt_at <= now,
                ),
                and_(
                    Delivery.status == DELIVERY_STATUS_DELIVERING,
                    Delivery.locked_at.is_not(None),
                    Delivery.locked_at <= stale_before,
                ),
            )
        )
        .order_by(Delivery.next_attempt_at.asc().nulls_last())
        .limit(limit)
        .with_for_update(skip_locked=True)
    )
    return list(result)


async def enqueue_due_deliveries(
    session: AsyncSession,
    *,
    settings: Settings,
    enqueue: Enqueue | None = None,
    now: datetime | None = None,
    limit: int | None = None,
    publisher: StreamPublisher | None = None,
) -> int:
    """Enqueue due deliveries and return how many were handed to the broker."""
    current = now or utcnow()
    rows = await claim_due_deliveries(
        session,
        limit=limit or settings.delivery_scan_batch_size,
        now=current,
        lock_timeout_seconds=settings.delivery_lock_timeout_seconds,
    )
    set_retry_queue_depth(len(rows))
    if not rows:
        await session.rollback()
        return 0

    enqueue = enqueue or _default_enqueue
    enqueued_rows: list[Delivery] = []
    for row in rows:
        try:
            enqueue(row.id)
        except Exception as exc:  # noqa: BLE001 - one row must not block the batch
            row.last_error = f"enqueue failed: {type(exc).__name__}: {exc}"[:2_000]
            logger.warning(
                "delivery_enqueue_failed",
                delivery_id=str(row.id),
                error_type=type(exc).__name__,
            )
            continue

        row.status = DELIVERY_STATUS_QUEUED
        row.locked_at = None
        row.next_attempt_at = current + timedelta(
            seconds=settings.delivery_queue_lease_seconds
        )
        enqueued_rows.append(row)

    await session.commit()

    for row in enqueued_rows:
        await publish_stream_event(
            publisher,
            org_id=row.org_id,
            event_type=StreamEventType.DELIVERY_QUEUED,
            data={
                "delivery_id": str(row.id),
                "event_id": str(row.event_id),
                "destination_id": str(row.destination_id),
                "delivery_mode": row.delivery_mode,
                "status": row.status,
                "attempts": row.attempts,
            },
        )
    return len(enqueued_rows)


def _default_enqueue(delivery_id: UUID) -> None:
    from hocwacht.workers.tasks.delivery_tasks import execute_delivery

    execute_delivery.delay(str(delivery_id))


__all__ = ["claim_due_deliveries", "enqueue_due_deliveries"]
