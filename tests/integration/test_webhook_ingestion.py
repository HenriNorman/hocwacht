"""Webhook ingestion integration tests."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from hocwacht.models.audit_log import AuditLog
from hocwacht.models.event import Event
from tests.harness.tenancy import Tenant, auth_header


def _events(engine: Engine, org_id: UUID) -> list[Event]:
    with Session(engine) as session:
        return list(session.scalars(select(Event).where(Event.org_id == org_id)))


def _audit_actions(engine: Engine, org_id: UUID) -> list[str]:
    with Session(engine) as session:
        return sorted(
            session.scalars(select(AuditLog.action).where(AuditLog.org_id == org_id))
        )


def _create_source(
    client: TestClient,
    tenant: Tenant,
    *,
    name: str = "Webhook Source",
    max_payload_bytes: int | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {"name": name}
    if max_payload_bytes is not None:
        payload["max_payload_bytes"] = max_payload_bytes
    response = client.post("/v1/sources", json=payload, headers=auth_header(tenant))
    assert response.status_code == 201, response.text
    return response.json()


def _generic_headers(
    body: bytes,
    secret: str,
    *,
    timestamp: int | None = None,
    idempotency_key: str | None = None,
    content_type: str = "application/json",
) -> dict[str, str]:
    ts = int(time.time()) if timestamp is None else timestamp
    digest = hmac.new(
        secret.encode(), f"{ts}.".encode() + body, hashlib.sha256
    ).hexdigest()
    headers = {
        "Content-Type": content_type,
        "X-Hocwacht-Timestamp": str(ts),
        "X-Hocwacht-Signature": f"sha256={digest}",
    }
    if idempotency_key is not None:
        headers["Idempotency-Key"] = idempotency_key
    return headers


def _github_headers(body: bytes, secret: str) -> dict[str, str]:
    digest = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return {
        "Content-Type": "application/json",
        "X-Hub-Signature-256": f"sha256={digest}",
        "X-GitHub-Event": "push",
        "X-GitHub-Delivery": "delivery-abc",
    }


def _stripe_headers(
    body: bytes, secret: str, *, timestamp: int | None = None
) -> dict[str, str]:
    ts = int(time.time()) if timestamp is None else timestamp
    digest = hmac.new(
        secret.encode(), f"{ts}.".encode() + body, hashlib.sha256
    ).hexdigest()
    return {
        "Content-Type": "application/json",
        "Stripe-Signature": f"t={ts},v1={digest}",
    }


def _post(
    client: TestClient,
    source_id: str,
    body: bytes,
    headers: dict[str, str],
) -> Any:
    return client.post(f"/v1/webhooks/{source_id}", content=body, headers=headers)


def test_valid_generic_webhook_creates_event_and_audit(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    source = _create_source(client, tenant)
    body = json.dumps(
        {
            "id": "evt_123",
            "type": "payment.succeeded",
            "occurred_at": "2026-12-09T10:00:00Z",
            "data": {"amount": 42},
        }
    ).encode()

    response = _post(
        client, source["id"], body, _generic_headers(body, source["signing_secret"])
    )

    assert response.status_code == 202
    payload = response.json()
    assert payload["status"] == "accepted"
    assert UUID(payload["event_id"])

    events = _events(db_engine, tenant.organization_id)
    assert len(events) == 1
    event = events[0]
    assert str(event.id) == payload["event_id"]
    assert event.source_id == UUID(source["id"])
    assert event.provider == "generic"
    assert event.external_event_id == "evt_123"
    assert event.event_type == "payment.succeeded"
    assert event.idempotency_key == "evt_123"
    assert event.payload["data"] == {"amount": 42}
    assert event.raw_body == body
    assert event.status == "received"

    assert _audit_actions(db_engine, tenant.organization_id) == [
        "event.received",
        "source.created",
    ]
    with Session(db_engine) as session:
        audit = session.scalar(
            select(AuditLog).where(AuditLog.action == "event.received")
        )
    assert audit is not None
    assert audit.actor_type == "source"
    assert audit.actor_id == UUID(source["id"])


def test_duplicate_provider_event_returns_the_original_id(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    source = _create_source(client, tenant)
    body = json.dumps({"id": "evt_dup", "type": "invoice.paid"}).encode()
    headers = _generic_headers(body, source["signing_secret"])

    first = _post(client, source["id"], body, headers)
    second = _post(client, source["id"], body, headers)

    assert first.status_code == 202
    assert first.json()["status"] == "accepted"
    assert second.status_code == 200
    assert second.json()["status"] == "duplicate"
    assert second.json()["event_id"] == first.json()["event_id"]
    assert len(_events(db_engine, tenant.organization_id)) == 1


def test_idempotency_header_is_used_when_the_body_has_no_event_id(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    source = _create_source(client, tenant)
    body = json.dumps({"type": "custom.event"}).encode()
    headers = _generic_headers(
        body,
        source["signing_secret"],
        idempotency_key="caller-key-1",
    )

    first = _post(client, source["id"], body, headers)
    second = _post(client, source["id"], body, headers)

    assert first.status_code == 202
    assert second.status_code == 200
    assert second.json()["event_id"] == first.json()["event_id"]
    events = _events(db_engine, tenant.organization_id)
    assert len(events) == 1
    assert events[0].idempotency_key == "caller-key-1"


def test_provider_event_id_beats_the_idempotency_header(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    source = _create_source(client, tenant)
    body = json.dumps({"id": "provider-id", "type": "x"}).encode()
    headers = _generic_headers(
        body, source["signing_secret"], idempotency_key="header-id"
    )

    response = _post(client, source["id"], body, headers)

    assert response.status_code == 202
    assert _events(db_engine, tenant.organization_id)[0].idempotency_key == (
        "provider-id"
    )


def test_invalid_signature_returns_401_and_stores_nothing(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    source = _create_source(client, tenant)
    body = json.dumps({"id": "evt_bad", "type": "x"}).encode()

    response = _post(client, source["id"], body, _generic_headers(body, "wrong-secret"))

    assert response.status_code == 401
    assert response.json()["code"] == "unauthenticated"
    assert _events(db_engine, tenant.organization_id) == []


def test_expired_timestamp_returns_401(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    source = _create_source(client, tenant)
    body = json.dumps({"id": "evt_old", "type": "x"}).encode()
    headers = _generic_headers(
        body,
        source["signing_secret"],
        timestamp=int(time.time()) - 301,
    )

    response = _post(client, source["id"], body, headers)

    assert response.status_code == 401
    assert _events(db_engine, tenant.organization_id) == []


def test_malformed_json_returns_400(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    source = _create_source(client, tenant)
    body = b'{"broken":'

    response = _post(
        client, source["id"], body, _generic_headers(body, source["signing_secret"])
    )

    assert response.status_code == 400
    assert response.json()["code"] == "invalid_payload"
    assert _events(db_engine, tenant.organization_id) == []


def test_non_json_content_type_returns_415(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    source = _create_source(client, tenant)
    body = json.dumps({"id": "evt_text", "type": "x"}).encode()
    headers = _generic_headers(
        body, source["signing_secret"], content_type="text/plain"
    )

    response = _post(client, source["id"], body, headers)

    assert response.status_code == 415
    assert response.json()["code"] == "unsupported_media_type"
    assert _events(db_engine, tenant.organization_id) == []


def test_oversized_body_returns_413(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    source = _create_source(client, tenant, max_payload_bytes=64)
    body = json.dumps({"id": "evt_big", "padding": "x" * 200}).encode()
    headers = _generic_headers(body, source["signing_secret"])

    response = _post(client, source["id"], body, headers)

    assert response.status_code == 413
    assert response.json()["code"] == "payload_too_large"
    assert _events(db_engine, tenant.organization_id) == []


def test_unknown_source_returns_404(client: TestClient, tenant_factory: Any) -> None:
    tenant_factory(name="Acme", slug="acme")
    body = b"{}"

    response = _post(client, str(uuid4()), body, _generic_headers(body, "secret"))

    assert response.status_code == 404


def test_deleted_source_cannot_receive_webhooks(
    client: TestClient, tenant_factory: Any, clean_redis: None
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    source = _create_source(client, tenant)
    body = json.dumps({"id": "evt_late", "type": "x"}).encode()
    headers = _generic_headers(body, source["signing_secret"])

    assert (
        client.delete(
            f"/v1/sources/{source['id']}", headers=auth_header(tenant)
        ).status_code
        == 204
    )
    response = _post(client, source["id"], body, headers)

    assert response.status_code == 404


def test_source_lookup_determines_the_organization(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
) -> None:
    org_a = tenant_factory(name="A", slug="org-a")
    org_b = tenant_factory(name="B", slug="org-b")
    source_b = _create_source(client, org_b)
    body = json.dumps({"id": "evt_cross", "type": "x"}).encode()
    headers = _generic_headers(body, source_b["signing_secret"])

    response = _post(client, source_b["id"], body, headers)

    assert response.status_code == 202
    assert len(_events(db_engine, org_b.organization_id)) == 1
    assert _events(db_engine, org_a.organization_id) == []


def test_github_adapter_stores_provider_metadata(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    source = _create_source(client, tenant)
    body = json.dumps({"ref": "refs/heads/main"}).encode()

    response = _post(
        client, source["id"], body, _github_headers(body, source["signing_secret"])
    )

    assert response.status_code == 202
    event = _events(db_engine, tenant.organization_id)[0]
    assert event.provider == "github"
    assert event.external_event_id == "delivery-abc"
    assert event.event_type == "push"
    assert event.idempotency_key == "delivery-abc"


def test_stripe_adapter_stores_provider_metadata(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    source = _create_source(client, tenant)
    body = json.dumps(
        {"id": "evt_stripe", "type": "invoice.paid", "created": 1_700_000_000}
    ).encode()

    response = _post(
        client, source["id"], body, _stripe_headers(body, source["signing_secret"])
    )

    assert response.status_code == 202
    event = _events(db_engine, tenant.organization_id)[0]
    assert event.provider == "stripe"
    assert event.external_event_id == "evt_stripe"
    assert event.event_type == "invoice.paid"
    assert event.occurred_at.timestamp() == 1_700_000_000


def test_secret_rotation_invalidates_the_old_signature(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    source = _create_source(client, tenant)
    old_secret = source["signing_secret"]

    rotated = client.post(
        f"/v1/sources/{source['id']}/rotate-secret",
        headers=auth_header(tenant),
    )
    assert rotated.status_code == 200
    new_secret = rotated.json()["signing_secret"]

    body = json.dumps({"id": "evt_rotate", "type": "x"}).encode()
    old_response = _post(client, source["id"], body, _generic_headers(body, old_secret))
    new_response = _post(client, source["id"], body, _generic_headers(body, new_secret))

    assert old_response.status_code == 401
    assert new_response.status_code == 202
    assert len(_events(db_engine, tenant.organization_id)) == 1


def test_event_and_audit_roll_back_together(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    source = _create_source(client, tenant)
    body = json.dumps({"id": "evt_rollback", "type": "x"}).encode()

    def fail(*args: object, **kwargs: object) -> None:
        raise RuntimeError("audit store unavailable")

    monkeypatch.setattr(
        "hocwacht.api.v1.endpoints.webhooks.audit_service.record_source",
        fail,
    )

    response = _post(
        client,
        source["id"],
        body,
        _generic_headers(body, source["signing_secret"]),
    )

    assert response.status_code == 500
    assert _events(db_engine, tenant.organization_id) == []
    assert _audit_actions(db_engine, tenant.organization_id) == ["source.created"]


def test_one_hundred_concurrent_duplicates_create_one_event(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    source = _create_source(client, tenant)
    body = json.dumps({"id": "evt_concurrent", "type": "x"}).encode()
    headers = _generic_headers(body, source["signing_secret"])

    def send(_: int) -> Any:
        return _post(client, source["id"], body, headers)

    with ThreadPoolExecutor(max_workers=20) as pool:
        responses = list(pool.map(send, range(100)))

    assert {response.status_code for response in responses} <= {200, 202}
    assert sum(response.status_code == 202 for response in responses) == 1
    event_ids = {response.json()["event_id"] for response in responses}
    assert len(event_ids) == 1
    assert len(_events(db_engine, tenant.organization_id)) == 1


def test_source_payload_limit_is_configurable(
    client: TestClient, tenant_factory: Any
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    source = _create_source(client, tenant, max_payload_bytes=2048)
    assert source["max_payload_bytes"] == 2048

    patch = client.patch(
        f"/v1/sources/{source['id']}",
        json={"max_payload_bytes": 4096},
        headers={**auth_header(tenant), "If-Match": '"1"'},
    )
    assert patch.status_code == 200
    assert patch.json()["max_payload_bytes"] == 4096
