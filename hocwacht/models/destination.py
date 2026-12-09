"""Delivery destination model."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from hocwacht.db.base import Base
from hocwacht.db.mixins import (
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    VersionMixin,
)


class Destination(Base, UUIDPrimaryKeyMixin, TimestampMixin, VersionMixin):
    """A delivery target belonging to an organization.

    Sensitive headers are stored only as an AES-GCM ciphertext.  The public
    representation exposes header names, never values.
    """

    __tablename__ = "destinations"
    __table_args__ = (
        Index("ix_destinations_org_id_deleted_at", "org_id", "deleted_at"),
    )

    org_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    url: Mapped[str] = mapped_column(String(2048), nullable=False)
    method: Mapped[str] = mapped_column(
        String(10), nullable=False, default="POST", server_default=text("'POST'")
    )
    timeout_seconds: Mapped[int] = mapped_column(
        Integer, nullable=False, default=10, server_default=text("10")
    )
    retry_policy: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="exponential",
        server_default=text("'exponential'"),
    )
    max_attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=5, server_default=text("5")
    )
    rate_limit_per_minute: Mapped[int | None] = mapped_column(Integer, nullable=True)
    headers_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
