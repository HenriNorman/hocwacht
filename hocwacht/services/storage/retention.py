"""Payload retention and orphan reconciliation.

The retention task is deliberately database-driven: it only deletes objects
that a stored event still points at, plus unreferenced objects older than a
grace period.  The grace period protects an upload that is in flight while a
concurrent retention run lists the bucket.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from hocwacht.models.event import PAYLOAD_STORAGE_PURGED, Event
from hocwacht.models.organization import Organization
from hocwacht.repositories import event_repo
from hocwacht.services.storage.backend import (
    StorageBackend,
    StorageError,
    StorageObjectNotFound,
)
from hocwacht.utils.time import ensure_utc, utcnow


@dataclass(slots=True)
class RetentionResult:
    """Counters returned by one retention run."""

    organizations: int = 0
    purged_events: int = 0
    deleted_orphans: int = 0
    failures: int = 0


async def purge_expired_payloads(
    session: AsyncSession,
    storage: StorageBackend,
    *,
    default_retention_days: int,
    batch_size: int = 200,
    orphan_grace_seconds: int = 3_600,
    now: datetime | None = None,
) -> RetentionResult:
    """Delete expired payload objects and purge their event references.

    An organization with ``payload_retention_days = 0`` is skipped entirely.
    """
    current = ensure_utc(now or utcnow())
    result = RetentionResult()
    organizations = list(
        await session.scalars(
            select(Organization).order_by(Organization.created_at.asc())
        )
    )

    for organization in organizations:
        days = (
            organization.payload_retention_days
            if organization.payload_retention_days is not None
            else default_retention_days
        )
        if days <= 0:
            continue
        result.organizations += 1
        cutoff = current - timedelta(days=days)

        while True:
            events = await event_repo.list_object_backed_before(
                session,
                organization.id,
                cutoff,
                limit=batch_size,
            )
            if not events:
                break

            progress = 0
            for event in events:
                key = event.payload_object_key
                if key is not None:
                    try:
                        await storage.delete_object(key)
                    except StorageObjectNotFound:
                        pass
                    except StorageError:
                        result.failures += 1
                        continue
                _mark_purged(event)
                result.purged_events += 1
                progress += 1

            await session.commit()
            if progress == 0 or len(events) < batch_size:
                break

        result.deleted_orphans += await _delete_orphans(
            session,
            storage,
            organization.id,
            current=current,
            grace_seconds=orphan_grace_seconds,
            result=result,
        )

    return result


def _mark_purged(event: Event) -> None:
    event.payload_storage_type = PAYLOAD_STORAGE_PURGED
    event.payload_object_key = None


async def _delete_orphans(
    session: AsyncSession,
    storage: StorageBackend,
    org_id: UUID,
    *,
    current: datetime,
    grace_seconds: int,
    result: RetentionResult,
) -> int:
    """Delete objects under the org prefix that no event references."""
    referenced = await event_repo.list_object_keys(session, org_id)
    try:
        objects = await storage.list_objects(f"hocwacht/{org_id}/")
    except StorageError:
        result.failures += 1
        return 0

    orphan_before = current - timedelta(seconds=grace_seconds)
    deleted = 0
    for stored in objects:
        if stored.key in referenced:
            continue
        if (
            stored.last_modified is not None
            and ensure_utc(stored.last_modified) > orphan_before
        ):
            # Possibly an upload that has not committed yet.
            continue
        try:
            await storage.delete_object(stored.key)
        except StorageObjectNotFound:
            continue
        except StorageError:
            result.failures += 1
            continue
        deleted += 1
    return deleted
