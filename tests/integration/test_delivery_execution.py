"""Delivery execution, retry, dead-letter, and retry-scanner tests."""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from hocwacht.core.config import Settings
from hocwacht.core.encryption import encryption_service_for_key
from hocwacht.models.audit_log import AuditLog
from hocwacht.models.dead_letter_entry import DeadLetterEntry
from hocwacht.models.delivery import Delivery
from hocwacht.models.delivery_attempt import DeliveryAttempt
from hocwacht.services.delivery.delivery_executor import execute_delivery
from hocwacht.services.delivery.delivery_scheduler import (
    claim_due_deliveries,
    enqueue_due_deliveries,
)
from hocwacht.utils.time import utcnow
from tests.harness.routing import (
    create_destination,
    create_rule,
    create_source,
    event_body,
    send_webhook,
)
from tests.harness.tenancy import Tenant, auth_header


def _create_delivery(
    client: TestClient,
    tenant: Tenant,
    db_engine: Engine,
    *,
    retry_policy: str = "exponential",
    max_attempts: int = 5,
    headers: dict[str, str] | None = None,
) -> UUID:
    source = create_source(client, tenant)
    destination = create_destination(
        client,
        tenant,
        retry_policy=retry_policy,
        max_attempts=max_attempts,
        headers=headers,
    )
    create_rule(client, tenant, destination["id"])
    response = send_webhook(client, source, event_body(event_id=f"evt_{uuid4().hex}"))
    assert response.status_code == 202, response.text

    with Session(db_engine) as session:
        delivery = session.scalar(
            select(Delivery).where(Delivery.org_id == tenant.organization_id)
        )
        assert delivery is not None
        return delivery.id


def _delivery(db_engine: Engine, delivery_id: UUID) -> Delivery:
    with Session(db_engine) as session:
        row = session.get(Delivery, delivery_id)
        assert row is not None
        return row


def _attempts(db_engine: Engine, delivery_id: UUID) -> list[DeliveryAttempt]:
    with Session(db_engine) as session:
        return list(
            session.scalars(
                select(DeliveryAttempt)
                .where(DeliveryAttempt.delivery_id == delivery_id)
                .order_by(DeliveryAttempt.attempt_number.asc())
            )
        )


def _dead_letters(db_engine: Engine, org_id: UUID) -> list[DeadLetterEntry]:
    with Session(db_engine) as session:
        return list(
            session.scalars(
                select(DeadLetterEntry).where(DeadLetterEntry.org_id == org_id)
            )
        )


def _audit_actions(db_engine: Engine, org_id: UUID) -> list[str]:
    with Session(db_engine) as session:
        return sorted(
            session.scalars(
                select(AuditLog.action).where(
                    AuditLog.org_id == org_id,
                    AuditLog.action.like("delivery.%"),
                )
            )
        )


async def _execute(
    session: AsyncSession,
    delivery_id: UUID,
    settings: Settings,
    handler: Any,
    *,
    now: Any = None,
) -> Any:
    encryption = encryption_service_for_key(settings.encryption_key.get_secret_value())
    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        return await execute_delivery(
            session,
            delivery_id=delivery_id,
            settings=settings,
            encryption=encryption,
            client=client,
            now=now,
        )


async def test_500_500_200_succeeds_on_the_third_attempt(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
    async_session: AsyncSession,
    test_settings: Settings,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    delivery_id = _create_delivery(client, tenant, db_engine)
    statuses = [500, 500, 200]

    def handler(request: httpx.Request) -> httpx.Response:
        status = statuses.pop(0)
        return httpx.Response(status, text=f"response-{status}")

    first = await _execute(async_session, delivery_id, test_settings, handler)
    assert first.status == "pending"
    assert first.outcome == "retryable"

    second = await _execute(async_session, delivery_id, test_settings, handler)
    assert second.status == "pending"

    third = await _execute(async_session, delivery_id, test_settings, handler)
    assert third.status == "delivered"
    assert third.outcome == "success"

    delivery = _delivery(db_engine, delivery_id)
    assert delivery.status == "delivered"
    assert delivery.attempts == 3
    assert delivery.delivered_at is not None
    assert delivery.next_attempt_at is None

    attempts = _attempts(db_engine, delivery_id)
    assert [attempt.attempt_number for attempt in attempts] == [1, 2, 3]
    assert [attempt.response_status_code for attempt in attempts] == [500, 500, 200]
    assert [attempt.outcome for attempt in attempts] == [
        "retryable",
        "retryable",
        "success",
    ]
    assert attempts[0].response_body == "response-500"
    assert attempts[0].duration_ms >= 0
    assert attempts[0].request_url is not None
    assert attempts[0].request_method == "POST"
    assert _audit_actions(db_engine, tenant.organization_id) == [
        "delivery.retry_scheduled",
        "delivery.retry_scheduled",
        "delivery.succeeded",
    ]


async def test_permanent_400_fails_once_without_retry(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
    async_session: AsyncSession,
    test_settings: Settings,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    delivery_id = _create_delivery(client, tenant, db_engine)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, text="bad request")

    result = await _execute(async_session, delivery_id, test_settings, handler)
    assert result.status == "failed"
    assert result.outcome == "permanent"

    delivery = _delivery(db_engine, delivery_id)
    assert delivery.status == "failed"
    assert delivery.attempts == 1
    assert delivery.next_attempt_at is None
    assert delivery.last_error == "HTTP 400"

    attempts = _attempts(db_engine, delivery_id)
    assert len(attempts) == 1
    assert attempts[0].outcome == "permanent"
    assert _dead_letters(db_engine, tenant.organization_id) == []

    # A terminal delivery is not executed again.
    again = await _execute(async_session, delivery_id, test_settings, handler)
    assert again.status == "skipped"
    assert len(_attempts(db_engine, delivery_id)) == 1
    assert _audit_actions(db_engine, tenant.organization_id) == ["delivery.failed"]


async def test_always_500_lands_in_dead_letter_after_max_attempts(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
    async_session: AsyncSession,
    test_settings: Settings,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    delivery_id = _create_delivery(client, tenant, db_engine, max_attempts=3)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="unavailable")

    for _ in range(3):
        await _execute(async_session, delivery_id, test_settings, handler)

    delivery = _delivery(db_engine, delivery_id)
    assert delivery.status == "dead_lettered"
    assert delivery.attempts == 3
    assert delivery.next_attempt_at is None

    entries = _dead_letters(db_engine, tenant.organization_id)
    assert len(entries) == 1
    assert entries[0].delivery_id == delivery_id
    assert entries[0].reason == "max_attempts"
    assert entries[0].attempts == 3
    assert "HTTP 503" in (entries[0].last_error or "")

    assert [
        attempt.attempt_number for attempt in _attempts(db_engine, delivery_id)
    ] == [
        1,
        2,
        3,
    ]

    again = await _execute(async_session, delivery_id, test_settings, handler)
    assert again.status == "skipped"
    assert len(_dead_letters(db_engine, tenant.organization_id)) == 1


async def test_timeout_is_classified_retryable(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
    async_session: AsyncSession,
    test_settings: Settings,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    delivery_id = _create_delivery(client, tenant, db_engine)

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("destination too slow")

    result = await _execute(async_session, delivery_id, test_settings, handler)
    assert result.status == "pending"
    assert result.outcome == "retryable"

    delivery = _delivery(db_engine, delivery_id)
    assert delivery.status == "pending"
    assert delivery.attempts == 1
    assert delivery.next_attempt_at is not None

    attempt = _attempts(db_engine, delivery_id)[0]
    assert attempt.outcome == "retryable"
    assert attempt.response_status_code is None
    assert "ReadTimeout" in (attempt.error_message or "")


async def test_response_body_is_capped_before_storage(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
    async_session: AsyncSession,
    test_settings: Settings,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    delivery_id = _create_delivery(client, tenant, db_engine)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="x" * 10_000)

    await _execute(async_session, delivery_id, test_settings, handler)

    attempt = _attempts(db_engine, delivery_id)[0]
    assert len(attempt.response_body or "") == (
        test_settings.delivery_response_body_limit_bytes
    )


async def test_attempt_numbers_are_unique_per_delivery(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
    async_session: AsyncSession,
    test_settings: Settings,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    delivery_id = _create_delivery(client, tenant, db_engine)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="boom")

    await _execute(async_session, delivery_id, test_settings, handler)

    from sqlalchemy.exc import IntegrityError

    with Session(db_engine) as session:
        session.add(
            DeliveryAttempt(
                org_id=tenant.organization_id,
                delivery_id=delivery_id,
                attempt_number=1,
                outcome="retryable",
                duration_ms=1,
                started_at=utcnow(),
                finished_at=utcnow(),
            )
        )
        with pytest.raises(IntegrityError):
            session.commit()


async def test_destination_headers_are_decrypted_and_sent(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
    async_session: AsyncSession,
    test_settings: Settings,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    delivery_id = _create_delivery(
        client,
        tenant,
        db_engine,
        headers={"Authorization": "Bearer super-secret", "Content-Type": "text/plain"},
    )
    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["authorization"] = request.headers.get("authorization")
        captured["content_type"] = request.headers.get("content-type")
        captured["event_type"] = request.headers.get("x-hocwacht-event-type")
        captured["delivery_id"] = request.headers.get("x-hocwacht-delivery-id")
        captured["body"] = request.content
        return httpx.Response(200, text="ok")

    result = await _execute(async_session, delivery_id, test_settings, handler)

    assert result.status == "delivered"
    assert captured["authorization"] == "Bearer super-secret"
    assert captured["content_type"] == "text/plain"
    assert captured["event_type"] == "payment.succeeded"
    assert captured["delivery_id"] == str(delivery_id)
    assert b'"type":"payment.succeeded"' in captured["body"]


async def test_a_live_claim_is_not_taken_over_but_a_stale_claim_is(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
    async_session: AsyncSession,
    test_settings: Settings,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    delivery_id = _create_delivery(client, tenant, db_engine)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="ok")

    with Session(db_engine) as session:
        delivery = session.get(Delivery, delivery_id)
        assert delivery is not None
        delivery.status = "delivering"
        delivery.locked_at = utcnow()
        session.commit()

    assert (
        await _execute(async_session, delivery_id, test_settings, handler)
    ).status == "skipped"

    with Session(db_engine) as session:
        delivery = session.get(Delivery, delivery_id)
        assert delivery is not None
        delivery.locked_at = utcnow() - timedelta(hours=1)
        session.commit()

    result = await _execute(async_session, delivery_id, test_settings, handler)
    assert result.status == "delivered"
    assert _delivery(db_engine, delivery_id).attempts == 1


async def test_fixed_policy_reuses_the_base_delay(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
    async_session: AsyncSession,
    test_settings: Settings,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    fixed_id = _create_delivery(
        client, tenant, db_engine, retry_policy="fixed", max_attempts=5
    )
    settings = test_settings.model_copy(update={"delivery_jitter": False})

    def fail(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="boom")

    before = utcnow()
    await _execute(async_session, fixed_id, settings, fail)
    fixed = _delivery(db_engine, fixed_id)
    assert fixed.next_attempt_at is not None
    assert fixed.next_attempt_at >= before + timedelta(
        seconds=settings.delivery_base_delay_seconds
    )


async def test_retry_policy_none_dead_letters_immediately(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
    async_session: AsyncSession,
    test_settings: Settings,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    delivery_id = _create_delivery(
        client, tenant, db_engine, retry_policy="none", max_attempts=5
    )

    def fail(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="boom")

    result = await _execute(async_session, delivery_id, test_settings, fail)
    assert result.status == "dead_lettered"

    entries = _dead_letters(db_engine, tenant.organization_id)
    assert len(entries) == 1
    assert entries[0].reason == "retry_disabled"


async def test_scanner_enqueues_only_due_rows_and_advances_the_lease(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
    async_session: AsyncSession,
    test_settings: Settings,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    delivery_id = _create_delivery(client, tenant, db_engine)

    with Session(db_engine) as session:
        delivery = session.get(Delivery, delivery_id)
        assert delivery is not None
        delivery.status = "pending"
        delivery.attempts = 1
        delivery.next_attempt_at = utcnow() - timedelta(seconds=1)
        session.commit()

    enqueued: list[UUID] = []
    count = await enqueue_due_deliveries(
        async_session, settings=test_settings, enqueue=enqueued.append
    )
    assert count == 1
    assert enqueued == [delivery_id]

    delivery = _delivery(db_engine, delivery_id)
    assert delivery.status == "queued"
    assert delivery.locked_at is None
    assert delivery.next_attempt_at is not None
    assert delivery.next_attempt_at > utcnow()

    # The lease prevents an immediate double enqueue.
    assert (
        await enqueue_due_deliveries(
            async_session, settings=test_settings, enqueue=enqueued.append
        )
        == 0
    )
    assert enqueued == [delivery_id]


async def test_scanner_reclaims_a_stale_delivering_row(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
    async_session: AsyncSession,
    test_settings: Settings,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    delivery_id = _create_delivery(client, tenant, db_engine)

    with Session(db_engine) as session:
        delivery = session.get(Delivery, delivery_id)
        assert delivery is not None
        delivery.status = "delivering"
        delivery.attempts = 1
        delivery.locked_at = utcnow() - timedelta(hours=1)
        session.commit()

    enqueued: list[UUID] = []
    count = await enqueue_due_deliveries(
        async_session, settings=test_settings, enqueue=enqueued.append
    )
    assert count == 1
    assert enqueued == [delivery_id]
    assert _delivery(db_engine, delivery_id).status == "queued"


async def test_concurrent_scanners_cannot_claim_the_same_row(
    database_url: str,
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    delivery_id = _create_delivery(client, tenant, db_engine)

    with Session(db_engine) as session:
        delivery = session.get(Delivery, delivery_id)
        assert delivery is not None
        delivery.status = "pending"
        delivery.attempts = 1
        delivery.next_attempt_at = utcnow() - timedelta(seconds=1)
        session.commit()

    engine_a = create_async_engine(database_url, poolclass=NullPool)
    engine_b = create_async_engine(database_url, poolclass=NullPool)
    factory_a = async_sessionmaker(
        engine_a, class_=AsyncSession, expire_on_commit=False
    )
    factory_b = async_sessionmaker(
        engine_b, class_=AsyncSession, expire_on_commit=False
    )
    try:
        async with factory_a() as session_a, factory_b() as session_b:
            rows_a = await claim_due_deliveries(
                session_a,
                limit=10,
                now=utcnow(),
                lock_timeout_seconds=300,
            )
            # session_a still holds the row lock, so session_b skips it.
            rows_b = await claim_due_deliveries(
                session_b,
                limit=10,
                now=utcnow(),
                lock_timeout_seconds=300,
            )
            assert [row.id for row in rows_a] == [delivery_id]
            assert rows_b == []
            await session_a.rollback()
            await session_b.rollback()
    finally:
        await engine_a.dispose()
        await engine_b.dispose()


async def test_manual_retry_restarts_the_budget_and_continues_attempt_numbers(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
    async_session: AsyncSession,
    test_settings: Settings,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    delivery_id = _create_delivery(
        client, tenant, db_engine, retry_policy="fixed", max_attempts=2
    )

    def fail(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="unavailable")

    for _ in range(2):
        await _execute(async_session, delivery_id, test_settings, fail)

    assert _delivery(db_engine, delivery_id).status == "dead_lettered"
    entries = _dead_letters(db_engine, tenant.organization_id)
    assert len(entries) == 1

    retried = client.post(
        f"/v1/dead-letter/{entries[0].id}/retry", headers=auth_header(tenant)
    )
    assert retried.status_code == 200, retried.text
    assert retried.json()["attempts"] == 0

    first = await _execute(async_session, delivery_id, test_settings, fail)
    assert first.status == "pending"
    assert first.attempt_number == 3
    assert _delivery(db_engine, delivery_id).attempts == 1

    await _execute(async_session, delivery_id, test_settings, fail)
    delivery = _delivery(db_engine, delivery_id)
    assert delivery.status == "dead_lettered"
    assert delivery.attempts == 2

    attempts = _attempts(db_engine, delivery_id)
    assert [attempt.attempt_number for attempt in attempts] == [1, 2, 3, 4]
    assert [attempt.response_status_code for attempt in attempts] == [
        503,
        503,
        503,
        503,
    ]
