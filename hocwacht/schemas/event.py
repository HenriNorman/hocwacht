"""Event schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel


class WebhookAccepted(BaseModel):
    """Response returned by the webhook ingestion endpoint."""

    event_id: UUID
    status: Literal["accepted", "duplicate"]


class EventListItem(BaseModel):
    """Event summary used by the list endpoint.

    Only a bounded payload preview is returned; operators can fetch the detail
    endpoint when they need the full stored JSON.
    """

    id: UUID
    source_id: UUID
    provider: str
    external_event_id: str | None = None
    event_type: str
    occurred_at: datetime
    received_at: datetime
    status: str
    payload_storage_type: str = "inline"
    payload_preview: str
    payload_truncated: bool
    payload_size_bytes: int


class EventList(BaseModel):
    """Keyset-paginated event list."""

    items: list[EventListItem]
    next_cursor: str | None = None
    has_more: bool = False


class EventDeliverySummary(BaseModel):
    """One delivery shown in an event's delivery history."""

    id: UUID
    event_id: UUID
    destination_id: UUID
    destination_name: str | None = None
    routing_rule_id: UUID | None = None
    replay_of_delivery_id: UUID | None = None
    delivery_mode: str
    status: str
    attempts: int
    attempt_count: int
    next_attempt_at: datetime | None = None
    last_error: str | None = None
    delivered_at: datetime | None = None
    dead_lettered: bool = False
    dead_letter_reason: str | None = None
    created_at: datetime
    updated_at: datetime


class EventDeliveryList(BaseModel):
    """Delivery history for one event."""

    items: list[EventDeliverySummary]
    total: int


class EventDetail(BaseModel):
    """Full event metadata plus its delivery and dead-letter state."""

    id: UUID
    source_id: UUID
    provider: str
    external_event_id: str | None = None
    event_type: str
    occurred_at: datetime
    received_at: datetime
    status: str
    payload: Any
    payload_storage_type: str = "inline"
    payload_checksum: str | None = None
    payload_preview: str
    payload_truncated: bool
    payload_size_bytes: int
    raw_body_size_bytes: int
    deliveries: list[EventDeliverySummary]
    delivery_count: int
    attempt_count: int
    dead_lettered: bool
    created_at: datetime
    updated_at: datetime


class EventPayloadMetadata(BaseModel):
    """Where an event payload lives and how to read it.

    Inline events include the full parsed payload.  Object-backed and purged
    events include only the bounded preview stored in Postgres.
    """

    event_id: UUID
    storage_type: str
    content_type: str = "application/json"
    size_bytes: int | None = None
    checksum: str | None = None
    object_key: str | None = None
    preview: str
    preview_truncated: bool
    downloadable: bool
    payload: Any | None = None


class EventPayloadDownload(BaseModel):
    """Short-lived download link for a stored payload object."""

    url: str
    mode: Literal["stream", "presigned"]
    expires_at: datetime
    expires_in_seconds: int


class EventReplayRequest(BaseModel):
    """Replay one event to one destination."""

    destination_id: UUID
    mode: Literal["replay"] = "replay"


class EventTestDeliveryRequest(BaseModel):
    """Create a test delivery without sending a live request."""

    destination_id: UUID
    mode: Literal["test"] = "test"
