"""Webhook event repository."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from hocwacht.models.event import Event


def add(session: AsyncSession, event: Event) -> Event:
    session.add(event)
    return event


async def get_by_idempotency_key(
    session: AsyncSession, org_id: UUID, source_id: UUID, idempotency_key: str
) -> Event | None:
    """Look up an event by its tenant-scoped deduplication key."""
    return await session.scalar(
        select(Event).where(
            Event.org_id == org_id,
            Event.source_id == source_id,
            Event.idempotency_key == idempotency_key,
        )
    )


async def get_for_org(
    session: AsyncSession, org_id: UUID, event_id: UUID
) -> Event | None:
    """Load an event only when it belongs to ``org_id``."""
    return await session.scalar(
        select(Event).where(Event.id == event_id, Event.org_id == org_id)
    )
