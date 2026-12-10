"""Replay idempotency model."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import ForeignKey, Index, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from hocwacht.db.base import Base
from hocwacht.db.mixins import TimestampMixin, UUIDPrimaryKeyMixin


class ReplayRequest(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """A replay request keyed by the caller's ``Idempotency-Key``.

    The row stores a hash of the request parameters and the delivery that was
    created for it.  A repeated request with the same key and hash returns the
    original delivery; reusing the key for different parameters is a conflict.
    """

    __tablename__ = "replay_requests"
    __table_args__ = (
        UniqueConstraint(
            "org_id",
            "idempotency_key",
            name="uq_replay_requests_org_id_idempotency_key",
        ),
        Index("ix_replay_requests_org_id_created_at", "org_id", "created_at"),
    )

    org_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    idempotency_key: Mapped[str] = mapped_column(String(255), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    mode: Mapped[str] = mapped_column(String(16), nullable=False)
    event_id: Mapped[UUID] = mapped_column(
        ForeignKey("events.id", ondelete="CASCADE"), nullable=False
    )
    destination_id: Mapped[UUID] = mapped_column(
        ForeignKey("destinations.id", ondelete="CASCADE"), nullable=False
    )
    delivery_id: Mapped[UUID] = mapped_column(
        ForeignKey("deliveries.id", ondelete="CASCADE"), nullable=False
    )
