"""FastAPI dependencies for shared application resources."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Annotated

from botocore.client import BaseClient
from fastapi import Depends, Request
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from hocwacht.core.config import Settings
from hocwacht.core.encryption import EncryptionService, encryption_service_for_key
from hocwacht.core.exceptions import HocwachtError, TooManyRequestsError
from hocwacht.services.storage.backend import StorageBackend

_DEPENDENCY_UNAVAILABLE = "A required application dependency is not available"


def get_app_settings(request: Request) -> Settings:
    """Return the settings bound to this application instance."""
    return request.app.state.settings


async def get_db_session(request: Request) -> AsyncIterator[AsyncSession]:
    """Yield a request-scoped database session.

    The session is rolled back if the request handler raises.  Handlers own
    their commits so a read-only request never leaves an open transaction
    behind.
    """
    factory = getattr(request.app.state, "db_session_factory", None)
    if factory is None:
        raise HocwachtError(
            _DEPENDENCY_UNAVAILABLE,
            code="dependency_unavailable",
            status_code=503,
        )

    async with factory() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise


def get_redis_client(request: Request) -> Redis:
    """Return the application-wide async Redis client (connection pool only)."""
    client = getattr(request.app.state, "redis", None)
    if client is None:
        raise HocwachtError(
            _DEPENDENCY_UNAVAILABLE,
            code="dependency_unavailable",
            status_code=503,
        )
    return client


def get_s3_client(request: Request) -> BaseClient:
    """Return the application-wide boto3 S3 client."""
    client = getattr(request.app.state, "s3_client", None)
    if client is None:
        raise HocwachtError(
            _DEPENDENCY_UNAVAILABLE,
            code="dependency_unavailable",
            status_code=503,
        )
    return client


def get_storage_backend(request: Request) -> StorageBackend:
    """Return the application-wide payload storage backend."""
    backend = getattr(request.app.state, "storage_backend", None)
    if backend is None:
        raise HocwachtError(
            _DEPENDENCY_UNAVAILABLE,
            code="dependency_unavailable",
            status_code=503,
        )
    return backend


def get_encryption_service(settings: AppSettings) -> EncryptionService:
    """Return an AES-GCM service bound to the configured key."""
    return encryption_service_for_key(settings.encryption_key.get_secret_value())


async def get_ingest_slot(request: Request) -> AsyncIterator[None]:
    """Admit or shed one webhook ingestion for this API process.

    The slot is released when the request finishes, including on error, so a
    single bad request cannot permanently consume capacity.
    """
    guard = getattr(request.app.state, "ingest_guard", None)
    if guard is None:
        yield
        return

    settings: Settings = request.app.state.settings
    if not guard.try_acquire():
        raise TooManyRequestsError(
            retry_after_seconds=settings.ingest_retry_after_seconds
        )
    try:
        yield
    finally:
        guard.release()


# Convenient annotated aliases for endpoint signatures.
DbSession = Annotated[AsyncSession, Depends(get_db_session)]
RedisClient = Annotated[Redis, Depends(get_redis_client)]
S3Client = Annotated[BaseClient, Depends(get_s3_client)]
StorageDep = Annotated[StorageBackend, Depends(get_storage_backend)]
AppSettings = Annotated[Settings, Depends(get_app_settings)]
EncryptionDep = Annotated[EncryptionService, Depends(get_encryption_service)]
IngestSlot = Annotated[None, Depends(get_ingest_slot)]

# Backwards-friendly aliases used by earlier feature skeletons.
get_db = get_db_session
get_redis = get_redis_client
