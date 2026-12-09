"""Delivery repository."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from hocwacht.models.delivery import Delivery


def add(session: AsyncSession, delivery: Delivery) -> Delivery:
    session.add(delivery)
    return delivery


async def get_for_org(
    session: AsyncSession, org_id: UUID, delivery_id: UUID
) -> Delivery | None:
    return await session.scalar(
        select(Delivery).where(
            Delivery.id == delivery_id,
            Delivery.org_id == org_id,
        )
    )


async def list_for_org(
    session: AsyncSession, org_id: UUID, *, limit: int = 100
) -> list[Delivery]:
    result = await session.scalars(
        select(Delivery)
        .where(Delivery.org_id == org_id)
        .order_by(Delivery.created_at.desc())
        .limit(limit)
    )
    return list(result)


async def list_for_event(
    session: AsyncSession, org_id: UUID, event_id: UUID
) -> list[Delivery]:
    result = await session.scalars(
        select(Delivery)
        .where(
            Delivery.org_id == org_id,
            Delivery.event_id == event_id,
        )
        .order_by(Delivery.created_at.asc())
    )
    return list(result)
