"""Webhook event repository."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from hocwacht.models.delivery import Delivery
from hocwacht.models.event import PAYLOAD_STORAGE_OBJECT, Event


def add(session: AsyncSession, event: Event) -> Event:
    session.add(event)
    return event


async def get_by_idempotency_key(
    session: AsyncSession, org_id: UUID, source_id: UUID, idempotency_key: str
) -> Event | None:
    """Look up an event by its tenant-scoped deduplication key."""
    return await session.scalar(
        select(Event).where(
            Event.org_id == org_id,
            Event.source_id == source_id,
            Event.idempotency_key == idempotency_key,
        )
    )


async def get_for_org(
    session: AsyncSession, org_id: UUID, event_id: UUID
) -> Event | None:
    """Load an event only when it belongs to ``org_id``."""
    return await session.scalar(
        select(Event).where(Event.id == event_id, Event.org_id == org_id)
    )


async def list_for_org(
    session: AsyncSession,
    org_id: UUID,
    *,
    limit: int,
    cursor_received_at: datetime | None = None,
    cursor_id: UUID | None = None,
    source_id: UUID | None = None,
    event_type: str | None = None,
    status: str | None = None,
    received_after: datetime | None = None,
    received_before: datetime | None = None,
    delivery_status: str | None = None,
    search: str | None = None,
) -> list[Event]:
    """List events with keyset pagination and optional filters.

    Rows are ordered by ``(created_at DESC, id DESC)``.  The cursor is the last
    row of the previous page, so inserts during pagination cannot shift or skip
    an already-returned row.  ``created_at`` is the public ``received_at``.

    ``search`` runs a Postgres full-text query against the generated
    ``search_vector``.  It composes with every other filter and with the cursor;
    Postgres remains the source of truth for search results.
    """
    stmt = select(Event).where(Event.org_id == org_id)

    if search is not None and search.strip():
        stmt = stmt.where(
            Event.search_vector.op("@@")(
                func.websearch_to_tsquery("simple", search.strip())
            )
        )

    if source_id is not None:
        stmt = stmt.where(Event.source_id == source_id)
    if event_type is not None:
        stmt = stmt.where(Event.event_type == event_type)
    if status is not None:
        stmt = stmt.where(Event.status == status)
    if received_after is not None:
        stmt = stmt.where(Event.created_at >= received_after)
    if received_before is not None:
        stmt = stmt.where(Event.created_at <= received_before)
    if delivery_status is not None:
        stmt = stmt.where(
            select(Delivery.id)
            .where(
                Delivery.org_id == org_id,
                Delivery.event_id == Event.id,
                Delivery.status == delivery_status,
            )
            .exists()
        )

    if cursor_received_at is not None and cursor_id is not None:
        stmt = stmt.where(
            or_(
                Event.created_at < cursor_received_at,
                and_(
                    Event.created_at == cursor_received_at,
                    Event.id < cursor_id,
                ),
            )
        )

    stmt = stmt.order_by(Event.created_at.desc(), Event.id.desc()).limit(limit)
    result = await session.scalars(stmt)
    return list(result)


async def list_object_backed_before(
    session: AsyncSession,
    org_id: UUID,
    cutoff: datetime,
    *,
    limit: int,
) -> list[Event]:
    """Return object-backed events older than ``cutoff``, oldest first."""
    result = await session.scalars(
        select(Event)
        .where(
            Event.org_id == org_id,
            Event.payload_storage_type == PAYLOAD_STORAGE_OBJECT,
            Event.created_at < cutoff,
        )
        .order_by(Event.created_at.asc(), Event.id.asc())
        .limit(limit)
    )
    return list(result)


async def list_object_keys(session: AsyncSession, org_id: UUID) -> set[str]:
    """Return every object key currently referenced by an event in the org."""
    result = await session.scalars(
        select(Event.payload_object_key).where(
            Event.org_id == org_id,
            Event.payload_object_key.is_not(None),
        )
    )
    return {key for key in result if key is not None}
