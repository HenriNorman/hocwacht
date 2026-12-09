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
from hocwacht.utils.time import utcnow

Enqueue = Callable[[UUID], Any]

_MAX_BACKOFF_SECONDS = 60


async def dispatch_pending(
    session: AsyncSession,
    *,
    limit: int = 100,
    enqueue: Enqueue | None = None,
    now: datetime | None = None,
) -> int:
    """Enqueue pending outbox rows and mark them dispatched.

    Returns the number of rows successfully enqueued.  A failed enqueue is
    retried later with bounded exponential backoff.
    """
    current = now or utcnow()
    rows = await outbox_repo.claim_pending(session, limit=limit, now=current)
    enqueue = enqueue or _default_enqueue

    dispatched = 0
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

    await session.commit()
    return dispatched


def _default_enqueue(delivery_id: UUID) -> None:
    from hocwacht.workers.tasks.delivery_tasks import execute_delivery

    execute_delivery.delay(str(delivery_id))
