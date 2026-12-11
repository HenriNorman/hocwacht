"""performance indexes for hot read paths

Revision ID: 000009
Revises: 000008
Create Date: 2026-12-11

Volume does not justify partitioning events or delivery attempts yet, so this
migration only adds covering composite indexes for the queries the API and
workers run most often.  Partitioning can be added later without changing the
application contract.

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "000009"
down_revision: str | Sequence[str] | None = "000008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add composite indexes for audit, event, and delivery reads."""
    # Audit history is ordered by (created_at DESC, id DESC).  A backward scan
    # of this ascending index satisfies both orderings for one tenant.
    op.drop_index("ix_audit_logs_org_id_created_at", table_name="audit_logs")
    op.create_index(
        "ix_audit_logs_org_id_created_at_id",
        "audit_logs",
        ["org_id", "created_at", "id"],
    )

    # Event lists filter by event type and then page by received_at.
    op.create_index(
        "ix_events_org_id_event_type_created_at",
        "events",
        ["org_id", "event_type", "created_at"],
    )

    # Event detail and delivery history fetch one event's deliveries by tenant.
    op.create_index(
        "ix_deliveries_org_id_event_id_created_at",
        "deliveries",
        ["org_id", "event_id", "created_at"],
    )


def downgrade() -> None:
    """Drop the composite indexes and restore the previous audit index."""
    op.drop_index("ix_deliveries_org_id_event_id_created_at", table_name="deliveries")
    op.drop_index("ix_events_org_id_event_type_created_at", table_name="events")
    op.drop_index("ix_audit_logs_org_id_created_at_id", table_name="audit_logs")
    op.create_index(
        "ix_audit_logs_org_id_created_at", "audit_logs", ["org_id", "created_at"]
    )
