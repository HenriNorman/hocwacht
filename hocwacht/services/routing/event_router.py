"""Turn a stored event into delivery rows and outbox records.

The router is called inside the ingestion transaction, immediately after the
event row is flushed.  It is deliberately provider-agnostic: rules always see
the canonical event type, source, and stored JSON payload.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from hocwacht.models.delivery import (
    DELIVERY_MODE_LIVE,
    DELIVERY_STATUS_PENDING,
    Delivery,
)
from hocwacht.models.event import Event
from hocwacht.models.outbox_event import OutboxEvent
from hocwacht.services.routing.routing_rule_evaluator import (
    EventView,
    select_matching_rules,
)

logger = logging.getLogger(__name__)

OUTBOX_AGGREGATE_TYPE = "delivery"
OUTBOX_EVENT_TYPE = "delivery.scheduled"


async def route_event(
    session: AsyncSession,
    *,
    event: Event,
    rules: Sequence[Any],
) -> list[Delivery]:
    """Create one live delivery per matched destination, plus outbox rows.

    Duplicate destinations are collapsed so the partial unique index on
    ``(event_id, destination_id) WHERE delivery_mode = 'live'`` is never
    violated.  The caller owns the transaction.
    """
    view = EventView(
        source_id=event.source_id,
        event_type=event.event_type,
        payload=event.payload,
    )

    deliveries: list[Delivery] = []
    seen_destinations: set[UUID] = set()
    for rule in select_matching_rules(rules, view):
        try:
            destination_id = _as_uuid(_get(rule, "destination_id"))
        except (TypeError, ValueError):
            logger.warning(  # type: ignore[call-arg]
                "routing_rule_invalid_destination", rule=_rule_id(rule)
            )
            continue

        if destination_id in seen_destinations:
            continue
        seen_destinations.add(destination_id)

        deliveries.append(
            Delivery(
                org_id=event.org_id,
                event_id=event.id,
                destination_id=destination_id,
                routing_rule_id=_optional_uuid(_get(rule, "id")),
                delivery_mode=DELIVERY_MODE_LIVE,
                status=DELIVERY_STATUS_PENDING,
            )
        )

    if not deliveries:
        return []

    session.add_all(deliveries)
    await session.flush()

    session.add_all(
        [
            OutboxEvent(
                org_id=event.org_id,
                aggregate_type=OUTBOX_AGGREGATE_TYPE,
                aggregate_id=delivery.id,
                event_type=OUTBOX_EVENT_TYPE,
                payload={
                    "delivery_id": str(delivery.id),
                    "event_id": str(event.id),
                    "destination_id": str(delivery.destination_id),
                },
            )
            for delivery in deliveries
        ]
    )
    await session.flush()
    return deliveries


def _get(obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(obj, Mapping):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _as_uuid(value: Any) -> UUID:
    if isinstance(value, UUID):
        return value
    return UUID(str(value))


def _optional_uuid(value: Any) -> UUID | None:
    if value is None:
        return None
    try:
        return _as_uuid(value)
    except (TypeError, ValueError):
        return None


def _rule_id(rule: Any) -> str | None:
    value = _get(rule, "id")
    return str(value) if value is not None else None
