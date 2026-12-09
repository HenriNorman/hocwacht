"""events

Revision ID: 000003
Revises: 000002
Create Date: 2026-12-09

"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "000003"
down_revision: str | Sequence[str] | None = "000002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add source payload limits and create the event store."""
    op.add_column(
        "sources",
        sa.Column(
            "max_payload_bytes",
            sa.Integer(),
            server_default=sa.text("1048576"),
            nullable=False,
        ),
    )

    op.create_table(
        "events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("source_id", sa.Uuid(), nullable=False),
        sa.Column(
            "provider",
            sa.String(length=32),
            server_default=sa.text("'generic'"),
            nullable=False,
        ),
        sa.Column("external_event_id", sa.String(length=255), nullable=True),
        sa.Column("event_type", sa.String(length=255), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("idempotency_key", sa.String(length=255), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column("raw_body", sa.LargeBinary(), nullable=False),
        sa.Column(
            "status",
            sa.String(length=32),
            server_default=sa.text("'received'"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["org_id"],
            ["organizations.id"],
            name="fk_events_org_id_organizations",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["source_id"],
            ["sources.id"],
            name="fk_events_source_id_sources",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_events"),
        sa.UniqueConstraint(
            "org_id",
            "source_id",
            "idempotency_key",
            name="uq_events_org_id_source_id_idempotency_key",
        ),
    )
    op.create_index("ix_events_org_id", "events", ["org_id"])
    op.create_index("ix_events_source_id", "events", ["source_id"])
    op.create_index("ix_events_org_id_created_at", "events", ["org_id", "created_at"])
    op.create_index(
        "ix_events_source_id_created_at", "events", ["source_id", "created_at"]
    )


def downgrade() -> None:
    """Drop the event store and the source payload limit."""
    op.drop_index("ix_events_source_id_created_at", table_name="events")
    op.drop_index("ix_events_org_id_created_at", table_name="events")
    op.drop_index("ix_events_source_id", table_name="events")
    op.drop_index("ix_events_org_id", table_name="events")
    op.drop_table("events")

    op.drop_column("sources", "max_payload_bytes")
