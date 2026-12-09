"""Webhook source API integration tests."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from hocwacht.core.config import Settings
from hocwacht.core.encryption import EncryptionService
from hocwacht.core.security import Role
from hocwacht.models.audit_log import AuditLog
from hocwacht.models.source import Source
from hocwacht.services.sources.source_service import SOURCE_SECRET_AAD
from tests.harness.tenancy import Tenant, auth_header


def _audit_actions(engine: Engine, org_id: UUID) -> list[str]:
    with Session(engine) as session:
        return sorted(
            session.scalars(select(AuditLog.action).where(AuditLog.org_id == org_id))
        )


def _sources(engine: Engine, org_id: UUID) -> list[Source]:
    with Session(engine) as session:
        return list(session.scalars(select(Source).where(Source.org_id == org_id)))


def _create_source(
    client: TestClient,
    tenant: Tenant,
    *,
    name: str = "Stripe Events",
    description: str | None = None,
) -> Any:
    return client.post(
        "/v1/sources",
        json={"name": name, "description": description},
        headers=auth_header(tenant),
    )


def test_source_creation_returns_the_secret_once_and_encrypts_it(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    test_settings: Settings,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")

    response = _create_source(client, tenant, name="Stripe Events")

    assert response.status_code == 201
    body = response.json()
    raw_secret = body["signing_secret"]
    assert raw_secret
    assert body["slug"] == "stripe-events"
    assert body["version"] == 1
    assert response.headers["ETag"] == '"1"'
    assert "signing_secret_encrypted" not in body

    fetched = client.get(f"/v1/sources/{body['id']}", headers=auth_header(tenant))
    assert fetched.status_code == 200
    assert "signing_secret" not in fetched.json()
    assert "signing_secret_encrypted" not in fetched.json()
    assert fetched.headers["ETag"] == '"1"'

    listed = client.get("/v1/sources", headers=auth_header(tenant))
    assert listed.status_code == 200
    assert listed.json()["total"] == 1
    assert raw_secret not in listed.text
    assert "signing_secret_encrypted" not in listed.text

    stored = _sources(db_engine, tenant.organization_id)
    assert len(stored) == 1
    ciphertext = stored[0].signing_secret_encrypted
    assert ciphertext.startswith("v1:")
    assert raw_secret not in ciphertext

    encryption = EncryptionService.from_secret(test_settings.encryption_key)
    assert encryption.decrypt(ciphertext, aad=SOURCE_SECRET_AAD) == raw_secret

    assert _audit_actions(db_engine, tenant.organization_id) == ["source.created"]


def test_source_slugs_are_unique_per_org(
    client: TestClient, tenant_factory: Any
) -> None:
    org_a = tenant_factory(name="A", slug="org-a")
    org_b = tenant_factory(name="B", slug="org-b")

    first = _create_source(client, org_a).json()["slug"]
    second = _create_source(client, org_a).json()["slug"]
    other_org = _create_source(client, org_b).json()["slug"]

    assert first == "stripe-events"
    assert second == "stripe-events-2"
    assert other_org == "stripe-events"


def test_source_patch_requires_if_match_and_bumps_version(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    created = _create_source(client, tenant)
    source_id = created.json()["id"]

    missing = client.patch(
        f"/v1/sources/{source_id}",
        json={"name": "Renamed"},
        headers=auth_header(tenant),
    )
    assert missing.status_code == 428
    assert missing.json()["code"] == "precondition_required"

    stale = client.patch(
        f"/v1/sources/{source_id}",
        json={"name": "Renamed"},
        headers={**auth_header(tenant), "If-Match": '"99"'},
    )
    assert stale.status_code == 412
    assert stale.json()["code"] == "precondition_failed"

    malformed = client.patch(
        f"/v1/sources/{source_id}",
        json={"name": "Renamed"},
        headers={**auth_header(tenant), "If-Match": "not-a-version"},
    )
    assert malformed.status_code == 400

    updated = client.patch(
        f"/v1/sources/{source_id}",
        json={"name": "Renamed", "description": "New description"},
        headers={**auth_header(tenant), "If-Match": '"1"'},
    )
    assert updated.status_code == 200
    assert updated.json()["version"] == 2
    assert updated.json()["name"] == "Renamed"
    assert updated.json()["description"] == "New description"
    assert updated.headers["ETag"] == '"2"'

    stale_again = client.patch(
        f"/v1/sources/{source_id}",
        json={"name": "Too late"},
        headers={**auth_header(tenant), "If-Match": '"1"'},
    )
    assert stale_again.status_code == 412

    assert _audit_actions(db_engine, tenant.organization_id) == [
        "source.created",
        "source.updated",
    ]


def test_source_secret_rotation_returns_a_new_secret_once(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    test_settings: Settings,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    created = _create_source(client, tenant)
    source_id = created.json()["id"]
    old_secret = created.json()["signing_secret"]

    rotated = client.post(
        f"/v1/sources/{source_id}/rotate-secret",
        headers=auth_header(tenant),
    )
    assert rotated.status_code == 200
    body = rotated.json()
    new_secret = body["signing_secret"]
    assert new_secret != old_secret
    assert body["version"] == 2
    assert rotated.headers["ETag"] == '"2"'

    fetched = client.get(f"/v1/sources/{source_id}", headers=auth_header(tenant))
    assert fetched.status_code == 200
    assert "signing_secret" not in fetched.json()
    assert fetched.json()["version"] == 2

    encryption = EncryptionService.from_secret(test_settings.encryption_key)
    stored = _sources(db_engine, tenant.organization_id)[0]
    assert (
        encryption.decrypt(stored.signing_secret_encrypted, aad=SOURCE_SECRET_AAD)
        == new_secret
    )

    assert _audit_actions(db_engine, tenant.organization_id) == [
        "source.created",
        "source.secret_rotated",
    ]


def test_source_delete_is_soft_and_audited(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    created = _create_source(client, tenant)
    source_id = created.json()["id"]

    deleted = client.delete(f"/v1/sources/{source_id}", headers=auth_header(tenant))
    assert deleted.status_code == 204

    assert (
        client.get(f"/v1/sources/{source_id}", headers=auth_header(tenant)).status_code
        == 404
    )
    assert client.get("/v1/sources", headers=auth_header(tenant)).json()["total"] == 0

    stored = _sources(db_engine, tenant.organization_id)[0]
    assert stored.deleted_at is not None
    assert stored.version == 2

    assert _audit_actions(db_engine, tenant.organization_id) == [
        "source.created",
        "source.deleted",
    ]


def test_source_cross_org_access_returns_404(
    client: TestClient, tenant_factory: Any
) -> None:
    org_a = tenant_factory(name="A", slug="org-a")
    org_b = tenant_factory(name="B", slug="org-b")
    source_id = _create_source(client, org_b).json()["id"]

    headers = auth_header(org_a)
    assert client.get(f"/v1/sources/{source_id}", headers=headers).status_code == 404
    assert (
        client.patch(
            f"/v1/sources/{source_id}",
            json={"name": "nope"},
            headers={**headers, "If-Match": '"1"'},
        ).status_code
        == 404
    )
    assert client.delete(f"/v1/sources/{source_id}", headers=headers).status_code == 404
    assert (
        client.post(
            f"/v1/sources/{source_id}/rotate-secret", headers=headers
        ).status_code
        == 404
    )

    listed = client.get("/v1/sources", headers=headers)
    assert listed.json()["total"] == 0


def test_source_role_permissions(client: TestClient, tenant_factory: Any) -> None:
    viewer = tenant_factory(name="Viewer", slug="viewer", role=Role.VIEWER)
    developer = tenant_factory(name="Developer", slug="developer", role=Role.DEVELOPER)

    assert client.get("/v1/sources", headers=auth_header(viewer)).status_code == 200
    assert _create_source(client, viewer).status_code == 403

    created = _create_source(client, developer)
    assert created.status_code == 201
    source_id = created.json()["id"]

    patched = client.patch(
        f"/v1/sources/{source_id}",
        json={"name": "Developer renamed"},
        headers={**auth_header(developer), "If-Match": '"1"'},
    )
    assert patched.status_code == 200

    assert (
        client.delete(
            f"/v1/sources/{source_id}", headers=auth_header(developer)
        ).status_code
        == 403
    )
