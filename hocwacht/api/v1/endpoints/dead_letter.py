"""Dead-letter inspection and retry endpoints."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Query, Response, status

from hocwacht.api.auth import PrincipalDep
from hocwacht.api.deps import DbSession
from hocwacht.api.v1.endpoints.deliveries import to_delivery_read
from hocwacht.core.exceptions import NotFoundError
from hocwacht.core.policy import Permission, require_permission
from hocwacht.models.delivery import DELIVERY_STATUS_QUEUED
from hocwacht.models.outbox_event import OutboxEvent
from hocwacht.repositories import (
    dead_letter_repo,
    delivery_repo,
    outbox_repo,
)
from hocwacht.schemas.dead_letter import (
    DeadLetterEntryList,
    DeadLetterEntryRead,
)
from hocwacht.schemas.delivery import DeliveryRead
from hocwacht.services.audit import audit_service
from hocwacht.services.audit.audit_service import AuditAction
from hocwacht.utils.time import utcnow

router = APIRouter(prefix="/dead-letter", tags=["dead-letter"])


def _to_read(entry: object) -> DeadLetterEntryRead:
    return DeadLetterEntryRead.model_validate(entry, from_attributes=True)


@router.get(
    "",
    response_model=DeadLetterEntryList,
    summary="List dead-letter entries in the caller's organization",
)
async def list_dead_letter(
    principal: PrincipalDep,
    session: DbSession,
    limit: int = Query(default=100, ge=1, le=500),
) -> DeadLetterEntryList:
    require_permission(principal, Permission.READ)

    entries = await dead_letter_repo.list_for_org(
        session, principal.org_id, limit=limit
    )
    return DeadLetterEntryList(
        items=[_to_read(entry) for entry in entries],
        total=len(entries),
    )


@router.get(
    "/{entry_id}",
    response_model=DeadLetterEntryRead,
    summary="Get a dead-letter entry",
)
async def get_dead_letter(
    entry_id: UUID,
    principal: PrincipalDep,
    session: DbSession,
) -> DeadLetterEntryRead:
    require_permission(principal, Permission.READ)

    entry = await dead_letter_repo.get_for_org(session, principal.org_id, entry_id)
    if entry is None:
        raise NotFoundError("Dead-letter entry not found")
    return _to_read(entry)


@router.post(
    "/{entry_id}/retry",
    response_model=DeliveryRead,
    summary="Requeue a dead-lettered delivery",
)
async def retry_dead_letter(
    entry_id: UUID,
    principal: PrincipalDep,
    session: DbSession,
) -> DeliveryRead:
    """Reset a delivery and write a durable outbox row for the retry."""
    require_permission(principal, Permission.REPLAY_EXECUTE)

    entry = await dead_letter_repo.get_for_org(session, principal.org_id, entry_id)
    if entry is None:
        raise NotFoundError("Dead-letter entry not found")

    delivery = await delivery_repo.get_for_org(
        session, principal.org_id, entry.delivery_id
    )
    if delivery is None:
        raise NotFoundError("Delivery not found")

    now = utcnow()
    delivery.status = DELIVERY_STATUS_QUEUED
    delivery.attempts = 0
    delivery.next_attempt_at = None
    delivery.locked_at = None
    delivery.last_error = None

    # A fresh event type per dead-letter entry keeps the outbox uniqueness
    # constraint valid across repeated manual retries.
    outbox_repo.add(
        session,
        OutboxEvent(
            org_id=principal.org_id,
            aggregate_type="delivery",
            aggregate_id=delivery.id,
            event_type=f"delivery.retry:{entry.id}",
            payload={
                "delivery_id": str(delivery.id),
                "dead_letter_id": str(entry.id),
                "retried_at": now.isoformat(),
            },
        ),
    )
    await dead_letter_repo.delete(session, entry)

    audit_service.record(
        principal,
        session,
        action=AuditAction.DEAD_LETTER_RETRIED,
        resource_type="delivery",
        resource_id=delivery.id,
        metadata={
            "dead_letter_id": str(entry_id),
            "event_id": str(delivery.event_id),
            "destination_id": str(delivery.destination_id),
        },
    )
    await session.commit()

    return to_delivery_read(delivery)


@router.delete(
    "/{entry_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Dismiss a dead-letter entry",
)
async def delete_dead_letter(
    entry_id: UUID,
    principal: PrincipalDep,
    session: DbSession,
) -> Response:
    """Delete a dead-letter entry without retrying the delivery."""
    require_permission(principal, Permission.CONFIG_DELETE)

    entry = await dead_letter_repo.get_for_org(session, principal.org_id, entry_id)
    if entry is None:
        raise NotFoundError("Dead-letter entry not found")

    delivery_id = entry.delivery_id
    await dead_letter_repo.delete(session, entry)

    audit_service.record(
        principal,
        session,
        action=AuditAction.DEAD_LETTER_DELETED,
        resource_type="delivery",
        resource_id=delivery_id,
        metadata={"dead_letter_id": str(entry_id)},
    )
    await session.commit()

    return Response(status_code=status.HTTP_204_NO_CONTENT)
