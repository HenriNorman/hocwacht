"""event full-text search vector

Revision ID: 000008
Revises: 000007
Create Date: 2026-12-11

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "000008"
down_revision: str | Sequence[str] | None = "000007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Keep this in sync with ``hocwacht.services.search.vector``.  The expression
# is frozen here so this migration always produces the same schema.  It indexes
# event_type, external_event_id, and a bounded allowlist of descriptive payload
# fields.  Headers, raw bodies, and credential-like fields are never included.
_SEARCH_VECTOR_SQL = """
to_tsvector(
    'simple',
    coalesce(event_type, '') || ' ' ||
    coalesce(external_event_id, '') || ' ' ||
    left(coalesce(payload->>'title', ''), 2000) || ' ' ||
    left(coalesce(payload->>'description', ''), 2000) || ' ' ||
    left(coalesce(payload->>'message', ''), 2000) || ' ' ||
    left(coalesce(payload->>'summary', ''), 2000) || ' ' ||
    left(coalesce(payload->>'name', ''), 500) || ' ' ||
    left(coalesce(payload->>'action', ''), 200) || ' ' ||
    left(coalesce(payload->>'status', ''), 200) || ' ' ||
    left(coalesce(payload->>'type', ''), 200) || ' ' ||
    left(coalesce(payload->'data'->>'title', ''), 1000) || ' ' ||
    left(coalesce(payload->'data'->>'message', ''), 2000) || ' ' ||
    left(coalesce(payload->'data'->>'name', ''), 500) || ' ' ||
    left(coalesce(payload->'data'->>'status', ''), 200) || ' ' ||
    left(coalesce(payload->'issue'->>'title', ''), 1000) || ' ' ||
    left(coalesce(payload->'issue'->>'body', ''), 2000) || ' ' ||
    left(coalesce(payload->'pull_request'->>'title', ''), 1000) || ' ' ||
    left(coalesce(payload->'repository'->>'full_name', ''), 500)
)
"""


def upgrade() -> None:
    """Add the generated search vector and its GIN index."""
    op.execute(
        f"ALTER TABLE events ADD COLUMN search_vector tsvector "
        f"GENERATED ALWAYS AS ({_SEARCH_VECTOR_SQL}) STORED"
    )
    op.create_index(
        "ix_events_search_vector",
        "events",
        ["search_vector"],
        postgresql_using="gin",
    )


def downgrade() -> None:
    """Drop the search index and vector column."""
    op.drop_index("ix_events_search_vector", table_name="events")
    op.drop_column("events", "search_vector")
