"""Replay request repository."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from hocwacht.models.replay_request import ReplayRequest


def add(session: AsyncSession, request: ReplayRequest) -> ReplayRequest:
    session.add(request)
    return request


async def get_by_key(
    session: AsyncSession, org_id: UUID, idempotency_key: str
) -> ReplayRequest | None:
    return await session.scalar(
        select(ReplayRequest).where(
            ReplayRequest.org_id == org_id,
            ReplayRequest.idempotency_key == idempotency_key,
        )
    )
