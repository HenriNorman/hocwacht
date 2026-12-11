"""Short-lived signed tokens for payload downloads.

SeaweedFS accepts presigned URLs but does not enforce their expiry, so the API
issues its own HMAC-signed capability token and streams the object itself.
The token is scoped to one organization and one event and is signed with the
application secret.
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

from hocwacht.core.exceptions import DownloadTokenError
from hocwacht.utils.time import ensure_utc, utcnow

_TOKEN_VERSION = 1


@dataclass(frozen=True, slots=True)
class DownloadClaims:
    """Validated content of a download token."""

    org_id: UUID
    event_id: UUID
    expires_at: datetime


def _sign(secret: str, body: str) -> str:
    return hmac.new(
        secret.encode("utf-8"), body.encode("ascii"), hashlib.sha256
    ).hexdigest()


def issue_download_token(
    *,
    secret: str,
    org_id: UUID,
    event_id: UUID,
    ttl_seconds: int,
    now: datetime | None = None,
) -> str:
    """Return a signed token that expires after ``ttl_seconds``."""
    issued = ensure_utc(now or utcnow())
    expires_at = issued + timedelta(seconds=ttl_seconds)
    payload = {
        "v": _TOKEN_VERSION,
        "org": str(org_id),
        "event": str(event_id),
        "exp": int(expires_at.timestamp()),
    }
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    body = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    return f"{body}.{_sign(secret, body)}"


def verify_download_token(
    *,
    secret: str,
    token: str,
    now: datetime | None = None,
) -> DownloadClaims:
    """Validate a token, raising :class:`DownloadTokenError` when unusable."""
    try:
        body, signature = token.split(".", 1)
    except ValueError as exc:
        raise DownloadTokenError() from exc

    if not hmac.compare_digest(signature, _sign(secret, body)):
        raise DownloadTokenError()

    padding = "=" * (-len(body) % 4)
    try:
        raw = base64.urlsafe_b64decode(body + padding)
        payload = json.loads(raw)
        org_id = UUID(str(payload["org"]))
        event_id = UUID(str(payload["event"]))
        expires_at = datetime.fromtimestamp(int(payload["exp"]), tz=UTC)
    except (
        ValueError,
        KeyError,
        TypeError,
        binascii.Error,
        json.JSONDecodeError,
    ) as exc:
        raise DownloadTokenError() from exc

    current = ensure_utc(now or utcnow())
    if current >= expires_at:
        raise DownloadTokenError("Download link has expired", code="download_expired")
    return DownloadClaims(org_id=org_id, event_id=event_id, expires_at=expires_at)
