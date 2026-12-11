"""Object storage interface for event payloads.

The interface is intentionally small: payloads are immutable, so there is no
update or append operation.  Retention needs to enumerate keys and ages,
which is why :meth:`StorageBackend.list_objects` is part of the contract in
addition to the four required operations.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from hocwacht.utils.time import ensure_utc

PAYLOAD_CONTENT_TYPE = "application/json"


class StorageError(Exception):
    """Base class for object storage failures."""


class StorageObjectNotFound(StorageError):
    """The object does not exist (or was already deleted)."""


@dataclass(frozen=True, slots=True)
class StoredObject:
    """One object returned by :meth:`StorageBackend.list_objects`."""

    key: str
    last_modified: datetime | None = None


class StorageBackend(Protocol):
    """Object storage used for immutable event payloads."""

    async def put_object(
        self,
        key: str,
        data: bytes,
        *,
        content_type: str = PAYLOAD_CONTENT_TYPE,
    ) -> None:
        """Store ``data`` under ``key``, overwriting only on retries."""

    async def get_object(self, key: str) -> bytes:
        """Return the object bytes or raise :class:`StorageObjectNotFound`."""

    async def delete_object(self, key: str) -> None:
        """Delete an object; deleting a missing object is not an error."""

    async def presign_get(self, key: str, *, expires_in: int) -> str:
        """Return a short-lived URL for a direct download."""

    async def list_objects(self, prefix: str) -> list[StoredObject]:
        """Return objects whose keys start with ``prefix``."""

    async def close(self) -> None:
        """Release any clients held by the backend."""


def sha256_hex(data: bytes) -> str:
    """Return the lowercase SHA-256 hex digest of ``data``."""
    return hashlib.sha256(data).hexdigest()


def payload_object_key(*, org_id: UUID, received_at: datetime, event_id: UUID) -> str:
    """Build the canonical, immutable object key for an event payload.

    ``hocwacht/{org_id}/{yyyy}/{mm}/{dd}/{event_id}.json`` keeps tenant data
    separated and gives retention a natural date prefix to scan.
    """
    moment = ensure_utc(received_at)
    return f"hocwacht/{org_id}/{moment:%Y}/{moment:%m}/{moment:%d}/{event_id}.json"
