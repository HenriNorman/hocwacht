"""Dead-letter response schemas."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel


class DeadLetterEntryRead(BaseModel):
    """A delivery removed from normal retry processing."""

    id: UUID
    delivery_id: UUID
    reason: str
    last_error: str | None = None
    attempts: int
    created_at: datetime
    updated_at: datetime


class DeadLetterEntryList(BaseModel):
    items: list[DeadLetterEntryRead]
    total: int
