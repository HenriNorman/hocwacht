"""Webhook source endpoints."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Response, status

from hocwacht.api.auth import PrincipalDep
from hocwacht.api.deps import DbSession, EncryptionDep
from hocwacht.core.etag import format_etag, parse_if_match
from hocwacht.core.exceptions import (
    HocwachtError,
    NotFoundError,
    PreconditionFailedError,
)
from hocwacht.core.policy import Permission, require_permission
from hocwacht.repositories import source_repo
from hocwacht.schemas.source import (
    SourceCreate,
    SourceCreated,
    SourceList,
    SourceRead,
    SourceSecretRotated,
    SourceUpdate,
)
from hocwacht.services.audit import audit_service
from hocwacht.services.audit.audit_service import AuditAction
from hocwacht.services.sources import source_service
from hocwacht.utils.time import utcnow

router = APIRouter(prefix="/sources", tags=["sources"])

IfMatch = Annotated[str | None, Header(alias="If-Match")]


def _set_etag(response: Response, version: int) -> None:
    response.headers["ETag"] = format_etag(version)


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=SourceCreated,
    summary="Create a webhook source",
)
async def create_source(
    payload: SourceCreate,
    principal: PrincipalDep,
    session: DbSession,
    encryption: EncryptionDep,
    response: Response,
) -> SourceCreated:
    """Create a source and return its signing secret exactly once."""
    require_permission(principal, Permission.SOURCES_MANAGE)

    existing_slugs = await source_repo.slugs_for_org(session, principal.org_id)
    source, raw_secret = source_service.create_source(
        org_id=principal.org_id,
        name=payload.name,
        description=payload.description,
        existing_slugs=existing_slugs,
        encryption=encryption,
        max_payload_bytes=payload.max_payload_bytes,
    )
    source_repo.add(session, source)
    await session.flush()

    audit_service.record(
        principal,
        session,
        action=AuditAction.SOURCE_CREATED,
        resource_type="source",
        resource_id=source.id,
        metadata={"name": source.name, "slug": source.slug},
    )
    await session.commit()

    _set_etag(response, source.version)
    read = SourceRead.model_validate(source)
    return SourceCreated(**read.model_dump(), signing_secret=raw_secret)


@router.get(
    "",
    response_model=SourceList,
    summary="List webhook sources in the caller's organization",
)
async def list_sources(
    principal: PrincipalDep,
    session: DbSession,
) -> SourceList:
    require_permission(principal, Permission.READ)
    sources = await source_repo.list_for_org(session, principal.org_id)
    return SourceList(
        items=[SourceRead.model_validate(source) for source in sources],
        total=len(sources),
    )


@router.get(
    "/{source_id}",
    response_model=SourceRead,
    summary="Get a webhook source",
)
async def get_source(
    source_id: UUID,
    principal: PrincipalDep,
    session: DbSession,
    response: Response,
) -> SourceRead:
    require_permission(principal, Permission.READ)
    source = await source_repo.get_for_org(session, principal.org_id, source_id)
    if source is None:
        raise NotFoundError("Source not found")

    _set_etag(response, source.version)
    return SourceRead.model_validate(source)


@router.patch(
    "/{source_id}",
    response_model=SourceRead,
    summary="Update a webhook source",
)
async def update_source(
    source_id: UUID,
    payload: SourceUpdate,
    principal: PrincipalDep,
    session: DbSession,
    response: Response,
    if_match: IfMatch = None,
) -> SourceRead:
    """Patch a source using optimistic concurrency.

    ``If-Match`` is required (428 when absent).  A stale version returns 412.
    """
    require_permission(principal, Permission.SOURCES_MANAGE)

    source = await source_repo.get_for_org(session, principal.org_id, source_id)
    if source is None:
        raise NotFoundError("Source not found")

    expected_version = parse_if_match(if_match)
    if source.version != expected_version:
        raise PreconditionFailedError()

    supplied = payload.model_fields_set
    values: dict[str, object] = {}
    if "name" in supplied:
        if payload.name is None:
            raise HocwachtError(
                "name must not be null",
                code="validation_error",
                status_code=422,
            )
        values["name"] = payload.name
    if "description" in supplied:
        values["description"] = payload.description
    if "max_payload_bytes" in supplied:
        if payload.max_payload_bytes is None:
            raise HocwachtError(
                "max_payload_bytes must not be null",
                code="validation_error",
                status_code=422,
            )
        values["max_payload_bytes"] = payload.max_payload_bytes

    changed = await source_repo.update_with_version(
        session,
        org_id=principal.org_id,
        source_id=source_id,
        expected_version=expected_version,
        values=values,
    )
    if not changed:
        raise PreconditionFailedError()

    audit_service.record(
        principal,
        session,
        action=AuditAction.SOURCE_UPDATED,
        resource_type="source",
        resource_id=source_id,
        metadata={
            "slug": source.slug,
            "fields": sorted(values),
        },
    )
    await session.commit()

    updated = await source_repo.get_for_org(session, principal.org_id, source_id)
    if updated is None:
        raise NotFoundError("Source not found")

    _set_etag(response, updated.version)
    return SourceRead.model_validate(updated)


@router.delete(
    "/{source_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Disable a webhook source",
)
async def delete_source(
    source_id: UUID,
    principal: PrincipalDep,
    session: DbSession,
) -> Response:
    """Soft-delete a source.  Events and deliveries remain for audit."""
    require_permission(principal, Permission.CONFIG_DELETE)

    source = await source_repo.get_for_org(session, principal.org_id, source_id)
    if source is None:
        raise NotFoundError("Source not found")

    source.deleted_at = utcnow()
    source.version += 1

    audit_service.record(
        principal,
        session,
        action=AuditAction.SOURCE_DELETED,
        resource_type="source",
        resource_id=source.id,
        metadata={"name": source.name, "slug": source.slug},
    )
    await session.commit()

    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{source_id}/rotate-secret",
    response_model=SourceSecretRotated,
    summary="Rotate a webhook source signing secret",
)
async def rotate_source_secret(
    source_id: UUID,
    principal: PrincipalDep,
    session: DbSession,
    encryption: EncryptionDep,
    response: Response,
) -> SourceSecretRotated:
    """Replace the source secret and return the new value exactly once."""
    require_permission(principal, Permission.SOURCES_MANAGE)

    source = await source_repo.get_for_org(session, principal.org_id, source_id)
    if source is None:
        raise NotFoundError("Source not found")

    raw_secret = source_service.rotate_source_secret(source, encryption)

    audit_service.record(
        principal,
        session,
        action=AuditAction.SOURCE_SECRET_ROTATED,
        resource_type="source",
        resource_id=source.id,
        metadata={"slug": source.slug, "version": source.version},
    )
    await session.commit()

    _set_etag(response, source.version)
    return SourceSecretRotated(
        id=source.id,
        version=source.version,
        signing_secret=raw_secret,
    )
