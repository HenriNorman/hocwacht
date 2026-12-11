"""Routing rule repository."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from hocwacht.models.routing_rule import RoutingRule
from hocwacht.utils.time import utcnow


async def get_for_org(
    session: AsyncSession, org_id: UUID, rule_id: UUID
) -> RoutingRule | None:
    """Load an active rule only when it belongs to ``org_id``."""
    return await session.scalar(
        select(RoutingRule).where(
            RoutingRule.id == rule_id,
            RoutingRule.org_id == org_id,
            RoutingRule.deleted_at.is_(None),
        )
    )


async def list_for_org(session: AsyncSession, org_id: UUID) -> list[RoutingRule]:
    result = await session.scalars(
        select(RoutingRule)
        .where(
            RoutingRule.org_id == org_id,
            RoutingRule.deleted_at.is_(None),
        )
        .order_by(RoutingRule.priority.asc(), RoutingRule.created_at.asc())
    )
    return list(result)


async def list_active_for_event(
    session: AsyncSession, org_id: UUID, source_id: UUID
) -> list[RoutingRule]:
    """Return enabled rules that could apply to an event from ``source_id``."""
    result = await session.scalars(
        select(RoutingRule)
        .where(
            RoutingRule.org_id == org_id,
            RoutingRule.deleted_at.is_(None),
            RoutingRule.enabled.is_(True),
            or_(
                RoutingRule.source_id.is_(None),
                RoutingRule.source_id == source_id,
            ),
        )
        .order_by(
            RoutingRule.priority.asc(),
            RoutingRule.created_at.asc(),
            RoutingRule.id.asc(),
        )
    )
    return list(result)


def add(session: AsyncSession, rule: RoutingRule) -> RoutingRule:
    session.add(rule)
    return rule


async def update_with_version(
    session: AsyncSession,
    *,
    org_id: UUID,
    rule_id: UUID,
    expected_version: int,
    values: dict[str, object],
) -> bool:
    """Apply a version-guarded update; return whether one row changed."""
    result = await session.execute(
        update(RoutingRule)
        .where(
            RoutingRule.id == rule_id,
            RoutingRule.org_id == org_id,
            RoutingRule.deleted_at.is_(None),
            RoutingRule.version == expected_version,
        )
        .values(
            **values,
            version=RoutingRule.version + 1,
            updated_at=utcnow(),
        )
    )
    return result.rowcount == 1  # type: ignore[attr-defined]


async def soft_delete_with_version(
    session: AsyncSession,
    *,
    org_id: UUID,
    rule_id: UUID,
    expected_version: int,
) -> bool:
    """Soft-delete a rule and disable it in one version-guarded update."""
    result = await session.execute(
        update(RoutingRule)
        .where(
            RoutingRule.id == rule_id,
            RoutingRule.org_id == org_id,
            RoutingRule.deleted_at.is_(None),
            RoutingRule.version == expected_version,
        )
        .values(
            deleted_at=utcnow(),
            enabled=False,
            version=RoutingRule.version + 1,
            updated_at=utcnow(),
        )
    )
    return result.rowcount == 1  # type: ignore[attr-defined]
