"""Postgres full-text search primitives for events.

Postgres is the initial search backend and remains the source of truth.  The
indexed text is deliberately a bounded allowlist: event type, external event
ID, and a small set of descriptive payload fields.  Raw headers, raw bodies,
and credential-like fields are never indexed.  An Elasticsearch backend can be
added later without changing the API as long as Postgres stays authoritative.
"""

from __future__ import annotations

# Payload keys that are safe to index.  Values are bounded with ``left`` so a
# very large field cannot exceed the tsvector size limit or bloat the index.
EVENT_SEARCH_PAYLOAD_FIELDS: tuple[tuple[str, int], ...] = (
    ("title", 2_000),
    ("description", 2_000),
    ("message", 2_000),
    ("summary", 2_000),
    ("name", 500),
    ("action", 200),
    ("status", 200),
    ("type", 200),
)

EVENT_SEARCH_NESTED_FIELDS: tuple[tuple[str, str, int], ...] = (
    ("data", "title", 1_000),
    ("data", "message", 2_000),
    ("data", "name", 500),
    ("data", "status", 200),
    ("issue", "title", 1_000),
    ("issue", "body", 2_000),
    ("pull_request", "title", 1_000),
    ("repository", "full_name", 500),
)


def _bounded(expression: str, limit: int) -> str:
    return f"left(coalesce({expression}, ''), {limit})"


def _search_text_parts() -> list[str]:
    parts = [
        "coalesce(event_type, '')",
        "coalesce(external_event_id, '')",
    ]
    parts.extend(
        _bounded(f"payload->>'{key}'", limit)
        for key, limit in EVENT_SEARCH_PAYLOAD_FIELDS
    )
    parts.extend(
        _bounded(f"payload->'{parent}'->>'{key}'", limit)
        for parent, key, limit in EVENT_SEARCH_NESTED_FIELDS
    )
    return parts


# ``to_tsvector(regconfig, text)`` and the JSONB/text operators used here are
# immutable, which is required for a generated column.
EVENT_SEARCH_VECTOR_SQL = (
    "to_tsvector('simple', " + " || ' ' || ".join(_search_text_parts()) + ")"
)

__all__ = [
    "EVENT_SEARCH_NESTED_FIELDS",
    "EVENT_SEARCH_PAYLOAD_FIELDS",
    "EVENT_SEARCH_VECTOR_SQL",
]
