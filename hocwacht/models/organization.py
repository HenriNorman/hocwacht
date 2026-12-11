"""Organization model."""

from __future__ import annotations

from sqlalchemy import Boolean, Integer, String, true
from sqlalchemy.orm import Mapped, mapped_column

from hocwacht.db.base import Base
from hocwacht.db.mixins import TimestampMixin, UUIDPrimaryKeyMixin


class Organization(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """A tenant.  Every tenant-scoped row references one of these."""

    __tablename__ = "organizations"

    name: Mapped[str] = mapped_column(String(255), nullable=False)
    slug: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=true()
    )
    # Days to keep stored payload objects.  ``None`` uses the global default;
    # zero disables purging for this organization.
    payload_retention_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
