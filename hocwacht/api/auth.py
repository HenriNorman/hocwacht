"""Authentication dependency.

Resolves a bearer API key to a :class:`Principal`.  All failures return the
same 401 response so callers cannot distinguish a missing key from a revoked,
expired, or unknown one.
"""

from __future__ import annotations

from typing import Annotated

import structlog
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from hocwacht.api.deps import DbSession
from hocwacht.core.context import Principal
from hocwacht.core.exceptions import AuthenticationError
from hocwacht.core.request_context import get_request_id
from hocwacht.core.security import (
    ActorType,
    Role,
    parse_api_key,
    verify_api_key,
)
from hocwacht.repositories import api_key_repo, organization_repo, user_repo
from hocwacht.utils.time import ensure_utc, utcnow

logger = structlog.get_logger(__name__)

bearer_scheme = HTTPBearer(
    auto_error=False,
    description="Hocwacht API key, e.g. `hoc_live_<prefix>_<secret>`",
)

_UNAUTHORIZED_MESSAGE = "Invalid or missing API key"


def _unauthorized() -> AuthenticationError:
    return AuthenticationError(
        _UNAUTHORIZED_MESSAGE, headers={"WWW-Authenticate": "Bearer"}
    )


async def get_principal(
    request: Request,
    session: DbSession,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
) -> Principal:
    """Authenticate the request and build its tenant-scoped principal."""
    if credentials is None or not credentials.credentials:
        raise _unauthorized()

    raw_key = credentials.credentials
    parsed = parse_api_key(raw_key)
    if parsed is None:
        raise _unauthorized()

    api_key = await api_key_repo.get_by_prefix(session, parsed.prefix)
    if api_key is None or not verify_api_key(raw_key, api_key.key_hash):
        raise _unauthorized()

    now = utcnow()
    if api_key.revoked_at is not None:
        raise _unauthorized()
    if api_key.expires_at is not None and ensure_utc(api_key.expires_at) <= now:
        raise _unauthorized()

    user = await user_repo.get_by_id(session, api_key.user_id)
    organization = await organization_repo.get_by_id(session, api_key.org_id)
    if (
        user is None
        or not user.is_active
        or organization is None
        or not organization.is_active
    ):
        raise _unauthorized()

    try:
        role = Role(user.role)
    except ValueError:
        logger.warning(
            "api_key_user_has_unknown_role",
            user_id=str(user.id),
            role=user.role,
        )
        raise _unauthorized() from None

    principal = Principal(
        request_id=get_request_id() or "",
        org_id=organization.id,
        actor_type=ActorType.API_KEY,
        actor_id=api_key.id,
        role=role,
        scopes=frozenset(api_key.scopes or []),
        user_id=user.id,
        api_key_id=api_key.id,
    )
    request.state.principal = principal
    return principal


PrincipalDep = Annotated[Principal, Depends(get_principal)]
