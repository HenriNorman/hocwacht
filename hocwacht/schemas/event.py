"""Event schemas."""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from pydantic import BaseModel


class WebhookAccepted(BaseModel):
    """Response returned by the webhook ingestion endpoint."""

    event_id: UUID
    status: Literal["accepted", "duplicate"]
