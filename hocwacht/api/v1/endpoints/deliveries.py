"""Delivery read endpoints."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter

from hocwacht.api.auth import PrincipalDep
from hocwacht.api.deps import DbSession
from hocwacht.core.exceptions import NotFoundError
from hocwacht.core.policy import Permission, require_permission
from hocwacht.models.delivery import Delivery
from hocwacht.repositories import delivery_attempt_repo, delivery_repo
from hocwacht.schemas.delivery import (
    DeliveryAttemptList,
    DeliveryAttemptRead,
    DeliveryRead,
)

router = APIRouter(prefix="/deliveries", tags=["deliveries"])


def to_delivery_read(delivery: Delivery) -> DeliveryRead:
    """Map a delivery row to its public representation."""
    return DeliveryRead(
        id=delivery.id,
        event_id=delivery.event_id,
        destination_id=delivery.destination_id,
        routing_rule_id=delivery.routing_rule_id,
        replay_of_delivery_id=delivery.replay_of_delivery_id,
        delivery_mode=delivery.delivery_mode,
        status=delivery.status,
        attempts=delivery.attempts,
        next_attempt_at=delivery.next_attempt_at,
        last_error=delivery.last_error,
        delivered_at=delivery.delivered_at,
        created_at=delivery.created_at,
        updated_at=delivery.updated_at,
    )


def to_attempt_read(attempt: object) -> DeliveryAttemptRead:
    """Map an attempt row to its public representation."""
    return DeliveryAttemptRead.model_validate(attempt, from_attributes=True)


@router.get(
    "/{delivery_id}",
    response_model=DeliveryRead,
    summary="Get a delivery",
)
async def get_delivery(
    delivery_id: UUID,
    principal: PrincipalDep,
    session: DbSession,
) -> DeliveryRead:
    require_permission(principal, Permission.READ)

    delivery = await delivery_repo.get_for_org(session, principal.org_id, delivery_id)
    if delivery is None:
        raise NotFoundError("Delivery not found")
    return to_delivery_read(delivery)


@router.get(
    "/{delivery_id}/attempts",
    response_model=DeliveryAttemptList,
    summary="List a delivery's attempts in order",
)
async def list_delivery_attempts(
    delivery_id: UUID,
    principal: PrincipalDep,
    session: DbSession,
) -> DeliveryAttemptList:
    require_permission(principal, Permission.READ)

    delivery = await delivery_repo.get_for_org(session, principal.org_id, delivery_id)
    if delivery is None:
        raise NotFoundError("Delivery not found")

    attempts = await delivery_attempt_repo.list_for_delivery(
        session, principal.org_id, delivery_id
    )
    return DeliveryAttemptList(
        items=[to_attempt_read(attempt) for attempt in attempts],
        total=len(attempts),
    )
