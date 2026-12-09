"""API key issuance and revocation helpers."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from hocwacht.core.security import generate_api_key, hash_api_key
from hocwacht.models.api_key import ApiKey
from hocwacht.utils.time import utcnow


@dataclass(frozen=True, slots=True)
class IssuedApiKey:
    """A newly issued key: the model to persist plus the one-time raw value."""

    model: ApiKey
    raw_key: str


def issue_api_key(
    *,
    org_id: UUID,
    user_id: UUID,
    name: str,
    scopes: Iterable[str],
    expires_at: datetime | None = None,
) -> IssuedApiKey:
    """Build a new API key.  The raw value is returned exactly once."""
    raw_key, prefix = generate_api_key()
    model = ApiKey(
        org_id=org_id,
        user_id=user_id,
        name=name,
        prefix=prefix,
        key_hash=hash_api_key(raw_key),
        scopes=sorted(set(scopes)),
        expires_at=expires_at,
    )
    return IssuedApiKey(model=model, raw_key=raw_key)


def revoke_api_key(api_key: ApiKey, *, when: datetime | None = None) -> None:
    """Mark ``api_key`` as revoked.  Idempotent."""
    if api_key.revoked_at is None:
        api_key.revoked_at = when or utcnow()
