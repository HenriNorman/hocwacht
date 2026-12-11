"""Audit log repository."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from hocwacht.models.audit_log import AuditLog


def add(session: AsyncSession, entry: AuditLog) -> AuditLog:
    session.add(entry)
    return entry


async def list_for_org(
    session: AsyncSession,
    org_id: UUID,
    *,
    limit: int = 100,
    cursor_created_at: datetime | None = None,
    cursor_id: UUID | None = None,
    action: str | None = None,
    resource_type: str | None = None,
    resource_id: str | None = None,
    actor_type: str | None = None,
    created_after: datetime | None = None,
    created_before: datetime | None = None,
) -> list[AuditLog]:
    """List one organization's audit rows with filters and keyset pagination.

    Results are ordered by ``(created_at DESC, id DESC)``.  The organization
    predicate is unconditional; callers never supply it from request input.
    """
    stmt = select(AuditLog).where(AuditLog.org_id == org_id)

    if action is not None:
        stmt = stmt.where(AuditLog.action == action)
    if resource_type is not None:
        stmt = stmt.where(AuditLog.resource_type == resource_type)
    if resource_id is not None:
        stmt = stmt.where(AuditLog.resource_id == resource_id)
    if actor_type is not None:
        stmt = stmt.where(AuditLog.actor_type == actor_type)
    if created_after is not None:
        stmt = stmt.where(AuditLog.created_at >= created_after)
    if created_before is not None:
        stmt = stmt.where(AuditLog.created_at <= created_before)

    if cursor_created_at is not None and cursor_id is not None:
        stmt = stmt.where(
            or_(
                AuditLog.created_at < cursor_created_at,
                and_(
                    AuditLog.created_at == cursor_created_at,
                    AuditLog.id < cursor_id,
                ),
            )
        )

    stmt = stmt.order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).limit(limit)
    result = await session.scalars(stmt)
    return list(result)
