"""Audit log response schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field


class AuditLogRead(BaseModel):
    """One append-only audit entry."""

    id: UUID
    actor_type: str
    actor_id: UUID | None = None
    action: str
    resource_type: str
    resource_id: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    request_id: str | None = None
    created_at: datetime


class AuditLogList(BaseModel):
    """Keyset-paginated audit history."""

    items: list[AuditLogRead]
    next_cursor: str | None = None
    has_more: bool = False
