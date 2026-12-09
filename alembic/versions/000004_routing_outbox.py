"""routing rules, deliveries, and outbox

Revision ID: 000004
Revises: 000003
Create Date: 2026-12-09

"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "000004"
down_revision: str | Sequence[str] | None = "000003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create rules, deliveries, and the transactional outbox."""
    op.create_table(
        "routing_rules",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("source_id", sa.Uuid(), nullable=True),
        sa.Column("destination_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column(
            "event_type_pattern",
            sa.String(length=255),
            server_default=sa.text("'*'"),
            nullable=False,
        ),
        sa.Column(
            "conditions",
            postgresql.JSONB(),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "priority", sa.Integer(), server_default=sa.text("0"), nullable=False
        ),
        sa.Column(
            "stop_on_match",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column(
            "enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False
        ),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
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
            name="fk_routing_rules_org_id_organizations",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["source_id"],
            ["sources.id"],
            name="fk_routing_rules_source_id_sources",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["destination_id"],
            ["destinations.id"],
            name="fk_routing_rules_destination_id_destinations",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_routing_rules"),
    )
    op.create_index("ix_routing_rules_org_id", "routing_rules", ["org_id"])
    op.create_index("ix_routing_rules_source_id", "routing_rules", ["source_id"])
    op.create_index(
        "ix_routing_rules_destination_id", "routing_rules", ["destination_id"]
    )
    op.create_index(
        "ix_routing_rules_org_id_enabled_priority",
        "routing_rules",
        ["org_id", "enabled", "priority"],
    )
    op.create_index(
        "ix_routing_rules_org_id_source_id_enabled",
        "routing_rules",
        ["org_id", "source_id", "enabled"],
    )
    op.create_index(
        "ix_routing_rules_org_id_deleted_at", "routing_rules", ["org_id", "deleted_at"]
    )

    op.create_table(
        "deliveries",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("event_id", sa.Uuid(), nullable=False),
        sa.Column("destination_id", sa.Uuid(), nullable=False),
        sa.Column("routing_rule_id", sa.Uuid(), nullable=True),
        sa.Column(
            "delivery_mode",
            sa.String(length=16),
            server_default=sa.text("'live'"),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.String(length=32),
            server_default=sa.text("'pending'"),
            nullable=False,
        ),
        sa.Column(
            "attempts", sa.Integer(), server_default=sa.text("0"), nullable=False
        ),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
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
            name="fk_deliveries_org_id_organizations",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["event_id"],
            ["events.id"],
            name="fk_deliveries_event_id_events",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["destination_id"],
            ["destinations.id"],
            name="fk_deliveries_destination_id_destinations",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["routing_rule_id"],
            ["routing_rules.id"],
            name="fk_deliveries_routing_rule_id_routing_rules",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_deliveries"),
    )
    op.create_index("ix_deliveries_org_id", "deliveries", ["org_id"])
    op.create_index("ix_deliveries_event_id", "deliveries", ["event_id"])
    op.create_index("ix_deliveries_destination_id", "deliveries", ["destination_id"])
    op.create_index(
        "ix_deliveries_org_id_status_created_at",
        "deliveries",
        ["org_id", "status", "created_at"],
    )
    op.create_index(
        "uq_deliveries_event_id_destination_id_live",
        "deliveries",
        ["event_id", "destination_id"],
        unique=True,
        postgresql_where=sa.text("delivery_mode = 'live'"),
    )

    op.create_table(
        "outbox_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("aggregate_type", sa.String(length=64), nullable=False),
        sa.Column("aggregate_id", sa.Uuid(), nullable=False),
        sa.Column("event_type", sa.String(length=128), nullable=False),
        sa.Column(
            "payload",
            postgresql.JSONB(),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.String(length=32),
            server_default=sa.text("'pending'"),
            nullable=False,
        ),
        sa.Column(
            "available_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("dispatched_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "attempts", sa.Integer(), server_default=sa.text("0"), nullable=False
        ),
        sa.Column("last_error", sa.Text(), nullable=True),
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
            name="fk_outbox_events_org_id_organizations",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_outbox_events"),
        sa.UniqueConstraint(
            "aggregate_type",
            "aggregate_id",
            "event_type",
            name="uq_outbox_events_aggregate_type_aggregate_id_event_type",
        ),
    )
    op.create_index("ix_outbox_events_org_id", "outbox_events", ["org_id"])
    op.create_index(
        "ix_outbox_events_status_available_at",
        "outbox_events",
        ["status", "available_at"],
    )
    op.create_index(
        "ix_outbox_events_org_id_status", "outbox_events", ["org_id", "status"]
    )


def downgrade() -> None:
    """Drop the outbox, deliveries, and routing rules."""
    op.drop_index("ix_outbox_events_org_id_status", table_name="outbox_events")
    op.drop_index("ix_outbox_events_status_available_at", table_name="outbox_events")
    op.drop_index("ix_outbox_events_org_id", table_name="outbox_events")
    op.drop_table("outbox_events")

    op.drop_index("uq_deliveries_event_id_destination_id_live", table_name="deliveries")
    op.drop_index("ix_deliveries_org_id_status_created_at", table_name="deliveries")
    op.drop_index("ix_deliveries_destination_id", table_name="deliveries")
    op.drop_index("ix_deliveries_event_id", table_name="deliveries")
    op.drop_index("ix_deliveries_org_id", table_name="deliveries")
    op.drop_table("deliveries")

    op.drop_index("ix_routing_rules_org_id_deleted_at", table_name="routing_rules")
    op.drop_index(
        "ix_routing_rules_org_id_source_id_enabled", table_name="routing_rules"
    )
    op.drop_index(
        "ix_routing_rules_org_id_enabled_priority", table_name="routing_rules"
    )
    op.drop_index("ix_routing_rules_destination_id", table_name="routing_rules")
    op.drop_index("ix_routing_rules_source_id", table_name="routing_rules")
    op.drop_index("ix_routing_rules_org_id", table_name="routing_rules")
    op.drop_table("routing_rules")
