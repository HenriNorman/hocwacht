"""Per-organization Redis Pub/Sub for the live event stream.

Every message is published on ``hocwacht:stream:{org_id}``.  The channel is
derived from the authenticated organization, never from client input, so a
subscriber cannot listen to another tenant's stream.  Publish failures are
logged and swallowed: a transient Redis problem must not fail ingestion or a
delivery.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Protocol
from uuid import UUID

import structlog
from redis.asyncio import Redis
from redis.exceptions import RedisError

from hocwacht.utils.time import utcnow

logger = structlog.get_logger(__name__)


class StreamEventType(StrEnum):
    """State transitions emitted on the live stream."""

    EVENT_RECEIVED = "event.received"
    DELIVERY_QUEUED = "delivery.queued"
    DELIVERY_SUCCEEDED = "delivery.succeeded"
    DELIVERY_FAILED = "delivery.failed"
    DELIVERY_DEAD_LETTERED = "delivery.dead_lettered"


def org_channel(org_id: UUID) -> str:
    """Return the Pub/Sub channel name for one organization."""
    return f"hocwacht:stream:{org_id}"


def build_stream_event(
    event_type: StreamEventType | str,
    *,
    org_id: UUID,
    data: dict[str, Any],
) -> dict[str, Any]:
    """Build the JSON envelope sent to SSE clients."""
    return {
        "type": event_type.value
        if isinstance(event_type, StreamEventType)
        else event_type,
        "org_id": str(org_id),
        "occurred_at": utcnow().isoformat(),
        "data": data,
    }


class StreamPublisher(Protocol):
    """Publish one event envelope to an organization's channel."""

    async def publish(self, org_id: UUID, event: dict[str, Any]) -> None: ...


@dataclass(frozen=True, slots=True)
class RedisStreamPublisher:
    """Publish stream envelopes through an async Redis client."""

    redis: Redis

    async def publish(self, org_id: UUID, event: dict[str, Any]) -> None:
        channel = org_channel(org_id)
        payload = json.dumps(event, separators=(",", ":"), default=str)
        try:
            await self.redis.publish(channel, payload)
        except RedisError:
            # Losing a live notification is acceptable; the database and audit
            # log remain the durable record.
            logger.warning(
                "stream_publish_failed",
                channel=channel,
                event_type=event.get("type"),
                exc_info=True,
            )


async def publish_stream_event(
    publisher: StreamPublisher | None,
    *,
    org_id: UUID,
    event_type: StreamEventType | str,
    data: dict[str, Any],
) -> None:
    """Publish an envelope when a publisher is configured."""
    if publisher is None:
        return
    await publisher.publish(
        org_id,
        build_stream_event(event_type, org_id=org_id, data=data),
    )


__all__ = [
    "RedisStreamPublisher",
    "StreamEventType",
    "StreamPublisher",
    "build_stream_event",
    "org_channel",
    "publish_stream_event",
]
