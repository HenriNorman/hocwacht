"""Routing rule cache tests."""

from __future__ import annotations

import json
from fnmatch import fnmatchcase
from typing import Any
from uuid import uuid4

from redis.exceptions import RedisError

from hocwacht.services.routing import rule_cache

ORG_ID = uuid4()
SOURCE_ID = uuid4()


class FakeRedis:
    def __init__(self, *, fail: bool = False) -> None:
        self.values: dict[str, str] = {}
        self.ttls: dict[str, int | None] = {}
        self.deleted: list[str] = []
        self.fail = fail

    async def get(self, key: str) -> str | None:
        if self.fail:
            raise RedisError("down")
        return self.values.get(key)

    async def set(self, key: str, value: str, ex: int | None = None) -> bool:
        if self.fail:
            raise RedisError("down")
        self.values[key] = value
        self.ttls[key] = ex
        return True

    async def scan_iter(self, match: str | None = None, count: int | None = None):
        del count
        if self.fail:
            raise RedisError("down")
        for key in list(self.values):
            if match is None or fnmatchcase(key, match):
                yield key

    async def delete(self, *keys: str) -> int:
        if self.fail:
            raise RedisError("down")
        removed = 0
        for key in keys:
            self.deleted.append(key)
            if self.values.pop(key, None) is not None:
                removed += 1
        return removed


class FakeSession:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.calls = 0

    async def scalars(self, statement: Any) -> list[Any]:
        self.calls += 1
        if self.fail:
            raise AssertionError("cache hit must not query PostgreSQL")
        return []


def test_cache_key_is_scoped_to_org_and_source() -> None:
    assert (
        rule_cache.cache_key(ORG_ID, SOURCE_ID)
        == f"hocwacht:routing:{ORG_ID}:{SOURCE_ID}"
    )
    assert rule_cache.cache_key(ORG_ID, None) == f"hocwacht:routing:{ORG_ID}:all"


async def test_get_active_rules_returns_the_cached_value() -> None:
    redis = FakeRedis()
    cached = [{"id": "rule-1", "destination_id": "dest-1"}]
    redis.values[rule_cache.cache_key(ORG_ID, SOURCE_ID)] = json.dumps(cached)
    session = FakeSession(fail=True)

    result = await rule_cache.get_active_rules(
        session,
        redis,
        org_id=ORG_ID,
        source_id=SOURCE_ID,
        ttl_seconds=30,
    )

    assert result == cached
    assert session.calls == 0


async def test_a_cache_miss_queries_postgres_and_sets_a_ttl() -> None:
    redis = FakeRedis()
    session = FakeSession()

    result = await rule_cache.get_active_rules(
        session,
        redis,
        org_id=ORG_ID,
        source_id=SOURCE_ID,
        ttl_seconds=45,
    )

    assert result == []
    assert session.calls == 1
    key = rule_cache.cache_key(ORG_ID, SOURCE_ID)
    assert redis.ttls[key] == 45
    assert json.loads(redis.values[key]) == []


async def test_cache_errors_fall_back_to_postgres() -> None:
    redis = FakeRedis(fail=True)
    session = FakeSession()

    result = await rule_cache.get_active_rules(
        session,
        redis,
        org_id=ORG_ID,
        source_id=SOURCE_ID,
        ttl_seconds=30,
    )

    assert result == []
    assert session.calls == 1


async def test_invalidate_removes_only_the_organizations_keys() -> None:
    redis = FakeRedis()
    other_org = uuid4()
    own_one = rule_cache.cache_key(ORG_ID, SOURCE_ID)
    own_two = rule_cache.cache_key(ORG_ID, None)
    foreign = rule_cache.cache_key(other_org, SOURCE_ID)
    redis.values.update({own_one: "[]", own_two: "[]", foreign: "[]"})

    await rule_cache.invalidate_for_org(redis, ORG_ID)

    assert own_one not in redis.values
    assert own_two not in redis.values
    assert foreign in redis.values


async def test_invalidate_is_fail_open() -> None:
    await rule_cache.invalidate_for_org(FakeRedis(fail=True), ORG_ID)
