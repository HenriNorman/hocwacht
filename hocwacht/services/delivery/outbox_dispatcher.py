"""Outbox dispatcher.

The dispatcher is the only place that enqueues delivery work.  It runs after
the ingestion transaction commits, so a crash between the commit and the
enqueue leaves a pending outbox row that is picked up on the next run.

Enqueue happens *before* the row is marked dispatched.  If the process dies in
between, the row is dispatched again; delivery tasks therefore must be
idempotent.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from hocwacht.repositories import outbox_repo
from hocwacht.services.stream import (
    StreamEventType,
    StreamPublisher,
    publish_stream_event,
)
from hocwacht.utils.time import utcnow

Enqueue = Callable[[UUID], Any]

_MAX_BACKOFF_SECONDS = 60


async def dispatch_pending(
    session: AsyncSession,
    *,
    limit: int = 100,
    enqueue: Enqueue | None = None,
    now: datetime | None = None,
    publisher: StreamPublisher | None = None,
) -> int:
    """Enqueue pending outbox rows and mark them dispatched.

    Returns the number of rows successfully enqueued.  A failed enqueue is
    retried later with bounded exponential backoff.  ``delivery.queued`` stream
    events are published only after the row commit.
    """
    current = now or utcnow()
    rows = await outbox_repo.claim_pending(session, limit=limit, now=current)
    enqueue = enqueue or _default_enqueue

    dispatched = 0
    queued_rows = []
    for row in rows:
        try:
            enqueue(row.aggregate_id)
        except Exception as exc:  # noqa: BLE001 - one task must not block the batch
            row.attempts += 1
            row.last_error = f"{type(exc).__name__}: {exc}"[:2000]
            row.available_at = current + timedelta(
                seconds=min(_MAX_BACKOFF_SECONDS, 2 ** min(row.attempts, 6))
            )
            continue

        row.status = "dispatched"
        row.dispatched_at = current
        row.attempts += 1
        dispatched += 1
        queued_rows.append(row)

    await session.commit()

    for row in queued_rows:
        await publish_stream_event(
            publisher,
            org_id=row.org_id,
            event_type=StreamEventType.DELIVERY_QUEUED,
            data={
                "delivery_id": str(row.aggregate_id),
                "outbox_event_type": row.event_type,
            },
        )
    return dispatched


def _default_enqueue(delivery_id: UUID) -> None:
    from hocwacht.workers.tasks.delivery_tasks import execute_delivery

    execute_delivery.delay(str(delivery_id))


async def dispatch_backlog(
    session: AsyncSession,
    *,
    limit: int = 100,
    max_batches: int = 50,
    enqueue: Enqueue | None = None,
    now: datetime | None = None,
    publisher: StreamPublisher | None = None,
) -> tuple[int, int]:
    """Drain pending outbox rows, paging until the backlog is empty.

    Beat triggers this on a short interval.  Dispatching only one page per tick
    turns the page size and tick cadence into a hard throughput ceiling; looping
    here lets a process enqueue a whole backlog in one run while workers scale
    horizontally.  ``max_batches`` bounds a single run so one dispatcher cannot
    starve other periodic tasks.

    Returns ``(dispatched_total, batches_processed)``.
    """
    total = 0
    batches = 0
    while batches < max_batches:
        dispatched = await dispatch_pending(
            session,
            limit=limit,
            enqueue=enqueue,
            now=now,
            publisher=publisher,
        )
        total += dispatched
        batches += 1
        if dispatched < limit:
            break
    return total, batches
