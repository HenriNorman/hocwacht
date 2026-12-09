"""Idempotency keys and the Redis fast deduplication path.

The database unique constraint is the final authority.  Redis only avoids the
common duplicate before it reaches PostgreSQL.  If Redis is unavailable the
request proceeds and the database still rejects duplicates.
"""

from __future__ import annotations

import hashlib
from typing import Any
from uuid import UUID

from redis.exceptions import RedisError

IDEMPOTENCY_TTL_SECONDS = 86_400
_MAX_KEY_LENGTH = 255


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _normalise_key(value: str | None) -> str | None:
    if value is None:
        return None
    candidate = value.strip()
    if not candidate:
        return None
    if len(candidate) > _MAX_KEY_LENGTH:
        return _hash(candidate)
    return candidate


def build_idempotency_key(
    *,
    provider_event_id: str | None,
    explicit_key: str | None,
    raw_body: bytes,
) -> str:
    """Choose an idempotency key.

    Precedence: provider event ID, explicit ``Idempotency-Key`` header, then a
    SHA-256 hash of the exact raw body.  Overlong values are hashed so the key
    always fits the database column.
    """
    return (
        _normalise_key(provider_event_id)
        or _normalise_key(explicit_key)
        or hashlib.sha256(raw_body).hexdigest()
    )


def redis_key(org_id: UUID, source_id: UUID, key: str) -> str:
    """Return the Redis key for one idempotency key."""
    return f"hocwacht:idem:{org_id}:{source_id}:{key}"


async def claim_event(redis: Any, *, org_id: UUID, source_id: UUID, key: str) -> bool:
    """Claim an idempotency key in Redis.

    Returns ``True`` when the caller should attempt the database insert.  A
    Redis failure also returns ``True`` so a cache outage cannot stop ingestion;
    the database unique index still prevents duplicates.
    """
    try:
        claimed = await redis.set(
            redis_key(org_id, source_id, key),
            "1",
            nx=True,
            ex=IDEMPOTENCY_TTL_SECONDS,
        )
    except RedisError:
        return True
    return bool(claimed)


async def release_event(redis: Any, *, org_id: UUID, source_id: UUID, key: str) -> None:
    """Release a claim after a non-duplicate failure so a retry can proceed."""
    try:
        await redis.delete(redis_key(org_id, source_id, key))
    except RedisError:
        return
