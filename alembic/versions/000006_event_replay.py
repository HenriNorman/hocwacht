"""event replay lineage and idempotency

Revision ID: 000006
Revises: 000005
Create Date: 2026-12-10

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "000006"
down_revision: str | Sequence[str] | None = "000005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add replay lineage and the idempotency request table."""
    op.add_column(
        "deliveries",
        sa.Column("replay_of_delivery_id", sa.Uuid(), nullable=True),
    )
    op.create_foreign_key(
        "fk_deliveries_replay_of_delivery_id_deliveries",
        "deliveries",
        "deliveries",
        ["replay_of_delivery_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_deliveries_replay_of_delivery_id",
        "deliveries",
        ["replay_of_delivery_id"],
    )

    op.create_table(
        "replay_requests",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=255), nullable=False),
        sa.Column("request_hash", sa.String(length=64), nullable=False),
        sa.Column("mode", sa.String(length=16), nullable=False),
        sa.Column("event_id", sa.Uuid(), nullable=False),
        sa.Column("destination_id", sa.Uuid(), nullable=False),
        sa.Column("delivery_id", sa.Uuid(), nullable=False),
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
            name="fk_replay_requests_org_id_organizations",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["event_id"],
            ["events.id"],
            name="fk_replay_requests_event_id_events",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["destination_id"],
            ["destinations.id"],
            name="fk_replay_requests_destination_id_destinations",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["delivery_id"],
            ["deliveries.id"],
            name="fk_replay_requests_delivery_id_deliveries",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_replay_requests"),
        sa.UniqueConstraint(
            "org_id",
            "idempotency_key",
            name="uq_replay_requests_org_id_idempotency_key",
        ),
    )
    op.create_index(
        "ix_replay_requests_org_id_created_at",
        "replay_requests",
        ["org_id", "created_at"],
    )


def downgrade() -> None:
    """Drop replay idempotency and lineage."""
    op.drop_index(
        "ix_replay_requests_org_id_created_at",
        table_name="replay_requests",
    )
    op.drop_table("replay_requests")

    op.drop_index(
        "ix_deliveries_replay_of_delivery_id",
        table_name="deliveries",
    )
    op.drop_constraint(
        "fk_deliveries_replay_of_delivery_id_deliveries",
        "deliveries",
        type_="foreignkey",
    )
    op.drop_column("deliveries", "replay_of_delivery_id")
