"""Event inspection, replay, and test-delivery endpoints."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from hocwacht.api.auth import PrincipalDep
from hocwacht.api.deps import AppSettings, DbSession, StorageDep
from hocwacht.api.v1.endpoints.deliveries import to_delivery_read
from hocwacht.core.config import Settings
from hocwacht.core.exceptions import (
    DownloadTokenError,
    HocwachtError,
    NotFoundError,
    PayloadUnavailableError,
    StorageUnavailableError,
)
from hocwacht.core.policy import Permission, require_permission
from hocwacht.models.delivery import DELIVERY_STATUS_DEAD_LETTERED
from hocwacht.models.event import (
    PAYLOAD_STORAGE_INLINE,
    PAYLOAD_STORAGE_OBJECT,
    PAYLOAD_STORAGE_PURGED,
    Event,
)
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
    EventPayloadDownload,
    EventPayloadMetadata,
    EventReplayRequest,
    EventTestDeliveryRequest,
)
from hocwacht.services.replay import replay_service
from hocwacht.services.storage import (
    issue_download_token,
    sha256_hex,
    verify_download_token,
)
from hocwacht.services.storage.backend import (
    PAYLOAD_CONTENT_TYPE,
    StorageError,
    StorageObjectNotFound,
)
from hocwacht.utils.cursor import decode_event_cursor, encode_event_cursor
from hocwacht.utils.time import ensure_utc, utcnow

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


def _event_is_object_backed(event: Event) -> bool:
    return event.payload_storage_type in {
        PAYLOAD_STORAGE_OBJECT,
        PAYLOAD_STORAGE_PURGED,
    }


def _event_preview(event: Event, settings: Settings) -> tuple[str, bool]:
    """Return the bounded preview for any storage type."""
    if _event_is_object_backed(event):
        stored = event.payload
        if isinstance(stored, str):
            return stored, True
        return (
            json.dumps(stored, separators=(",", ":"), ensure_ascii=False, default=str),
            True,
        )
    preview, truncated, _size = _preview(
        event.payload, settings.event_payload_preview_bytes
    )
    return preview, truncated


def _event_size_bytes(event: Event, settings: Settings) -> int:
    """Return the received payload size, falling back for pre-Feature-8 rows."""
    if event.payload_size_bytes is not None:
        return event.payload_size_bytes
    if _event_is_object_backed(event):
        return len(event.raw_body or b"")
    _preview_text, _truncated, size = _preview(
        event.payload, settings.event_payload_preview_bytes
    )
    return size


def _to_list_item(event: Event, settings: Settings) -> EventListItem:
    preview, truncated = _event_preview(event, settings)
    return EventListItem(
        id=event.id,
        source_id=event.source_id,
        provider=event.provider,
        external_event_id=event.external_event_id,
        event_type=event.event_type,
        occurred_at=event.occurred_at,
        received_at=event.created_at,
        status=event.status,
        payload_storage_type=event.payload_storage_type or PAYLOAD_STORAGE_INLINE,
        payload_preview=preview,
        payload_truncated=truncated,
        payload_size_bytes=_event_size_bytes(event, settings),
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
    q: Annotated[str | None, Query(max_length=500)] = None,
    cursor: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1)] = 50,
) -> EventList:
    """Return events ordered by ``received_at DESC, id DESC``.

    ``received_at`` is the stored ``events.created_at`` value.  The response
    includes an opaque ``next_cursor`` when another page exists.  ``q`` runs a
    Postgres full-text search over the event type, external event ID, and a
    bounded allowlist of descriptive payload fields; it composes with every
    other filter.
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
        search=q,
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
    preview, truncated = _event_preview(event, settings)
    size = _event_size_bytes(event, settings)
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
        payload_storage_type=event.payload_storage_type or PAYLOAD_STORAGE_INLINE,
        payload_checksum=event.payload_checksum,
        payload_preview=preview,
        payload_truncated=truncated,
        payload_size_bytes=size,
        raw_body_size_bytes=(
            event.payload_size_bytes
            if event.payload_size_bytes is not None
            else len(event.raw_body or b"")
        ),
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


@router.get(
    "/{event_id}/payload",
    response_model=EventPayloadMetadata,
    summary="Describe how an event payload is stored",
)
async def get_event_payload(
    event_id: UUID,
    principal: PrincipalDep,
    session: DbSession,
    settings: AppSettings,
) -> EventPayloadMetadata:
    """Return payload metadata, plus the inline payload for small events."""
    require_permission(principal, Permission.READ)

    event = await event_repo.get_for_org(session, principal.org_id, event_id)
    if event is None:
        raise NotFoundError("Event not found")

    storage_type = event.payload_storage_type or PAYLOAD_STORAGE_INLINE
    preview, truncated = _event_preview(event, settings)
    return EventPayloadMetadata(
        event_id=event.id,
        storage_type=storage_type,
        size_bytes=_event_size_bytes(event, settings),
        checksum=event.payload_checksum,
        object_key=event.payload_object_key,
        preview=preview,
        preview_truncated=truncated,
        downloadable=bool(event.payload_object_key),
        payload=event.payload if storage_type == PAYLOAD_STORAGE_INLINE else None,
    )


@router.get(
    "/{event_id}/payload/download",
    response_model=EventPayloadDownload,
    summary="Create a short-lived payload download link",
)
async def download_event_payload(
    event_id: UUID,
    request: Request,
    principal: PrincipalDep,
    session: DbSession,
    settings: AppSettings,
    storage: StorageDep,
) -> EventPayloadDownload:
    """Authorize the caller, then mint a short-lived download capability.

    Tenant authorization always happens before a URL is generated.  The
    streaming mode exists because SeaweedFS does not enforce presigned expiry;
    operators can still opt into direct presigned URLs.
    """
    require_permission(principal, Permission.READ)

    event = await event_repo.get_for_org(session, principal.org_id, event_id)
    if event is None:
        raise NotFoundError("Event not found")
    if event.payload_storage_type == PAYLOAD_STORAGE_PURGED:
        raise PayloadUnavailableError(
            "Event payload was purged by the retention policy"
        )

    key = event.payload_object_key
    if not key:
        raise NotFoundError("Event payload is stored inline and has no download")

    ttl = settings.payload_download_ttl_seconds
    mode: Literal["stream", "presigned"]
    if settings.payload_download_mode == "presigned":
        try:
            url = await storage.presign_get(key, expires_in=ttl)
        except StorageError as exc:
            raise StorageUnavailableError(
                "Could not create a payload download link"
            ) from exc
        mode = "presigned"
    else:
        token = issue_download_token(
            secret=settings.secret_key.get_secret_value(),
            org_id=principal.org_id,
            event_id=event.id,
            ttl_seconds=ttl,
        )
        url = str(
            request.url_for(
                "stream_event_payload", event_id=str(event.id)
            ).include_query_params(token=token)
        )
        mode = "stream"

    return EventPayloadDownload(
        url=url,
        mode=mode,
        expires_at=utcnow() + timedelta(seconds=ttl),
        expires_in_seconds=ttl,
    )


@router.get(
    "/{event_id}/payload/content",
    response_class=Response,
    summary="Stream a payload using a download token",
)
async def stream_event_payload(
    event_id: UUID,
    token: Annotated[str, Query(min_length=1)],
    session: DbSession,
    settings: AppSettings,
    storage: StorageDep,
) -> Response:
    """Validate the capability token and stream the immutable payload bytes."""
    claims = verify_download_token(
        secret=settings.secret_key.get_secret_value(), token=token
    )
    if claims.event_id != event_id:
        raise DownloadTokenError()

    event = await event_repo.get_for_org(session, claims.org_id, event_id)
    if event is None or not event.payload_object_key:
        raise NotFoundError("Event payload is not available")

    try:
        data = await storage.get_object(event.payload_object_key)
    except StorageObjectNotFound as exc:
        raise PayloadUnavailableError("Event payload object is missing") from exc
    except StorageError as exc:
        raise StorageUnavailableError(
            "Could not read the stored event payload"
        ) from exc

    if event.payload_checksum and sha256_hex(data) != event.payload_checksum:
        raise PayloadUnavailableError("Event payload checksum mismatch")

    return Response(
        content=data,
        media_type=PAYLOAD_CONTENT_TYPE,
        headers={
            "Content-Disposition": f'attachment; filename="{event.id}.json"',
            "Cache-Control": "no-store",
        },
    )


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
