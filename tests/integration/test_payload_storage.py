"""Object storage, payload download, retention, and replay-fidelity tests.

These tests run against the filesystem backend, so they never need SeaweedFS.
They cover the Feature 8 contract: threshold routing, stored metadata, previews,
short-lived downloads, tenant isolation, checksum-verified replay, retention,
and the failure path when object storage is unavailable.
"""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.engine import Engine
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from hocwacht.core.config import Settings
from hocwacht.core.encryption import encryption_service_for_key
from hocwacht.models.dead_letter_entry import DeadLetterEntry
from hocwacht.models.delivery import Delivery
from hocwacht.models.event import (
    PAYLOAD_STORAGE_INLINE,
    PAYLOAD_STORAGE_OBJECT,
    PAYLOAD_STORAGE_PURGED,
    Event,
)
from hocwacht.models.organization import Organization
from hocwacht.services.delivery.delivery_executor import execute_delivery
from hocwacht.services.storage.backend import (
    PAYLOAD_CONTENT_TYPE,
    StorageError,
    StorageObjectNotFound,
)
from hocwacht.services.storage.download_token import issue_download_token
from hocwacht.services.storage.local import LocalFSBackend
from hocwacht.services.storage.retention import purge_expired_payloads
from hocwacht.utils.time import utcnow
from tests.harness.routing import (
    create_destination,
    create_rule,
    send_webhook,
)
from tests.harness.tenancy import Tenant, auth_header

# Anything above the 64 KiB threshold must be object-backed.
LARGE_BODY_BYTES = 200_000
FIVE_MIB = 5 * 1024 * 1024


def _create_source(
    client: TestClient,
    tenant: Tenant,
    *,
    max_payload_bytes: int | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {"name": "Payload source"}
    if max_payload_bytes is not None:
        body["max_payload_bytes"] = max_payload_bytes
    response = client.post("/v1/sources", json=body, headers=auth_header(tenant))
    assert response.status_code == 201, response.text
    return response.json()


def _large_body(size: int = LARGE_BODY_BYTES) -> bytes:
    return json.dumps(
        {
            "id": f"evt_{uuid4().hex}",
            "type": "payload.large",
            "data": {"blob": "x" * size},
        }
    ).encode()


def _event(db_engine: Engine, event_id: str | UUID) -> Event:
    with Session(db_engine) as session:
        event = session.get(Event, UUID(str(event_id)))
        assert event is not None
        return event


def _ingest_large(
    client: TestClient, tenant: Tenant, *, size: int = LARGE_BODY_BYTES
) -> tuple[bytes, str]:
    source = _create_source(client, tenant, max_payload_bytes=6_000_000)
    body = _large_body(size)
    response = send_webhook(client, source, body)
    assert response.status_code == 202, response.text
    return body, response.json()["event_id"]


async def _execute(
    session: AsyncSession,
    delivery_id: UUID,
    settings: Settings,
    handler: Any,
    storage: LocalFSBackend,
) -> Any:
    encryption = encryption_service_for_key(settings.encryption_key.get_secret_value())
    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        return await execute_delivery(
            session,
            delivery_id=delivery_id,
            settings=settings,
            encryption=encryption,
            client=client,
            storage=storage,
        )


def _setup_delivery(
    client: TestClient, tenant: Tenant, db_engine: Engine, body: bytes
) -> UUID:
    source = _create_source(client, tenant, max_payload_bytes=6_000_000)
    destination = create_destination(client, tenant)
    create_rule(client, tenant, destination["id"])
    response = send_webhook(client, source, body)
    assert response.status_code == 202, response.text

    with Session(db_engine) as session:
        delivery = session.scalar(
            select(Delivery).where(Delivery.org_id == tenant.organization_id)
        )
        assert delivery is not None
        return delivery.id


def _content_path(url: str) -> str:
    parsed = urlparse(url)
    assert parsed.path.endswith("/payload/content")
    return f"{parsed.path}?{parsed.query}"


def _write_object(
    storage: LocalFSBackend, tmp_path: Path, key: str, data: bytes
) -> Path:
    path = tmp_path / "payloads" / key
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


# ---------------------------------------------------------------------------
# Ingestion and metadata
# ---------------------------------------------------------------------------


def test_large_payload_is_stored_as_object_with_metadata(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
    storage: LocalFSBackend,
    tmp_path: Path,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    body, event_id = _ingest_large(client, tenant)

    event = _event(db_engine, event_id)
    assert event.payload_storage_type == PAYLOAD_STORAGE_OBJECT
    assert event.payload_size_bytes == len(body)
    assert event.payload_checksum is not None
    assert len(event.payload_checksum) == 64
    assert event.raw_body == b""
    # The database keeps only a bounded preview, never the full payload.
    assert isinstance(event.payload, str)
    assert len(event.payload.encode("utf-8")) <= 512

    created = event.created_at
    expected_key = (
        f"hocwacht/{tenant.organization_id}/{created:%Y/%m/%d}/{event.id}.json"
    )
    assert event.payload_object_key == expected_key
    stored = (tmp_path / "payloads" / expected_key).read_bytes()
    assert stored == body


def test_small_payload_stays_inline_in_postgres(
    client: TestClient, tenant_factory: Any, db_engine: Engine, clean_redis: None
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    source = _create_source(client, tenant)
    body = json.dumps(
        {"id": "evt_small", "type": "payload.small", "data": {"amount": 42}}
    ).encode()

    response = send_webhook(client, source, body)
    assert response.status_code == 202, response.text
    event_id = response.json()["event_id"]

    event = _event(db_engine, event_id)
    assert event.payload_storage_type == PAYLOAD_STORAGE_INLINE
    assert event.payload_object_key is None
    assert event.payload_size_bytes == len(body)
    assert event.payload_checksum is not None
    assert event.raw_body == body
    assert isinstance(event.payload, dict)


def test_five_megabyte_payload_roundtrips_through_local_storage(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
    storage: LocalFSBackend,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    body, event_id = _ingest_large(client, tenant, size=FIVE_MIB)

    event = _event(db_engine, event_id)
    assert event.payload_storage_type == PAYLOAD_STORAGE_OBJECT
    assert event.payload_size_bytes == len(body)
    assert _read_object(storage, event.payload_object_key) == body

    download = client.get(
        f"/v1/events/{event_id}/payload/download", headers=auth_header(tenant)
    )
    assert download.status_code == 200, download.text
    content = client.get(_content_path(download.json()["url"]))
    assert content.status_code == 200
    assert content.content == body


def _read_object(storage: LocalFSBackend, key: str | None) -> bytes:
    """Tiny synchronous bridge so plain tests can read the async backend."""
    import asyncio

    assert key is not None
    return asyncio.run(storage.get_object(key))


# ---------------------------------------------------------------------------
# Payload endpoints and tenant isolation
# ---------------------------------------------------------------------------


def test_payload_metadata_endpoint_describes_object_storage(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    body, event_id = _ingest_large(client, tenant)

    response = client.get(f"/v1/events/{event_id}/payload", headers=auth_header(tenant))
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["storage_type"] == PAYLOAD_STORAGE_OBJECT
    assert data["size_bytes"] == len(body)
    assert data["checksum"] == _event(db_engine, event_id).payload_checksum
    assert data["object_key"] is not None
    assert data["downloadable"] is True
    assert data["payload"] is None
    assert data["preview_truncated"] is True


def test_payload_metadata_endpoint_returns_inline_payload(
    client: TestClient, tenant_factory: Any, clean_redis: None
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    source = _create_source(client, tenant)
    payload = {"id": "evt_inline", "type": "payload.small", "data": {"ok": True}}
    response = send_webhook(client, source, json.dumps(payload).encode())
    assert response.status_code == 202, response.text
    event_id = response.json()["event_id"]

    meta = client.get(f"/v1/events/{event_id}/payload", headers=auth_header(tenant))
    assert meta.status_code == 200, meta.text
    data = meta.json()
    assert data["storage_type"] == PAYLOAD_STORAGE_INLINE
    assert data["payload"] == payload
    assert data["downloadable"] is False

    download = client.get(
        f"/v1/events/{event_id}/payload/download", headers=auth_header(tenant)
    )
    assert download.status_code == 404


def test_download_streams_exact_bytes_and_rejects_tampering(
    client: TestClient,
    tenant_factory: Any,
    clean_redis: None,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    body, event_id = _ingest_large(client, tenant)

    link = client.get(
        f"/v1/events/{event_id}/payload/download", headers=auth_header(tenant)
    )
    assert link.status_code == 200, link.text
    data = link.json()
    assert data["mode"] == "stream"
    assert data["expires_in_seconds"] == 60
    assert urlparse(data["url"]).path == (f"/v1/events/{event_id}/payload/content")

    content = client.get(_content_path(data["url"]))
    assert content.status_code == 200
    assert content.content == body
    assert content.headers["content-type"].startswith(PAYLOAD_CONTENT_TYPE)

    tampered = client.get(
        f"/v1/events/{event_id}/payload/content",
        params={"token": data["url"].split("token=", 1)[1] + "x"},
    )
    assert tampered.status_code == 403
    assert tampered.json()["code"] == "invalid_download_token"


def test_expired_download_token_is_rejected(
    client: TestClient,
    tenant_factory: Any,
    clean_redis: None,
    test_settings: Settings,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    _body, event_id = _ingest_large(client, tenant)

    expired = issue_download_token(
        secret=test_settings.secret_key.get_secret_value(),
        org_id=tenant.organization_id,
        event_id=UUID(event_id),
        ttl_seconds=-1,
    )
    response = client.get(
        f"/v1/events/{event_id}/payload/content",
        params={"token": expired},
    )
    assert response.status_code == 403
    assert response.json()["code"] == "download_expired"


def test_other_org_cannot_read_or_download_a_payload(
    client: TestClient,
    tenant_factory: Any,
    clean_redis: None,
) -> None:
    owner = tenant_factory(name="Acme", slug="acme")
    intruder = tenant_factory(name="Beta", slug="beta")
    _body, event_id = _ingest_large(client, owner)

    assert (
        client.get(
            f"/v1/events/{event_id}/payload", headers=auth_header(intruder)
        ).status_code
        == 404
    )
    assert (
        client.get(
            f"/v1/events/{event_id}/payload/download", headers=auth_header(intruder)
        ).status_code
        == 404
    )
    # A token minted for one org cannot be repurposed for another.
    token = issue_download_token(
        secret="test-secret-key",
        org_id=intruder.organization_id,
        event_id=UUID(event_id),
        ttl_seconds=60,
    )
    response = client.get(
        f"/v1/events/{event_id}/payload/content", params={"token": token}
    )
    assert response.status_code == 404


# ---------------------------------------------------------------------------
# Replay fidelity and checksum verification
# ---------------------------------------------------------------------------


async def test_replay_reads_the_original_object(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
    async_session: AsyncSession,
    test_settings: Settings,
    storage: LocalFSBackend,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    body = _large_body()
    delivery_id = _setup_delivery(client, tenant, db_engine, body)
    captured: dict[str, bytes] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["body"] = request.content
        return httpx.Response(200, text="ok")

    result = await _execute(async_session, delivery_id, test_settings, handler, storage)
    assert result.status == "delivered"
    assert captured["body"] == body


async def test_replay_dead_letters_when_object_checksum_mismatches(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
    async_session: AsyncSession,
    test_settings: Settings,
    storage: LocalFSBackend,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    body = _large_body()
    delivery_id = _setup_delivery(client, tenant, db_engine, body)

    with Session(db_engine) as session:
        delivery = session.get(Delivery, delivery_id)
        assert delivery is not None
        event = session.get(Event, delivery.event_id)
        assert event is not None
        key = event.payload_object_key
    assert key is not None
    # Corrupt the stored object without touching the expected checksum.
    await storage.put_object(key, b'{"tampered":true}')

    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
        raise AssertionError("poisoned payload must not be delivered")

    result = await _execute(async_session, delivery_id, test_settings, handler, storage)
    assert result.status == "dead_lettered"
    assert result.outcome == "poison"

    with Session(db_engine) as session:
        entries = list(
            session.scalars(
                select(DeadLetterEntry).where(
                    DeadLetterEntry.org_id == tenant.organization_id
                )
            )
        )
        assert len(entries) == 1


async def test_purged_payload_cannot_be_delivered(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
    async_session: AsyncSession,
    test_settings: Settings,
    storage: LocalFSBackend,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    delivery_id = _setup_delivery(client, tenant, db_engine, _large_body())

    with Session(db_engine) as session:
        delivery = session.get(Delivery, delivery_id)
        assert delivery is not None
        event = session.get(Event, delivery.event_id)
        assert event is not None
        event.payload_storage_type = PAYLOAD_STORAGE_PURGED
        event.payload_object_key = None
        session.commit()

    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
        raise AssertionError("purged payload must not be delivered")

    result = await _execute(async_session, delivery_id, test_settings, handler, storage)
    assert result.status == "dead_lettered"
    assert result.outcome == "poison"


# ---------------------------------------------------------------------------
# Retention and orphan reconciliation
# ---------------------------------------------------------------------------


async def test_retention_only_purges_the_configured_org(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
    async_session: AsyncSession,
    storage: LocalFSBackend,
) -> None:
    short_lived = tenant_factory(name="Acme", slug="acme")
    long_lived = tenant_factory(name="Beta", slug="beta")
    _, short_event_id = _ingest_large(client, short_lived)
    _, long_event_id = _ingest_large(client, long_lived)

    old = utcnow() - timedelta(days=10)
    with db_engine.begin() as connection:
        connection.execute(
            update(Event)
            .where(Event.id.in_([UUID(short_event_id), UUID(long_event_id)]))
            .values(created_at=old)
        )
        connection.execute(
            update(Organization)
            .where(Organization.id == short_lived.organization_id)
            .values(payload_retention_days=1)
        )

    short_event = _event(db_engine, short_event_id)
    long_event = _event(db_engine, long_event_id)
    short_key = short_event.payload_object_key
    long_key = long_event.payload_object_key
    assert short_key is not None and long_key is not None

    result = await purge_expired_payloads(
        async_session,
        storage,
        default_retention_days=30,
        orphan_grace_seconds=60,
    )
    assert result.purged_events == 1

    short_after = _event(db_engine, short_event_id)
    long_after = _event(db_engine, long_event_id)
    assert short_after.payload_storage_type == PAYLOAD_STORAGE_PURGED
    assert short_after.payload_object_key is None
    assert long_after.payload_storage_type == PAYLOAD_STORAGE_OBJECT
    assert long_after.payload_object_key == long_key

    with pytest.raises(StorageObjectNotFound):
        await storage.get_object(short_key)
    assert await storage.get_object(long_key)


async def test_retention_purged_payload_returns_gone(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
    async_session: AsyncSession,
    storage: LocalFSBackend,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    _body, event_id = _ingest_large(client, tenant)
    old = utcnow() - timedelta(days=10)
    with db_engine.begin() as connection:
        connection.execute(
            update(Event).where(Event.id == UUID(event_id)).values(created_at=old)
        )

    await purge_expired_payloads(
        async_session,
        storage,
        default_retention_days=1,
        orphan_grace_seconds=60,
    )

    response = client.get(
        f"/v1/events/{event_id}/payload/download", headers=auth_header(tenant)
    )
    assert response.status_code == 410
    assert response.json()["code"] == "payload_unavailable"


async def test_retention_reconciles_unreferenced_orphans(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
    async_session: AsyncSession,
    storage: LocalFSBackend,
    tmp_path: Path,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    _body, event_id = _ingest_large(client, tenant)
    event = _event(db_engine, event_id)
    referenced_key = event.payload_object_key
    assert referenced_key is not None

    orphan_key = f"hocwacht/{tenant.organization_id}/2020/01/01/{uuid4()}.json"
    _write_object(storage, tmp_path, orphan_key, b"orphan")

    result = await purge_expired_payloads(
        async_session,
        storage,
        default_retention_days=30,
        orphan_grace_seconds=0,
        now=utcnow() + timedelta(seconds=5),
    )

    assert result.deleted_orphans == 1
    with pytest.raises(StorageObjectNotFound):
        await storage.get_object(orphan_key)
    # The referenced object is untouched.
    assert await storage.get_object(referenced_key)


# ---------------------------------------------------------------------------
# Upload failure
# ---------------------------------------------------------------------------


class _FailingStorage:
    """Delegate everything except uploads, which always fail."""

    def __init__(self, inner: LocalFSBackend) -> None:
        self._inner = inner

    async def put_object(
        self,
        key: str,
        data: bytes,
        *,
        content_type: str = PAYLOAD_CONTENT_TYPE,
    ) -> None:
        del key, data, content_type
        raise StorageError("simulated upload failure")

    async def get_object(self, key: str) -> bytes:
        return await self._inner.get_object(key)

    async def delete_object(self, key: str) -> None:
        await self._inner.delete_object(key)

    async def presign_get(self, key: str, *, expires_in: int) -> str:
        return await self._inner.presign_get(key, expires_in=expires_in)

    async def list_objects(self, prefix: str) -> list[Any]:
        return await self._inner.list_objects(prefix)

    async def close(self) -> None:
        return None


def test_upload_failure_returns_503_and_does_not_commit(
    client: TestClient,
    tenant_factory: Any,
    db_engine: Engine,
    clean_redis: None,
    storage: LocalFSBackend,
) -> None:
    tenant = tenant_factory(name="Acme", slug="acme")
    source = _create_source(client, tenant, max_payload_bytes=6_000_000)
    body = _large_body()

    original = client.app.state.storage_backend
    client.app.state.storage_backend = _FailingStorage(storage)
    try:
        response = send_webhook(client, source, body)
    finally:
        client.app.state.storage_backend = original

    assert response.status_code == 503, response.text
    assert response.json()["code"] == "storage_unavailable"
    with Session(db_engine) as session:
        assert (
            session.scalar(select(Event).where(Event.org_id == tenant.organization_id))
            is None
        )

    # The idempotency claim is released, so a retry is accepted once storage
    # recovers instead of being swallowed as a duplicate.
    retry = send_webhook(client, source, body)
    assert retry.status_code == 202, retry.text
