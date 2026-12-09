"""Short-lived cache for active routing rules.

Ingestion reads rules on every webhook, so the compiled rule set is cached in
Redis per organization and source.  A cache failure is never fatal: the caller
falls back to PostgreSQL.  Rule writes invalidate every cached source for the
organization.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from redis.exceptions import RedisError
from sqlalchemy.ext.asyncio import AsyncSession

from hocwacht.models.routing_rule import RoutingRule
from hocwacht.repositories import routing_rule_repo

_CACHE_PREFIX = "hocwacht:routing"


def cache_key(org_id: UUID, source_id: UUID | None) -> str:
    source = str(source_id) if source_id is not None else "all"
    return f"{_CACHE_PREFIX}:{org_id}:{source}"


def serialize_rule(rule: RoutingRule) -> dict[str, Any]:
    return {
        "id": str(rule.id),
        "source_id": str(rule.source_id) if rule.source_id is not None else None,
        "destination_id": str(rule.destination_id),
        "name": rule.name,
        "event_type_pattern": rule.event_type_pattern,
        "conditions": list(rule.conditions or []),
        "priority": rule.priority,
        "stop_on_match": rule.stop_on_match,
        "enabled": rule.enabled,
    }


async def get_active_rules(
    session: AsyncSession,
    redis: Any,
    *,
    org_id: UUID,
    source_id: UUID,
    ttl_seconds: int,
) -> list[dict[str, Any]]:
    """Return active rules for an event source, using the cache when possible."""
    cached = await _read_cache(redis, org_id, source_id)
    if cached is not None:
        return cached

    rules = await routing_rule_repo.list_active_for_event(session, org_id, source_id)
    serialised = [serialize_rule(rule) for rule in rules]
    await _write_cache(redis, org_id, source_id, serialised, ttl_seconds)
    return serialised


async def invalidate_for_org(redis: Any, org_id: UUID) -> None:
    """Drop every cached rule set for an organization."""
    pattern = f"{_CACHE_PREFIX}:{org_id}:*"
    try:
        keys = [key async for key in redis.scan_iter(match=pattern, count=100)]
        if keys:
            await redis.delete(*keys)
    except RedisError:
        return
    except Exception:  # noqa: BLE001 - cache invalidation must not fail a write
        return


async def _read_cache(
    redis: Any, org_id: UUID, source_id: UUID
) -> list[dict[str, Any]] | None:
    import json

    try:
        raw = await redis.get(cache_key(org_id, source_id))
    except RedisError:
        return None
    except Exception:  # noqa: BLE001 - fall back to PostgreSQL
        return None
    if raw is None:
        return None
    try:
        decoded = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if not isinstance(decoded, list):
        return None
    return decoded


async def _write_cache(
    redis: Any,
    org_id: UUID,
    source_id: UUID,
    rules: list[dict[str, Any]],
    ttl_seconds: int,
) -> None:
    import json

    try:
        await redis.set(
            cache_key(org_id, source_id),
            json.dumps(rules),
            ex=ttl_seconds,
        )
    except RedisError:
        return
    except Exception:  # noqa: BLE001 - cache writes are best effort
        return
