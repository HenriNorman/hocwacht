"""Webhook source repository."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from hocwacht.models.source import Source
from hocwacht.utils.time import utcnow


async def get_for_org(
    session: AsyncSession, org_id: UUID, source_id: UUID
) -> Source | None:
    """Load an active source only when it belongs to ``org_id``."""
    return await session.scalar(
        select(Source).where(
            Source.id == source_id,
            Source.org_id == org_id,
            Source.deleted_at.is_(None),
        )
    )


async def get_active(session: AsyncSession, source_id: UUID) -> Source | None:
    """Load an active source by ID.

    The source row is what determines the organization during webhook
    ingestion; the caller must never accept an ``org_id`` from the request.
    """
    return await session.scalar(
        select(Source).where(
            Source.id == source_id,
            Source.deleted_at.is_(None),
        )
    )


async def list_for_org(session: AsyncSession, org_id: UUID) -> list[Source]:
    result = await session.scalars(
        select(Source)
        .where(Source.org_id == org_id, Source.deleted_at.is_(None))
        .order_by(Source.created_at.desc())
    )
    return list(result)


async def slugs_for_org(session: AsyncSession, org_id: UUID) -> set[str]:
    """Return every slug ever used in the org, including soft-deleted rows."""
    result = await session.scalars(select(Source.slug).where(Source.org_id == org_id))
    return set(result)


def add(session: AsyncSession, source: Source) -> Source:
    session.add(source)
    return source


async def update_with_version(
    session: AsyncSession,
    *,
    org_id: UUID,
    source_id: UUID,
    expected_version: int,
    values: dict[str, object],
) -> bool:
    """Apply a version-guarded update; return whether one row changed."""
    result = await session.execute(
        update(Source)
        .where(
            Source.id == source_id,
            Source.org_id == org_id,
            Source.deleted_at.is_(None),
            Source.version == expected_version,
        )
        .values(
            **values,
            version=Source.version + 1,
            updated_at=utcnow(),
        )
    )
    return result.rowcount == 1  # type: ignore[attr-defined]
