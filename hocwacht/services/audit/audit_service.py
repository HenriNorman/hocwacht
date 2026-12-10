"""Audit recording.

Call :func:`record` inside the same transaction as the mutation it describes.
The caller owns the commit; this module only adds the row to the session so the
change and its audit entry are committed or rolled back together.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from hocwacht.core.context import Principal
from hocwacht.core.security import ActorType
from hocwacht.models.audit_log import AuditLog
from hocwacht.repositories import audit_log_repo


class AuditAction(StrEnum):
    ORGANIZATION_CREATED = "organization.create"
    USER_CREATED = "user.create"
    API_KEY_CREATED = "api_key.create"
    API_KEY_REVOKED = "api_key.revoke"
    SOURCE_CREATED = "source.created"
    SOURCE_UPDATED = "source.updated"
    SOURCE_SECRET_ROTATED = "source.secret_rotated"
    SOURCE_DELETED = "source.deleted"
    DESTINATION_CREATED = "destination.created"
    DESTINATION_UPDATED = "destination.updated"
    DESTINATION_DELETED = "destination.deleted"
    ROUTING_RULE_CREATED = "routing_rule.created"
    ROUTING_RULE_UPDATED = "routing_rule.updated"
    ROUTING_RULE_DELETED = "routing_rule.deleted"
    EVENT_RECEIVED = "event.received"
    EVENT_REPLAYED = "event.replayed"
    EVENT_TEST_DELIVERY_REQUESTED = "event.test_delivery_requested"
    DELIVERY_SUCCEEDED = "delivery.succeeded"
    DELIVERY_RETRY_SCHEDULED = "delivery.retry_scheduled"
    DELIVERY_FAILED = "delivery.failed"
    DELIVERY_DEAD_LETTERED = "delivery.dead_lettered"
    DEAD_LETTER_RETRIED = "dead_letter.retried"
    DEAD_LETTER_DELETED = "dead_letter.deleted"


def record(
    ctx: Principal,
    session: AsyncSession,
    *,
    action: AuditAction | str,
    resource_type: str,
    resource_id: UUID | str | None = None,
    metadata: dict[str, Any] | None = None,
) -> AuditLog:
    """Add an audit row for ``action`` to the current transaction."""
    entry = AuditLog(
        org_id=ctx.org_id,
        actor_type=ctx.actor_type.value,
        actor_id=ctx.actor_id,
        action=action.value if isinstance(action, AuditAction) else action,
        resource_type=resource_type,
        resource_id=str(resource_id) if resource_id is not None else None,
        request_id=ctx.request_id or None,
        event_metadata=dict(metadata or {}),
    )
    return audit_log_repo.add(session, entry)


def record_system(
    session: AsyncSession,
    *,
    org_id: UUID,
    action: AuditAction | str,
    resource_type: str,
    resource_id: UUID | str | None = None,
    metadata: dict[str, Any] | None = None,
    request_id: str | None = None,
) -> AuditLog:
    """Add an audit row for work performed by a background worker."""
    entry = AuditLog(
        org_id=org_id,
        actor_type=ActorType.SYSTEM.value,
        actor_id=None,
        action=action.value if isinstance(action, AuditAction) else action,
        resource_type=resource_type,
        resource_id=str(resource_id) if resource_id is not None else None,
        request_id=request_id or None,
        event_metadata=dict(metadata or {}),
    )
    return audit_log_repo.add(session, entry)


def record_source(
    session: AsyncSession,
    *,
    org_id: UUID,
    source_id: UUID,
    action: AuditAction | str,
    resource_type: str,
    resource_id: UUID | str | None = None,
    metadata: dict[str, Any] | None = None,
    request_id: str | None = None,
) -> AuditLog:
    """Add an audit row for an action performed by a webhook source.

    Webhook ingestion has no API key or user principal; the source itself is
    the authenticated actor.
    """
    entry = AuditLog(
        org_id=org_id,
        actor_type=ActorType.SOURCE.value,
        actor_id=source_id,
        action=action.value if isinstance(action, AuditAction) else action,
        resource_type=resource_type,
        resource_id=str(resource_id) if resource_id is not None else None,
        request_id=request_id or None,
        event_metadata=dict(metadata or {}),
    )
    return audit_log_repo.add(session, entry)
