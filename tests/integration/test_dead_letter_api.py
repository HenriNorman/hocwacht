"""Delivery, attempt, and dead-letter API tests."""

from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from hocwacht.core.security import Role
from hocwacht.models.audit_log import AuditLog
from hocwacht.models.dead_letter_entry import DeadLetterEntry
from hocwacht.models.delivery import Delivery
from hocwacht.models.delivery_attempt import DeliveryAttempt
from hocwacht.models.outbox_event import OutboxEvent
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
) -> UUID:
    source = create_source(client, tenant)
    destination = create_destination(client, tenant)
    create_rule(client, tenant, destination["id"])
    response = send_webhook(client, source, event_body(event_id=f"evt_{uuid4().hex}"))
    assert response.status_code == 202, response.text

    with Session(db_engine) as session:
        delivery = session.scalar(
            select(Delivery).where(Delivery.org_id == tenant.organization_id)
        )
        assert delivery is not None
        return delivery.id


def _add_attempts(db_engine: Engine, delivery_id: UUID, org_id: UUID) -> None:
    now = utcnow()
    with Session(db_engine) as session:
        session.add_all(
            [
                DeliveryAttempt(
                    org_id=org_id,
                    delivery_id=delivery_id,
                    attempt_number=1,
                    request_url="https://93.184.216.34/hook",
                    request_method="POST",
                    response_status_code=500,
                    response_body="first",
                    outcome="retryable",
                    duration_ms=12,
                    started_at=now,
                    finished_at=now,
                ),
                DeliveryAttempt(
                    org_id=org_id,
                    delivery_id=delivery_id,
                    attempt_number=2,
                    request_url="https://93.184.216.34/hook",
                    request_method="POST",
                    response_status_code=200,
                    response_body="second",
                    outcome="success",
                    duration_ms=8,
                    started_at=now,
                    finished_at=now,
                ),
            ]
        )
        session.commit()


def _make_dead_letter(
    db_engine: Engine,
    tenant: Tenant,
    delivery_id: UUID,
    *,
    attempts: int = 5,
) -> UUID:
    with Session(db_engine) as session:
        delivery = session.get(Delivery, delivery_id)
        assert delivery is not None
        delivery.status = "dead_lettered"
        delivery.attempts = attempts
        delivery.last_error = "HTTP 503"

        entry = DeadLetterEntry(
            org_id=tenant.organization_id,
            delivery_id=delivery_id,
            reason="max_attempts",
            last_error="HTTP 503",
            attempts=attempts,
        )
        session.add(entry)
        session.commit()
        return entry.id


def _audit_actions(db_engine: Engine, org_id: UUID, prefix: str) -> list[str]:
    with Session(db_engine) as session:
        return sorted(
            session.scalars(
                select(AuditLog.action).where(
                    AuditLog.org_id == org_id,
                    AuditLog.action.like(f"{prefix}%"),
                )
            )
        )


def test_get_delivery_and_ordered_attempts(
    client: TestClient, tenant_factory: Any, db_engine: Engine
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    delivery_id = _create_delivery(client, tenant, db_engine)
    _add_attempts(db_engine, delivery_id, tenant.organization_id)

    response = client.get(f"/v1/deliveries/{delivery_id}", headers=auth_header(tenant))
    assert response.status_code == 200
    body = response.json()
    assert body["id"] == str(delivery_id)
    assert body["status"] == "pending"
    assert body["attempts"] == 0

    attempts = client.get(
        f"/v1/deliveries/{delivery_id}/attempts", headers=auth_header(tenant)
    )
    assert attempts.status_code == 200
    payload = attempts.json()
    assert payload["total"] == 2
    assert [item["attempt_number"] for item in payload["items"]] == [1, 2]
    assert [item["response_status_code"] for item in payload["items"]] == [500, 200]


def test_delivery_access_is_scoped_to_the_organization(
    client: TestClient, tenant_factory: Any, db_engine: Engine
) -> None:
    org_a = tenant_factory(name="A", slug="org-a")
    org_b = tenant_factory(name="B", slug="org-b")
    delivery_id = _create_delivery(client, org_a, db_engine)

    assert (
        client.get(
            f"/v1/deliveries/{delivery_id}", headers=auth_header(org_b)
        ).status_code
        == 404
    )
    assert (
        client.get(
            f"/v1/deliveries/{delivery_id}/attempts", headers=auth_header(org_b)
        ).status_code
        == 404
    )


def test_list_and_get_dead_letter_entries(
    client: TestClient, tenant_factory: Any, db_engine: Engine
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    delivery_id = _create_delivery(client, tenant, db_engine)
    entry_id = _make_dead_letter(db_engine, tenant, delivery_id)

    listed = client.get("/v1/dead-letter", headers=auth_header(tenant))
    assert listed.status_code == 200
    assert listed.json()["total"] == 1
    assert listed.json()["items"][0]["id"] == str(entry_id)

    fetched = client.get(f"/v1/dead-letter/{entry_id}", headers=auth_header(tenant))
    assert fetched.status_code == 200
    body = fetched.json()
    assert body["delivery_id"] == str(delivery_id)
    assert body["reason"] == "max_attempts"
    assert body["attempts"] == 5


def test_retry_dead_letter_requeues_through_the_outbox(
    client: TestClient, tenant_factory: Any, db_engine: Engine
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    delivery_id = _create_delivery(client, tenant, db_engine)
    entry_id = _make_dead_letter(db_engine, tenant, delivery_id)

    response = client.post(
        f"/v1/dead-letter/{entry_id}/retry", headers=auth_header(tenant)
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["id"] == str(delivery_id)
    assert body["status"] == "queued"
    assert body["attempts"] == 0

    with Session(db_engine) as session:
        delivery = session.get(Delivery, delivery_id)
        assert delivery is not None
        assert delivery.status == "queued"
        assert delivery.attempts == 0
        assert delivery.next_attempt_at is None
        assert delivery.last_error is None
        assert session.get(DeadLetterEntry, entry_id) is None

        outbox = list(
            session.scalars(
                select(OutboxEvent).where(
                    OutboxEvent.org_id == tenant.organization_id,
                    OutboxEvent.event_type.like("delivery.retry:%"),
                )
            )
        )
        assert len(outbox) == 1
        assert outbox[0].aggregate_id == delivery_id

    assert _audit_actions(db_engine, tenant.organization_id, "dead_letter.") == [
        "dead_letter.retried"
    ]

    # The entry is consumed, so a second retry is a 404.
    assert (
        client.post(
            f"/v1/dead-letter/{entry_id}/retry", headers=auth_header(tenant)
        ).status_code
        == 404
    )


def test_delete_dead_letter_entry_dismisses_it(
    client: TestClient, tenant_factory: Any, db_engine: Engine
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    delivery_id = _create_delivery(client, tenant, db_engine)
    entry_id = _make_dead_letter(db_engine, tenant, delivery_id)

    response = client.delete(f"/v1/dead-letter/{entry_id}", headers=auth_header(tenant))
    assert response.status_code == 204

    assert (
        client.get(
            f"/v1/dead-letter/{entry_id}", headers=auth_header(tenant)
        ).status_code
        == 404
    )
    with Session(db_engine) as session:
        delivery = session.get(Delivery, delivery_id)
        assert delivery is not None
        assert delivery.status == "dead_lettered"

    assert _audit_actions(db_engine, tenant.organization_id, "dead_letter.") == [
        "dead_letter.deleted"
    ]


def test_dead_letter_access_is_scoped_to_the_organization(
    client: TestClient, tenant_factory: Any, db_engine: Engine
) -> None:
    org_a = tenant_factory(name="A", slug="org-a")
    org_b = tenant_factory(name="B", slug="org-b")
    delivery_id = _create_delivery(client, org_a, db_engine)
    entry_id = _make_dead_letter(db_engine, org_a, delivery_id)

    assert (
        client.get(
            f"/v1/dead-letter/{entry_id}", headers=auth_header(org_b)
        ).status_code
        == 404
    )
    assert (
        client.post(
            f"/v1/dead-letter/{entry_id}/retry", headers=auth_header(org_b)
        ).status_code
        == 404
    )
    assert (
        client.delete(
            f"/v1/dead-letter/{entry_id}", headers=auth_header(org_b)
        ).status_code
        == 404
    )
    assert (
        client.get("/v1/dead-letter", headers=auth_header(org_b)).json()["total"] == 0
    )


def test_dead_letter_permissions(
    client: TestClient, tenant_factory: Any, db_engine: Engine
) -> None:
    viewer = tenant_factory(name="Viewer", slug="viewer", role=Role.VIEWER)

    assert client.get("/v1/dead-letter", headers=auth_header(viewer)).status_code == 200
    assert (
        client.get(f"/v1/deliveries/{uuid4()}", headers=auth_header(viewer)).status_code
        == 404
    )
    assert (
        client.post(
            f"/v1/dead-letter/{uuid4()}/retry", headers=auth_header(viewer)
        ).status_code
        == 403
    )
    assert (
        client.delete(
            f"/v1/dead-letter/{uuid4()}", headers=auth_header(viewer)
        ).status_code
        == 403
    )

    developer = tenant_factory(name="Developer", slug="developer", role=Role.DEVELOPER)
    developer_delivery = _create_delivery(client, developer, db_engine)
    developer_entry = _make_dead_letter(db_engine, developer, developer_delivery)

    assert (
        client.post(
            f"/v1/dead-letter/{developer_entry}/retry",
            headers=auth_header(developer),
        ).status_code
        == 200
    )
