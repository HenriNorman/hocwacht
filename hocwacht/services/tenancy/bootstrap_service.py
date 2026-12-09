"""Organization bootstrap.

Creates one organization, one owner user, and one API key in a single
transaction.  Used by ``scripts/bootstrap_org.py``; not exposed as an HTTP
endpoint.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from hocwacht.core.context import Principal
from hocwacht.core.exceptions import ConflictError
from hocwacht.core.policy import Permission, permissions_for_role
from hocwacht.core.security import ActorType, Role
from hocwacht.models.api_key import ApiKey
from hocwacht.models.organization import Organization
from hocwacht.models.user import User
from hocwacht.repositories import organization_repo
from hocwacht.services.audit.audit_service import AuditAction, record
from hocwacht.services.tenancy.api_key_service import issue_api_key


@dataclass(frozen=True, slots=True)
class BootstrapResult:
    organization: Organization
    user: User
    api_key: ApiKey
    raw_key: str


async def bootstrap_organization(
    session: AsyncSession,
    *,
    org_name: str,
    org_slug: str,
    email: str,
    user_name: str | None = None,
    role: Role = Role.OWNER,
    key_name: str = "bootstrap",
    scopes: Iterable[str] | None = None,
    expires_at: datetime | None = None,
) -> BootstrapResult:
    """Create an organization, its first user, and its first API key.

    The caller owns the transaction and must commit.
    """
    if await organization_repo.get_by_slug(session, org_slug) is not None:
        raise ConflictError(f"Organization slug already exists: {org_slug}")

    organization = Organization(name=org_name, slug=org_slug)
    session.add(organization)
    await session.flush()

    resolved_role = Role(role)
    user = User(
        org_id=organization.id,
        email=email,
        name=user_name,
        role=resolved_role.value,
    )
    session.add(user)
    await session.flush()

    if scopes is None:
        effective_scopes = frozenset(
            permission.value for permission in permissions_for_role(resolved_role)
        )
    else:
        effective_scopes = frozenset(scopes)

    issued = issue_api_key(
        org_id=organization.id,
        user_id=user.id,
        name=key_name,
        scopes=effective_scopes,
        expires_at=expires_at,
    )
    session.add(issued.model)
    await session.flush()

    system_context = Principal(
        request_id="bootstrap",
        org_id=organization.id,
        actor_type=ActorType.SYSTEM,
        actor_id=organization.id,
        role=resolved_role,
        scopes=frozenset(permission.value for permission in Permission),
    )
    record(
        system_context,
        session,
        action=AuditAction.ORGANIZATION_CREATED,
        resource_type="organization",
        resource_id=organization.id,
        metadata={"slug": organization.slug, "name": organization.name},
    )
    record(
        system_context,
        session,
        action=AuditAction.USER_CREATED,
        resource_type="user",
        resource_id=user.id,
        metadata={"email": user.email, "role": user.role},
    )
    record(
        system_context,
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

    return BootstrapResult(
        organization=organization,
        user=user,
        api_key=issued.model,
        raw_key=issued.raw_key,
    )
