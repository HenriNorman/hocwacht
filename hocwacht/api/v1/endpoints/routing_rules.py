"""Routing rule endpoints."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from hocwacht.api.auth import PrincipalDep
from hocwacht.api.deps import DbSession, RedisClient
from hocwacht.core.etag import format_etag, parse_if_match
from hocwacht.core.exceptions import (
    HocwachtError,
    NotFoundError,
    PreconditionFailedError,
)
from hocwacht.core.policy import Permission, require_permission
from hocwacht.models.routing_rule import RoutingRule
from hocwacht.repositories import (
    destination_repo,
    routing_rule_repo,
    source_repo,
)
from hocwacht.schemas.routing_rule import (
    RoutingRuleCreate,
    RoutingRuleList,
    RoutingRuleRead,
    RoutingRuleUpdate,
)
from hocwacht.services.audit import audit_service
from hocwacht.services.audit.audit_service import AuditAction
from hocwacht.services.routing import rule_cache

router = APIRouter(prefix="/routing-rules", tags=["routing-rules"])

IfMatch = Annotated[str | None, Header(alias="If-Match")]


def _set_etag(response: Response, version: int) -> None:
    response.headers["ETag"] = format_etag(version)


def _to_read(rule: RoutingRule) -> RoutingRuleRead:
    return RoutingRuleRead(
        id=rule.id,
        name=rule.name,
        source_id=rule.source_id,
        destination_id=rule.destination_id,
        event_type_pattern=rule.event_type_pattern,
        conditions=list(rule.conditions or []),
        priority=rule.priority,
        stop_on_match=rule.stop_on_match,
        enabled=rule.enabled,
        version=rule.version,
        created_at=rule.created_at,
        updated_at=rule.updated_at,
    )


async def _validate_references(
    session: AsyncSession,
    org_id: UUID,
    *,
    source_id: UUID | None,
    destination_id: UUID,
) -> None:
    """Ensure source and destination belong to the caller's organization."""
    destination = await destination_repo.get_for_org(session, org_id, destination_id)
    if destination is None:
        raise HocwachtError(
            "Destination does not exist in this organization",
            code="invalid_destination",
            status_code=422,
        )

    if source_id is not None:
        source = await source_repo.get_for_org(session, org_id, source_id)
        if source is None:
            raise HocwachtError(
                "Source does not exist in this organization",
                code="invalid_source",
                status_code=422,
            )


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=RoutingRuleRead,
    summary="Create a routing rule",
)
async def create_routing_rule(
    payload: RoutingRuleCreate,
    principal: PrincipalDep,
    session: DbSession,
    redis: RedisClient,
    response: Response,
) -> RoutingRuleRead:
    """Create a rule that routes matching events to one destination."""
    require_permission(principal, Permission.RULES_MANAGE)

    await _validate_references(
        session,
        principal.org_id,
        source_id=payload.source_id,
        destination_id=payload.destination_id,
    )

    rule = RoutingRule(
        org_id=principal.org_id,
        source_id=payload.source_id,
        destination_id=payload.destination_id,
        name=payload.name,
        event_type_pattern=payload.event_type_pattern,
        conditions=[
            condition.model_dump(mode="json") for condition in payload.conditions
        ],
        priority=payload.priority,
        stop_on_match=payload.stop_on_match,
        enabled=payload.enabled,
    )
    routing_rule_repo.add(session, rule)
    await session.flush()

    audit_service.record(
        principal,
        session,
        action=AuditAction.ROUTING_RULE_CREATED,
        resource_type="routing_rule",
        resource_id=rule.id,
        metadata={
            "name": rule.name,
            "destination_id": str(rule.destination_id),
            "source_id": str(rule.source_id) if rule.source_id else None,
            "priority": rule.priority,
        },
    )
    await session.commit()
    await rule_cache.invalidate_for_org(redis, principal.org_id)

    _set_etag(response, rule.version)
    return _to_read(rule)


@router.get(
    "",
    response_model=RoutingRuleList,
    summary="List routing rules in the caller's organization",
)
async def list_routing_rules(
    principal: PrincipalDep,
    session: DbSession,
) -> RoutingRuleList:
    require_permission(principal, Permission.READ)

    rules = await routing_rule_repo.list_for_org(session, principal.org_id)
    return RoutingRuleList(items=[_to_read(rule) for rule in rules], total=len(rules))


@router.get(
    "/{rule_id}",
    response_model=RoutingRuleRead,
    summary="Get a routing rule",
)
async def get_routing_rule(
    rule_id: UUID,
    principal: PrincipalDep,
    session: DbSession,
    response: Response,
) -> RoutingRuleRead:
    require_permission(principal, Permission.READ)

    rule = await routing_rule_repo.get_for_org(session, principal.org_id, rule_id)
    if rule is None:
        raise NotFoundError("Routing rule not found")

    _set_etag(response, rule.version)
    return _to_read(rule)


@router.patch(
    "/{rule_id}",
    response_model=RoutingRuleRead,
    summary="Update a routing rule",
)
async def update_routing_rule(
    rule_id: UUID,
    payload: RoutingRuleUpdate,
    principal: PrincipalDep,
    session: DbSession,
    redis: RedisClient,
    response: Response,
    if_match: IfMatch = None,
) -> RoutingRuleRead:
    """Patch a rule using optimistic concurrency."""
    require_permission(principal, Permission.RULES_MANAGE)

    rule = await routing_rule_repo.get_for_org(session, principal.org_id, rule_id)
    if rule is None:
        raise NotFoundError("Routing rule not found")

    expected_version = parse_if_match(if_match)
    if rule.version != expected_version:
        raise PreconditionFailedError()

    supplied = payload.model_fields_set
    source_id = payload.source_id if "source_id" in supplied else rule.source_id
    destination_id = (
        payload.destination_id if "destination_id" in supplied else rule.destination_id
    )
    if destination_id is None:
        raise HocwachtError(
            "destination_id must not be null",
            code="validation_error",
            status_code=422,
        )

    if "source_id" in supplied or "destination_id" in supplied:
        await _validate_references(
            session,
            principal.org_id,
            source_id=source_id,
            destination_id=destination_id,
        )

    values: dict[str, object] = {}
    if "name" in supplied:
        values["name"] = _require_value(payload.name, "name")
    if "source_id" in supplied:
        values["source_id"] = payload.source_id
    if "destination_id" in supplied:
        values["destination_id"] = destination_id
    if "event_type_pattern" in supplied:
        values["event_type_pattern"] = _require_value(
            payload.event_type_pattern, "event_type_pattern"
        )
    if "conditions" in supplied:
        if payload.conditions is None:
            raise _null_field("conditions")
        values["conditions"] = [
            condition.model_dump(mode="json") for condition in payload.conditions
        ]
    if "priority" in supplied:
        values["priority"] = _require_value(payload.priority, "priority")
    if "stop_on_match" in supplied:
        values["stop_on_match"] = _require_value(payload.stop_on_match, "stop_on_match")
    if "enabled" in supplied:
        values["enabled"] = _require_value(payload.enabled, "enabled")

    changed = await routing_rule_repo.update_with_version(
        session,
        org_id=principal.org_id,
        rule_id=rule_id,
        expected_version=expected_version,
        values=values,
    )
    if not changed:
        raise PreconditionFailedError()

    audit_service.record(
        principal,
        session,
        action=AuditAction.ROUTING_RULE_UPDATED,
        resource_type="routing_rule",
        resource_id=rule_id,
        metadata={"name": rule.name, "fields": sorted(values)},
    )
    await session.commit()
    await rule_cache.invalidate_for_org(redis, principal.org_id)

    updated = await routing_rule_repo.get_for_org(session, principal.org_id, rule_id)
    if updated is None:
        raise NotFoundError("Routing rule not found")

    _set_etag(response, updated.version)
    return _to_read(updated)


@router.delete(
    "/{rule_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Disable a routing rule",
)
async def delete_routing_rule(
    rule_id: UUID,
    principal: PrincipalDep,
    session: DbSession,
    redis: RedisClient,
) -> Response:
    """Soft-delete a rule.  Existing deliveries remain for audit."""
    require_permission(principal, Permission.RULES_MANAGE)

    rule = await routing_rule_repo.get_for_org(session, principal.org_id, rule_id)
    if rule is None:
        raise NotFoundError("Routing rule not found")

    deleted = await routing_rule_repo.soft_delete_with_version(
        session,
        org_id=principal.org_id,
        rule_id=rule_id,
        expected_version=rule.version,
    )
    if not deleted:
        raise PreconditionFailedError()

    audit_service.record(
        principal,
        session,
        action=AuditAction.ROUTING_RULE_DELETED,
        resource_type="routing_rule",
        resource_id=rule_id,
        metadata={"name": rule.name},
    )
    await session.commit()
    await rule_cache.invalidate_for_org(redis, principal.org_id)

    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _require_value(value: object | None, field: str) -> object:
    if value is None:
        raise _null_field(field)
    return value


def _null_field(field: str) -> HocwachtError:
    return HocwachtError(
        f"{field} must not be null",
        code="validation_error",
        status_code=422,
    )
