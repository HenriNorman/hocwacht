"""Tenant test harness.

Creates organizations, users, and API keys directly in the test database so
every feature can reuse the same tenant setup.  The API itself is exercised
through HTTP in the tests.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy.orm import Session

from hocwacht.core.policy import permissions_for_role
from hocwacht.core.security import Role, generate_api_key, hash_api_key
from hocwacht.models.api_key import ApiKey
from hocwacht.models.organization import Organization
from hocwacht.models.user import User
from hocwacht.utils.time import utcnow


@dataclass(frozen=True, slots=True)
class Tenant:
    organization_id: UUID
    user_id: UUID
    api_key_id: UUID
    raw_api_key: str
    prefix: str
    role: Role
    scopes: frozenset[str]


def create_tenant(
    session: Session,
    *,
    name: str,
    slug: str,
    email: str | None = None,
    role: Role | str = Role.OWNER,
    scopes: list[str] | None = None,
    expires_at: datetime | None = None,
    revoked: bool = False,
) -> Tenant:
    """Create an org, user, and API key, returning the tenant handle."""
    resolved_role = Role(role)

    organization = Organization(name=name, slug=slug)
    session.add(organization)
    session.flush()

    user = User(
        org_id=organization.id,
        email=email or f"owner@{slug}.test",
        name=name,
        role=resolved_role.value,
    )
    session.add(user)
    session.flush()

    raw_key, prefix = generate_api_key()
    effective_scopes = (
        frozenset(scopes)
        if scopes is not None
        else frozenset(
            permission.value for permission in permissions_for_role(resolved_role)
        )
    )
    api_key = ApiKey(
        org_id=organization.id,
        user_id=user.id,
        name=f"{slug} key",
        prefix=prefix,
        key_hash=hash_api_key(raw_key),
        scopes=sorted(effective_scopes),
        expires_at=expires_at,
        revoked_at=utcnow() if revoked else None,
    )
    session.add(api_key)
    session.flush()

    return Tenant(
        organization_id=organization.id,
        user_id=user.id,
        api_key_id=api_key.id,
        raw_api_key=raw_key,
        prefix=prefix,
        role=resolved_role,
        scopes=effective_scopes,
    )


def auth_header(tenant: Tenant) -> dict[str, str]:
    """Return an Authorization header for ``tenant``."""
    return {"Authorization": f"Bearer {tenant.raw_api_key}"}
