"""Audit history API tests."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from hocwacht.models.audit_log import AuditLog
from hocwacht.utils.time import utcnow
from tests.harness.tenancy import Tenant, auth_header


def _add_audit(
    engine: Engine,
    tenant: Tenant,
    *,
    action: str,
    resource_type: str,
    resource_id: str | None = None,
    actor_type: str = "system",
    actor_id: UUID | None = None,
    created_at: datetime | None = None,
    metadata: dict[str, Any] | None = None,
) -> UUID:
    with Session(engine) as session, session.begin():
        entry = AuditLog(
            org_id=tenant.organization_id,
            actor_type=actor_type,
            actor_id=actor_id,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            event_metadata=metadata or {},
            request_id="req-test",
            created_at=created_at or utcnow(),
        )
        session.add(entry)
        session.flush()
        return entry.id


def _list(client: TestClient, tenant: Tenant, **params: Any) -> Any:
    return client.get("/v1/audit-logs", params=params, headers=auth_header(tenant))


def _actions(response: Any) -> list[str]:
    assert response.status_code == 200, response.text
    return [item["action"] for item in response.json()["items"]]


def test_audit_list_is_tenant_isolated(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
) -> None:
    acme = tenant_factory(name="Acme", slug="acme")
    beta = tenant_factory(name="Beta", slug="beta")
    _add_audit(db_engine, acme, action="source.created", resource_type="source")
    _add_audit(
        db_engine, beta, action="destination.deleted", resource_type="destination"
    )

    response = _list(client, acme)

    assert _actions(response) == ["source.created"]
    assert response.json()["items"][0]["resource_type"] == "source"


def test_audit_filters(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    resource_id = str(uuid4())
    base = utcnow()
    _add_audit(
        db_engine,
        tenant,
        action="source.created",
        resource_type="source",
        resource_id=resource_id,
        actor_type="user",
        created_at=base - timedelta(minutes=3),
    )
    _add_audit(
        db_engine,
        tenant,
        action="delivery.succeeded",
        resource_type="delivery",
        actor_type="system",
        created_at=base - timedelta(minutes=2),
    )
    _add_audit(
        db_engine,
        tenant,
        action="delivery.failed",
        resource_type="delivery",
        actor_type="system",
        created_at=base - timedelta(minutes=1),
    )

    assert _actions(_list(client, tenant, action="delivery.succeeded")) == [
        "delivery.succeeded"
    ]
    assert _actions(_list(client, tenant, resource_type="source")) == ["source.created"]
    assert _actions(_list(client, tenant, resource_id=resource_id)) == [
        "source.created"
    ]
    assert _actions(_list(client, tenant, actor_type="user")) == ["source.created"]
    assert _actions(
        _list(
            client,
            tenant,
            created_after=(base - timedelta(minutes=2, seconds=30)).isoformat(),
        )
    ) == ["delivery.failed", "delivery.succeeded"]
    assert _actions(
        _list(
            client,
            tenant,
            created_before=(base - timedelta(minutes=2, seconds=30)).isoformat(),
        )
    ) == ["source.created"]


def test_audit_keyset_pagination(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    base = utcnow()
    for index in range(3):
        _add_audit(
            db_engine,
            tenant,
            action="source.created",
            resource_type="source",
            resource_id=f"resource-{index}",
            created_at=base - timedelta(minutes=index),
        )

    first = _list(client, tenant, limit=2)
    assert first.status_code == 200
    body = first.json()
    assert body["has_more"] is True
    assert body["next_cursor"]

    second = _list(client, tenant, limit=2, cursor=body["next_cursor"])
    assert second.status_code == 200
    second_body = second.json()
    assert second_body["has_more"] is False
    assert {item["id"] for item in body["items"]}.isdisjoint(
        {item["id"] for item in second_body["items"]}
    )
    assert len(body["items"]) + len(second_body["items"]) == 3


def test_audit_rejects_an_invalid_cursor(
    client: TestClient, tenant_factory: Any, clean_redis: None
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")

    response = _list(client, tenant, cursor="not-a-cursor")

    assert response.status_code == 400
    assert response.json()["code"] == "invalid_cursor"


def test_audit_rejects_an_inverted_time_range(
    client: TestClient, tenant_factory: Any, clean_redis: None
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    now = utcnow()

    response = _list(
        client,
        tenant,
        created_after=(now + timedelta(hours=1)).isoformat(),
        created_before=now.isoformat(),
    )

    assert response.status_code == 400
    assert response.json()["code"] == "invalid_time_range"


def test_audit_requires_authentication(client: TestClient) -> None:
    response = client.get("/v1/audit-logs")

    assert response.status_code == 401
