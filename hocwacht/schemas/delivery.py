"""Delivery and delivery-attempt response schemas."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel


class DeliveryRead(BaseModel):
    """Public delivery state."""

    id: UUID
    event_id: UUID
    destination_id: UUID
    routing_rule_id: UUID | None = None
    replay_of_delivery_id: UUID | None = None
    delivery_mode: str
    status: str
    attempts: int
    next_attempt_at: datetime | None = None
    last_error: str | None = None
    delivered_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class DeliveryAttemptRead(BaseModel):
    """One recorded outbound HTTP attempt."""

    id: UUID
    delivery_id: UUID
    attempt_number: int
    request_url: str | None = None
    request_method: str | None = None
    response_status_code: int | None = None
    response_body: str | None = None
    error_message: str | None = None
    outcome: str
    duration_ms: int
    started_at: datetime
    finished_at: datetime
    created_at: datetime


class DeliveryAttemptList(BaseModel):
    items: list[DeliveryAttemptRead]
    total: int
