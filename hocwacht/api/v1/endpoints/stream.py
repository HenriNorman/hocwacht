"""Live event stream (SSE) and short-lived token endpoints.

Authentication accepts either the normal bearer API key or a short-lived
stream token in the ``token`` query parameter.  The organization always comes
from the credential, never from request input, so cross-tenant subscriptions
are impossible.
"""

from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Annotated
from uuid import UUID

import structlog
from fastapi import APIRouter, Query, Request
from fastapi.responses import StreamingResponse
from redis.exceptions import RedisError
from sqlalchemy.ext.asyncio import AsyncSession

from hocwacht.api.auth import PrincipalDep, bearer_scheme, get_principal
from hocwacht.api.deps import AppSettings
from hocwacht.core.exceptions import AuthenticationError, HocwachtError
from hocwacht.core.policy import Permission, require_permission
from hocwacht.repositories import organization_repo
from hocwacht.schemas.stream import StreamToken
from hocwacht.services.stream import (
    issue_stream_token,
    org_channel,
    stream_events,
    verify_stream_token,
)
from hocwacht.utils.time import utcnow

logger = structlog.get_logger(__name__)

router = APIRouter(prefix="/stream", tags=["stream"])

_DEPENDENCY_UNAVAILABLE = "A required application dependency is not available"
_UNAUTHORIZED_MESSAGE = "Invalid or missing API key"
_SSE_HEADERS = {
    "Cache-Control": "no-cache",
    "Connection": "keep-alive",
    "X-Accel-Buffering": "no",
}


def _unauthorized() -> AuthenticationError:
    return AuthenticationError(
        _UNAUTHORIZED_MESSAGE, headers={"WWW-Authenticate": "Bearer"}
    )


async def _authenticate_stream_org(
    request: Request,
    session: AsyncSession,
    settings: AppSettings,
    token: str | None,
) -> UUID:
    """Resolve the tenant for a stream connection.

    A bearer API key takes precedence; otherwise a short-lived stream token is
    verified.  The returned organization ID is always the only channel the
    caller may subscribe to.
    """
    credentials = await bearer_scheme(request)
    if credentials is not None and credentials.credentials:
        principal = await get_principal(request, session, credentials)
        require_permission(principal, Permission.READ)
        return principal.org_id

    if not token:
        raise _unauthorized()

    claims = verify_stream_token(
        secret=settings.secret_key.get_secret_value(),
        token=token,
    )
    organization = await organization_repo.get_by_id(session, claims.org_id)
    if organization is None or not organization.is_active:
        raise _unauthorized()
    return organization.id


@router.post(
    "/token",
    response_model=StreamToken,
    summary="Mint a short-lived token for the live event stream",
)
async def create_stream_token(
    principal: PrincipalDep,
    settings: AppSettings,
) -> StreamToken:
    """Return a token that can be passed to EventSource as ``?token=``."""
    require_permission(principal, Permission.READ)

    now = utcnow()
    expires_at = now + timedelta(seconds=settings.stream_token_ttl_seconds)
    token = issue_stream_token(
        secret=settings.secret_key.get_secret_value(),
        org_id=principal.org_id,
        ttl_seconds=settings.stream_token_ttl_seconds,
        now=now,
    )
    return StreamToken(
        token=token,
        expires_at=expires_at,
        expires_in_seconds=settings.stream_token_ttl_seconds,
    )


@router.get(
    "/events",
    summary="Stream live delivery state transitions as server-sent events",
    response_class=StreamingResponse,
)
async def stream_events_endpoint(
    request: Request,
    settings: AppSettings,
    token: Annotated[str | None, Query()] = None,
) -> StreamingResponse:
    """Subscribe to the caller's organization stream.

    ``EventSource`` cannot send an ``Authorization`` header, so clients that
    use it should mint ``POST /v1/stream/token`` and pass the result in the
    ``token`` query parameter.  Regular clients may send a bearer API key.
    """
    factory = getattr(request.app.state, "db_session_factory", None)
    if factory is None:
        raise HocwachtError(
            _DEPENDENCY_UNAVAILABLE,
            code="dependency_unavailable",
            status_code=503,
        )

    # Resolve authentication before the response starts so failures are normal
    # JSON errors.  Closing the session here also avoids holding a database
    # connection for the lifetime of the stream.
    async with factory() as session:
        org_id = await _authenticate_stream_org(request, session, settings, token)

    redis = getattr(request.app.state, "redis", None)
    if redis is None:
        raise HocwachtError(
            _DEPENDENCY_UNAVAILABLE,
            code="dependency_unavailable",
            status_code=503,
        )

    channel = org_channel(org_id)
    pubsub = redis.pubsub()
    try:
        await pubsub.subscribe(channel)
    except RedisError as exc:
        with contextlib.suppress(Exception):
            await pubsub.aclose()
        raise HocwachtError(
            "The live stream is temporarily unavailable",
            code="stream_unavailable",
            status_code=503,
        ) from exc

    async def frames() -> AsyncIterator[str]:
        try:
            async for frame in stream_events(
                pubsub,
                heartbeat_seconds=settings.stream_heartbeat_seconds,
                queue_size=settings.stream_queue_size,
                request=request,
            ):
                yield frame
        finally:
            with contextlib.suppress(Exception):
                await pubsub.unsubscribe(channel)
            with contextlib.suppress(Exception):
                await pubsub.aclose()

    return StreamingResponse(
        frames(),
        media_type="text/event-stream",
        headers=_SSE_HEADERS,
    )
