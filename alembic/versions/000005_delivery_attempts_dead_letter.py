"""delivery attempts and dead-letter entries

Revision ID: 000005
Revises: 000004
Create Date: 2026-12-10

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "000005"
down_revision: str | Sequence[str] | None = "000004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the delivery lease plus attempt and dead-letter history."""
    op.add_column(
        "deliveries",
        sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_deliveries_status_next_attempt_at",
        "deliveries",
        ["status", "next_attempt_at"],
    )
    op.create_index(
        "ix_deliveries_status_locked_at",
        "deliveries",
        ["status", "locked_at"],
    )

    op.create_table(
        "delivery_attempts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("delivery_id", sa.Uuid(), nullable=False),
        sa.Column("attempt_number", sa.Integer(), nullable=False),
        sa.Column("request_url", sa.String(length=2048), nullable=True),
        sa.Column("request_method", sa.String(length=10), nullable=True),
        sa.Column("response_status_code", sa.Integer(), nullable=True),
        sa.Column("response_body", sa.Text(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("outcome", sa.String(length=16), nullable=False),
        sa.Column(
            "duration_ms",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["org_id"],
            ["organizations.id"],
            name="fk_delivery_attempts_org_id_organizations",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["delivery_id"],
            ["deliveries.id"],
            name="fk_delivery_attempts_delivery_id_deliveries",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_delivery_attempts"),
        sa.UniqueConstraint(
            "delivery_id",
            "attempt_number",
            name="uq_delivery_attempts_delivery_id_attempt_number",
        ),
    )
    op.create_index(
        "ix_delivery_attempts_delivery_id_attempt_number",
        "delivery_attempts",
        ["delivery_id", "attempt_number"],
    )
    op.create_index(
        "ix_delivery_attempts_org_id_created_at",
        "delivery_attempts",
        ["org_id", "created_at"],
    )

    op.create_table(
        "dead_letter_entries",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("delivery_id", sa.Uuid(), nullable=False),
        sa.Column("reason", sa.String(length=32), nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column(
            "attempts",
            sa.Integer(),
            server_default=sa.text("0"),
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
            name="fk_dead_letter_entries_org_id_organizations",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["delivery_id"],
            ["deliveries.id"],
            name="fk_dead_letter_entries_delivery_id_deliveries",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_dead_letter_entries"),
        sa.UniqueConstraint("delivery_id", name="uq_dead_letter_entries_delivery_id"),
    )
    op.create_index(
        "ix_dead_letter_entries_org_id_created_at",
        "dead_letter_entries",
        ["org_id", "created_at"],
    )


def downgrade() -> None:
    """Drop dead-letter entries, attempts, and the delivery lease."""
    op.drop_index(
        "ix_dead_letter_entries_org_id_created_at",
        table_name="dead_letter_entries",
    )
    op.drop_table("dead_letter_entries")

    op.drop_index(
        "ix_delivery_attempts_org_id_created_at",
        table_name="delivery_attempts",
    )
    op.drop_index(
        "ix_delivery_attempts_delivery_id_attempt_number",
        table_name="delivery_attempts",
    )
    op.drop_table("delivery_attempts")

    op.drop_index("ix_deliveries_status_locked_at", table_name="deliveries")
    op.drop_index("ix_deliveries_status_next_attempt_at", table_name="deliveries")
    op.drop_column("deliveries", "locked_at")
