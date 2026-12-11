"""Delivery model."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from hocwacht.db.base import Base
from hocwacht.db.mixins import TimestampMixin, UUIDPrimaryKeyMixin

DELIVERY_MODE_LIVE = "live"
DELIVERY_MODE_TEST = "test"
DELIVERY_MODE_REPLAY = "replay"

DELIVERY_STATUS_PENDING = "pending"
DELIVERY_STATUS_QUEUED = "queued"
DELIVERY_STATUS_DELIVERING = "delivering"
DELIVERY_STATUS_DELIVERED = "delivered"
DELIVERY_STATUS_FAILED = "failed"
DELIVERY_STATUS_DEAD_LETTERED = "dead_lettered"


class Delivery(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """One event destined for one destination.

    A partial unique index prevents two *live* deliveries for the same event and
    destination.  Test and replay deliveries are intentionally exempt so they
    can be created alongside the live delivery.
    """

    __tablename__ = "deliveries"
    __table_args__ = (
        Index(
            "ix_deliveries_org_id_status_created_at",
            "org_id",
            "status",
            "created_at",
        ),
        Index(
            "ix_deliveries_status_next_attempt_at",
            "status",
            "next_attempt_at",
        ),
        Index("ix_deliveries_status_locked_at", "status", "locked_at"),
        Index("ix_deliveries_event_id", "event_id"),
        Index(
            "ix_deliveries_org_id_event_id_created_at",
            "org_id",
            "event_id",
            "created_at",
        ),
        Index("ix_deliveries_destination_id", "destination_id"),
        Index("ix_deliveries_replay_of_delivery_id", "replay_of_delivery_id"),
        Index(
            "uq_deliveries_event_id_destination_id_live",
            "event_id",
            "destination_id",
            unique=True,
            postgresql_where=text("delivery_mode = 'live'"),
        ),
    )

    org_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    event_id: Mapped[UUID] = mapped_column(
        ForeignKey("events.id", ondelete="CASCADE"), nullable=False
    )
    destination_id: Mapped[UUID] = mapped_column(
        ForeignKey("destinations.id", ondelete="CASCADE"), nullable=False
    )
    routing_rule_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("routing_rules.id", ondelete="SET NULL"), nullable=True
    )
    # Replay lineage.  A replay points at the live (or earlier replay) delivery
    # it was created from; the original event and delivery are never mutated.
    replay_of_delivery_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("deliveries.id", ondelete="SET NULL"), nullable=True
    )
    delivery_mode: Mapped[str] = mapped_column(
        String(16), nullable=False, default="live", server_default=text("'live'")
    )
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="pending", server_default=text("'pending'")
    )
    attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    next_attempt_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Set while a worker owns the delivery.  A stale value lets a later run
    # reclaim work after a worker is killed mid-delivery.
    locked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    delivered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
