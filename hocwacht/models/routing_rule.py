"""Routing rule model."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from hocwacht.db.base import Base
from hocwacht.db.mixins import TimestampMixin, UUIDPrimaryKeyMixin, VersionMixin


class RoutingRule(Base, UUIDPrimaryKeyMixin, TimestampMixin, VersionMixin):
    """A rule that turns a matching event into deliveries.

    ``source_id`` is optional: a null value matches events from every source in
    the organization.  ``destination_id`` is always required and must belong to
    the same organization; the API enforces that invariant.
    """

    __tablename__ = "routing_rules"
    __table_args__ = (
        Index(
            "ix_routing_rules_org_id_enabled_priority",
            "org_id",
            "enabled",
            "priority",
        ),
        Index(
            "ix_routing_rules_org_id_source_id_enabled",
            "org_id",
            "source_id",
            "enabled",
        ),
        Index("ix_routing_rules_org_id_deleted_at", "org_id", "deleted_at"),
    )

    org_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    source_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("sources.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    destination_id: Mapped[UUID] = mapped_column(
        ForeignKey("destinations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    event_type_pattern: Mapped[str] = mapped_column(
        String(255), nullable=False, default="*", server_default=text("'*'")
    )
    conditions: Mapped[list[Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=list,
        server_default=text("'[]'::jsonb"),
    )
    priority: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    stop_on_match: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
