"""payload object storage metadata

Revision ID: 000007
Revises: 000006
Create Date: 2026-12-10

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "000007"
down_revision: str | Sequence[str] | None = "000006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add payload storage metadata and the per-org retention override."""
    op.add_column(
        "events",
        sa.Column(
            "payload_storage_type",
            sa.String(length=16),
            server_default=sa.text("'inline'"),
            nullable=False,
        ),
    )
    op.add_column(
        "events",
        sa.Column("payload_object_key", sa.String(length=1024), nullable=True),
    )
    op.add_column(
        "events",
        sa.Column("payload_checksum", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "events",
        sa.Column("payload_size_bytes", sa.BigInteger(), nullable=True),
    )
    op.create_index(
        "ix_events_org_id_payload_storage_type_created_at",
        "events",
        ["org_id", "payload_storage_type", "created_at"],
    )

    op.add_column(
        "organizations",
        sa.Column("payload_retention_days", sa.Integer(), nullable=True),
    )


def downgrade() -> None:
    """Drop payload storage metadata and the retention override."""
    op.drop_column("organizations", "payload_retention_days")

    op.drop_index(
        "ix_events_org_id_payload_storage_type_created_at",
        table_name="events",
    )
    op.drop_column("events", "payload_size_bytes")
    op.drop_column("events", "payload_checksum")
    op.drop_column("events", "payload_object_key")
    op.drop_column("events", "payload_storage_type")
