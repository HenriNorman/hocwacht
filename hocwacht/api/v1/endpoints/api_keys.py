"""API key management endpoints."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Response, status

from hocwacht.api.auth import PrincipalDep
from hocwacht.api.deps import DbSession
from hocwacht.core.exceptions import (
    AuthenticationError,
    HocwachtError,
    NotFoundError,
    PermissionDeniedError,
)
from hocwacht.core.policy import (
    Permission,
    known_scope_values,
    permissions_for_role,
    require_permission,
)
from hocwacht.repositories import api_key_repo
from hocwacht.schemas.api_key import (
    ApiKeyCreate,
    ApiKeyCreated,
    ApiKeyList,
    ApiKeyRead,
)
from hocwacht.services.audit import audit_service
from hocwacht.services.audit.audit_service import AuditAction
from hocwacht.services.tenancy import api_key_service

router = APIRouter(prefix="/api-keys", tags=["api-keys"])


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=ApiKeyCreated,
    summary="Create an API key",
)
async def create_api_key(
    payload: ApiKeyCreate,
    principal: PrincipalDep,
    session: DbSession,
) -> ApiKeyCreated:
    """Issue a key.  The raw value is returned once and never stored."""
    require_permission(principal, Permission.KEYS_MANAGE)

    allowed_values = {
        permission.value for permission in permissions_for_role(principal.role)
    }
    requested = (
        set(payload.scopes) if payload.scopes is not None else set(allowed_values)
    )

    unknown = requested - known_scope_values()
    if unknown:
        raise HocwachtError(
            "Unknown scope(s): " + ", ".join(sorted(unknown)),
            code="invalid_scope",
            status_code=422,
        )

    if requested - allowed_values:
        raise PermissionDeniedError(
            "Requested scopes exceed the actor's role permissions"
        )

    if principal.user_id is None:
        raise AuthenticationError("An API key must belong to a user")

    issued = api_key_service.issue_api_key(
        org_id=principal.org_id,
        user_id=principal.user_id,
        name=payload.name,
        scopes=requested,
        expires_at=payload.expires_at,
    )
    session.add(issued.model)
    await session.flush()

    audit_service.record(
        principal,
        session,
        action=AuditAction.API_KEY_CREATED,
        resource_type="api_key",
        resource_id=issued.model.id,
        metadata={
            "name": issued.model.name,
            "prefix": issued.model.prefix,
            "scopes": issued.model.scopes,
        },
    )
    # The audit row and the key are committed together.
    await session.commit()

    read = ApiKeyRead.model_validate(issued.model)
    return ApiKeyCreated(**read.model_dump(), key=issued.raw_key)


@router.get(
    "",
    response_model=ApiKeyList,
    summary="List API keys in the caller's organization",
)
async def list_api_keys(
    principal: PrincipalDep,
    session: DbSession,
) -> ApiKeyList:
    require_permission(principal, Permission.KEYS_MANAGE)
    keys = await api_key_repo.list_for_org(session, principal.org_id)
    return ApiKeyList(
        items=[ApiKeyRead.model_validate(key) for key in keys],
        total=len(keys),
    )


@router.delete(
    "/{key_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Revoke an API key",
)
async def revoke_api_key(
    key_id: UUID,
    principal: PrincipalDep,
    session: DbSession,
) -> Response:
    """Revoke a key in the caller's organization.

    Keys belonging to another organization are reported as 404, never 403, so
    their existence is not confirmed.
    """
    require_permission(principal, Permission.KEYS_MANAGE)

    api_key = await api_key_repo.get_for_org(session, principal.org_id, key_id)
    if api_key is None:
        raise NotFoundError("API key not found")

    if api_key.revoked_at is None:
        api_key_service.revoke_api_key(api_key)
        audit_service.record(
            principal,
            session,
            action=AuditAction.API_KEY_REVOKED,
            resource_type="api_key",
            resource_id=api_key.id,
            metadata={"name": api_key.name, "prefix": api_key.prefix},
        )
        await session.commit()

    return Response(status_code=status.HTTP_204_NO_CONTENT)
