"""Event inspection, keyset pagination, replay, and test-mode tests."""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from hocwacht.core.config import Settings
from hocwacht.core.encryption import encryption_service_for_key
from hocwacht.core.security import Role
from hocwacht.models.audit_log import AuditLog
from hocwacht.models.dead_letter_entry import DeadLetterEntry
from hocwacht.models.delivery import Delivery
from hocwacht.models.delivery_attempt import DeliveryAttempt
from hocwacht.models.destination import Destination
from hocwacht.models.event import Event
from hocwacht.models.outbox_event import OutboxEvent
from hocwacht.models.replay_request import ReplayRequest
from hocwacht.services.delivery.delivery_executor import execute_delivery
from hocwacht.utils.time import ensure_utc, utcnow
from tests.harness.routing import (
    create_destination,
    create_rule,
    create_source,
    event_body,
    send_webhook,
)
from tests.harness.tenancy import Tenant, auth_header


def _send_event(
    client: TestClient,
    source: dict[str, Any],
    *,
    event_type: str = "payment.succeeded",
    event_id: str | None = None,
    extra: dict[str, Any] | None = None,
) -> str:
    response = send_webhook(
        client,
        source,
        event_body(
            event_id=event_id or f"evt_{uuid4().hex}",
            event_type=event_type,
            extra=extra,
        ),
    )
    assert response.status_code == 202, response.text
    return response.json()["event_id"]


def _event(engine: Engine, event_id: str) -> Event:
    with Session(engine) as session:
        event = session.get(Event, UUID(event_id))
        assert event is not None
        return event


def _deliveries(engine: Engine, event_id: str) -> list[Delivery]:
    with Session(engine) as session:
        return list(
            session.scalars(
                select(Delivery)
                .where(Delivery.event_id == UUID(event_id))
                .order_by(Delivery.created_at.asc())
            )
        )


def _audit_actions(engine: Engine, org_id: UUID, prefix: str) -> list[str]:
    with Session(engine) as session:
        return sorted(
            session.scalars(
                select(AuditLog.action).where(
                    AuditLog.org_id == org_id,
                    AuditLog.action.like(f"{prefix}%"),
                )
            )
        )


def _add_attempts(
    engine: Engine, org_id: UUID, delivery_id: UUID, *, count: int = 2
) -> None:
    now = utcnow()
    with Session(engine) as session:
        session.add_all(
            [
                DeliveryAttempt(
                    org_id=org_id,
                    delivery_id=delivery_id,
                    attempt_number=index,
                    request_url="https://93.184.216.34/hook",
                    request_method="POST",
                    response_status_code=500,
                    response_body=f"attempt-{index}",
                    outcome="retryable",
                    duration_ms=5,
                    started_at=now,
                    finished_at=now,
                )
                for index in range(1, count + 1)
            ]
        )
        session.commit()


def _make_dead_letter(engine: Engine, org_id: UUID, delivery_id: UUID) -> UUID:
    with Session(engine) as session:
        delivery = session.get(Delivery, delivery_id)
        assert delivery is not None
        delivery.status = "dead_lettered"
        delivery.attempts = 3
        delivery.last_error = "HTTP 503"
        entry = DeadLetterEntry(
            org_id=org_id,
            delivery_id=delivery_id,
            reason="max_attempts",
            last_error="HTTP 503",
            attempts=3,
        )
        session.add(entry)
        session.commit()
        return entry.id


def _setup_routed_event(
    client: TestClient,
    tenant: Tenant,
    engine: Engine,
) -> tuple[dict[str, Any], dict[str, Any], str, UUID]:
    source = create_source(client, tenant, name="Event source")
    destination = create_destination(client, tenant, name="Event destination")
    create_rule(client, tenant, destination["id"])
    event_id = _send_event(client, source)
    deliveries = _deliveries(engine, event_id)
    assert len(deliveries) == 1
    return source, destination, event_id, deliveries[0].id


def test_event_list_paginates_exactly_once_while_new_events_arrive(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    source = create_source(client, tenant)
    original_ids = [
        _send_event(client, source, event_type=f"page.{index}") for index in range(5)
    ]

    first = client.get("/v1/events", params={"limit": 2}, headers=auth_header(tenant))
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["has_more"] is True
    assert len(body["items"]) == 2
    assert body["items"][0]["received_at"] is not None
    assert "payload" not in body["items"][0]

    # A new event arriving after page one must not shift or duplicate rows
    # already returned by the keyset cursor.
    late_id = _send_event(client, source, event_type="page.late")

    seen = [item["id"] for item in body["items"]]
    cursor = body["next_cursor"]
    while cursor is not None:
        page = client.get(
            "/v1/events",
            params={"limit": 2, "cursor": cursor},
            headers=auth_header(tenant),
        )
        assert page.status_code == 200, page.text
        page_body = page.json()
        seen.extend(item["id"] for item in page_body["items"])
        cursor = page_body["next_cursor"]

    assert len(seen) == len(set(seen))
    assert set(original_ids) <= set(seen)
    assert late_id not in seen
    assert seen == list(reversed(original_ids))


def test_event_list_filters_and_cursor_validation(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    source_a = create_source(client, tenant, name="A")
    source_b = create_source(client, tenant, name="B")
    destination = create_destination(client, tenant)
    create_rule(client, tenant, destination["id"], event_type_pattern="payment.*")

    payment_event = _send_event(
        client, source_a, event_type="payment.succeeded", event_id="evt_payment"
    )
    _send_event(client, source_b, event_type="invoice.created", event_id="evt_invoice")

    by_source = client.get(
        "/v1/events",
        params={"source_id": source_a["id"]},
        headers=auth_header(tenant),
    )
    assert by_source.status_code == 200
    assert [item["id"] for item in by_source.json()["items"]] == [payment_event]

    by_type = client.get(
        "/v1/events",
        params={"event_type": "invoice.created"},
        headers=auth_header(tenant),
    )
    assert by_type.status_code == 200
    assert len(by_type.json()["items"]) == 1
    assert by_type.json()["items"][0]["event_type"] == "invoice.created"

    by_status = client.get(
        "/v1/events",
        params={"status": "received"},
        headers=auth_header(tenant),
    )
    assert by_status.status_code == 200
    assert len(by_status.json()["items"]) == 2

    now = utcnow()
    in_range = client.get(
        "/v1/events",
        params={
            "received_after": (now - timedelta(minutes=1)).isoformat(),
            "received_before": (now + timedelta(minutes=1)).isoformat(),
        },
        headers=auth_header(tenant),
    )
    assert in_range.status_code == 200
    assert len(in_range.json()["items"]) == 2

    invalid_range = client.get(
        "/v1/events",
        params={
            "received_after": (now + timedelta(minutes=1)).isoformat(),
            "received_before": now.isoformat(),
        },
        headers=auth_header(tenant),
    )
    assert invalid_range.status_code == 400
    assert invalid_range.json()["code"] == "invalid_time_range"

    invalid_cursor = client.get(
        "/v1/events",
        params={"cursor": "not-a-cursor"},
        headers=auth_header(tenant),
    )
    assert invalid_cursor.status_code == 400
    assert invalid_cursor.json()["code"] == "invalid_cursor"

    # delivery_status only matches events with a matching delivery.
    with Session(db_engine) as session:
        delivery = session.scalar(
            select(Delivery).where(Delivery.event_id == UUID(payment_event))
        )
        assert delivery is not None
        delivery.status = "delivered"
        session.commit()

    delivered = client.get(
        "/v1/events",
        params={"delivery_status": "delivered"},
        headers=auth_header(tenant),
    )
    assert delivered.status_code == 200
    assert [item["id"] for item in delivered.json()["items"]] == [payment_event]

    # The limit is capped rather than rejected.
    capped = client.get(
        "/v1/events", params={"limit": 500}, headers=auth_header(tenant)
    )
    assert capped.status_code == 200
    assert len(capped.json()["items"]) <= 100


def test_event_detail_includes_payload_deliveries_attempts_and_dead_letter(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    _source, destination, event_id, delivery_id = _setup_routed_event(
        client, tenant, db_engine
    )
    _add_attempts(db_engine, tenant.organization_id, delivery_id, count=2)
    entry_id = _make_dead_letter(db_engine, tenant.organization_id, delivery_id)

    response = client.get(f"/v1/events/{event_id}", headers=auth_header(tenant))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["id"] == event_id
    assert body["payload"]["data"]["amount"] == 100
    assert body["payload_preview"]
    assert body["raw_body_size_bytes"] > 0
    assert body["delivery_count"] == 1
    assert body["attempt_count"] == 2
    assert body["dead_lettered"] is True
    assert body["deliveries"][0]["id"] == str(delivery_id)
    assert body["deliveries"][0]["destination_name"] == destination["name"]
    assert body["deliveries"][0]["attempt_count"] == 2
    assert body["deliveries"][0]["dead_lettered"] is True
    assert body["deliveries"][0]["dead_letter_reason"] == "max_attempts"

    history = client.get(
        f"/v1/events/{event_id}/deliveries", headers=auth_header(tenant)
    )
    assert history.status_code == 200
    assert history.json()["total"] == 1
    assert history.json()["items"][0]["dead_lettered"] is True

    with Session(db_engine) as session:
        entry = session.get(DeadLetterEntry, entry_id)
        assert entry is not None
        assert entry.delivery_id == delivery_id


def test_event_detail_preview_is_bounded_in_list(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
    test_settings: Settings,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    source = create_source(client, tenant)
    event_id = _send_event(
        client,
        source,
        extra={"large": "x" * (test_settings.event_payload_preview_bytes * 2)},
    )

    listed = client.get(
        f"/v1/events?source_id={source['id']}", headers=auth_header(tenant)
    )
    assert listed.status_code == 200
    item = listed.json()["items"][0]
    assert item["id"] == event_id
    assert item["payload_truncated"] is True
    assert len(item["payload_preview"]) <= test_settings.event_payload_preview_bytes
    assert "payload" not in item

    detail = client.get(f"/v1/events/{event_id}", headers=auth_header(tenant))
    assert detail.status_code == 200
    assert len(detail.json()["payload"]["large"]) > len(item["payload_preview"])

    # The preview budget is bytes, not characters: a multi-byte payload must
    # still not exceed the configured limit.
    unicode_event_id = _send_event(
        client,
        source,
        extra={"unicode": "é" * (test_settings.event_payload_preview_bytes * 2)},
    )
    listed_unicode = client.get(
        f"/v1/events?source_id={source['id']}&limit=10",
        headers=auth_header(tenant),
    )
    assert listed_unicode.status_code == 200
    unicode_item = next(
        candidate
        for candidate in listed_unicode.json()["items"]
        if candidate["id"] == unicode_event_id
    )
    assert unicode_item["payload_truncated"] is True
    assert (
        len(unicode_item["payload_preview"].encode("utf-8"))
        <= test_settings.event_payload_preview_bytes
    )


def test_event_access_is_scoped_to_the_organization(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
) -> None:
    org_a = tenant_factory(name="A", slug="org-a")
    org_b = tenant_factory(name="B", slug="org-b")
    _source, _destination, event_id, _delivery_id = _setup_routed_event(
        client, org_a, db_engine
    )

    assert (
        client.get(f"/v1/events/{event_id}", headers=auth_header(org_b)).status_code
        == 404
    )
    assert (
        client.get(
            f"/v1/events/{event_id}/deliveries", headers=auth_header(org_b)
        ).status_code
        == 404
    )
    assert (
        client.post(
            f"/v1/events/{event_id}/replay",
            json={"destination_id": str(uuid4())},
            headers=auth_header(org_b),
        ).status_code
        == 404
    )
    assert client.get("/v1/events", headers=auth_header(org_b)).json()["items"] == []


def test_replay_creates_lineage_and_is_idempotent(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    _source, destination, event_id, live_delivery_id = _setup_routed_event(
        client, tenant, db_engine
    )
    original_event = _event(db_engine, event_id)
    original_payload = original_event.payload
    original_raw_body = original_event.raw_body
    original_updated_at = ensure_utc(original_event.updated_at)

    headers = auth_header(tenant) | {"Idempotency-Key": "replay-once"}
    first = client.post(
        f"/v1/events/{event_id}/replay",
        json={"destination_id": destination["id"], "mode": "replay"},
        headers=headers,
    )
    assert first.status_code == 201, first.text
    replay = first.json()
    assert replay["delivery_mode"] == "replay"
    assert replay["event_id"] == event_id
    assert replay["destination_id"] == destination["id"]
    assert replay["replay_of_delivery_id"] == str(live_delivery_id)
    assert replay["status"] == "pending"

    deliveries = _deliveries(db_engine, event_id)
    assert len(deliveries) == 2
    assert deliveries[1].delivery_mode == "replay"
    assert deliveries[1].replay_of_delivery_id == live_delivery_id

    # The original event is untouched by replay.
    unchanged = _event(db_engine, event_id)
    assert unchanged.payload == original_payload
    assert unchanged.raw_body == original_raw_body
    assert ensure_utc(unchanged.updated_at) == original_updated_at

    with Session(db_engine) as session:
        outbox = session.scalar(
            select(OutboxEvent).where(OutboxEvent.aggregate_id == UUID(replay["id"]))
        )
        assert outbox is not None
        assert outbox.event_type == "delivery.scheduled"
        assert outbox.payload["delivery_mode"] == "replay"

    duplicate = client.post(
        f"/v1/events/{event_id}/replay",
        json={"destination_id": destination["id"], "mode": "replay"},
        headers=headers,
    )
    assert duplicate.status_code == 200, duplicate.text
    assert duplicate.json()["id"] == replay["id"]
    assert len(_deliveries(db_engine, event_id)) == 2

    second_destination = create_destination(client, tenant, name="Other")
    conflict = client.post(
        f"/v1/events/{event_id}/replay",
        json={"destination_id": second_destination["id"], "mode": "replay"},
        headers=headers,
    )
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "conflict"

    # Without a key every request creates a new replay delivery.
    first_unkeyed = client.post(
        f"/v1/events/{event_id}/replay",
        json={"destination_id": destination["id"]},
        headers=auth_header(tenant),
    )
    second_unkeyed = client.post(
        f"/v1/events/{event_id}/replay",
        json={"destination_id": destination["id"]},
        headers=auth_header(tenant),
    )
    assert first_unkeyed.status_code == 201
    assert second_unkeyed.status_code == 201
    assert first_unkeyed.json()["id"] != second_unkeyed.json()["id"]

    assert "event.replayed" in _audit_actions(
        db_engine, tenant.organization_id, "event."
    )
    with Session(db_engine) as session:
        requests = list(
            session.scalars(
                select(ReplayRequest).where(
                    ReplayRequest.org_id == tenant.organization_id
                )
            )
        )
        assert len(requests) == 1
        assert requests[0].idempotency_key == "replay-once"


def test_replay_rejects_missing_or_disabled_destination(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    _source, destination, event_id, _delivery_id = _setup_routed_event(
        client, tenant, db_engine
    )

    missing = client.post(
        f"/v1/events/{event_id}/replay",
        json={"destination_id": str(uuid4())},
        headers=auth_header(tenant),
    )
    assert missing.status_code == 404

    with Session(db_engine) as session:
        row = session.get(Destination, UUID(destination["id"]))
        assert row is not None
        row.deleted_at = utcnow()
        session.commit()

    disabled = client.post(
        f"/v1/events/{event_id}/replay",
        json={"destination_id": destination["id"]},
        headers=auth_header(tenant),
    )
    assert disabled.status_code == 404


async def test_test_mode_does_not_create_live_delivery_or_call_the_destination(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
    async_session: AsyncSession,
    test_settings: Settings,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    _source, destination, event_id, live_delivery_id = _setup_routed_event(
        client, tenant, db_engine
    )

    response = client.post(
        f"/v1/events/{event_id}/test",
        json={"destination_id": destination["id"], "mode": "test"},
        headers=auth_header(tenant),
    )
    assert response.status_code == 201, response.text
    test_delivery = response.json()
    assert test_delivery["delivery_mode"] == "test"
    assert test_delivery["replay_of_delivery_id"] is None
    assert test_delivery["status"] == "pending"

    deliveries = _deliveries(db_engine, event_id)
    assert len(deliveries) == 2
    assert sum(1 for delivery in deliveries if delivery.delivery_mode == "live") == 1

    with Session(db_engine) as session:
        outbox = session.scalar(
            select(OutboxEvent).where(
                OutboxEvent.aggregate_id == UUID(test_delivery["id"])
            )
        )
        assert outbox is not None
        assert outbox.event_type == "delivery.test"
        assert outbox.payload["delivery_mode"] == "test"

    called = False

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        raise AssertionError("test mode must not call the destination")

    encryption = encryption_service_for_key(
        test_settings.encryption_key.get_secret_value()
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client_:
        result = await execute_delivery(
            async_session,
            delivery_id=UUID(test_delivery["id"]),
            settings=test_settings,
            encryption=encryption,
            client=client_,
        )

    assert called is False
    assert result.status == "delivered"
    assert result.outcome == "test"

    with Session(db_engine) as session:
        row = session.get(Delivery, UUID(test_delivery["id"]))
        assert row is not None
        assert row.status == "delivered"
        assert row.attempts == 1
        assert row.delivered_at is not None
        attempt = session.scalar(
            select(DeliveryAttempt).where(
                DeliveryAttempt.delivery_id == UUID(test_delivery["id"])
            )
        )
        assert attempt is not None
        assert attempt.outcome == "test"

        live = session.get(Delivery, live_delivery_id)
        assert live is not None
        assert live.status == "pending"
        assert live.attempts == 0

    assert "event.test_delivery_requested" in _audit_actions(
        db_engine, tenant.organization_id, "event."
    )


def test_event_and_replay_permissions(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
) -> None:
    owner = tenant_factory(name="Owner", slug="owner")
    owner_source = create_source(client, owner)
    owner_event_id = _send_event(client, owner_source)

    viewer = tenant_factory(name="Viewer", slug="viewer", role=Role.VIEWER)
    assert client.get("/v1/events", headers=auth_header(viewer)).status_code == 200
    assert (
        client.get(
            f"/v1/events/{owner_event_id}", headers=auth_header(viewer)
        ).status_code
        == 404
    )
    assert (
        client.post(
            f"/v1/events/{owner_event_id}/replay",
            json={"destination_id": str(uuid4())},
            headers=auth_header(viewer),
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/v1/events/{owner_event_id}/test",
            json={"destination_id": str(uuid4())},
            headers=auth_header(viewer),
        ).status_code
        == 403
    )

    developer = tenant_factory(name="Developer", slug="developer", role=Role.DEVELOPER)
    dev_source = create_source(client, developer)
    dev_destination = create_destination(client, developer)
    create_rule(client, developer, dev_destination["id"])
    dev_event_id = _send_event(client, dev_source)

    assert (
        client.post(
            f"/v1/events/{dev_event_id}/replay",
            json={"destination_id": dev_destination["id"]},
            headers=auth_header(developer),
        ).status_code
        == 201
    )
    assert (
        client.post(
            f"/v1/events/{dev_event_id}/test",
            json={"destination_id": dev_destination["id"]},
            headers=auth_header(developer),
        ).status_code
        == 201
    )
