"""Live SSE stream and stream-token API tests."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import redis as redis_sync
from fastapi.testclient import TestClient

from hocwacht.core.config import Settings
from hocwacht.main import create_app
from hocwacht.services.storage.local import LocalFSBackend
from hocwacht.services.stream import (
    issue_stream_token,
    org_channel,
    verify_stream_token,
)
from tests.harness.tenancy import Tenant, auth_header


@pytest.fixture
def fast_client(
    test_settings: Settings, storage: LocalFSBackend
) -> Iterator[TestClient]:
    """Use a short heartbeat so stream tests never wait 15 seconds."""
    settings = test_settings.model_copy(
        update={
            "stream_heartbeat_seconds": 0.05,
            "stream_queue_size": 16,
        }
    )
    app = create_app(settings, storage_backend=storage)
    with TestClient(app) as test_client:
        yield test_client


@contextmanager
def _publish_loop(
    redis_url: str, channel: str, payload: dict[str, Any]
) -> Iterator[None]:
    stop = threading.Event()
    client = redis_sync.Redis.from_url(redis_url)

    def run() -> None:
        try:
            body = json.dumps(payload)
            while not stop.is_set():
                client.publish(channel, body)
                time.sleep(0.02)
        finally:
            client.close()

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join(timeout=2)


def _read_data(
    response: Any, wanted_type: str, *, max_lines: int = 100
) -> dict[str, Any]:
    lines = response.iter_lines()
    for _ in range(max_lines):
        line = next(lines)
        if line.startswith("data: "):
            data = json.loads(line[6:])
            if data.get("type") == wanted_type:
                return data
    raise AssertionError(f"did not receive {wanted_type!r}")


def _token(client: TestClient, tenant: Tenant) -> str:
    response = client.post("/v1/stream/token", headers=auth_header(tenant))
    assert response.status_code == 200, response.text
    return response.json()["token"]


def test_stream_token_endpoint_returns_a_short_lived_token(
    client: TestClient, tenant_factory: Any
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")

    response = client.post("/v1/stream/token", headers=auth_header(tenant))

    assert response.status_code == 200
    body = response.json()
    assert body["expires_in_seconds"] == 60
    secret = client.app.state.settings.secret_key.get_secret_value()
    claims = verify_stream_token(secret=secret, token=body["token"])
    assert claims.org_id == tenant.organization_id


def test_stream_token_requires_authentication(client: TestClient) -> None:
    assert client.post("/v1/stream/token").status_code == 401


def test_stream_endpoint_requires_authentication(client: TestClient) -> None:
    response = client.get("/v1/stream/events")

    assert response.status_code == 401


def test_stream_endpoint_rejects_invalid_and_expired_tokens(
    client: TestClient, tenant_factory: Any
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")

    invalid = client.get("/v1/stream/events", params={"token": "nope"})
    assert invalid.status_code == 403
    assert invalid.json()["code"] == "invalid_stream_token"

    secret = client.app.state.settings.secret_key.get_secret_value()
    expired = issue_stream_token(
        secret=secret,
        org_id=tenant.organization_id,
        ttl_seconds=60,
        now=datetime.now(tz=UTC) - timedelta(minutes=5),
    )
    response = client.get("/v1/stream/events", params={"token": expired})
    assert response.status_code == 403
    assert response.json()["code"] == "stream_expired"


def test_stream_token_receives_events_for_its_own_organization(
    fast_client: TestClient, tenant_factory: Any
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    token = _token(fast_client, tenant)
    channel = org_channel(tenant.organization_id)
    payload = {
        "type": "event.received",
        "org_id": str(tenant.organization_id),
        "data": {"event_id": "evt_stream"},
    }

    with (
        _publish_loop(fast_client.app.state.settings.redis_url, channel, payload),
        fast_client.stream(
            "GET", "/v1/stream/events", params={"token": token}
        ) as response,
    ):
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        data = _read_data(response, "event.received")

    assert data["data"]["event_id"] == "evt_stream"


def test_stream_endpoint_accepts_a_bearer_api_key(
    fast_client: TestClient, tenant_factory: Any
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    channel = org_channel(tenant.organization_id)
    payload = {"type": "delivery.queued", "data": {"delivery_id": "del_1"}}

    with (
        _publish_loop(fast_client.app.state.settings.redis_url, channel, payload),
        fast_client.stream(
            "GET", "/v1/stream/events", headers=auth_header(tenant)
        ) as response,
    ):
        assert response.status_code == 200
        data = _read_data(response, "delivery.queued")

    assert data["data"]["delivery_id"] == "del_1"


def test_stream_subscription_is_scoped_to_the_token_organization(
    fast_client: TestClient, tenant_factory: Any
) -> None:
    acme = tenant_factory(name="Acme", slug="acme")
    beta = tenant_factory(name="Beta", slug="beta")
    token = _token(fast_client, acme)
    beta_channel = org_channel(beta.organization_id)
    payload = {
        "type": "event.received",
        "org_id": str(beta.organization_id),
        "data": {"event_id": "beta-secret"},
    }

    with (
        _publish_loop(fast_client.app.state.settings.redis_url, beta_channel, payload),
        fast_client.stream(
            "GET", "/v1/stream/events", params={"token": token}
        ) as response,
    ):
        assert response.status_code == 200
        lines = response.iter_lines()
        frames = [next(lines) for _ in range(20)]

    assert not any(line.startswith("data: ") for line in frames)
