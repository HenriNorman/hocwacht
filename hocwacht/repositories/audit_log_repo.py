"""Audit log repository."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from hocwacht.models.audit_log import AuditLog


def add(session: AsyncSession, entry: AuditLog) -> AuditLog:
    session.add(entry)
    return entry


async def list_for_org(
    session: AsyncSession, org_id: UUID, *, limit: int = 100
) -> list[AuditLog]:
    result = await session.scalars(
        select(AuditLog)
        .where(AuditLog.org_id == org_id)
        .order_by(AuditLog.created_at.desc())
        .limit(limit)
    )
    return list(result)
