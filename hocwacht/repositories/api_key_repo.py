"""API key repository."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from hocwacht.models.api_key import ApiKey


async def get_by_prefix(session: AsyncSession, prefix: str) -> ApiKey | None:
    """Look up a key by its public prefix (the authentication fast path)."""
    return await session.scalar(select(ApiKey).where(ApiKey.prefix == prefix))


async def get_for_org(
    session: AsyncSession, org_id: UUID, key_id: UUID
) -> ApiKey | None:
    """Load a key only when it belongs to ``org_id`` (tenant scoping)."""
    return await session.scalar(
        select(ApiKey).where(ApiKey.id == key_id, ApiKey.org_id == org_id)
    )


async def list_for_org(session: AsyncSession, org_id: UUID) -> list[ApiKey]:
    result = await session.scalars(
        select(ApiKey).where(ApiKey.org_id == org_id).order_by(ApiKey.created_at.desc())
    )
    return list(result)


def add(session: AsyncSession, api_key: ApiKey) -> ApiKey:
    session.add(api_key)
    return api_key
