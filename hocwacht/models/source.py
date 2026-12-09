"""Webhook source model."""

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
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from hocwacht.core.limits import DEFAULT_MAX_PAYLOAD_BYTES
from hocwacht.db.base import Base
from hocwacht.db.mixins import (
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    VersionMixin,
)


class Source(Base, UUIDPrimaryKeyMixin, TimestampMixin, VersionMixin):
    """A webhook source belonging to an organization.

    The signing secret is stored only as an AES-GCM ciphertext.  ``slug`` is
    human-friendly and unique per organization; ``id`` is the stable machine
    identifier used in ingestion URLs.
    """

    __tablename__ = "sources"
    __table_args__ = (
        UniqueConstraint("org_id", "slug", name="uq_sources_org_id_slug"),
        Index("ix_sources_org_id_deleted_at", "org_id", "deleted_at"),
    )

    org_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    slug: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    signing_secret_encrypted: Mapped[str] = mapped_column(Text, nullable=False)
    max_payload_bytes: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=DEFAULT_MAX_PAYLOAD_BYTES,
        server_default=text(str(DEFAULT_MAX_PAYLOAD_BYTES)),
    )
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
