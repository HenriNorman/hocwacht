"""Delivery attempt model."""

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
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from hocwacht.db.base import Base
from hocwacht.db.mixins import UUIDPrimaryKeyMixin


class DeliveryAttempt(Base, UUIDPrimaryKeyMixin):
    """One outbound HTTP attempt for a delivery.

    Attempt numbers are one-based, ordered, and gapless per delivery.  The
    worker assigns them while holding the delivery row lock, and a unique
    ``(delivery_id, attempt_number)`` constraint is the final guard against a
    duplicate attempt.
    """

    __tablename__ = "delivery_attempts"
    __table_args__ = (
        UniqueConstraint(
            "delivery_id",
            "attempt_number",
            name="uq_delivery_attempts_delivery_id_attempt_number",
        ),
        Index(
            "ix_delivery_attempts_delivery_id_attempt_number",
            "delivery_id",
            "attempt_number",
        ),
        Index(
            "ix_delivery_attempts_org_id_created_at",
            "org_id",
            "created_at",
        ),
    )

    org_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    delivery_id: Mapped[UUID] = mapped_column(
        ForeignKey("deliveries.id", ondelete="CASCADE"), nullable=False
    )
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False)
    request_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    request_method: Mapped[str | None] = mapped_column(String(10), nullable=True)
    response_status_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Capped, redacted response snippet for debugging.  Never stores request
    # headers or the destination's authentication material.
    response_body: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    outcome: Mapped[str] = mapped_column(String(16), nullable=False)
    duration_ms: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    finished_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
