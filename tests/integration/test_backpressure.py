"""Webhook backpressure integration tests."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from fastapi.testclient import TestClient

from hocwacht.core.backpressure import OverloadGuard
from tests.harness.routing import create_source, event_body, send_webhook
from tests.harness.tenancy import Tenant


def test_overloaded_ingestion_returns_429_with_retry_after(
    client: TestClient,
) -> None:
    guard = OverloadGuard(1)
    assert guard.try_acquire() is True
    client.app.state.ingest_guard = guard
    try:
        response = client.post(f"/v1/webhooks/{uuid4()}", json={})
    finally:
        guard.release()

    assert response.status_code == 429
    assert response.json()["code"] == "too_many_requests"
    assert response.headers["Retry-After"].isdigit()


def test_successful_ingestion_releases_its_slot(
    client: TestClient, tenant_factory: Any, clean_redis: None
) -> None:
    tenant: Tenant = tenant_factory(name="Acme", slug="acme")
    source = create_source(client, tenant)
    guard = client.app.state.ingest_guard
    assert guard.in_flight == 0

    response = send_webhook(client, source, event_body(event_id="evt_bp_1"))

    assert response.status_code == 202
    assert guard.in_flight == 0
