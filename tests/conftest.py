"""Shared test configuration.

Tenancy tests use a real PostgreSQL database.  Start one with::

    docker compose up -d postgres

The test database is created automatically and migrated with Alembic at
session start.  Override the server with ``HOCWACHT_TEST_DATABASE_URL``.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator, Callable, Iterator
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]

TEST_DATABASE_URL = os.environ.get(
    "HOCWACHT_TEST_DATABASE_URL",
    "postgresql+psycopg://postgres:postgres@localhost:5432/hocwacht_test",
)

# Set required settings before any hocwacht module reads configuration.
os.environ["HOCWACHT_DATABASE_URL"] = TEST_DATABASE_URL
os.environ.setdefault("HOCWACHT_SECRET_KEY", "test-secret-key")
os.environ.setdefault(
    "HOCWACHT_ENCRYPTION_KEY",
    "MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY=",
)
os.environ.setdefault("HOCWACHT_REDIS_URL", "redis://localhost:6379/15")
os.environ.setdefault("HOCWACHT_S3_ENDPOINT_URL", "http://localhost:9000")
os.environ.setdefault("HOCWACHT_S3_ACCESS_KEY", "test")
os.environ.setdefault("HOCWACHT_S3_SECRET_KEY", "test")
os.environ.setdefault("HOCWACHT_S3_BUCKET_PAYLOADS", "hocwacht-test")
os.environ.setdefault("HOCWACHT_ENVIRONMENT", "test")
os.environ.setdefault("HOCWACHT_LOG_LEVEL", "WARNING")
os.environ.setdefault("HOCWACHT_LOG_JSON", "false")

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from hocwacht.core.config import Settings, get_settings
from hocwacht.main import create_app
from hocwacht.services.storage.local import LocalFSBackend
from tests.harness.tenancy import Tenant, create_tenant


def _ensure_database() -> None:
    """Create the test database when it does not exist yet."""
    url = make_url(TEST_DATABASE_URL)
    if url.get_backend_name() != "postgresql":
        return

    admin_engine = create_engine(
        url.set(database="postgres"),
        poolclass=NullPool,
        isolation_level="AUTOCOMMIT",
    )
    try:
        with admin_engine.connect() as connection:
            exists = connection.execute(
                text("SELECT 1 FROM pg_database WHERE datname = :name"),
                {"name": url.database},
            ).scalar()
            if not exists:
                connection.execute(text(f'CREATE DATABASE "{url.database}"'))
    finally:
        admin_engine.dispose()


@pytest.fixture(scope="session")
def database_url() -> str:
    """Create and migrate the test database once per session."""
    _ensure_database()

    get_settings.cache_clear()
    from alembic.config import Config

    from alembic import command

    alembic_config = Config(str(ROOT / "alembic.ini"))
    alembic_config.set_main_option("script_location", str(ROOT / "alembic"))
    command.upgrade(alembic_config, "head")
    return TEST_DATABASE_URL


@pytest.fixture(scope="session")
def db_engine(database_url: str) -> Iterator[Engine]:
    engine = create_engine(database_url, poolclass=NullPool)
    try:
        yield engine
    finally:
        engine.dispose()


def _truncate(engine: Engine) -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                "TRUNCATE TABLE audit_logs, api_keys, dead_letter_entries, "
                "deliveries, delivery_attempts, destinations, events, "
                "outbox_events, replay_requests, routing_rules, sources, users, "
                "organizations RESTART IDENTITY CASCADE"
            )
        )


@pytest.fixture
def clean_db(db_engine: Engine) -> Iterator[None]:
    """Start and end each tenancy test with empty tables."""
    _truncate(db_engine)
    yield
    _truncate(db_engine)


@pytest.fixture
async def async_session(database_url: str) -> AsyncIterator[Any]:
    """Yield an async session for services that run inside the API worker."""
    from sqlalchemy.ext.asyncio import (
        AsyncSession,
        async_sessionmaker,
        create_async_engine,
    )

    engine = create_async_engine(database_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    try:
        async with factory() as session:
            yield session
    finally:
        await engine.dispose()


@pytest.fixture
def clean_redis(test_settings: Settings) -> Iterator[None]:
    """Flush the test Redis database when it is reachable.

    Ingestion treats Redis as a fast path, so tests must still run when Redis
    is unavailable; the database unique index provides correctness.
    """
    import redis as redis_sync

    client = redis_sync.Redis.from_url(test_settings.redis_url)
    try:
        try:
            client.flushdb()
        except redis_sync.exceptions.RedisError:
            yield
            return
        yield
        try:
            client.flushdb()
        except redis_sync.exceptions.RedisError:
            pass
    finally:
        client.close()


@pytest.fixture
def tenant_factory(clean_db: None, db_engine: Engine) -> Callable[..., Tenant]:
    """Seed a tenant (org, user, API key) directly in the test database."""

    def factory(**kwargs: Any) -> Tenant:
        with Session(db_engine, expire_on_commit=False) as session, session.begin():
            return create_tenant(session, **kwargs)

    return factory


@pytest.fixture
def test_settings() -> Settings:
    return Settings(
        environment="test",
        debug=False,
        secret_key="test-secret-key",
        encryption_key="MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY=",
        log_level="WARNING",
        log_json=False,
        database_url=TEST_DATABASE_URL,
        redis_url="redis://localhost:6379/15",
        s3_endpoint_url="http://localhost:9000",
        s3_access_key="test",
        s3_secret_key="test",
        s3_bucket_payloads="hocwacht-test",
        readiness_timeout_seconds=0.2,
    )


@pytest.fixture
def storage(tmp_path: Path) -> LocalFSBackend:
    """Use a filesystem backend so payload tests never need SeaweedFS."""
    return LocalFSBackend(tmp_path / "payloads")


@pytest.fixture
def app(test_settings: Settings, storage: LocalFSBackend) -> FastAPI:
    return create_app(test_settings, storage_backend=storage)


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client
