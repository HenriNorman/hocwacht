"""Execute one delivery attempt.

The workflow is deliberately split into three durable steps:

1. claim the delivery with a row lock and move it to ``delivering``;
2. send the HTTP request outside the transaction;
3. record the attempt and apply the outcome in a second short transaction.

If the worker dies after step 1, ``locked_at`` becomes stale and a later run
(either a redelivered Celery task or the retry scanner) may reclaim the row.
Attempt numbers are allocated from the largest stored number while the delivery
is claimed, so they stay ordered and gapless per delivery.  The retry budget
(``deliveries.attempts``) is tracked separately: a manual dead-letter retry
resets it without deleting attempt history, so numbering continues while the
backoff and ``max_attempts`` budget start fresh.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

import httpx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from hocwacht import __version__
from hocwacht.core.config import Settings
from hocwacht.core.encryption import EncryptionError, EncryptionService
from hocwacht.core.metrics import (
    observe_delivery_duration,
    record_dead_letter,
    record_delivery,
)
from hocwacht.models.dead_letter_entry import (
    DEAD_LETTER_REASON_MAX_ATTEMPTS,
    DEAD_LETTER_REASON_POISON,
    DEAD_LETTER_REASON_RETRY_DISABLED,
    DeadLetterEntry,
)
from hocwacht.models.delivery import (
    DELIVERY_MODE_TEST,
    DELIVERY_STATUS_DEAD_LETTERED,
    DELIVERY_STATUS_DELIVERED,
    DELIVERY_STATUS_DELIVERING,
    DELIVERY_STATUS_FAILED,
    DELIVERY_STATUS_PENDING,
    DELIVERY_STATUS_QUEUED,
    Delivery,
)
from hocwacht.models.delivery_attempt import DeliveryAttempt
from hocwacht.models.destination import Destination
from hocwacht.models.event import (
    PAYLOAD_STORAGE_OBJECT,
    PAYLOAD_STORAGE_PURGED,
    Event,
)
from hocwacht.repositories import dead_letter_repo
from hocwacht.services.audit import audit_service
from hocwacht.services.audit.audit_service import AuditAction
from hocwacht.services.delivery.failure_classification import (
    FailureKind,
    PoisonDeliveryError,
    classify_exception,
    classify_status_code,
)
from hocwacht.services.delivery.retry_policy import next_retry_at
from hocwacht.services.destinations import destination_service
from hocwacht.services.storage.backend import (
    StorageBackend,
    StorageError,
    StorageObjectNotFound,
    sha256_hex,
)
from hocwacht.services.stream import (
    StreamEventType,
    StreamPublisher,
    publish_stream_event,
)
from hocwacht.utils.time import ensure_utc, utcnow

_TERMINAL_STATUSES = frozenset(
    {
        DELIVERY_STATUS_DELIVERED,
        DELIVERY_STATUS_FAILED,
        DELIVERY_STATUS_DEAD_LETTERED,
    }
)
_MAX_ERROR_LENGTH = 2_000


@dataclass(frozen=True, slots=True)
class DeliveryExecutionResult:
    """Outcome of one delivery task invocation."""

    status: str
    attempt_number: int | None = None
    outcome: str | None = None


async def execute_delivery(
    session: AsyncSession,
    *,
    delivery_id: UUID,
    settings: Settings,
    encryption: EncryptionService,
    client: httpx.AsyncClient | None = None,
    storage: StorageBackend | None = None,
    now: datetime | None = None,
    publisher: StreamPublisher | None = None,
) -> DeliveryExecutionResult:
    """Claim and execute a delivery, recording exactly one attempt."""
    current = now or utcnow()
    delivery = await _claim(session, delivery_id, settings=settings, now=current)
    if delivery is None:
        return DeliveryExecutionResult(status="skipped")

    event = await session.get(Event, delivery.event_id)
    destination = await session.get(Destination, delivery.destination_id)
    if event is None or destination is None or destination.deleted_at is not None:
        return await _record_poison(
            session,
            delivery=delivery,
            destination=destination,
            error="Delivery references a missing event or destination",
            publisher=publisher,
        )

    # Test deliveries validate their references but never contact the live
    # destination.  They are acknowledged with a synthetic attempt so operators
    # can see that the test ran without risking production side effects.
    if delivery.delivery_mode == DELIVERY_MODE_TEST:
        return await _execute_test_delivery(
            session,
            delivery=delivery,
            destination=destination,
            now=current,
            publisher=publisher,
        )

    attempt_number = await _next_attempt_number(session, delivery.id)
    cycle_attempt = delivery.attempts + 1
    own_client = client is None
    if client is None:
        client = httpx.AsyncClient(follow_redirects=False)

    started_at = utcnow()
    started_clock = time.perf_counter()
    try:
        try:
            request_headers, body = await _build_request(
                delivery, event, destination, encryption, storage
            )
        except PoisonDeliveryError as exc:
            return await _record_poison(
                session,
                delivery=delivery,
                destination=destination,
                error=str(exc),
                publisher=publisher,
            )

        try:
            response = await client.request(
                destination.method,
                destination.url,
                headers=request_headers,
                content=body,
                timeout=destination.timeout_seconds,
            )
        except Exception as exc:  # noqa: BLE001 - classification decides
            finished_at = utcnow()
            kind = classify_exception(exc)
            observe_delivery_duration(
                outcome=kind.value, seconds=time.perf_counter() - started_clock
            )
            error: str | None = _truncate(
                f"{type(exc).__name__}: {exc}", _MAX_ERROR_LENGTH
            )
            _add_attempt(
                session,
                delivery=delivery,
                attempt_number=attempt_number,
                destination=destination,
                response_status_code=None,
                response_body=None,
                error_message=error,
                outcome=kind,
                duration_ms=_duration_ms(started_clock),
                started_at=started_at,
                finished_at=finished_at,
            )
            await _apply_outcome(
                session,
                delivery=delivery,
                destination=destination,
                cycle_attempt=cycle_attempt,
                kind=kind,
                error=error,
                settings=settings,
                now=current,
                publisher=publisher,
            )
            return DeliveryExecutionResult(
                status=delivery.status,
                attempt_number=attempt_number,
                outcome=kind.value,
            )

        finished_at = utcnow()
        kind = classify_status_code(response.status_code)
        observe_delivery_duration(
            outcome=kind.value, seconds=time.perf_counter() - started_clock
        )
        error = None if kind is FailureKind.SUCCESS else f"HTTP {response.status_code}"
        _add_attempt(
            session,
            delivery=delivery,
            attempt_number=attempt_number,
            destination=destination,
            response_status_code=response.status_code,
            response_body=_response_snippet(
                response, settings.delivery_response_body_limit_bytes
            ),
            error_message=error,
            outcome=kind,
            duration_ms=_duration_ms(started_clock),
            started_at=started_at,
            finished_at=finished_at,
        )
        await _apply_outcome(
            session,
            delivery=delivery,
            destination=destination,
            cycle_attempt=cycle_attempt,
            kind=kind,
            error=error,
            settings=settings,
            now=current,
            publisher=publisher,
        )
        return DeliveryExecutionResult(
            status=delivery.status,
            attempt_number=attempt_number,
            outcome=kind.value,
        )
    finally:
        if own_client:
            await client.aclose()


async def _execute_test_delivery(
    session: AsyncSession,
    *,
    delivery: Delivery,
    destination: Destination,
    now: datetime,
    publisher: StreamPublisher | None = None,
) -> DeliveryExecutionResult:
    """Acknowledge a test delivery without making an outbound request."""
    attempt_number = await _next_attempt_number(session, delivery.id)
    cycle_attempt = delivery.attempts + 1
    finished_at = utcnow()

    session.add(
        DeliveryAttempt(
            org_id=delivery.org_id,
            delivery_id=delivery.id,
            attempt_number=attempt_number,
            request_url=destination.url,
            request_method=destination.method,
            response_status_code=None,
            response_body=None,
            error_message=None,
            outcome="test",
            duration_ms=0,
            started_at=finished_at,
            finished_at=finished_at,
        )
    )

    delivery.attempts = cycle_attempt
    delivery.status = DELIVERY_STATUS_DELIVERED
    delivery.delivered_at = finished_at
    delivery.next_attempt_at = None
    delivery.locked_at = None
    delivery.last_error = None

    audit_service.record_system(
        session,
        org_id=delivery.org_id,
        action=AuditAction.DELIVERY_SUCCEEDED,
        resource_type="delivery",
        resource_id=delivery.id,
        metadata={
            "attempt": cycle_attempt,
            "destination_id": str(delivery.destination_id),
            "delivery_mode": DELIVERY_MODE_TEST,
            "network": "skipped",
            "requested_at": now.isoformat(),
        },
    )
    await session.commit()
    record_delivery(outcome="delivered", mode=DELIVERY_MODE_TEST)
    await _publish_delivery_event(
        publisher, delivery, StreamEventType.DELIVERY_SUCCEEDED
    )
    return DeliveryExecutionResult(
        status=delivery.status,
        attempt_number=attempt_number,
        outcome="test",
    )


async def _next_attempt_number(session: AsyncSession, delivery_id: UUID) -> int:
    """Return the next global attempt number for a delivery.

    Numbering continues across manual dead-letter retries so stored attempts
    stay ordered and gapless even though the retry budget restarts at zero.
    """
    latest = await session.scalar(
        select(func.max(DeliveryAttempt.attempt_number)).where(
            DeliveryAttempt.delivery_id == delivery_id
        )
    )
    return int(latest or 0) + 1


async def _claim(
    session: AsyncSession,
    delivery_id: UUID,
    *,
    settings: Settings,
    now: datetime,
) -> Delivery | None:
    """Lock and claim a delivery, returning ``None`` when it is not eligible."""
    delivery = await session.scalar(
        select(Delivery).where(Delivery.id == delivery_id).with_for_update()
    )
    if delivery is None:
        await session.rollback()
        return None

    if delivery.status in _TERMINAL_STATUSES:
        await session.rollback()
        return None

    eligible = delivery.status in {
        DELIVERY_STATUS_PENDING,
        DELIVERY_STATUS_QUEUED,
    }
    if not eligible and delivery.status == DELIVERY_STATUS_DELIVERING:
        stale_before = now - timedelta(seconds=settings.delivery_lock_timeout_seconds)
        eligible = (
            delivery.locked_at is not None
            and ensure_utc(delivery.locked_at) <= stale_before
        )

    if not eligible:
        await session.rollback()
        return None

    delivery.status = DELIVERY_STATUS_DELIVERING
    delivery.locked_at = now
    await session.commit()
    return delivery


async def _build_request(
    delivery: Delivery,
    event: Event,
    destination: Destination,
    encryption: EncryptionService,
    storage: StorageBackend | None,
) -> tuple[dict[str, str], bytes]:
    """Build headers and the canonical JSON body for the outbound request."""
    try:
        destination_headers = destination_service.decrypt_headers(
            destination.headers_encrypted, encryption
        )
    except (EncryptionError, ValueError) as exc:
        raise PoisonDeliveryError("Destination headers could not be decrypted") from exc

    headers: dict[str, str] = {
        "Content-Type": "application/json",
        "User-Agent": f"hocwacht/{__version__}",
        "X-Hocwacht-Delivery-Id": str(delivery.id),
        "X-Hocwacht-Delivery-Mode": delivery.delivery_mode,
        "X-Hocwacht-Event-Id": str(event.id),
        "X-Hocwacht-Event-Type": event.event_type,
    }
    # Destination headers win, but compare case-insensitively so we never send
    # two Content-Type headers.
    for name, value in destination_headers.items():
        for existing in [key for key in headers if key.lower() == name.lower()]:
            headers.pop(existing)
        headers[name] = value

    if event.payload_storage_type == PAYLOAD_STORAGE_PURGED:
        raise PoisonDeliveryError("Event payload was purged by the retention policy")

    if event.payload_storage_type == PAYLOAD_STORAGE_OBJECT:
        return headers, await _read_stored_payload(event, storage)

    try:
        body = json.dumps(
            event.payload, separators=(",", ":"), ensure_ascii=False, default=str
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise PoisonDeliveryError("Event payload is not JSON serialisable") from exc
    return headers, body


async def _read_stored_payload(event: Event, storage: StorageBackend | None) -> bytes:
    """Read the immutable object and verify its checksum before replaying it."""
    if storage is None:
        raise PoisonDeliveryError("Event payload storage is not configured")
    key = event.payload_object_key
    if not key:
        raise PoisonDeliveryError("Event payload object key is missing")

    try:
        body = await storage.get_object(key)
    except StorageObjectNotFound as exc:
        raise PoisonDeliveryError("Event payload object is missing") from exc
    except StorageError as exc:
        raise PoisonDeliveryError("Event payload object could not be read") from exc

    if event.payload_checksum and sha256_hex(body) != event.payload_checksum:
        raise PoisonDeliveryError("Event payload checksum mismatch")
    return body


def _add_attempt(
    session: AsyncSession,
    *,
    delivery: Delivery,
    attempt_number: int,
    destination: Destination | None,
    response_status_code: int | None,
    response_body: str | None,
    error_message: str | None,
    outcome: FailureKind,
    duration_ms: int,
    started_at: datetime,
    finished_at: datetime,
) -> DeliveryAttempt:
    attempt = DeliveryAttempt(
        org_id=delivery.org_id,
        delivery_id=delivery.id,
        attempt_number=attempt_number,
        request_url=destination.url if destination is not None else None,
        request_method=destination.method if destination is not None else None,
        response_status_code=response_status_code,
        response_body=response_body,
        error_message=error_message,
        outcome=outcome.value,
        duration_ms=duration_ms,
        started_at=started_at,
        finished_at=finished_at,
    )
    session.add(attempt)
    return attempt


async def _apply_outcome(
    session: AsyncSession,
    *,
    delivery: Delivery,
    destination: Destination,
    cycle_attempt: int,
    kind: FailureKind,
    error: str | None,
    settings: Settings,
    now: datetime,
    publisher: StreamPublisher | None = None,
) -> None:
    delivery.attempts = cycle_attempt
    delivery.locked_at = None

    if kind is FailureKind.SUCCESS:
        delivery.status = DELIVERY_STATUS_DELIVERED
        delivery.delivered_at = now
        delivery.next_attempt_at = None
        delivery.last_error = None
        audit_service.record_system(
            session,
            org_id=delivery.org_id,
            action=AuditAction.DELIVERY_SUCCEEDED,
            resource_type="delivery",
            resource_id=delivery.id,
            metadata={
                "attempt": cycle_attempt,
                "destination_id": str(delivery.destination_id),
            },
        )
        await session.commit()
        record_delivery(outcome="delivered", mode=delivery.delivery_mode)
        await _publish_delivery_event(
            publisher, delivery, StreamEventType.DELIVERY_SUCCEEDED
        )
        return

    delivery.last_error = error

    if kind is FailureKind.PERMANENT:
        delivery.status = DELIVERY_STATUS_FAILED
        delivery.next_attempt_at = None
        audit_service.record_system(
            session,
            org_id=delivery.org_id,
            action=AuditAction.DELIVERY_FAILED,
            resource_type="delivery",
            resource_id=delivery.id,
            metadata={
                "attempt": cycle_attempt,
                "destination_id": str(delivery.destination_id),
                "error": error,
            },
        )
        await session.commit()
        record_delivery(outcome="failed", mode=delivery.delivery_mode)
        await _publish_delivery_event(
            publisher, delivery, StreamEventType.DELIVERY_FAILED
        )
        return

    if kind is FailureKind.POISON:
        await _dead_letter(
            session,
            delivery=delivery,
            reason=DEAD_LETTER_REASON_POISON,
            error=error,
            publisher=publisher,
        )
        return

    # Retryable failure.
    if cycle_attempt >= destination.max_attempts:
        await _dead_letter(
            session,
            delivery=delivery,
            reason=DEAD_LETTER_REASON_MAX_ATTEMPTS,
            error=error,
            publisher=publisher,
        )
        return

    retry_at = next_retry_at(
        cycle_attempt,
        destination.retry_policy,
        base_delay=settings.delivery_base_delay_seconds,
        max_delay=settings.delivery_max_delay_seconds,
        jitter=settings.delivery_jitter,
        now=now,
    )
    if retry_at is None:
        await _dead_letter(
            session,
            delivery=delivery,
            reason=DEAD_LETTER_REASON_RETRY_DISABLED,
            error=error,
            publisher=publisher,
        )
        return

    delivery.status = DELIVERY_STATUS_PENDING
    delivery.next_attempt_at = retry_at
    audit_service.record_system(
        session,
        org_id=delivery.org_id,
        action=AuditAction.DELIVERY_RETRY_SCHEDULED,
        resource_type="delivery",
        resource_id=delivery.id,
        metadata={
            "attempt": cycle_attempt,
            "destination_id": str(delivery.destination_id),
            "next_attempt_at": retry_at.isoformat(),
            "error": error,
        },
    )
    await session.commit()


async def _dead_letter(
    session: AsyncSession,
    *,
    delivery: Delivery,
    reason: str,
    error: str | None,
    publisher: StreamPublisher | None = None,
) -> None:
    delivery.status = DELIVERY_STATUS_DEAD_LETTERED
    delivery.next_attempt_at = None

    entry = await dead_letter_repo.get_for_delivery(session, delivery.id)
    if entry is None:
        dead_letter_repo.add(
            session,
            DeadLetterEntry(
                org_id=delivery.org_id,
                delivery_id=delivery.id,
                reason=reason,
                last_error=error,
                attempts=delivery.attempts,
            ),
        )
    else:
        entry.reason = reason
        entry.last_error = error
        entry.attempts = delivery.attempts

    audit_service.record_system(
        session,
        org_id=delivery.org_id,
        action=AuditAction.DELIVERY_DEAD_LETTERED,
        resource_type="delivery",
        resource_id=delivery.id,
        metadata={
            "attempt": delivery.attempts,
            "destination_id": str(delivery.destination_id),
            "reason": reason,
            "error": error,
        },
    )
    await session.commit()
    record_dead_letter(reason=reason)
    record_delivery(outcome="dead_lettered", mode=delivery.delivery_mode)
    await _publish_delivery_event(
        publisher,
        delivery,
        StreamEventType.DELIVERY_DEAD_LETTERED,
        extra={"reason": reason},
    )


async def _record_poison(
    session: AsyncSession,
    *,
    delivery: Delivery,
    destination: Destination | None,
    error: str,
    publisher: StreamPublisher | None = None,
) -> DeliveryExecutionResult:
    attempt_number = await _next_attempt_number(session, delivery.id)
    cycle_attempt = delivery.attempts + 1
    started_at = utcnow()
    _add_attempt(
        session,
        delivery=delivery,
        attempt_number=attempt_number,
        destination=destination,
        response_status_code=None,
        response_body=None,
        error_message=_truncate(error, _MAX_ERROR_LENGTH),
        outcome=FailureKind.POISON,
        duration_ms=0,
        started_at=started_at,
        finished_at=started_at,
    )
    delivery.attempts = cycle_attempt
    delivery.locked_at = None
    delivery.last_error = _truncate(error, _MAX_ERROR_LENGTH)
    await _dead_letter(
        session,
        delivery=delivery,
        reason=DEAD_LETTER_REASON_POISON,
        error=_truncate(error, _MAX_ERROR_LENGTH),
        publisher=publisher,
    )
    return DeliveryExecutionResult(
        status=delivery.status,
        attempt_number=attempt_number,
        outcome=FailureKind.POISON.value,
    )


async def _publish_delivery_event(
    publisher: StreamPublisher | None,
    delivery: Delivery,
    event_type: StreamEventType,
    *,
    extra: dict[str, object] | None = None,
) -> None:
    """Publish a delivery state transition after the database commit."""
    if publisher is None:
        return
    data: dict[str, object] = {
        "delivery_id": str(delivery.id),
        "event_id": str(delivery.event_id),
        "destination_id": str(delivery.destination_id),
        "delivery_mode": delivery.delivery_mode,
        "status": delivery.status,
        "attempts": delivery.attempts,
    }
    if extra:
        data.update(extra)
    await publish_stream_event(
        publisher,
        org_id=delivery.org_id,
        event_type=event_type,
        data=data,
    )


def _response_snippet(response: httpx.Response, limit: int) -> str | None:
    if limit <= 0:
        return None
    return response.content[:limit].decode("utf-8", errors="replace")


def _duration_ms(started_clock: float) -> int:
    return max(0, int((time.perf_counter() - started_clock) * 1_000))


def _truncate(value: str, limit: int) -> str:
    return value[:limit]
