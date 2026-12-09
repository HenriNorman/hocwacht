"""User repository."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from hocwacht.models.user import User


async def get_by_id(session: AsyncSession, user_id: UUID) -> User | None:
    return await session.get(User, user_id)


def add(session: AsyncSession, user: User) -> User:
    session.add(user)
    return user
