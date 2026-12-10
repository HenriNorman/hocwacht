"""Delivery repository."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import case, select
from sqlalchemy.ext.asyncio import AsyncSession

from hocwacht.models.delivery import (
    DELIVERY_MODE_LIVE,
    DELIVERY_MODE_TEST,
    Delivery,
)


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
        .order_by(Delivery.created_at.asc(), Delivery.id.asc())
    )
    return list(result)


async def get_latest_replay_source(
    session: AsyncSession, org_id: UUID, event_id: UUID, destination_id: UUID
) -> Delivery | None:
    """Return the delivery a replay should point at as its origin.

    Prefer the live delivery for the event/destination pair, then an earlier
    replay.  Test deliveries are never used as replay lineage.
    """
    result = await session.scalars(
        select(Delivery)
        .where(
            Delivery.org_id == org_id,
            Delivery.event_id == event_id,
            Delivery.destination_id == destination_id,
            Delivery.delivery_mode != DELIVERY_MODE_TEST,
        )
        .order_by(
            case((Delivery.delivery_mode == DELIVERY_MODE_LIVE, 0), else_=1),
            Delivery.created_at.desc(),
            Delivery.id.desc(),
        )
        .limit(1)
    )
    return result.first()
