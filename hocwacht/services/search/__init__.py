"""Event search.

The public API only knows about the query parameter ``q``.  Postgres full-text
search implements it today; a future Elasticsearch adapter can sit behind the
same repository interface while Postgres remains the source of truth.
"""

from __future__ import annotations

from hocwacht.services.search.vector import (
    EVENT_SEARCH_NESTED_FIELDS,
    EVENT_SEARCH_PAYLOAD_FIELDS,
    EVENT_SEARCH_VECTOR_SQL,
)

__all__ = [
    "EVENT_SEARCH_NESTED_FIELDS",
    "EVENT_SEARCH_PAYLOAD_FIELDS",
    "EVENT_SEARCH_VECTOR_SQL",
]
