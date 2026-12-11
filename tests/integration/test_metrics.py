"""Prometheus metrics endpoint tests."""

from __future__ import annotations

from typing import Any
from uuid import UUID

import httpx
from fastapi.testclient import TestClient
from prometheus_client import REGISTRY
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from hocwacht.core.config import Settings
from hocwacht.core.encryption import encryption_service_for_key
from hocwacht.models.delivery import Delivery
from hocwacht.services.delivery.delivery_executor import execute_delivery
from hocwacht.services.delivery.delivery_scheduler import enqueue_due_deliveries
from tests.harness.routing import (
    create_destination,
    create_rule,
    create_source,
    event_body,
    send_webhook,
)
from tests.harness.tenancy import Tenant


def _sample(name: str, labels: dict[str, str] | None = None) -> float:
    value = REGISTRY.get_sample_value(name, labels or {})
    return 0.0 if value is None else value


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
        client, source, event_body(event_id=f"evt_metrics_{max_attempts}")
    )
    assert response.status_code == 202, response.text
    return _delivery_id(engine, tenant.organization_id)


async def _run(
    session: AsyncSession,
    delivery_id: UUID,
    settings: Settings,
    handler: Any,
) -> Any:
    encryption = encryption_service_for_key(settings.encryption_key.get_secret_value())
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        return await execute_delivery(
            session,
            delivery_id=delivery_id,
            settings=settings,
            encryption=encryption,
            client=client,
        )


def test_metrics_endpoint_exposes_counters_and_histograms(client: TestClient) -> None:
    response = client.get("/metrics")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    body = response.text
    for name in (
        "hocwacht_webhooks_received_total",
        "hocwacht_deliveries_total",
        "hocwacht_delivery_duration_seconds",
        "hocwacht_retry_queue_depth",
        "hocwacht_dead_letter_total",
        "hocwacht_ingest_inflight",
        "hocwacht_ingest_rejected_total",
    ):
        assert name in body


def test_webhook_ingestion_increments_the_received_counter(
    client: TestClient,
    tenant_factory: Any,
    clean_redis: None,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    source = create_source(client, tenant)
    before = _sample(
        "hocwacht_webhooks_received_total",
        {"provider": "generic", "status": "accepted"},
    )

    response = send_webhook(client, source, event_body(event_id="evt_metrics_1"))
    assert response.status_code == 202

    after = _sample(
        "hocwacht_webhooks_received_total",
        {"provider": "generic", "status": "accepted"},
    )
    assert after == before + 1


async def test_delivery_outcomes_and_duration_are_recorded(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
    async_session: AsyncSession,
    test_settings: Settings,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    delivery_id = _create_delivery(client, tenant, db_engine)
    deliveries_before = _sample(
        "hocwacht_deliveries_total", {"outcome": "delivered", "mode": "live"}
    )
    duration_before = _sample(
        "hocwacht_delivery_duration_seconds_count", {"outcome": "success"}
    )

    result = await _run(
        async_session,
        delivery_id,
        test_settings,
        lambda _request: httpx.Response(200, text="ok"),
    )

    assert result.status == "delivered"
    assert (
        _sample("hocwacht_deliveries_total", {"outcome": "delivered", "mode": "live"})
        == deliveries_before + 1
    )
    assert (
        _sample("hocwacht_delivery_duration_seconds_count", {"outcome": "success"})
        == duration_before + 1
    )


async def test_dead_letters_and_retry_depth_are_recorded(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
    async_session: AsyncSession,
    test_settings: Settings,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    delivery_id = _create_delivery(client, tenant, db_engine, max_attempts=1)
    dead_letters_before = _sample(
        "hocwacht_dead_letter_total", {"reason": "max_attempts"}
    )

    result = await _run(
        async_session,
        delivery_id,
        test_settings,
        lambda _request: httpx.Response(500, text="boom"),
    )

    assert result.status == "dead_lettered"
    assert (
        _sample("hocwacht_dead_letter_total", {"reason": "max_attempts"})
        == dead_letters_before + 1
    )

    await enqueue_due_deliveries(
        async_session, settings=test_settings, enqueue=lambda _id: None
    )
    assert _sample("hocwacht_retry_queue_depth") == 0


def test_metrics_do_not_use_event_ids_as_labels(
    client: TestClient,
    tenant_factory: Any,
    clean_redis: None,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    source = create_source(client, tenant)
    event_id = "evt_metrics_unique_label"
    response = send_webhook(client, source, event_body(event_id=event_id))
    assert response.status_code == 202

    body = client.get("/metrics").text

    assert event_id not in body


def test_metrics_can_be_disabled(
    test_settings: Settings,
) -> None:
    from hocwacht.main import create_app
    from hocwacht.services.storage.local import LocalFSBackend

    settings = test_settings.model_copy(update={"metrics_enabled": False})
    app = create_app(settings, storage_backend=LocalFSBackend("/tmp/metrics-disabled"))
    with TestClient(app) as client:
        assert client.get("/metrics").status_code == 404
