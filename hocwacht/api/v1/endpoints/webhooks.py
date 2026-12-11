"""Webhook ingestion endpoint.

Authentication here is the source signature, not a bearer API key.  The source
ID in the path determines the organization, so a client can never inject an
event into another tenant by supplying an ``org_id``.
"""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

import structlog
from fastapi import APIRouter, Request, Response, status
from sqlalchemy.exc import IntegrityError

from hocwacht.api.deps import (
    AppSettings,
    DbSession,
    EncryptionDep,
    IngestSlot,
    RedisClient,
    StorageDep,
)
from hocwacht.core.exceptions import (
    InvalidWebhookPayloadError,
    NotFoundError,
    PayloadTooLargeError,
    UnsupportedMediaTypeError,
)
from hocwacht.core.metrics import record_webhook_received
from hocwacht.core.request_context import get_request_id
from hocwacht.core.signatures import verify_signature
from hocwacht.models.event import Event
from hocwacht.repositories import event_repo, source_repo
from hocwacht.schemas.event import WebhookAccepted
from hocwacht.services.audit import audit_service
from hocwacht.services.audit.audit_service import AuditAction
from hocwacht.services.ingestion import idempotency, providers
from hocwacht.services.ingestion.payload_storage import persist_event_payload
from hocwacht.services.routing import event_router, rule_cache
from hocwacht.services.sources import source_service
from hocwacht.services.storage.backend import StorageBackend, StorageError
from hocwacht.services.stream import (
    RedisStreamPublisher,
    StreamEventType,
    publish_stream_event,
)

router = APIRouter(prefix="/webhooks", tags=["webhooks"])

logger = structlog.get_logger(__name__)


@router.post(
    "/{source_id}",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=WebhookAccepted,
    summary="Receive a signed webhook",
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {
                    "schema": {"type": "object", "additionalProperties": True}
                }
            },
        }
    },
    responses={
        200: {
            "model": WebhookAccepted,
            "description": "Duplicate webhook; the original event ID is returned.",
        },
        400: {"description": "Malformed JSON payload."},
        401: {"description": "Invalid signature or expired timestamp."},
        413: {"description": "Payload exceeds the source limit."},
        415: {"description": "Content-Type is not JSON."},
        429: {
            "description": "The process is at its admission limit; retry later.",
            "headers": {
                "Retry-After": {
                    "description": "Seconds to wait before retrying.",
                    "schema": {"type": "string"},
                }
            },
        },
    },
)
async def receive_webhook(
    source_id: UUID,
    request: Request,
    slot: IngestSlot,
    session: DbSession,
    redis: RedisClient,
    settings: AppSettings,
    encryption: EncryptionDep,
    storage: StorageDep,
    response: Response,
) -> WebhookAccepted:
    """Verify, normalise, deduplicate, and durably store a webhook event.

    A new event returns ``202`` with ``status: accepted``.  A duplicate returns
    ``200`` with ``status: duplicate`` and the original event ID.
    """
    source = await source_repo.get_active(session, source_id)
    if source is None:
        raise NotFoundError("Source not found")

    org_id = source.org_id
    event_source_id = source.id
    secret = source_service.decrypt_signing_secret(source, encryption)

    raw_body = await _read_body(request, source.max_payload_bytes)
    verified = verify_signature(
        raw_body,
        request.headers,
        secret,
        settings.webhook_timestamp_tolerance_seconds,
    )

    if not _is_json_content_type(request.headers.get("content-type")):
        raise UnsupportedMediaTypeError()

    payload = _parse_json(raw_body)
    normalized = providers.normalize_event(
        verified.provider,
        raw_body=raw_body,
        headers=request.headers,
        payload=payload,
    )
    idempotency_key = idempotency.build_idempotency_key(
        provider_event_id=normalized.external_event_id,
        explicit_key=request.headers.get("idempotency-key"),
        raw_body=raw_body,
    )

    claimed = await idempotency.claim_event(
        redis,
        org_id=org_id,
        source_id=event_source_id,
        key=idempotency_key,
    )
    if not claimed:
        existing = await event_repo.get_by_idempotency_key(
            session, org_id, event_source_id, idempotency_key
        )
        if existing is not None:
            record_webhook_received(
                provider=normalized.provider.value, status="duplicate"
            )
            response.status_code = status.HTTP_200_OK
            return WebhookAccepted(event_id=existing.id, status="duplicate")

    event = Event(
        org_id=org_id,
        source_id=event_source_id,
        provider=normalized.provider.value,
        external_event_id=normalized.external_event_id,
        event_type=normalized.event_type,
        occurred_at=normalized.occurred_at,
        idempotency_key=idempotency_key,
        payload=normalized.payload,
        raw_body=raw_body,
        status="received",
    )

    uploaded_key: str | None = None
    try:
        event_repo.add(session, event)
        await session.flush()

        # Routing is isolated in a savepoint: a bad rule or a transient routing
        # error must not discard the event that was just accepted.
        try:
            async with session.begin_nested():
                rules = await rule_cache.get_active_rules(
                    session,
                    redis,
                    org_id=org_id,
                    source_id=event_source_id,
                    ttl_seconds=settings.routing_rules_cache_ttl_seconds,
                )
                await event_router.route_event(session, event=event, rules=rules)
        except Exception:  # ingestion must survive routing failure
            logger.warning(
                "event_routing_failed",
                event_id=str(event.id),
                source_id=str(event_source_id),
                exc_info=True,
            )

        # Decide storage after routing so matching rules still see the full
        # payload, then commit only a bounded preview for large events.
        uploaded_key = await persist_event_payload(
            event=event,
            raw_body=raw_body,
            storage=storage,
            settings=settings,
        )

        audit_service.record_source(
            session,
            org_id=org_id,
            source_id=event_source_id,
            action=AuditAction.EVENT_RECEIVED,
            resource_type="event",
            resource_id=event.id,
            metadata={
                "event_type": event.event_type,
                "provider": event.provider,
                "external_event_id": event.external_event_id,
                "payload_storage_type": event.payload_storage_type,
            },
            request_id=get_request_id(),
        )
        await session.commit()
    except IntegrityError:
        # The database unique index is the final authority.  Another request
        # inserted the same event between our lookup and this insert.
        await session.rollback()
        await _delete_uploaded_payload(storage, uploaded_key)
        existing = await event_repo.get_by_idempotency_key(
            session, org_id, event_source_id, idempotency_key
        )
        if existing is None:
            raise
        record_webhook_received(provider=normalized.provider.value, status="duplicate")
        response.status_code = status.HTTP_200_OK
        return WebhookAccepted(event_id=existing.id, status="duplicate")
    except Exception:
        await _delete_uploaded_payload(storage, uploaded_key)
        await idempotency.release_event(
            redis, org_id=org_id, source_id=event_source_id, key=idempotency_key
        )
        raise

    record_webhook_received(provider=event.provider, status="accepted")
    await publish_stream_event(
        RedisStreamPublisher(redis),
        org_id=org_id,
        event_type=StreamEventType.EVENT_RECEIVED,
        data={
            "event_id": str(event.id),
            "event_type": event.event_type,
            "source_id": str(event_source_id),
            "provider": event.provider,
            "received_at": (
                event.created_at.isoformat() if event.created_at is not None else None
            ),
        },
    )
    return WebhookAccepted(event_id=event.id, status="accepted")


async def _delete_uploaded_payload(storage: StorageBackend, key: str | None) -> None:
    """Best-effort cleanup of an object whose transaction did not commit.

    A crash between upload and commit can still leave an orphan; retention
    reconciles unreferenced objects after a grace period.
    """
    if key is None:
        return
    try:
        await storage.delete_object(key)
    except StorageError:
        logger.warning("payload_orphan_cleanup_failed", object_key=key, exc_info=True)


async def _read_body(request: Request, limit: int) -> bytes:
    """Read at most ``limit`` bytes, rejecting a declared or actual oversize."""
    declared = request.headers.get("content-length")
    if declared is not None:
        try:
            if int(declared) > limit:
                raise PayloadTooLargeError()
        except ValueError:
            pass

    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > limit:
            raise PayloadTooLargeError()
        chunks.append(chunk)
    return b"".join(chunks)


def _is_json_content_type(content_type: str | None) -> bool:
    if not content_type:
        return False
    media_type = content_type.split(";", 1)[0].strip().lower()
    return media_type == "application/json" or (
        media_type.startswith("application/") and media_type.endswith("+json")
    )


def _parse_json(raw_body: bytes) -> Any:
    try:
        return json.loads(raw_body, parse_constant=_reject_constant)
    except (UnicodeDecodeError, ValueError) as exc:
        raise InvalidWebhookPayloadError() from exc


def _reject_constant(value: str) -> Any:
    raise ValueError(f"Invalid JSON constant: {value}")
