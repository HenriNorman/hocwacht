"""Tenancy, API key, and audit integration tests.

These tests exercise the real PostgreSQL schema and the HTTP API.  The shared
fixtures create (and migrate) the test database and seed tenants directly.
"""

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from hocwacht.api.v1.endpoints import api_keys as api_keys_endpoint
from hocwacht.core.config import Settings
from hocwacht.core.security import Role, generate_api_key, hash_api_key
from hocwacht.db.session import build_engine, build_session_factory
from hocwacht.models.api_key import ApiKey
from hocwacht.models.audit_log import AuditLog
from hocwacht.services.tenancy.bootstrap_service import bootstrap_organization
from hocwacht.utils.time import utcnow
from tests.harness.tenancy import Tenant, auth_header


def _audit_actions(engine: Engine, org_id: UUID) -> list[str]:
    with Session(engine) as session:
        return sorted(
            session.scalars(select(AuditLog.action).where(AuditLog.org_id == org_id))
        )


def _api_keys(engine: Engine, org_id: UUID) -> list[ApiKey]:
    with Session(engine) as session:
        return list(session.scalars(select(ApiKey).where(ApiKey.org_id == org_id)))


def _count_named_keys(engine: Engine, name: str) -> int:
    with Session(engine) as session:
        return len(list(session.scalars(select(ApiKey).where(ApiKey.name == name))))


def _count_audit(engine: Engine, org_id: UUID) -> int:
    with Session(engine) as session:
        return len(
            list(session.scalars(select(AuditLog).where(AuditLog.org_id == org_id)))
        )


# ---------------------------------------------------------------------------
# Authentication and principal resolution
# ---------------------------------------------------------------------------


def test_valid_key_resolves_to_the_correct_org(
    client: TestClient, tenant_factory: Any
) -> None:
    tenant: Tenant = tenant_factory(name="Acme", slug="acme", role=Role.OWNER)

    response = client.get("/v1/principal", headers=auth_header(tenant))

    assert response.status_code == 200
    body = response.json()
    assert body["org"]["id"] == str(tenant.organization_id)
    assert body["org"]["slug"] == "acme"
    assert body["user"]["id"] == str(tenant.user_id)
    assert body["actor_type"] == "api_key"
    assert body["actor_id"] == str(tenant.api_key_id)
    assert body["role"] == "owner"
    assert set(body["scopes"]) == set(tenant.scopes)


def test_missing_key_returns_401(client: TestClient) -> None:
    response = client.get("/v1/principal")

    assert response.status_code == 401
    assert response.json()["code"] == "unauthenticated"


@pytest.mark.parametrize(
    "authorization",
    [
        "Bearer not-a-key",
        "Bearer hoc_live_0011223344556677_" + "a" * 64,
        "Basic dXNlcjpwYXNz",
        "",
    ],
)
def test_invalid_key_returns_401(client: TestClient, authorization: str) -> None:
    response = client.get("/v1/principal", headers={"Authorization": authorization})

    assert response.status_code == 401


def test_revoked_key_returns_401(client: TestClient, tenant_factory: Any) -> None:
    tenant = tenant_factory(name="Revoked", slug="revoked", revoked=True)

    response = client.get("/v1/principal", headers=auth_header(tenant))

    assert response.status_code == 401


def test_expired_key_returns_401(client: TestClient, tenant_factory: Any) -> None:
    tenant = tenant_factory(
        name="Expired",
        slug="expired",
        expires_at=utcnow() - timedelta(minutes=1),
    )

    response = client.get("/v1/principal", headers=auth_header(tenant))

    assert response.status_code == 401


# ---------------------------------------------------------------------------
# Role policy
# ---------------------------------------------------------------------------


def test_viewer_cannot_create_an_api_key(
    client: TestClient, tenant_factory: Any
) -> None:
    viewer = tenant_factory(name="Viewer", slug="viewer", role=Role.VIEWER)

    response = client.post(
        "/v1/api-keys", json={"name": "nope"}, headers=auth_header(viewer)
    )

    assert response.status_code == 403
    assert response.json()["code"] == "permission_denied"


def test_developer_cannot_create_an_api_key(
    client: TestClient, tenant_factory: Any
) -> None:
    developer = tenant_factory(name="Developer", slug="developer", role=Role.DEVELOPER)

    response = client.post(
        "/v1/api-keys", json={"name": "nope"}, headers=auth_header(developer)
    )

    assert response.status_code == 403


def test_viewer_can_read_its_principal(client: TestClient, tenant_factory: Any) -> None:
    viewer = tenant_factory(name="Viewer", slug="viewer", role=Role.VIEWER)

    response = client.get("/v1/principal", headers=auth_header(viewer))

    assert response.status_code == 200
    assert response.json()["role"] == "viewer"


# ---------------------------------------------------------------------------
# Key creation, listing, and revocation
# ---------------------------------------------------------------------------


def test_owner_creates_a_key_and_sees_the_raw_value_once(
    client: TestClient, tenant_factory: Any, db_engine: Engine
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")

    created = client.post(
        "/v1/api-keys",
        json={"name": "ci", "scopes": ["read"]},
        headers=auth_header(tenant),
    )

    assert created.status_code == 201
    body = created.json()
    raw_key = body["key"]
    assert raw_key.startswith("hoc_live_")
    assert body["prefix"] in raw_key
    assert body["scopes"] == ["read"]
    assert "key_hash" not in body

    listed = client.get("/v1/api-keys", headers=auth_header(tenant))
    assert listed.status_code == 200
    payload = listed.json()
    assert payload["total"] == 2
    assert raw_key not in listed.text
    assert all("key_hash" not in item for item in payload["items"])
    assert all("key" not in item for item in payload["items"])

    stored = _api_keys(db_engine, tenant.organization_id)
    matching = [key for key in stored if key.prefix == body["prefix"]]
    assert len(matching) == 1
    assert matching[0].key_hash == hash_api_key(raw_key)
    assert raw_key != matching[0].key_hash


def test_created_key_authenticates_and_uses_its_scopes(
    client: TestClient, tenant_factory: Any
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    raw_key = client.post(
        "/v1/api-keys",
        json={"name": "read-only", "scopes": ["read"]},
        headers=auth_header(tenant),
    ).json()["key"]
    headers = {"Authorization": f"Bearer {raw_key}"}

    principal = client.get("/v1/principal", headers=headers)
    assert principal.status_code == 200
    assert principal.json()["scopes"] == ["read"]

    # The key has the owner role, but its scope list does not allow key admin.
    forbidden = client.post("/v1/api-keys", json={"name": "escalate"}, headers=headers)
    assert forbidden.status_code == 403


def test_unknown_scope_is_rejected(client: TestClient, tenant_factory: Any) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")

    response = client.post(
        "/v1/api-keys",
        json={"name": "bad", "scopes": ["read", "root:everything"]},
        headers=auth_header(tenant),
    )

    assert response.status_code == 422
    assert response.json()["code"] == "invalid_scope"


def test_expired_expiry_in_the_past_is_rejected(
    client: TestClient, tenant_factory: Any
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")

    response = client.post(
        "/v1/api-keys",
        json={
            "name": "past",
            "expires_at": (utcnow() - timedelta(days=1)).isoformat(),
        },
        headers=auth_header(tenant),
    )

    assert response.status_code == 422


def test_create_and_revoke_write_audit_rows(
    client: TestClient, tenant_factory: Any, db_engine: Engine
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")

    created = client.post(
        "/v1/api-keys",
        json={"name": "audited"},
        headers=auth_header(tenant),
    )
    assert created.status_code == 201
    key_id = created.json()["id"]

    assert _audit_actions(db_engine, tenant.organization_id) == ["api_key.create"]

    revoked = client.delete(f"/v1/api-keys/{key_id}", headers=auth_header(tenant))
    assert revoked.status_code == 204

    assert _audit_actions(db_engine, tenant.organization_id) == [
        "api_key.create",
        "api_key.revoke",
    ]

    # The revoked key can no longer authenticate.
    headers = {"Authorization": f"Bearer {created.json()['key']}"}
    assert client.get("/v1/principal", headers=headers).status_code == 401


def test_revoking_an_already_revoked_key_is_idempotent(
    client: TestClient, tenant_factory: Any, db_engine: Engine
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    created = client.post(
        "/v1/api-keys",
        json={"name": "second"},
        headers=auth_header(tenant),
    )
    key_id = created.json()["id"]

    first = client.delete(f"/v1/api-keys/{key_id}", headers=auth_header(tenant))
    assert first.status_code == 204

    second = client.delete(f"/v1/api-keys/{key_id}", headers=auth_header(tenant))
    assert second.status_code == 204

    assert _audit_actions(db_engine, tenant.organization_id) == [
        "api_key.create",
        "api_key.revoke",
    ]


# ---------------------------------------------------------------------------
# Tenant isolation
# ---------------------------------------------------------------------------


def test_cross_org_revoke_returns_404_and_does_not_mutate(
    client: TestClient, tenant_factory: Any, db_engine: Engine
) -> None:
    org_a = tenant_factory(name="A", slug="org-a")
    org_b = tenant_factory(name="B", slug="org-b")

    response = client.delete(
        f"/v1/api-keys/{org_b.api_key_id}", headers=auth_header(org_a)
    )

    assert response.status_code == 404
    assert response.json()["code"] == "not_found"

    # Org B's key still works and was not revoked.
    assert client.get("/v1/principal", headers=auth_header(org_b)).status_code == 200
    assert _audit_actions(db_engine, org_b.organization_id) == []


def test_cross_org_revoke_of_unknown_id_returns_404(
    client: TestClient, tenant_factory: Any
) -> None:
    tenant = tenant_factory(name="A", slug="org-a")

    response = client.delete(
        "/v1/api-keys/00000000-0000-0000-0000-000000000000",
        headers=auth_header(tenant),
    )

    assert response.status_code == 404


def test_listing_keys_only_returns_the_callers_org(
    client: TestClient, tenant_factory: Any
) -> None:
    org_a = tenant_factory(name="A", slug="org-a")
    tenant_factory(name="B", slug="org-b")

    response = client.get("/v1/api-keys", headers=auth_header(org_a))

    assert response.status_code == 200
    ids = {item["id"] for item in response.json()["items"]}
    assert ids == {str(org_a.api_key_id)}


# ---------------------------------------------------------------------------
# Atomic audit
# ---------------------------------------------------------------------------


def test_audit_failure_rolls_back_the_new_key(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")

    def boom(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("audit unavailable")

    monkeypatch.setattr(api_keys_endpoint.audit_service, "record", boom)

    response = client.post(
        "/v1/api-keys",
        json={"name": "doomed"},
        headers=auth_header(tenant),
    )

    assert response.status_code == 500
    assert _count_named_keys(db_engine, "doomed") == 0
    assert _count_audit(db_engine, tenant.organization_id) == 0


# ---------------------------------------------------------------------------
# Bootstrap
# ---------------------------------------------------------------------------


def _run_bootstrap(settings: Settings, *, slug: str) -> Any:
    async def run() -> Any:
        engine = build_engine(settings)
        factory = build_session_factory(engine)
        try:
            async with factory() as session:
                result = await bootstrap_organization(
                    session,
                    org_name="Bootstrap Co",
                    org_slug=slug,
                    email=f"owner@{slug}.test",
                    user_name="Owner",
                )
                await session.commit()
                return result
        finally:
            await engine.dispose()

    return asyncio.run(run())


def test_bootstrap_creates_org_user_key_and_audit_rows(
    client: TestClient,
    clean_db: None,
    test_settings: Settings,
    db_engine: Engine,
) -> None:
    result = _run_bootstrap(test_settings, slug="bootstrap-co")

    assert result.raw_key.startswith("hoc_live_")
    assert result.organization.slug == "bootstrap-co"
    assert result.user.email == "owner@bootstrap-co.test"

    response = client.get(
        "/v1/principal",
        headers={"Authorization": f"Bearer {result.raw_key}"},
    )
    assert response.status_code == 200
    assert response.json()["org"]["slug"] == "bootstrap-co"
    assert response.json()["role"] == "owner"

    assert _audit_actions(db_engine, result.organization.id) == [
        "api_key.create",
        "organization.create",
        "user.create",
    ]


def test_bootstrap_rejects_a_duplicate_slug(
    clean_db: None, test_settings: Settings
) -> None:
    _run_bootstrap(test_settings, slug="duplicate-co")

    with pytest.raises(Exception, match="already exists"):
        _run_bootstrap(test_settings, slug="duplicate-co")


def test_prefix_alone_is_not_enough_to_authenticate(
    client: TestClient, tenant_factory: Any, db_engine: Engine
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    raw_key, prefix = generate_api_key()
    other_key, _ = generate_api_key()

    # A row with the right prefix but a hash for a different secret must not
    # authenticate: the stored hash is verified, not just the public prefix.
    with Session(db_engine) as session, session.begin():
        session.add(
            ApiKey(
                org_id=tenant.organization_id,
                user_id=tenant.user_id,
                name="manual",
                prefix=prefix,
                key_hash=hash_api_key(other_key),
                scopes=["read"],
            )
        )

    response = client.get(
        "/v1/principal", headers={"Authorization": f"Bearer {raw_key}"}
    )

    assert response.status_code == 401
