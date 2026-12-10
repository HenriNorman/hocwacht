"""Event inspection, replay, and test-delivery endpoints."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from hocwacht.api.auth import PrincipalDep
from hocwacht.api.deps import AppSettings, DbSession
from hocwacht.api.v1.endpoints.deliveries import to_delivery_read
from hocwacht.core.config import Settings
from hocwacht.core.exceptions import HocwachtError, NotFoundError
from hocwacht.core.policy import Permission, require_permission
from hocwacht.models.delivery import DELIVERY_STATUS_DEAD_LETTERED
from hocwacht.models.event import Event
from hocwacht.repositories import (
    dead_letter_repo,
    delivery_attempt_repo,
    delivery_repo,
    destination_repo,
    event_repo,
)
from hocwacht.schemas.delivery import DeliveryRead
from hocwacht.schemas.event import (
    EventDeliveryList,
    EventDeliverySummary,
    EventDetail,
    EventList,
    EventListItem,
    EventReplayRequest,
    EventTestDeliveryRequest,
)
from hocwacht.services.replay import replay_service
from hocwacht.utils.cursor import decode_event_cursor, encode_event_cursor
from hocwacht.utils.time import ensure_utc

router = APIRouter(prefix="/events", tags=["events"])

IdempotencyKey = Annotated[str | None, Header(alias="Idempotency-Key")]
_MAX_LIMIT = 100


def _preview(payload: object, limit: int) -> tuple[str, bool, int]:
    """Return a bounded JSON preview, whether it was truncated, and its size.

    ``limit`` is a byte budget, so the preview is cut on a UTF-8 boundary.  A
    character-count cut would overshoot the budget for non-ASCII payloads.
    """
    text = json.dumps(payload, separators=(",", ":"), ensure_ascii=False, default=str)
    encoded = text.encode("utf-8")
    if len(encoded) <= limit:
        return text, False, len(encoded)
    return encoded[:limit].decode("utf-8", errors="ignore"), True, len(encoded)


def _to_list_item(event: Event, settings: Settings) -> EventListItem:
    preview, truncated, size = _preview(
        event.payload, settings.event_payload_preview_bytes
    )
    return EventListItem(
        id=event.id,
        source_id=event.source_id,
        provider=event.provider,
        external_event_id=event.external_event_id,
        event_type=event.event_type,
        occurred_at=event.occurred_at,
        received_at=event.created_at,
        status=event.status,
        payload_preview=preview,
        payload_truncated=truncated,
        payload_size_bytes=size,
    )


async def _delivery_summaries(
    session: AsyncSession, org_id: UUID, event_id: UUID
) -> list[EventDeliverySummary]:
    deliveries = await delivery_repo.list_for_event(session, org_id, event_id)
    delivery_ids = [delivery.id for delivery in deliveries]
    attempt_counts = await delivery_attempt_repo.count_by_delivery(
        session, org_id, delivery_ids
    )
    dead_letters = {
        entry.delivery_id: entry
        for entry in await dead_letter_repo.list_for_deliveries(
            session, org_id, delivery_ids
        )
    }
    destinations = {
        destination.id: destination
        for destination in await destination_repo.list_by_ids_for_org(
            session, org_id, [delivery.destination_id for delivery in deliveries]
        )
    }

    summaries: list[EventDeliverySummary] = []
    for delivery in deliveries:
        entry = dead_letters.get(delivery.id)
        destination = destinations.get(delivery.destination_id)
        summaries.append(
            EventDeliverySummary(
                id=delivery.id,
                event_id=delivery.event_id,
                destination_id=delivery.destination_id,
                destination_name=destination.name if destination is not None else None,
                routing_rule_id=delivery.routing_rule_id,
                replay_of_delivery_id=delivery.replay_of_delivery_id,
                delivery_mode=delivery.delivery_mode,
                status=delivery.status,
                attempts=delivery.attempts,
                attempt_count=attempt_counts.get(delivery.id, 0),
                next_attempt_at=delivery.next_attempt_at,
                last_error=delivery.last_error,
                delivered_at=delivery.delivered_at,
                dead_lettered=(
                    entry is not None
                    or delivery.status == DELIVERY_STATUS_DEAD_LETTERED
                ),
                dead_letter_reason=entry.reason if entry is not None else None,
                created_at=delivery.created_at,
                updated_at=delivery.updated_at,
            )
        )
    return summaries


@router.get(
    "",
    response_model=EventList,
    summary="List events with keyset pagination",
)
async def list_events(
    principal: PrincipalDep,
    session: DbSession,
    settings: AppSettings,
    source_id: Annotated[UUID | None, Query()] = None,
    event_type: Annotated[str | None, Query()] = None,
    status: Annotated[str | None, Query()] = None,
    received_after: Annotated[datetime | None, Query()] = None,
    received_before: Annotated[datetime | None, Query()] = None,
    delivery_status: Annotated[str | None, Query()] = None,
    cursor: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1)] = 50,
) -> EventList:
    """Return events ordered by ``received_at DESC, id DESC``.

    ``received_at`` is the stored ``events.created_at`` value.  The response
    includes an opaque ``next_cursor`` when another page exists.
    """
    require_permission(principal, Permission.READ)

    page_size = min(limit, _MAX_LIMIT)
    cursor_received_at = None
    cursor_id = None
    if cursor:
        try:
            cursor_received_at, cursor_id = decode_event_cursor(cursor)
        except ValueError as exc:
            raise HocwachtError(
                "Invalid cursor", code="invalid_cursor", status_code=400
            ) from exc

    after = ensure_utc(received_after) if received_after is not None else None
    before = ensure_utc(received_before) if received_before is not None else None
    if after is not None and before is not None and after > before:
        raise HocwachtError(
            "received_after must not be later than received_before",
            code="invalid_time_range",
            status_code=400,
        )

    events = await event_repo.list_for_org(
        session,
        principal.org_id,
        limit=page_size + 1,
        cursor_received_at=cursor_received_at,
        cursor_id=cursor_id,
        source_id=source_id,
        event_type=event_type,
        status=status,
        received_after=after,
        received_before=before,
        delivery_status=delivery_status,
    )
    has_more = len(events) > page_size
    page = events[:page_size]
    next_cursor = (
        encode_event_cursor(page[-1].created_at, page[-1].id)
        if has_more and page
        else None
    )
    return EventList(
        items=[_to_list_item(event, settings) for event in page],
        next_cursor=next_cursor,
        has_more=has_more,
    )


@router.get(
    "/{event_id}",
    response_model=EventDetail,
    summary="Get an event with delivery and dead-letter state",
)
async def get_event(
    event_id: UUID,
    principal: PrincipalDep,
    session: DbSession,
    settings: AppSettings,
) -> EventDetail:
    require_permission(principal, Permission.READ)

    event = await event_repo.get_for_org(session, principal.org_id, event_id)
    if event is None:
        raise NotFoundError("Event not found")

    deliveries = await _delivery_summaries(session, principal.org_id, event_id)
    preview, truncated, size = _preview(
        event.payload, settings.event_payload_preview_bytes
    )
    return EventDetail(
        id=event.id,
        source_id=event.source_id,
        provider=event.provider,
        external_event_id=event.external_event_id,
        event_type=event.event_type,
        occurred_at=event.occurred_at,
        received_at=event.created_at,
        status=event.status,
        payload=event.payload,
        payload_preview=preview,
        payload_truncated=truncated,
        payload_size_bytes=size,
        raw_body_size_bytes=len(event.raw_body or b""),
        deliveries=deliveries,
        delivery_count=len(deliveries),
        attempt_count=sum(delivery.attempt_count for delivery in deliveries),
        dead_lettered=any(delivery.dead_lettered for delivery in deliveries),
        created_at=event.created_at,
        updated_at=event.updated_at,
    )


@router.get(
    "/{event_id}/deliveries",
    response_model=EventDeliveryList,
    summary="List an event's deliveries and dead-letter state",
)
async def list_event_deliveries(
    event_id: UUID,
    principal: PrincipalDep,
    session: DbSession,
) -> EventDeliveryList:
    require_permission(principal, Permission.READ)

    event = await event_repo.get_for_org(session, principal.org_id, event_id)
    if event is None:
        raise NotFoundError("Event not found")

    items = await _delivery_summaries(session, principal.org_id, event_id)
    return EventDeliveryList(items=items, total=len(items))


@router.post(
    "/{event_id}/replay",
    status_code=status.HTTP_201_CREATED,
    response_model=DeliveryRead,
    summary="Replay an event to one destination",
    responses={
        200: {
            "model": DeliveryRead,
            "description": "Idempotency-Key matched an existing replay; the "
            "original replay delivery is returned.",
        },
        409: {"description": "Idempotency-Key was reused with different parameters."},
    },
)
async def replay_event(
    event_id: UUID,
    payload: EventReplayRequest,
    principal: PrincipalDep,
    session: DbSession,
    response: Response,
    idempotency_key: IdempotencyKey = None,
) -> DeliveryRead:
    """Create a replay delivery without mutating the original event."""
    require_permission(principal, Permission.REPLAY_EXECUTE)

    outcome = await replay_service.replay_event(
        session,
        principal=principal,
        event_id=event_id,
        destination_id=payload.destination_id,
        idempotency_key=idempotency_key,
    )
    if not outcome.created:
        response.status_code = status.HTTP_200_OK
    return to_delivery_read(outcome.delivery)


@router.post(
    "/{event_id}/test",
    status_code=status.HTTP_201_CREATED,
    response_model=DeliveryRead,
    summary="Create a test delivery without contacting the live destination",
)
async def request_test_delivery(
    event_id: UUID,
    payload: EventTestDeliveryRequest,
    principal: PrincipalDep,
    session: DbSession,
) -> DeliveryRead:
    """Queue a test delivery; the worker records it without a network call."""
    require_permission(principal, Permission.REPLAY_EXECUTE)

    delivery = await replay_service.request_test_delivery(
        session,
        principal=principal,
        event_id=event_id,
        destination_id=payload.destination_id,
    )
    return to_delivery_read(delivery)
