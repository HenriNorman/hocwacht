"""Transactional outbox repository."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from hocwacht.models.outbox_event import OutboxEvent


def add(session: AsyncSession, event: OutboxEvent) -> OutboxEvent:
    session.add(event)
    return event


async def claim_pending(
    session: AsyncSession,
    *,
    limit: int,
    now: datetime,
) -> list[OutboxEvent]:
    """Lock and return pending rows ready to dispatch.

    ``SKIP LOCKED`` lets several dispatcher processes run concurrently without
    blocking each other or double-claiming a row.
    """
    result = await session.scalars(
        select(OutboxEvent)
        .where(
            OutboxEvent.status == "pending",
            OutboxEvent.available_at <= now,
        )
        .order_by(OutboxEvent.created_at.asc())
        .limit(limit)
        .with_for_update(skip_locked=True)
    )
    return list(result)


async def list_for_org(
    session: AsyncSession, org_id: UUID, *, limit: int = 100
) -> list[OutboxEvent]:
    result = await session.scalars(
        select(OutboxEvent)
        .where(OutboxEvent.org_id == org_id)
        .order_by(OutboxEvent.created_at.desc())
        .limit(limit)
    )
    return list(result)
