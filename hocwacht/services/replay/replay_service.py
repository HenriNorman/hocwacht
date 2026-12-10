"""Event replay and test-delivery service.

Replay intentionally targets one destination at a time.  Replaying to every
matching destination is convenient but can create a delivery storm, so an
operator must make one explicit request per destination.

A replay creates a new delivery and leaves the original event and delivery
untouched.  ``replay_of_delivery_id`` records the live delivery it came from.
Test deliveries use ``delivery_mode = test``; the worker validates and
acknowledges them without contacting the real destination.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from hocwacht.core.context import Principal
from hocwacht.core.exceptions import ConflictError, HocwachtError, NotFoundError
from hocwacht.models.delivery import (
    DELIVERY_MODE_REPLAY,
    DELIVERY_MODE_TEST,
    DELIVERY_STATUS_PENDING,
    Delivery,
)
from hocwacht.models.destination import Destination
from hocwacht.models.event import Event
from hocwacht.models.outbox_event import OutboxEvent
from hocwacht.models.replay_request import ReplayRequest
from hocwacht.repositories import (
    delivery_repo,
    destination_repo,
    event_repo,
    outbox_repo,
    replay_request_repo,
)
from hocwacht.services.audit import audit_service
from hocwacht.services.audit.audit_service import AuditAction

OUTBOX_AGGREGATE_TYPE = "delivery"
OUTBOX_EVENT_TYPE_REPLAY = "delivery.scheduled"
OUTBOX_EVENT_TYPE_TEST = "delivery.test"
_IDEMPOTENCY_KEY_MAX_LENGTH = 255


@dataclass(frozen=True, slots=True)
class ReplayOutcome:
    """Result of a replay request."""

    delivery: Delivery
    created: bool


def _normalise_key(idempotency_key: str | None) -> str | None:
    if idempotency_key is None:
        return None
    key = idempotency_key.strip()
    if not key:
        return None
    if len(key) > _IDEMPOTENCY_KEY_MAX_LENGTH:
        raise HocwachtError(
            "Idempotency-Key is too long",
            code="invalid_idempotency_key",
            status_code=400,
        )
    return key


def _request_hash(event_id: UUID, destination_id: UUID, mode: str) -> str:
    payload = json.dumps(
        {
            "event_id": str(event_id),
            "destination_id": str(destination_id),
            "mode": mode,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


async def _load_event_and_destination(
    session: AsyncSession,
    *,
    org_id: UUID,
    event_id: UUID,
    destination_id: UUID,
) -> tuple[Event, Destination]:
    event = await event_repo.get_for_org(session, org_id, event_id)
    if event is None:
        raise NotFoundError("Event not found")

    destination = await destination_repo.get_for_org(session, org_id, destination_id)
    if destination is None:
        # Soft-deleted destinations are treated as missing so replay never
        # silently bypasses the disabled state.
        raise NotFoundError("Destination not found")
    return event, destination


async def replay_event(
    session: AsyncSession,
    *,
    principal: Principal,
    event_id: UUID,
    destination_id: UUID,
    idempotency_key: str | None = None,
) -> ReplayOutcome:
    """Create one replay delivery, optionally idempotently."""
    event, _destination = await _load_event_and_destination(
        session,
        org_id=principal.org_id,
        event_id=event_id,
        destination_id=destination_id,
    )
    key = _normalise_key(idempotency_key)
    request_hash = _request_hash(event_id, destination_id, DELIVERY_MODE_REPLAY)

    if key is not None:
        existing = await replay_request_repo.get_by_key(session, principal.org_id, key)
        if existing is not None:
            return await _reuse_or_conflict(
                session,
                org_id=principal.org_id,
                existing=existing,
                request_hash=request_hash,
            )

    original = await delivery_repo.get_latest_replay_source(
        session, principal.org_id, event_id, destination_id
    )
    delivery = Delivery(
        org_id=principal.org_id,
        event_id=event_id,
        destination_id=destination_id,
        routing_rule_id=original.routing_rule_id if original is not None else None,
        replay_of_delivery_id=original.id if original is not None else None,
        delivery_mode=DELIVERY_MODE_REPLAY,
        status=DELIVERY_STATUS_PENDING,
    )
    delivery_repo.add(session, delivery)
    await session.flush()

    if key is not None:
        replay_request_repo.add(
            session,
            ReplayRequest(
                org_id=principal.org_id,
                idempotency_key=key,
                request_hash=request_hash,
                mode=DELIVERY_MODE_REPLAY,
                event_id=event_id,
                destination_id=destination_id,
                delivery_id=delivery.id,
            ),
        )
        try:
            await session.flush()
        except IntegrityError:
            # Another request won the unique (org_id, idempotency_key) race.
            # Discard this attempt and return the delivery the winner stored.
            await session.rollback()
            existing = await replay_request_repo.get_by_key(
                session, principal.org_id, key
            )
            if existing is None:
                raise
            return await _reuse_or_conflict(
                session,
                org_id=principal.org_id,
                existing=existing,
                request_hash=request_hash,
            )

    outbox_repo.add(
        session,
        OutboxEvent(
            org_id=principal.org_id,
            aggregate_type=OUTBOX_AGGREGATE_TYPE,
            aggregate_id=delivery.id,
            event_type=OUTBOX_EVENT_TYPE_REPLAY,
            payload={
                "delivery_id": str(delivery.id),
                "event_id": str(event_id),
                "destination_id": str(destination_id),
                "delivery_mode": DELIVERY_MODE_REPLAY,
                "replay_of_delivery_id": (
                    str(original.id) if original is not None else None
                ),
            },
        ),
    )

    audit_service.record(
        principal,
        session,
        action=AuditAction.EVENT_REPLAYED,
        resource_type="event",
        resource_id=event.id,
        metadata={
            "event_id": str(event.id),
            "destination_id": str(destination_id),
            "delivery_id": str(delivery.id),
            "replay_of_delivery_id": (
                str(original.id) if original is not None else None
            ),
            "idempotency_key": key,
        },
    )
    await session.commit()
    return ReplayOutcome(delivery=delivery, created=True)


async def _reuse_or_conflict(
    session: AsyncSession,
    *,
    org_id: UUID,
    existing: ReplayRequest,
    request_hash: str,
) -> ReplayOutcome:
    if existing.request_hash != request_hash:
        raise ConflictError(
            "Idempotency-Key was already used for a different replay request",
            details={"idempotency_key": existing.idempotency_key},
        )

    delivery = await delivery_repo.get_for_org(session, org_id, existing.delivery_id)
    if delivery is None:
        raise NotFoundError("Replay delivery not found")
    return ReplayOutcome(delivery=delivery, created=False)


async def request_test_delivery(
    session: AsyncSession,
    *,
    principal: Principal,
    event_id: UUID,
    destination_id: UUID,
) -> Delivery:
    """Create a test delivery that the worker will acknowledge without sending."""
    event, _destination = await _load_event_and_destination(
        session,
        org_id=principal.org_id,
        event_id=event_id,
        destination_id=destination_id,
    )

    delivery = Delivery(
        org_id=principal.org_id,
        event_id=event_id,
        destination_id=destination_id,
        routing_rule_id=None,
        replay_of_delivery_id=None,
        delivery_mode=DELIVERY_MODE_TEST,
        status=DELIVERY_STATUS_PENDING,
    )
    delivery_repo.add(session, delivery)
    await session.flush()

    outbox_repo.add(
        session,
        OutboxEvent(
            org_id=principal.org_id,
            aggregate_type=OUTBOX_AGGREGATE_TYPE,
            aggregate_id=delivery.id,
            event_type=OUTBOX_EVENT_TYPE_TEST,
            payload={
                "delivery_id": str(delivery.id),
                "event_id": str(event_id),
                "destination_id": str(destination_id),
                "delivery_mode": DELIVERY_MODE_TEST,
            },
        ),
    )

    audit_service.record(
        principal,
        session,
        action=AuditAction.EVENT_TEST_DELIVERY_REQUESTED,
        resource_type="event",
        resource_id=event.id,
        metadata={
            "event_id": str(event.id),
            "destination_id": str(destination_id),
            "delivery_id": str(delivery.id),
        },
    )
    await session.commit()
    return delivery
