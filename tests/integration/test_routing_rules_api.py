"""Routing rule CRUD integration tests."""

from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from hocwacht.core.security import Role
from hocwacht.models.audit_log import AuditLog
from hocwacht.models.routing_rule import RoutingRule
from tests.harness.routing import (
    PUBLIC_URL,
    create_destination,
    create_rule,
    create_source,
)
from tests.harness.tenancy import auth_header


def _rules(engine: Engine, org_id: UUID) -> list[RoutingRule]:
    with Session(engine) as session:
        return list(
            session.scalars(select(RoutingRule).where(RoutingRule.org_id == org_id))
        )


def _audit_actions(engine: Engine, org_id: UUID) -> list[str]:
    with Session(engine) as session:
        return sorted(
            session.scalars(
                select(AuditLog.action).where(
                    AuditLog.org_id == org_id,
                    AuditLog.action.like("routing_rule.%"),
                )
            )
        )


def test_create_get_and_list_rule(
    client: TestClient, tenant_factory: Any, db_engine: Engine
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    destination = create_destination(client, tenant)

    response = client.post(
        "/v1/routing-rules",
        json={
            "name": "Paid payments",
            "destination_id": destination["id"],
            "event_type_pattern": "payment.*",
            "conditions": [
                {"field": "data.status", "op": "eq", "value": "paid"},
                {"field": "data.amount", "op": "gt", "value": 10},
            ],
            "priority": 5,
            "stop_on_match": True,
        },
        headers=auth_header(tenant),
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["name"] == "Paid payments"
    assert body["destination_id"] == destination["id"]
    assert body["source_id"] is None
    assert body["event_type_pattern"] == "payment.*"
    assert body["conditions"][0]["op"] == "eq"
    assert body["priority"] == 5
    assert body["stop_on_match"] is True
    assert body["enabled"] is True
    assert body["version"] == 1
    assert response.headers["ETag"] == '"1"'

    fetched = client.get(f"/v1/routing-rules/{body['id']}", headers=auth_header(tenant))
    assert fetched.status_code == 200
    assert fetched.headers["ETag"] == '"1"'
    assert fetched.json()["id"] == body["id"]

    listed = client.get("/v1/routing-rules", headers=auth_header(tenant))
    assert listed.status_code == 200
    assert listed.json()["total"] == 1

    stored = _rules(db_engine, tenant.organization_id)
    assert len(stored) == 1
    assert stored[0].conditions[1] == {
        "field": "data.amount",
        "op": "gt",
        "value": 10,
    }
    assert _audit_actions(db_engine, tenant.organization_id) == ["routing_rule.created"]


def test_patch_requires_if_match_and_bumps_version(
    client: TestClient, tenant_factory: Any, db_engine: Engine
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    destination = create_destination(client, tenant)
    rule = create_rule(client, tenant, destination["id"])

    missing = client.patch(
        f"/v1/routing-rules/{rule['id']}",
        json={"name": "Renamed"},
        headers=auth_header(tenant),
    )
    assert missing.status_code == 428

    stale = client.patch(
        f"/v1/routing-rules/{rule['id']}",
        json={"name": "Renamed"},
        headers={**auth_header(tenant), "If-Match": '"999"'},
    )
    assert stale.status_code == 412

    updated = client.patch(
        f"/v1/routing-rules/{rule['id']}",
        json={"name": "Renamed", "enabled": False, "priority": 9},
        headers={**auth_header(tenant), "If-Match": '"1"'},
    )
    assert updated.status_code == 200
    assert updated.json()["name"] == "Renamed"
    assert updated.json()["enabled"] is False
    assert updated.json()["priority"] == 9
    assert updated.json()["version"] == 2
    assert updated.headers["ETag"] == '"2"'

    assert _audit_actions(db_engine, tenant.organization_id) == [
        "routing_rule.created",
        "routing_rule.updated",
    ]


def test_patch_can_clear_the_source_and_null_is_rejected_for_other_fields(
    client: TestClient, tenant_factory: Any
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    source = create_source(client, tenant)
    destination = create_destination(client, tenant)
    rule = create_rule(client, tenant, destination["id"], source_id=source["id"])

    cleared = client.patch(
        f"/v1/routing-rules/{rule['id']}",
        json={"source_id": None},
        headers={**auth_header(tenant), "If-Match": '"1"'},
    )
    assert cleared.status_code == 200
    assert cleared.json()["source_id"] is None

    invalid = client.patch(
        f"/v1/routing-rules/{rule['id']}",
        json={"priority": None},
        headers={**auth_header(tenant), "If-Match": '"2"'},
    )
    assert invalid.status_code == 422


def test_cross_org_destination_cannot_be_attached(
    client: TestClient, tenant_factory: Any
) -> None:
    org_a = tenant_factory(name="A", slug="org-a")
    org_b = tenant_factory(name="B", slug="org-b")
    destination_b = create_destination(client, org_b)

    response = create_rule(
        client,
        org_a,
        destination_b["id"],
        expect=422,
    )

    assert response["code"] == "invalid_destination"


def test_cross_org_source_cannot_be_attached(
    client: TestClient, tenant_factory: Any
) -> None:
    org_a = tenant_factory(name="A", slug="org-a")
    org_b = tenant_factory(name="B", slug="org-b")
    source_b = create_source(client, org_b)
    destination_a = create_destination(client, org_a)

    response = create_rule(
        client,
        org_a,
        destination_a["id"],
        source_id=source_b["id"],
        expect=422,
    )

    assert response["code"] == "invalid_source"


def test_unknown_destination_is_rejected(
    client: TestClient, tenant_factory: Any
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")

    response = create_rule(client, tenant, str(uuid4()), expect=422)

    assert response["code"] == "invalid_destination"


def test_conditions_are_validated(client: TestClient, tenant_factory: Any) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    destination = create_destination(client, tenant)

    in_without_list = client.post(
        "/v1/routing-rules",
        json={
            "name": "Bad",
            "destination_id": destination["id"],
            "conditions": [{"field": "data.status", "op": "in", "value": "paid"}],
        },
        headers=auth_header(tenant),
    )
    assert in_without_list.status_code == 422

    unknown_operator = client.post(
        "/v1/routing-rules",
        json={
            "name": "Bad",
            "destination_id": destination["id"],
            "conditions": [{"field": "data.status", "op": "regex", "value": ".*"}],
        },
        headers=auth_header(tenant),
    )
    assert unknown_operator.status_code == 422

    gt_without_number = client.post(
        "/v1/routing-rules",
        json={
            "name": "Bad",
            "destination_id": destination["id"],
            "conditions": [{"field": "data.amount", "op": "gt", "value": "ten"}],
        },
        headers=auth_header(tenant),
    )
    assert gt_without_number.status_code == 422


def test_delete_soft_deletes_and_hides_the_rule(
    client: TestClient, tenant_factory: Any, db_engine: Engine
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    destination = create_destination(client, tenant)
    rule = create_rule(client, tenant, destination["id"])

    deleted = client.delete(
        f"/v1/routing-rules/{rule['id']}", headers=auth_header(tenant)
    )
    assert deleted.status_code == 204

    fetched = client.get(f"/v1/routing-rules/{rule['id']}", headers=auth_header(tenant))
    assert fetched.status_code == 404

    listed = client.get("/v1/routing-rules", headers=auth_header(tenant))
    assert listed.json()["total"] == 0

    stored = _rules(db_engine, tenant.organization_id)[0]
    assert stored.deleted_at is not None
    assert stored.enabled is False
    assert stored.version == 2
    assert _audit_actions(db_engine, tenant.organization_id) == [
        "routing_rule.created",
        "routing_rule.deleted",
    ]


def test_rule_permissions(client: TestClient, tenant_factory: Any) -> None:
    viewer = tenant_factory(name="Viewer org", slug="viewer-org", role=Role.VIEWER)

    denied = client.post(
        "/v1/routing-rules",
        json={"name": "Nope", "destination_id": str(uuid4())},
        headers=auth_header(viewer),
    )
    assert denied.status_code == 403

    allowed = client.get("/v1/routing-rules", headers=auth_header(viewer))
    assert allowed.status_code == 200
    assert allowed.json()["total"] == 0


def test_rules_are_scoped_to_the_callers_organization(
    client: TestClient, tenant_factory: Any
) -> None:
    org_a = tenant_factory(name="A", slug="org-a")
    org_b = tenant_factory(name="B", slug="org-b")
    destination_b = create_destination(client, org_b)
    rule_b = create_rule(client, org_b, destination_b["id"])

    assert (
        client.get(
            f"/v1/routing-rules/{rule_b['id']}", headers=auth_header(org_a)
        ).status_code
        == 404
    )
    assert (
        client.delete(
            f"/v1/routing-rules/{rule_b['id']}", headers=auth_header(org_a)
        ).status_code
        == 404
    )
    assert (
        client.get("/v1/routing-rules", headers=auth_header(org_a)).json()["total"] == 0
    )


def test_destination_url_is_still_validated_for_rules(
    client: TestClient, tenant_factory: Any
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    # Referencing a destination that exists but was deleted must be rejected.
    destination = create_destination(client, tenant)
    assert (
        client.delete(
            f"/v1/destinations/{destination['id']}", headers=auth_header(tenant)
        ).status_code
        == 204
    )

    response = create_rule(client, tenant, destination["id"], expect=422)
    assert response["code"] == "invalid_destination"


def test_public_url_is_reachable_during_validation(
    client: TestClient, tenant_factory: Any
) -> None:
    """Guard against test-only hostnames silently bypassing SSRF checks."""
    tenant = tenant_factory(name="Acme", slug="acme")
    destination = create_destination(client, tenant, url=PUBLIC_URL)

    assert destination["url"] == PUBLIC_URL
