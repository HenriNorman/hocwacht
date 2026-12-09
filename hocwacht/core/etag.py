"""ETag helpers for optimistic concurrency."""

from __future__ import annotations

from hocwacht.core.exceptions import (
    HocwachtError,
    PreconditionRequiredError,
)


def format_etag(version: int) -> str:
    """Return the strong ETag for a resource version."""
    return f'"{version}"'


def parse_if_match(value: str | None) -> int:
    """Parse an ``If-Match`` header into a resource version.

    A missing header is 428.  A malformed value is 400; a well-formed but stale
    version is left to the caller to report as 412.
    """
    if value is None or not value.strip():
        raise PreconditionRequiredError()

    candidate = value.strip()
    if candidate.startswith("W/"):
        candidate = candidate[2:].strip()
    if candidate.startswith('"') and candidate.endswith('"') and len(candidate) >= 2:
        candidate = candidate[1:-1]

    try:
        version = int(candidate)
    except ValueError as exc:
        raise HocwachtError(
            "If-Match must be a numeric version ETag",
            code="invalid_if_match",
            status_code=400,
        ) from exc

    if version < 1:
        raise HocwachtError(
            "If-Match must be a positive version ETag",
            code="invalid_if_match",
            status_code=400,
        )
    return version
