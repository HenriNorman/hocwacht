"""Idempotency key and Redis fast-path tests."""

from __future__ import annotations

import hashlib
from uuid import uuid4

import pytest
from redis.exceptions import RedisError

from hocwacht.services.ingestion.idempotency import (
    IDEMPOTENCY_TTL_SECONDS,
    build_idempotency_key,
    claim_event,
    redis_key,
    release_event,
)

BODY = b'{"id":"evt_1","type":"payment.succeeded"}'


class FakeRedis:
    """Small async stand-in for ``redis.asyncio.Redis``."""

    def __init__(self, *, fail: bool = False) -> None:
        self.values: dict[str, str] = {}
        self.calls: list[tuple[str, dict[str, object]]] = []
        self.deleted: list[str] = []
        self.fail = fail

    async def set(self, key: str, value: str, **kwargs: object) -> bool | None:
        if self.fail:
            raise RedisError("redis is unavailable")
        self.calls.append((key, kwargs))
        if kwargs.get("nx") and key in self.values:
            return None
        self.values[key] = value
        return True

    async def delete(self, key: str) -> int:
        if self.fail:
            raise RedisError("redis is unavailable")
        self.deleted.append(key)
        return 1 if self.values.pop(key, None) is not None else 0


def test_provider_event_id_wins() -> None:
    key = build_idempotency_key(
        provider_event_id="evt_123",
        explicit_key="header-key",
        raw_body=BODY,
    )

    assert key == "evt_123"


def test_explicit_header_is_the_first_fallback() -> None:
    key = build_idempotency_key(
        provider_event_id=None,
        explicit_key="  header-key  ",
        raw_body=BODY,
    )

    assert key == "header-key"


def test_body_hash_is_the_last_resort() -> None:
    key = build_idempotency_key(
        provider_event_id=None, explicit_key=None, raw_body=BODY
    )

    assert key == hashlib.sha256(BODY).hexdigest()


def test_blank_values_fall_through() -> None:
    key = build_idempotency_key(
        provider_event_id="   ", explicit_key="   ", raw_body=BODY
    )

    assert key == hashlib.sha256(BODY).hexdigest()


def test_overlong_keys_are_hashed() -> None:
    key = build_idempotency_key(
        provider_event_id=None, explicit_key="x" * 300, raw_body=BODY
    )

    assert len(key) == 64
    assert key == hashlib.sha256(("x" * 300).encode()).hexdigest()


def test_redis_key_is_scoped_to_org_source_and_key() -> None:
    org_id = uuid4()
    source_id = uuid4()

    assert (
        redis_key(org_id, source_id, "evt_1")
        == f"hocwacht:idem:{org_id}:{source_id}:evt_1"
    )


async def test_claim_event_sets_nx_with_ttl() -> None:
    redis = FakeRedis()
    org_id = uuid4()
    source_id = uuid4()

    first = await claim_event(redis, org_id=org_id, source_id=source_id, key="evt_1")
    second = await claim_event(redis, org_id=org_id, source_id=source_id, key="evt_1")

    assert first is True
    assert second is False
    assert redis.calls[0][0] == redis_key(org_id, source_id, "evt_1")
    assert redis.calls[0][1] == {"nx": True, "ex": IDEMPOTENCY_TTL_SECONDS}


async def test_claim_event_fails_open_when_redis_is_down() -> None:
    redis = FakeRedis(fail=True)

    claimed = await claim_event(redis, org_id=uuid4(), source_id=uuid4(), key="evt_1")

    assert claimed is True


async def test_release_event_deletes_the_key() -> None:
    redis = FakeRedis()
    org_id = uuid4()
    source_id = uuid4()

    await release_event(redis, org_id=org_id, source_id=source_id, key="evt_1")

    assert redis.deleted == [redis_key(org_id, source_id, "evt_1")]


async def test_release_event_ignores_redis_errors() -> None:
    redis = FakeRedis(fail=True)

    # Must not raise: a failed cache cleanup cannot fail the request.
    await release_event(redis, org_id=uuid4(), source_id=uuid4(), key="evt_1")


@pytest.mark.parametrize("value", ["", "   "])
def test_empty_body_hash_is_stable(value: str) -> None:
    assert (
        build_idempotency_key(
            provider_event_id=None,
            explicit_key=None,
            raw_body=value.encode(),
        )
        == hashlib.sha256(value.encode()).hexdigest()
    )
