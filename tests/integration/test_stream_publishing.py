"""Verify that ingestion and delivery transitions reach the org's channel."""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

import httpx
import redis as redis_sync
from fastapi.testclient import TestClient
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from hocwacht.core.config import Settings
from hocwacht.core.encryption import encryption_service_for_key
from hocwacht.models.delivery import Delivery
from hocwacht.services.delivery.delivery_executor import execute_delivery
from hocwacht.services.delivery.outbox_dispatcher import dispatch_pending
from hocwacht.services.stream import RedisStreamPublisher, org_channel
from tests.harness.routing import (
    create_destination,
    create_rule,
    create_source,
    event_body,
    send_webhook,
)
from tests.harness.tenancy import Tenant


def _next_event(pubsub: Any, *, timeout: float = 3.0) -> dict[str, Any]:
    deadline = timeout
    while deadline > 0:
        message = pubsub.get_message(ignore_subscribe_messages=True, timeout=0.1)
        if message is None:
            deadline -= 0.1
            continue
        return json.loads(message["data"])
    raise AssertionError("no stream event received")


def _delivery_id(engine: Engine, org_id: UUID) -> UUID:
    with Session(engine) as session:
        delivery = session.scalar(select(Delivery).where(Delivery.org_id == org_id))
        assert delivery is not None
        return delivery.id


def _create_delivery(
    client: TestClient,
    tenant: Tenant,
    engine: Engine,
    *,
    max_attempts: int = 5,
) -> UUID:
    source = create_source(client, tenant)
    destination = create_destination(client, tenant, max_attempts=max_attempts)
    create_rule(client, tenant, destination["id"])
    response = send_webhook(
        client, source, event_body(event_id=f"evt_stream_{max_attempts}")
    )
    assert response.status_code == 202, response.text
    return _delivery_id(engine, tenant.organization_id)


async def _execute(
    session: AsyncSession,
    delivery_id: UUID,
    settings: Settings,
    handler: Any,
    publisher: RedisStreamPublisher,
) -> Any:
    encryption = encryption_service_for_key(settings.encryption_key.get_secret_value())
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        return await execute_delivery(
            session,
            delivery_id=delivery_id,
            settings=settings,
            encryption=encryption,
            client=client,
            publisher=publisher,
        )


def test_webhook_publishes_event_received(
    client: TestClient,
    tenant_factory: Any,
    clean_redis: None,
    test_settings: Settings,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    channel = org_channel(tenant.organization_id)
    subscriber = redis_sync.Redis.from_url(test_settings.redis_url)
    pubsub = subscriber.pubsub()
    pubsub.subscribe(channel)
    try:
        source = create_source(client, tenant)
        response = send_webhook(client, source, event_body(event_id="evt_published"))
        assert response.status_code == 202

        event = _next_event(pubsub)
        assert event["type"] == "event.received"
        assert event["org_id"] == str(tenant.organization_id)
        assert event["data"]["event_id"] == response.json()["event_id"]
    finally:
        pubsub.close()
        subscriber.close()


async def test_outbox_dispatch_publishes_delivery_queued(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
    async_session: AsyncSession,
    test_settings: Settings,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    delivery_id = _create_delivery(client, tenant, db_engine)
    channel = org_channel(tenant.organization_id)
    subscriber = redis_sync.Redis.from_url(test_settings.redis_url)
    pubsub = subscriber.pubsub()
    pubsub.subscribe(channel)
    redis_client = Redis.from_url(test_settings.redis_url, decode_responses=True)
    try:
        await dispatch_pending(
            async_session,
            enqueue=lambda _id: None,
            publisher=RedisStreamPublisher(redis_client),
        )
        event = _next_event(pubsub)
        assert event["type"] == "delivery.queued"
        assert event["data"]["delivery_id"] == str(delivery_id)
    finally:
        await redis_client.aclose()
        pubsub.close()
        subscriber.close()


async def test_executor_publishes_succeeded(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
    async_session: AsyncSession,
    test_settings: Settings,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    delivery_id = _create_delivery(client, tenant, db_engine)
    channel = org_channel(tenant.organization_id)
    subscriber = redis_sync.Redis.from_url(test_settings.redis_url)
    pubsub = subscriber.pubsub()
    pubsub.subscribe(channel)
    redis_client = Redis.from_url(test_settings.redis_url, decode_responses=True)
    publisher = RedisStreamPublisher(redis_client)
    try:
        result = await _execute(
            async_session,
            delivery_id,
            test_settings,
            lambda _request: httpx.Response(200, text="ok"),
            publisher,
        )
        assert result.status == "delivered"
        event = _next_event(pubsub)
        assert event["type"] == "delivery.succeeded"
        assert event["data"]["delivery_id"] == str(delivery_id)
        assert event["data"]["status"] == "delivered"
    finally:
        await redis_client.aclose()
        pubsub.close()
        subscriber.close()


async def test_executor_publishes_failed(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
    async_session: AsyncSession,
    test_settings: Settings,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    delivery_id = _create_delivery(client, tenant, db_engine)
    channel = org_channel(tenant.organization_id)
    subscriber = redis_sync.Redis.from_url(test_settings.redis_url)
    pubsub = subscriber.pubsub()
    pubsub.subscribe(channel)
    redis_client = Redis.from_url(test_settings.redis_url, decode_responses=True)
    publisher = RedisStreamPublisher(redis_client)
    try:
        result = await _execute(
            async_session,
            delivery_id,
            test_settings,
            lambda _request: httpx.Response(400, text="bad request"),
            publisher,
        )
        assert result.status == "failed"
        event = _next_event(pubsub)
        assert event["type"] == "delivery.failed"
        assert event["data"]["delivery_id"] == str(delivery_id)
        assert event["data"]["status"] == "failed"
    finally:
        await redis_client.aclose()
        pubsub.close()
        subscriber.close()


async def test_executor_publishes_dead_lettered(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
    async_session: AsyncSession,
    test_settings: Settings,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    delivery_id = _create_delivery(client, tenant, db_engine, max_attempts=1)
    channel = org_channel(tenant.organization_id)
    subscriber = redis_sync.Redis.from_url(test_settings.redis_url)
    pubsub = subscriber.pubsub()
    pubsub.subscribe(channel)
    redis_client = Redis.from_url(test_settings.redis_url, decode_responses=True)
    publisher = RedisStreamPublisher(redis_client)
    try:
        result = await _execute(
            async_session,
            delivery_id,
            test_settings,
            lambda _request: httpx.Response(500, text="boom"),
            publisher,
        )
        assert result.status == "dead_lettered"
        event = _next_event(pubsub)
        assert event["type"] == "delivery.dead_lettered"
        assert event["data"]["delivery_id"] == str(delivery_id)
        assert event["data"]["reason"] == "max_attempts"
    finally:
        await redis_client.aclose()
        pubsub.close()
        subscriber.close()
