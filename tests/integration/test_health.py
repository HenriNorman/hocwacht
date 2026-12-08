"""Runtime skeleton integration tests."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from hocwacht.api.v1.endpoints import health
from hocwacht.core.config import Settings
from hocwacht.main import create_app


def _test_settings() -> Settings:
    return Settings(
        environment="test",
        debug=False,
        secret_key="test-secret-key",
        log_level="WARNING",
        log_json=False,
        database_url="postgresql+psycopg://postgres:postgres@localhost:5432/hocwacht",
        redis_url="redis://localhost:6379/15",
        s3_endpoint_url="http://localhost:9000",
        s3_access_key="test",
        s3_secret_key="test",
        s3_bucket_payloads="hocwacht-test",
        readiness_timeout_seconds=0.2,
    )


@pytest.fixture
def app() -> FastAPI:
    return create_app(_test_settings())


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


def test_liveness_returns_request_id(client: TestClient) -> None:
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert response.headers["X-Request-ID"]


def test_incoming_request_id_is_echoed(client: TestClient) -> None:
    response = client.get("/health", headers={"X-Request-ID": "trace-abc-123"})

    assert response.headers["X-Request-ID"] == "trace-abc-123"


def test_readiness_is_ready_when_dependencies_pass(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def check_ok(*_args: object) -> None:
        return None

    monkeypatch.setattr(health, "_postgres_check", check_ok)
    monkeypatch.setattr(health, "_redis_check", check_ok)
    monkeypatch.setattr(health, "_s3_check", check_ok)

    response = client.get("/health/ready")

    assert response.status_code == 200
    assert response.json()["status"] == "ready"
    assert set(response.json()["checks"]) == {"postgres", "redis", "s3"}


def test_readiness_is_503_when_a_dependency_fails(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def check_ok(*_args: object) -> None:
        return None

    async def check_fail(*_args: object) -> None:
        raise RuntimeError("dependency down")

    monkeypatch.setattr(health, "_postgres_check", check_fail)
    monkeypatch.setattr(health, "_redis_check", check_ok)
    monkeypatch.setattr(health, "_s3_check", check_ok)

    response = client.get("/health/ready")

    assert response.status_code == 503
    assert response.json()["status"] == "not_ready"
    assert response.json()["checks"]["postgres"]["status"] == "error"


def test_http_errors_have_a_request_id(client: TestClient) -> None:
    response = client.get("/missing")

    assert response.status_code == 404
    assert response.headers["X-Request-ID"]
    assert response.json()["request_id"] == response.headers["X-Request-ID"]


def test_unhandled_exceptions_have_a_request_id(app: FastAPI) -> None:
    @app.get("/__test_boom")
    async def boom() -> None:
        raise RuntimeError("boom")

    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/__test_boom")

    assert response.status_code == 500
    assert response.headers["X-Request-ID"]
    assert response.json()["request_id"] == response.headers["X-Request-ID"]
