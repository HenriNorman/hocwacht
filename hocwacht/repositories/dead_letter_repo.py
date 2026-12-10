"""Dead-letter repository."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from hocwacht.models.dead_letter_entry import DeadLetterEntry


def add(session: AsyncSession, entry: DeadLetterEntry) -> DeadLetterEntry:
    session.add(entry)
    return entry


async def get_for_org(
    session: AsyncSession, org_id: UUID, entry_id: UUID
) -> DeadLetterEntry | None:
    return await session.scalar(
        select(DeadLetterEntry).where(
            DeadLetterEntry.id == entry_id,
            DeadLetterEntry.org_id == org_id,
        )
    )


async def get_for_delivery(
    session: AsyncSession, delivery_id: UUID
) -> DeadLetterEntry | None:
    return await session.scalar(
        select(DeadLetterEntry).where(DeadLetterEntry.delivery_id == delivery_id)
    )


async def list_for_deliveries(
    session: AsyncSession, org_id: UUID, delivery_ids: list[UUID]
) -> list[DeadLetterEntry]:
    if not delivery_ids:
        return []
    result = await session.scalars(
        select(DeadLetterEntry).where(
            DeadLetterEntry.org_id == org_id,
            DeadLetterEntry.delivery_id.in_(delivery_ids),
        )
    )
    return list(result)


async def list_for_org(
    session: AsyncSession, org_id: UUID, *, limit: int = 100
) -> list[DeadLetterEntry]:
    result = await session.scalars(
        select(DeadLetterEntry)
        .where(DeadLetterEntry.org_id == org_id)
        .order_by(DeadLetterEntry.created_at.desc())
        .limit(limit)
    )
    return list(result)


async def delete(session: AsyncSession, entry: DeadLetterEntry) -> None:
    await session.delete(entry)
