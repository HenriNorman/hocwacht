"""Delivery attempt repository."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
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
