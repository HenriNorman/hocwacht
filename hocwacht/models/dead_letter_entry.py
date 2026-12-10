"""Dead-letter entry model."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from hocwacht.db.base import Base
from hocwacht.db.mixins import TimestampMixin, UUIDPrimaryKeyMixin

DEAD_LETTER_REASON_MAX_ATTEMPTS = "max_attempts"
DEAD_LETTER_REASON_POISON = "poison"
DEAD_LETTER_REASON_PERMANENT = "permanent"
DEAD_LETTER_REASON_RETRY_DISABLED = "retry_disabled"


class DeadLetterEntry(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """A delivery removed from normal retry processing.

    A dead-letter row is created when retryable failures exhaust the
    destination's attempt budget, or when the stored delivery data is poison.
    Permanent HTTP failures are recorded on the delivery itself as ``failed``
    and do not enter the dead-letter queue, because retrying cannot help.
    """

    __tablename__ = "dead_letter_entries"
    __table_args__ = (
        UniqueConstraint("delivery_id", name="uq_dead_letter_entries_delivery_id"),
        Index("ix_dead_letter_entries_org_id_created_at", "org_id", "created_at"),
    )

    org_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    delivery_id: Mapped[UUID] = mapped_column(
        ForeignKey("deliveries.id", ondelete="CASCADE"), nullable=False
    )
    reason: Mapped[str] = mapped_column(String(32), nullable=False)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
