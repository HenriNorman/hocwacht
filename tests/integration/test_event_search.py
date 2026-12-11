"""Event full-text search integration tests."""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from hocwacht.models.event import Event
from hocwacht.utils.time import utcnow
from tests.harness.routing import create_source
from tests.harness.tenancy import Tenant, auth_header


def _insert_event(
    engine: Engine,
    tenant: Tenant,
    source_id: str,
    *,
    event_type: str,
    external_event_id: str | None = None,
    payload: dict[str, Any] | None = None,
    created_at: Any = None,
) -> UUID:
    with Session(engine) as session, session.begin():
        event = Event(
            org_id=tenant.organization_id,
            source_id=UUID(source_id),
            provider="generic",
            external_event_id=external_event_id,
            event_type=event_type,
            occurred_at=utcnow(),
            idempotency_key=f"idem-{uuid4()}",
            payload=payload or {},
            raw_body=b"{}",
            status="received",
            created_at=created_at or utcnow(),
            updated_at=created_at or utcnow(),
        )
        session.add(event)
        session.flush()
        return event.id


def _search(client: TestClient, tenant: Tenant, query: str, **params: Any) -> Any:
    return client.get(
        "/v1/events",
        params={"q": query, **params},
        headers=auth_header(tenant),
    )


def _event_types(response: Any) -> list[str]:
    assert response.status_code == 200, response.text
    return [item["event_type"] for item in response.json()["items"]]


def test_search_finds_events_by_event_type(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    source = create_source(client, tenant)
    _insert_event(db_engine, tenant, source["id"], event_type="issues.opened")
    _insert_event(db_engine, tenant, source["id"], event_type="push")

    response = _search(client, tenant, "issues.opened")

    assert _event_types(response) == ["issues.opened"]


def test_search_matches_external_event_id_and_payload_text(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    source = create_source(client, tenant)
    _insert_event(
        db_engine,
        tenant,
        source["id"],
        event_type="push",
        external_event_id="evt_needle",
        payload={"title": "Database outage in eu-west"},
    )
    _insert_event(
        db_engine,
        tenant,
        source["id"],
        event_type="push",
        external_event_id="evt_other",
        payload={"title": "Routine deploy"},
    )

    assert _event_types(_search(client, tenant, "evt_needle")) == ["push"]
    response = _search(client, tenant, "outage")
    assert len(response.json()["items"]) == 1
    assert response.json()["items"][0]["external_event_id"] == "evt_needle"


def test_search_is_tenant_isolated(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
) -> None:
    acme = tenant_factory(name="Acme", slug="acme")
    beta = tenant_factory(name="Beta", slug="beta")
    acme_source = create_source(client, acme)
    beta_source = create_source(client, beta)
    _insert_event(
        db_engine,
        acme,
        acme_source["id"],
        event_type="issues.opened",
        payload={"title": "Acme issue"},
    )
    _insert_event(
        db_engine,
        beta,
        beta_source["id"],
        event_type="issues.opened",
        payload={"title": "Beta secret"},
    )

    assert len(_event_types(_search(client, acme, "issues.opened"))) == 1
    assert _event_types(_search(client, acme, "Beta")) == []
    assert len(_event_types(_search(client, beta, "issues.opened"))) == 1


def test_search_does_not_index_unlisted_or_secret_fields(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    source = create_source(client, tenant)
    _insert_event(
        db_engine,
        tenant,
        source["id"],
        event_type="payment.succeeded",
        payload={"title": "Safe title", "token": "super-secret-token"},
    )

    assert _event_types(_search(client, tenant, "Safe")) == ["payment.succeeded"]
    assert _event_types(_search(client, tenant, "super-secret-token")) == []


def test_search_combines_with_filters(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    source = create_source(client, tenant)
    _insert_event(db_engine, tenant, source["id"], event_type="issues.opened")
    _insert_event(db_engine, tenant, source["id"], event_type="push")

    assert _event_types(_search(client, tenant, "issues", event_type="push")) == []
    response = _search(
        client, tenant, "issues.opened", source_id=source["id"], status="received"
    )
    assert _event_types(response) == ["issues.opened"]


def test_search_pagination_uses_the_keyset_cursor(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    source = create_source(client, tenant)
    now = utcnow()
    for index in range(3):
        _insert_event(
            db_engine,
            tenant,
            source["id"],
            event_type="issues.opened",
            external_event_id=f"evt_{index}",
            created_at=now - timedelta(minutes=index),
        )

    first = _search(client, tenant, "issues.opened", limit=2)
    assert first.status_code == 200
    body = first.json()
    assert body["has_more"] is True
    assert body["next_cursor"]

    second = _search(
        client, tenant, "issues.opened", limit=2, cursor=body["next_cursor"]
    )
    assert second.status_code == 200
    second_body = second.json()
    assert second_body["has_more"] is False
    first_ids = {item["id"] for item in body["items"]}
    second_ids = {item["id"] for item in second_body["items"]}
    assert first_ids.isdisjoint(second_ids)


def test_search_with_no_matches_returns_an_empty_page(
    client: TestClient, tenant_factory: Any, clean_redis: None
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")

    response = _search(client, tenant, "nothing-matches-this")

    assert response.status_code == 200
    assert response.json() == {"items": [], "next_cursor": None, "has_more": False}
