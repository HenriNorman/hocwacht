"""Delivery attempt repository."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from hocwacht.models.delivery_attempt import DeliveryAttempt


def add(session: AsyncSession, attempt: DeliveryAttempt) -> DeliveryAttempt:
    session.add(attempt)
    return attempt


async def list_for_delivery(
    session: AsyncSession, org_id: UUID, delivery_id: UUID
) -> list[DeliveryAttempt]:
    result = await session.scalars(
        select(DeliveryAttempt)
        .where(
            DeliveryAttempt.org_id == org_id,
            DeliveryAttempt.delivery_id == delivery_id,
        )
        .order_by(DeliveryAttempt.attempt_number.asc())
    )
    return list(result)


async def count_by_delivery(
    session: AsyncSession, org_id: UUID, delivery_ids: list[UUID]
) -> dict[UUID, int]:
    """Return the number of stored attempts for each delivery."""
    if not delivery_ids:
        return {}
    result = await session.execute(
        select(DeliveryAttempt.delivery_id, func.count(DeliveryAttempt.id))
        .where(
            DeliveryAttempt.org_id == org_id,
            DeliveryAttempt.delivery_id.in_(delivery_ids),
        )
        .group_by(DeliveryAttempt.delivery_id)
    )
    return {delivery_id: int(count) for delivery_id, count in result.all()}
