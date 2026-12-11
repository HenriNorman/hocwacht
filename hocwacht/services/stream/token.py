"""Short-lived tokens for the live event stream.

``EventSource`` cannot set an ``Authorization`` header, so callers can mint a
short-lived HMAC token scoped to exactly one organization and pass it in the
query string.  The token is signed with the application secret and never grants
access to another tenant's channel.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from hocwacht.core.exceptions import StreamTokenError
from hocwacht.utils.time import ensure_utc, utcnow

_TOKEN_VERSION = 1


@dataclass(frozen=True, slots=True)
class StreamClaims:
    """Validated content of a stream token."""

    org_id: UUID
    expires_at: datetime


def _sign(secret: str, body: str) -> str:
    return hmac.new(
        secret.encode("utf-8"), body.encode("ascii"), hashlib.sha256
    ).hexdigest()


def issue_stream_token(
    *,
    secret: str,
    org_id: UUID,
    ttl_seconds: int,
    now: datetime | None = None,
) -> str:
    """Return a signed token scoped to ``org_id`` that expires after ``ttl``."""
    issued = ensure_utc(now or utcnow())
    expires_at = issued + timedelta(seconds=ttl_seconds)
    payload = {
        "v": _TOKEN_VERSION,
        "org": str(org_id),
        "exp": int(expires_at.timestamp()),
    }
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    body = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    return f"{body}.{_sign(secret, body)}"


def verify_stream_token(
    *,
    secret: str,
    token: str,
    now: datetime | None = None,
) -> StreamClaims:
    """Validate a token, raising :class:`StreamTokenError` when unusable."""
    try:
        body, signature = token.split(".", 1)
    except ValueError as exc:
        raise StreamTokenError() from exc

    if not hmac.compare_digest(signature, _sign(secret, body)):
        raise StreamTokenError()

    padding = "=" * (-len(body) % 4)
    try:
        raw = base64.urlsafe_b64decode(body + padding)
        payload = json.loads(raw)
        org_id = UUID(str(payload["org"]))
        expires_at = datetime.fromtimestamp(int(payload["exp"]), tz=UTC)
    except (
        ValueError,
        KeyError,
        TypeError,
        binascii.Error,
        json.JSONDecodeError,
    ) as exc:
        raise StreamTokenError() from exc

    current = ensure_utc(now or utcnow())
    if current >= expires_at:
        raise StreamTokenError("Stream token has expired", code="stream_expired")
    return StreamClaims(org_id=org_id, expires_at=expires_at)
