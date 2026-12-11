"""Webhook event model."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKey,
    Index,
    LargeBinary,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from hocwacht.db.base import Base
from hocwacht.db.mixins import TimestampMixin, UUIDPrimaryKeyMixin

# How the event payload is stored.  ``inline`` keeps the full JSON in Postgres;
# ``object`` keeps only metadata and a preview in Postgres; ``purged`` means the
# object was removed by the retention task and only the preview remains.
PAYLOAD_STORAGE_INLINE = "inline"
PAYLOAD_STORAGE_OBJECT = "object"
PAYLOAD_STORAGE_PURGED = "purged"


class Event(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """A verified, deduplicated webhook event.

    ``raw_body`` preserves the exact received bytes for replay fidelity.
    Payloads are capped by ``sources.max_payload_bytes`` (at most 10 MiB), so
    inline storage is bounded.
    """

    __tablename__ = "events"
    __table_args__ = (
        UniqueConstraint(
            "org_id",
            "source_id",
            "idempotency_key",
            name="uq_events_org_id_source_id_idempotency_key",
        ),
        Index("ix_events_org_id_created_at", "org_id", "created_at"),
        Index("ix_events_source_id_created_at", "source_id", "created_at"),
    )

    org_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    source_id: Mapped[UUID] = mapped_column(
        ForeignKey("sources.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    provider: Mapped[str] = mapped_column(
        String(32), nullable=False, default="generic", server_default=text("'generic'")
    )
    external_event_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    event_type: Mapped[str] = mapped_column(String(255), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    idempotency_key: Mapped[str] = mapped_column(String(255), nullable=False)
    payload: Mapped[Any] = mapped_column(JSONB, nullable=False)
    raw_body: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    # Payload storage metadata.  ``payload`` above holds the full parsed JSON
    # for inline events and a bounded preview string for object-backed events.
    payload_storage_type: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default=PAYLOAD_STORAGE_INLINE,
        server_default=text("'inline'"),
    )
    payload_object_key: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    payload_checksum: Mapped[str | None] = mapped_column(String(64), nullable=True)
    payload_size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="received",
        server_default=text("'received'"),
    )
