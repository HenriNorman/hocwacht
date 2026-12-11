"""Delivery destination repository."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from hocwacht.models.destination import Destination
from hocwacht.utils.time import utcnow


async def get_for_org(
    session: AsyncSession, org_id: UUID, destination_id: UUID
) -> Destination | None:
    """Load an active destination only when it belongs to ``org_id``."""
    return await session.scalar(
        select(Destination).where(
            Destination.id == destination_id,
            Destination.org_id == org_id,
            Destination.deleted_at.is_(None),
        )
    )


async def list_for_org(session: AsyncSession, org_id: UUID) -> list[Destination]:
    result = await session.scalars(
        select(Destination)
        .where(
            Destination.org_id == org_id,
            Destination.deleted_at.is_(None),
        )
        .order_by(Destination.created_at.desc())
    )
    return list(result)


async def list_by_ids_for_org(
    session: AsyncSession, org_id: UUID, destination_ids: list[UUID]
) -> list[Destination]:
    """Load destinations by ID, including soft-deleted ones.

    Event history still refers to a destination after it is disabled, so the
    read model keeps its name available while replay and test requests continue
    to require an active destination.
    """
    if not destination_ids:
        return []
    result = await session.scalars(
        select(Destination).where(
            Destination.org_id == org_id,
            Destination.id.in_(destination_ids),
        )
    )
    return list(result)


def add(session: AsyncSession, destination: Destination) -> Destination:
    session.add(destination)
    return destination


async def update_with_version(
    session: AsyncSession,
    *,
    org_id: UUID,
    destination_id: UUID,
    expected_version: int,
    values: dict[str, object],
) -> bool:
    """Apply a version-guarded update; return whether one row changed."""
    result = await session.execute(
        update(Destination)
        .where(
            Destination.id == destination_id,
            Destination.org_id == org_id,
            Destination.deleted_at.is_(None),
            Destination.version == expected_version,
        )
        .values(
            **values,
            version=Destination.version + 1,
            updated_at=utcnow(),
        )
    )
    return result.rowcount == 1  # type: ignore[attr-defined]
