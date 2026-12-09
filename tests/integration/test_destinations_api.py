"""Delivery destination API integration tests."""

from __future__ import annotations

from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from hocwacht.core.config import Settings
from hocwacht.core.encryption import EncryptionService
from hocwacht.core.security import Role
from hocwacht.models.audit_log import AuditLog
from hocwacht.models.destination import Destination
from hocwacht.services.destinations import destination_service
from tests.harness.tenancy import Tenant, auth_header

PUBLIC_URL = "https://93.184.216.34/hook"


def _audit_actions(engine: Engine, org_id: UUID) -> list[str]:
    with Session(engine) as session:
        return sorted(
            session.scalars(select(AuditLog.action).where(AuditLog.org_id == org_id))
        )


def _destinations(engine: Engine, org_id: UUID) -> list[Destination]:
    with Session(engine) as session:
        return list(
            session.scalars(select(Destination).where(Destination.org_id == org_id))
        )


def _create_destination(
    client: TestClient,
    tenant: Tenant,
    *,
    url: str = PUBLIC_URL,
    headers: dict[str, str] | None = None,
    **overrides: object,
) -> Any:
    payload: dict[str, object] = {
        "name": "Production",
        "url": url,
        "method": "POST",
        "timeout_seconds": 10,
        "retry_policy": "exponential",
        "max_attempts": 5,
        "headers": headers,
    }
    payload.update(overrides)
    return client.post("/v1/destinations", json=payload, headers=auth_header(tenant))


def test_destination_creation_validates_and_encrypts_headers(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    test_settings: Settings,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    secret_header = "Bearer super-secret"

    response = _create_destination(
        client,
        tenant,
        method="PATCH",
        timeout_seconds=15,
        retry_policy="fixed",
        max_attempts=3,
        rate_limit_per_minute=60,
        headers={
            "Authorization": secret_header,
            "X-Custom": "value",
        },
    )

    assert response.status_code == 201
    body = response.json()
    assert body["url"] == PUBLIC_URL
    assert body["method"] == "PATCH"
    assert body["timeout_seconds"] == 15
    assert body["retry_policy"] == "fixed"
    assert body["max_attempts"] == 3
    assert body["rate_limit_per_minute"] == 60
    assert body["header_names"] == ["Authorization", "X-Custom"]
    assert body["version"] == 1
    assert response.headers["ETag"] == '"1"'
    assert "headers" not in body
    assert "headers_encrypted" not in body
    assert secret_header not in response.text

    fetched = client.get(f"/v1/destinations/{body['id']}", headers=auth_header(tenant))
    assert fetched.status_code == 200
    assert fetched.json()["header_names"] == ["Authorization", "X-Custom"]
    assert secret_header not in fetched.text

    listed = client.get("/v1/destinations", headers=auth_header(tenant))
    assert listed.status_code == 200
    assert listed.json()["total"] == 1
    assert secret_header not in listed.text
    assert "headers_encrypted" not in listed.text

    stored = _destinations(db_engine, tenant.organization_id)[0]
    assert stored.headers_encrypted is not None
    assert stored.headers_encrypted.startswith("v1:")
    assert secret_header not in stored.headers_encrypted

    encryption = EncryptionService.from_secret(test_settings.encryption_key)
    assert destination_service.decrypt_headers(
        stored.headers_encrypted, encryption
    ) == {
        "Authorization": secret_header,
        "X-Custom": "value",
    }

    assert _audit_actions(db_engine, tenant.organization_id) == ["destination.created"]


def test_destination_rejects_client_supplied_org_id(
    client: TestClient, tenant_factory: Any
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")

    response = client.post(
        "/v1/destinations",
        json={
            "name": "Bad",
            "url": PUBLIC_URL,
            "org_id": str(tenant.organization_id),
        },
        headers=auth_header(tenant),
    )

    assert response.status_code == 422


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/hook",
        "http://localhost/hook",
        "http://169.254.169.254/latest/meta-data",
        "http://10.0.0.5/hook",
        "http://192.168.1.5/hook",
        "http://[::1]/hook",
        "ftp://93.184.216.34/hook",
    ],
)
def test_destination_rejects_unsafe_urls(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    url: str,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")

    response = _create_destination(client, tenant, url=url)

    assert response.status_code == 422
    assert response.json()["code"] == "unsafe_destination_url"
    assert _destinations(db_engine, tenant.organization_id) == []
    assert _audit_actions(db_engine, tenant.organization_id) == []


def test_destination_patch_uses_optimistic_concurrency(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    created = _create_destination(
        client,
        tenant,
        headers={"Authorization": "Bearer token"},
    )
    destination_id = created.json()["id"]

    missing = client.patch(
        f"/v1/destinations/{destination_id}",
        json={"name": "Renamed"},
        headers=auth_header(tenant),
    )
    assert missing.status_code == 428

    stale = client.patch(
        f"/v1/destinations/{destination_id}",
        json={"name": "Renamed"},
        headers={**auth_header(tenant), "If-Match": '"99"'},
    )
    assert stale.status_code == 412

    updated = client.patch(
        f"/v1/destinations/{destination_id}",
        json={
            "name": "Renamed",
            "url": "https://8.8.8.8/hook",
            "method": "PUT",
            "timeout_seconds": 20,
            "retry_policy": "none",
            "max_attempts": 1,
            "rate_limit_per_minute": None,
        },
        headers={**auth_header(tenant), "If-Match": '"1"'},
    )
    assert updated.status_code == 200
    body = updated.json()
    assert body["version"] == 2
    assert body["name"] == "Renamed"
    assert body["url"] == "https://8.8.8.8/hook"
    assert body["method"] == "PUT"
    assert body["timeout_seconds"] == 20
    assert body["retry_policy"] == "none"
    assert body["max_attempts"] == 1
    assert body["rate_limit_per_minute"] is None
    # Headers were omitted, so the existing names remain.
    assert body["header_names"] == ["Authorization"]
    assert updated.headers["ETag"] == '"2"'

    cleared = client.patch(
        f"/v1/destinations/{destination_id}",
        json={"headers": {}},
        headers={**auth_header(tenant), "If-Match": '"2"'},
    )
    assert cleared.status_code == 200
    assert cleared.json()["version"] == 3
    assert cleared.json()["header_names"] == []

    assert _audit_actions(db_engine, tenant.organization_id) == [
        "destination.created",
        "destination.updated",
        "destination.updated",
    ]


def test_destination_patch_rejects_an_unsafe_new_url(
    client: TestClient, tenant_factory: Any
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    created = _create_destination(client, tenant)
    destination_id = created.json()["id"]

    response = client.patch(
        f"/v1/destinations/{destination_id}",
        json={"url": "http://127.0.0.1/hook"},
        headers={**auth_header(tenant), "If-Match": '"1"'},
    )

    assert response.status_code == 422
    fetched = client.get(
        f"/v1/destinations/{destination_id}", headers=auth_header(tenant)
    )
    assert fetched.json()["version"] == 1
    assert fetched.json()["url"] == PUBLIC_URL


def test_destination_delete_is_soft_and_audited(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    created = _create_destination(client, tenant)
    destination_id = created.json()["id"]

    deleted = client.delete(
        f"/v1/destinations/{destination_id}", headers=auth_header(tenant)
    )
    assert deleted.status_code == 204

    assert (
        client.get(
            f"/v1/destinations/{destination_id}", headers=auth_header(tenant)
        ).status_code
        == 404
    )
    assert (
        client.get("/v1/destinations", headers=auth_header(tenant)).json()["total"] == 0
    )

    stored = _destinations(db_engine, tenant.organization_id)[0]
    assert stored.deleted_at is not None
    assert stored.version == 2

    assert _audit_actions(db_engine, tenant.organization_id) == [
        "destination.created",
        "destination.deleted",
    ]


def test_destination_cross_org_access_returns_404(
    client: TestClient, tenant_factory: Any
) -> None:
    org_a = tenant_factory(name="A", slug="org-a")
    org_b = tenant_factory(name="B", slug="org-b")
    destination_id = _create_destination(client, org_b).json()["id"]

    headers = auth_header(org_a)
    assert (
        client.get(f"/v1/destinations/{destination_id}", headers=headers).status_code
        == 404
    )
    assert (
        client.patch(
            f"/v1/destinations/{destination_id}",
            json={"name": "nope"},
            headers={**headers, "If-Match": '"1"'},
        ).status_code
        == 404
    )
    assert (
        client.delete(f"/v1/destinations/{destination_id}", headers=headers).status_code
        == 404
    )
    assert client.get("/v1/destinations", headers=headers).json()["total"] == 0


def test_destination_role_permissions(client: TestClient, tenant_factory: Any) -> None:
    viewer = tenant_factory(name="Viewer", slug="viewer", role=Role.VIEWER)
    developer = tenant_factory(name="Developer", slug="developer", role=Role.DEVELOPER)

    assert (
        client.get("/v1/destinations", headers=auth_header(viewer)).status_code == 200
    )
    assert _create_destination(client, viewer).status_code == 403

    created = _create_destination(client, developer)
    assert created.status_code == 201
    destination_id = created.json()["id"]

    patched = client.patch(
        f"/v1/destinations/{destination_id}",
        json={"name": "Developer renamed"},
        headers={**auth_header(developer), "If-Match": '"1"'},
    )
    assert patched.status_code == 200

    assert (
        client.delete(
            f"/v1/destinations/{destination_id}",
            headers=auth_header(developer),
        ).status_code
        == 403
    )
