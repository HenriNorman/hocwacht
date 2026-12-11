"""Delivery destination endpoints."""

from __future__ import annotations

from typing import Annotated, TypeVar
from uuid import UUID

from fastapi import APIRouter, Header, Response, status

from hocwacht.api.auth import PrincipalDep
from hocwacht.api.deps import AppSettings, DbSession, EncryptionDep
from hocwacht.core.encryption import EncryptionService
from hocwacht.core.etag import format_etag, parse_if_match
from hocwacht.core.exceptions import (
    HocwachtError,
    NotFoundError,
    PreconditionFailedError,
)
from hocwacht.core.policy import Permission, require_permission
from hocwacht.core.url_safety import validate_destination_url
from hocwacht.models.destination import Destination
from hocwacht.repositories import destination_repo
from hocwacht.schemas.destination import (
    DestinationCreate,
    DestinationList,
    DestinationRead,
    DestinationUpdate,
)
from hocwacht.services.audit import audit_service
from hocwacht.services.audit.audit_service import AuditAction
from hocwacht.services.destinations import destination_service
from hocwacht.utils.time import utcnow

router = APIRouter(prefix="/destinations", tags=["destinations"])

IfMatch = Annotated[str | None, Header(alias="If-Match")]


def _set_etag(response: Response, version: int) -> None:
    response.headers["ETag"] = format_etag(version)


def _to_read(
    destination: Destination, encryption: EncryptionService
) -> DestinationRead:
    return DestinationRead(
        id=destination.id,
        name=destination.name,
        url=destination.url,
        method=destination.method,
        timeout_seconds=destination.timeout_seconds,
        retry_policy=destination.retry_policy,
        max_attempts=destination.max_attempts,
        rate_limit_per_minute=destination.rate_limit_per_minute,
        header_names=destination_service.header_names(
            destination.headers_encrypted, encryption
        ),
        version=destination.version,
        created_at=destination.created_at,
        updated_at=destination.updated_at,
    )


async def _validate_url(url: str, settings: AppSettings) -> str:
    return await validate_destination_url(
        url,
        allow_hosts=settings.ssrf_allow_host_set,
        allow_private=settings.ssrf_allow_private_targets,
    )


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=DestinationRead,
    summary="Create a delivery destination",
)
async def create_destination(
    payload: DestinationCreate,
    principal: PrincipalDep,
    session: DbSession,
    settings: AppSettings,
    encryption: EncryptionDep,
    response: Response,
) -> DestinationRead:
    """Create a destination after validating its URL against SSRF rules."""
    require_permission(principal, Permission.DESTINATIONS_MANAGE)

    url = await _validate_url(payload.url, settings)
    destination = Destination(
        org_id=principal.org_id,
        name=payload.name,
        url=url,
        method=payload.method.value,
        timeout_seconds=payload.timeout_seconds,
        retry_policy=payload.retry_policy.value,
        max_attempts=payload.max_attempts,
        rate_limit_per_minute=payload.rate_limit_per_minute,
        headers_encrypted=destination_service.encrypt_headers(
            payload.headers, encryption
        ),
    )
    destination_repo.add(session, destination)
    await session.flush()

    audit_service.record(
        principal,
        session,
        action=AuditAction.DESTINATION_CREATED,
        resource_type="destination",
        resource_id=destination.id,
        metadata={
            "name": destination.name,
            "url": destination.url,
            "method": destination.method,
        },
    )
    await session.commit()

    _set_etag(response, destination.version)
    return _to_read(destination, encryption)


@router.get(
    "",
    response_model=DestinationList,
    summary="List delivery destinations in the caller's organization",
)
async def list_destinations(
    principal: PrincipalDep,
    session: DbSession,
    encryption: EncryptionDep,
) -> DestinationList:
    require_permission(principal, Permission.READ)
    destinations = await destination_repo.list_for_org(session, principal.org_id)
    return DestinationList(
        items=[_to_read(destination, encryption) for destination in destinations],
        total=len(destinations),
    )


@router.get(
    "/{destination_id}",
    response_model=DestinationRead,
    summary="Get a delivery destination",
)
async def get_destination(
    destination_id: UUID,
    principal: PrincipalDep,
    session: DbSession,
    encryption: EncryptionDep,
    response: Response,
) -> DestinationRead:
    require_permission(principal, Permission.READ)
    destination = await destination_repo.get_for_org(
        session, principal.org_id, destination_id
    )
    if destination is None:
        raise NotFoundError("Destination not found")

    _set_etag(response, destination.version)
    return _to_read(destination, encryption)


@router.patch(
    "/{destination_id}",
    response_model=DestinationRead,
    summary="Update a delivery destination",
)
async def update_destination(
    destination_id: UUID,
    payload: DestinationUpdate,
    principal: PrincipalDep,
    session: DbSession,
    settings: AppSettings,
    encryption: EncryptionDep,
    response: Response,
    if_match: IfMatch = None,
) -> DestinationRead:
    """Patch a destination using optimistic concurrency."""
    require_permission(principal, Permission.DESTINATIONS_MANAGE)

    destination = await destination_repo.get_for_org(
        session, principal.org_id, destination_id
    )
    if destination is None:
        raise NotFoundError("Destination not found")

    expected_version = parse_if_match(if_match)
    if destination.version != expected_version:
        raise PreconditionFailedError()

    supplied = payload.model_fields_set
    values: dict[str, object] = {}

    if "name" in supplied:
        values["name"] = _require_value(payload.name, "name")
    if "url" in supplied:
        url = _require_value(payload.url, "url")
        values["url"] = await _validate_url(url, settings)
    if "method" in supplied:
        method = _require_value(payload.method, "method")
        values["method"] = method.value
    if "timeout_seconds" in supplied:
        values["timeout_seconds"] = _require_value(
            payload.timeout_seconds, "timeout_seconds"
        )
    if "retry_policy" in supplied:
        retry_policy = _require_value(payload.retry_policy, "retry_policy")
        values["retry_policy"] = retry_policy.value
    if "max_attempts" in supplied:
        values["max_attempts"] = _require_value(payload.max_attempts, "max_attempts")
    if "rate_limit_per_minute" in supplied:
        values["rate_limit_per_minute"] = payload.rate_limit_per_minute
    if "headers" in supplied:
        values["headers_encrypted"] = destination_service.encrypt_headers(
            payload.headers, encryption
        )

    changed = await destination_repo.update_with_version(
        session,
        org_id=principal.org_id,
        destination_id=destination_id,
        expected_version=expected_version,
        values=values,
    )
    if not changed:
        raise PreconditionFailedError()

    audit_service.record(
        principal,
        session,
        action=AuditAction.DESTINATION_UPDATED,
        resource_type="destination",
        resource_id=destination_id,
        metadata={
            "name": destination.name,
            "fields": sorted(values),
        },
    )
    await session.commit()

    updated = await destination_repo.get_for_org(
        session, principal.org_id, destination_id
    )
    if updated is None:
        raise NotFoundError("Destination not found")

    _set_etag(response, updated.version)
    return _to_read(updated, encryption)


@router.delete(
    "/{destination_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Disable a delivery destination",
)
async def delete_destination(
    destination_id: UUID,
    principal: PrincipalDep,
    session: DbSession,
) -> Response:
    """Soft-delete a destination.  Events and deliveries remain for audit."""
    require_permission(principal, Permission.CONFIG_DELETE)

    destination = await destination_repo.get_for_org(
        session, principal.org_id, destination_id
    )
    if destination is None:
        raise NotFoundError("Destination not found")

    destination.deleted_at = utcnow()
    destination.version += 1

    audit_service.record(
        principal,
        session,
        action=AuditAction.DESTINATION_DELETED,
        resource_type="destination",
        resource_id=destination.id,
        metadata={"name": destination.name, "url": destination.url},
    )
    await session.commit()

    return Response(status_code=status.HTTP_204_NO_CONTENT)


_T = TypeVar("_T")


def _require_value(value: _T | None, field: str) -> _T:
    if value is None:
        raise HocwachtError(
            f"{field} must not be null",
            code="validation_error",
            status_code=422,
        )
    return value
