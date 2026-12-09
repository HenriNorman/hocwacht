"""Routing fan-out, delivery uniqueness, and outbox dispatcher tests."""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from hocwacht.models.audit_log import AuditLog
from hocwacht.models.delivery import Delivery
from hocwacht.models.event import Event
from hocwacht.models.outbox_event import OutboxEvent
from hocwacht.models.routing_rule import RoutingRule
from hocwacht.services.delivery.outbox_dispatcher import dispatch_pending
from hocwacht.utils.time import utcnow
from tests.harness.routing import (
    create_destination,
    create_rule,
    create_source,
    event_body,
    send_webhook,
)


def _deliveries(engine: Engine, org_id: UUID) -> list[Delivery]:
    with Session(engine) as session:
        return list(
            session.scalars(
                select(Delivery)
                .where(Delivery.org_id == org_id)
                .order_by(Delivery.created_at.asc())
            )
        )


def _outbox(engine: Engine, org_id: UUID) -> list[OutboxEvent]:
    with Session(engine) as session:
        return list(
            session.scalars(
                select(OutboxEvent)
                .where(OutboxEvent.org_id == org_id)
                .order_by(OutboxEvent.created_at.asc())
            )
        )


def _events(engine: Engine, org_id: UUID) -> list[Event]:
    with Session(engine) as session:
        return list(session.scalars(select(Event).where(Event.org_id == org_id)))


def _event_audit_count(engine: Engine, org_id: UUID) -> int:
    with Session(engine) as session:
        return len(
            list(
                session.scalars(
                    select(AuditLog).where(
                        AuditLog.org_id == org_id,
                        AuditLog.action == "event.received",
                    )
                )
            )
        )


def test_one_event_matching_two_rules_creates_two_deliveries(
    client: TestClient, tenant_factory: Any, db_engine: Engine, clean_redis: None
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    source = create_source(client, tenant)
    first = create_destination(client, tenant, name="First")
    second = create_destination(client, tenant, name="Second")
    create_rule(client, tenant, first["id"], event_type_pattern="payment.*")
    create_rule(client, tenant, second["id"], event_type_pattern="payment.*")

    response = send_webhook(client, source, event_body())

    assert response.status_code == 202
    deliveries = _deliveries(db_engine, tenant.organization_id)
    assert len(deliveries) == 2
    assert {str(delivery.destination_id) for delivery in deliveries} == {
        first["id"],
        second["id"],
    }
    assert {delivery.delivery_mode for delivery in deliveries} == {"live"}
    assert {delivery.status for delivery in deliveries} == {"pending"}

    outbox = _outbox(db_engine, tenant.organization_id)
    assert len(outbox) == 2
    assert {row.aggregate_type for row in outbox} == {"delivery"}
    assert {row.event_type for row in outbox} == {"delivery.scheduled"}
    assert {row.status for row in outbox} == {"pending"}
    assert {row.aggregate_id for row in outbox} == {
        delivery.id for delivery in deliveries
    }
    assert _event_audit_count(db_engine, tenant.organization_id) == 1


def test_two_rules_for_the_same_destination_create_one_delivery(
    client: TestClient, tenant_factory: Any, db_engine: Engine, clean_redis: None
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    source = create_source(client, tenant)
    destination = create_destination(client, tenant)
    create_rule(client, tenant, destination["id"], priority=1)
    create_rule(client, tenant, destination["id"], priority=2)

    send_webhook(client, source, event_body())

    assert len(_deliveries(db_engine, tenant.organization_id)) == 1
    assert len(_outbox(db_engine, tenant.organization_id)) == 1


def test_stop_on_match_prevents_later_rules(
    client: TestClient, tenant_factory: Any, db_engine: Engine, clean_redis: None
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    source = create_source(client, tenant)
    first = create_destination(client, tenant, name="First")
    second = create_destination(client, tenant, name="Second")
    create_rule(client, tenant, first["id"], priority=1, stop_on_match=True)
    create_rule(client, tenant, second["id"], priority=2)

    send_webhook(client, source, event_body())

    deliveries = _deliveries(db_engine, tenant.organization_id)
    assert [str(delivery.destination_id) for delivery in deliveries] == [first["id"]]


def test_priority_controls_which_rule_stops_the_chain(
    client: TestClient, tenant_factory: Any, db_engine: Engine, clean_redis: None
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    source = create_source(client, tenant)
    low = create_destination(client, tenant, name="Low")
    high = create_destination(client, tenant, name="High")
    create_rule(client, tenant, high["id"], priority=1, stop_on_match=True)
    create_rule(client, tenant, low["id"], priority=10, stop_on_match=True)

    send_webhook(client, source, event_body())

    assert [
        str(delivery.destination_id)
        for delivery in _deliveries(db_engine, tenant.organization_id)
    ] == [high["id"]]


def test_disabled_rules_do_not_route(
    client: TestClient, tenant_factory: Any, db_engine: Engine, clean_redis: None
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    source = create_source(client, tenant)
    destination = create_destination(client, tenant)
    create_rule(client, tenant, destination["id"], enabled=False)

    response = send_webhook(client, source, event_body())

    assert response.status_code == 202
    assert len(_events(db_engine, tenant.organization_id)) == 1
    assert _deliveries(db_engine, tenant.organization_id) == []
    assert _outbox(db_engine, tenant.organization_id) == []


def test_rule_source_filter_is_org_scoped(
    client: TestClient, tenant_factory: Any, db_engine: Engine, clean_redis: None
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    source_a = create_source(client, tenant, name="A")
    source_b = create_source(client, tenant, name="B")
    destination = create_destination(client, tenant)
    create_rule(client, tenant, destination["id"], source_id=source_a["id"])

    send_webhook(client, source_b, event_body(event_id="evt_b"))
    assert _deliveries(db_engine, tenant.organization_id) == []

    send_webhook(client, source_a, event_body(event_id="evt_a"))
    assert len(_deliveries(db_engine, tenant.organization_id)) == 1


def test_conditions_are_evaluated_against_the_stored_payload(
    client: TestClient, tenant_factory: Any, db_engine: Engine, clean_redis: None
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    source = create_source(client, tenant)
    destination = create_destination(client, tenant)
    create_rule(
        client,
        tenant,
        destination["id"],
        event_type_pattern="payment.*",
        conditions=[
            {"field": "data.status", "op": "eq", "value": "paid"},
            {"field": "data.amount", "op": "gt", "value": 50},
        ],
    )

    send_webhook(
        client,
        source,
        event_body(event_id="evt_paid", status="paid", amount=100),
    )
    assert len(_deliveries(db_engine, tenant.organization_id)) == 1

    send_webhook(
        client,
        source,
        event_body(event_id="evt_failed", status="failed", amount=100),
    )
    send_webhook(
        client,
        source,
        event_body(event_id="evt_small", status="paid", amount=10),
    )
    assert len(_deliveries(db_engine, tenant.organization_id)) == 1
    assert len(_events(db_engine, tenant.organization_id)) == 3


def test_duplicate_webhook_does_not_duplicate_deliveries(
    client: TestClient, tenant_factory: Any, db_engine: Engine, clean_redis: None
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    source = create_source(client, tenant)
    destination = create_destination(client, tenant)
    create_rule(client, tenant, destination["id"])
    body = event_body(event_id="evt_dup_route")

    first = send_webhook(client, source, body)
    second = send_webhook(client, source, body)

    assert first.status_code == 202
    assert second.status_code == 200
    assert len(_deliveries(db_engine, tenant.organization_id)) == 1
    assert len(_outbox(db_engine, tenant.organization_id)) == 1


def test_live_delivery_uniqueness_is_enforced_by_the_database(
    client: TestClient, tenant_factory: Any, db_engine: Engine, clean_redis: None
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    source = create_source(client, tenant)
    destination = create_destination(client, tenant)
    create_rule(client, tenant, destination["id"])
    send_webhook(client, source, event_body(event_id="evt_unique"))

    with Session(db_engine) as session:
        original = session.scalar(
            select(Delivery).where(Delivery.org_id == tenant.organization_id)
        )
        assert original is not None
        org_id = original.org_id
        event_id = original.event_id
        destination_id = original.destination_id
        duplicate = Delivery(
            org_id=org_id,
            event_id=event_id,
            destination_id=destination_id,
            delivery_mode="live",
            status="pending",
        )
        session.add(duplicate)
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()

    # Replay and test rows are intentionally exempt from the live index.
    with Session(db_engine) as session:
        replay = Delivery(
            org_id=org_id,
            event_id=event_id,
            destination_id=destination_id,
            delivery_mode="replay",
            status="pending",
        )
        session.add(replay)
        session.commit()

    assert len(_deliveries(db_engine, tenant.organization_id)) == 2


async def test_outbox_dispatcher_enqueues_and_marks_dispatched(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
    async_session: Any,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    source = create_source(client, tenant)
    destination = create_destination(client, tenant)
    create_rule(client, tenant, destination["id"])

    send_webhook(client, source, event_body(event_id="evt_outbox"))
    delivery = _deliveries(db_engine, tenant.organization_id)[0]

    enqueued: list[UUID] = []
    dispatched = await dispatch_pending(async_session, enqueue=enqueued.append)

    assert dispatched == 1
    assert enqueued == [delivery.id]

    rows = _outbox(db_engine, tenant.organization_id)
    assert rows[0].status == "dispatched"
    assert rows[0].dispatched_at is not None
    assert rows[0].attempts == 1

    # A second run is a no-op: already dispatched rows are not re-enqueued.
    again = await dispatch_pending(async_session, enqueue=enqueued.append)
    assert again == 0
    assert enqueued == [delivery.id]


async def test_failed_enqueue_is_retried_with_backoff(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
    async_session: Any,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    source = create_source(client, tenant)
    destination = create_destination(client, tenant)
    create_rule(client, tenant, destination["id"])

    send_webhook(client, source, event_body(event_id="evt_retry"))
    delivery = _deliveries(db_engine, tenant.organization_id)[0]

    def fail(_: UUID) -> None:
        raise RuntimeError("broker unavailable")

    dispatched = await dispatch_pending(async_session, enqueue=fail)
    assert dispatched == 0

    rows = _outbox(db_engine, tenant.organization_id)
    assert rows[0].status == "pending"
    assert rows[0].attempts == 1
    assert rows[0].last_error is not None
    assert "broker unavailable" in rows[0].last_error
    retry_at = rows[0].available_at
    assert retry_at > utcnow()

    enqueued: list[UUID] = []
    later = retry_at + timedelta(seconds=1)
    dispatched = await dispatch_pending(
        async_session, enqueue=enqueued.append, now=later
    )

    assert dispatched == 1
    assert enqueued == [delivery.id]
    assert _outbox(db_engine, tenant.organization_id)[0].status == "dispatched"


async def test_a_crash_between_enqueue_and_mark_re_enqueues_the_same_idempotent_task(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
    async_session: Any,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    source = create_source(client, tenant)
    destination = create_destination(client, tenant)
    create_rule(client, tenant, destination["id"])

    send_webhook(client, source, event_body(event_id="evt_crash"))
    delivery = _deliveries(db_engine, tenant.organization_id)[0]

    enqueued: list[UUID] = []
    await dispatch_pending(async_session, enqueue=enqueued.append)

    # Simulate a crash after enqueue but before the dispatched mark committed.
    with Session(db_engine) as session:
        row = session.scalar(
            select(OutboxEvent).where(OutboxEvent.org_id == tenant.organization_id)
        )
        assert row is not None
        row.status = "pending"
        row.dispatched_at = None
        session.commit()

    await dispatch_pending(async_session, enqueue=enqueued.append)

    assert enqueued == [delivery.id, delivery.id]


def test_a_bad_rule_does_not_break_ingestion(
    client: TestClient, tenant_factory: Any, db_engine: Engine, clean_redis: None
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    source = create_source(client, tenant)
    destination = create_destination(client, tenant)

    # Bypass API validation: a bad row may exist because of an old schema or a
    # manual database change.  It must be treated as a non-match.
    with Session(db_engine) as session:
        session.add(
            RoutingRule(
                org_id=tenant.organization_id,
                destination_id=UUID(destination["id"]),
                name="Broken rule",
                conditions=[{"field": "data.status", "op": "regex", "value": ".*"}],
                enabled=True,
            )
        )
        session.commit()

    response = send_webhook(client, source, event_body(event_id="evt_badrule"))

    assert response.status_code == 202
    assert len(_events(db_engine, tenant.organization_id)) == 1
    assert _deliveries(db_engine, tenant.organization_id) == []


def test_routing_errors_are_isolated_from_event_storage(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    source = create_source(client, tenant)
    destination = create_destination(client, tenant)
    create_rule(client, tenant, destination["id"])

    def explode(*args: object, **kwargs: object) -> None:
        raise RuntimeError("routing exploded")

    monkeypatch.setattr(
        "hocwacht.api.v1.endpoints.webhooks.event_router.route_event", explode
    )

    response = send_webhook(client, source, event_body(event_id="evt_isolated"))

    assert response.status_code == 202
    assert len(_events(db_engine, tenant.organization_id)) == 1
    assert _deliveries(db_engine, tenant.organization_id) == []
    assert _outbox(db_engine, tenant.organization_id) == []
    assert _event_audit_count(db_engine, tenant.organization_id) == 1


def test_unrouted_event_is_still_accepted(
    client: TestClient, tenant_factory: Any, db_engine: Engine, clean_redis: None
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    source = create_source(client, tenant)

    response = send_webhook(client, source, event_body(event_id="evt_norules"))

    assert response.status_code == 202
    assert len(_events(db_engine, tenant.organization_id)) == 1
    assert _deliveries(db_engine, tenant.organization_id) == []
    assert _outbox(db_engine, tenant.organization_id) == []


def test_event_outside_rule_source_is_not_routed(
    client: TestClient, tenant_factory: Any, db_engine: Engine, clean_redis: None
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    source = create_source(client, tenant)
    other = create_source(client, tenant, name="Other")
    destination = create_destination(client, tenant)
    create_rule(client, tenant, destination["id"], source_id=source["id"])

    send_webhook(client, other, event_body(event_id="evt_other"))

    assert _deliveries(db_engine, tenant.organization_id) == []
