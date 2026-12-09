"""Principal introspection endpoint."""

from __future__ import annotations

from fastapi import APIRouter

from hocwacht.api.auth import PrincipalDep
from hocwacht.api.deps import DbSession
from hocwacht.core.exceptions import NotFoundError
from hocwacht.repositories import organization_repo, user_repo
from hocwacht.schemas.principal import (
    OrganizationSummary,
    PrincipalRead,
    UserSummary,
)

router = APIRouter(tags=["tenancy"])


@router.get(
    "/principal",
    response_model=PrincipalRead,
    summary="Describe the authenticated principal",
)
async def read_principal(
    principal: PrincipalDep,
    session: DbSession,
) -> PrincipalRead:
    organization = await organization_repo.get_by_id(session, principal.org_id)
    if organization is None:
        raise NotFoundError("Organization not found")

    user = (
        await user_repo.get_by_id(session, principal.user_id)
        if principal.user_id is not None
        else None
    )

    return PrincipalRead(
        request_id=principal.request_id,
        org=OrganizationSummary.model_validate(organization),
        actor_type=principal.actor_type.value,
        actor_id=principal.actor_id,
        role=principal.role.value,
        scopes=sorted(principal.scopes),
        user=UserSummary.model_validate(user) if user is not None else None,
    )
