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
