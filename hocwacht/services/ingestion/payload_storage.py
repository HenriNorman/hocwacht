"""Persist an event payload inline or in object storage.

The decision is made from the received byte length, not the parsed JSON size,
so the same payload always lands in the same place.  Object-backed events keep
only a bounded preview in Postgres; the exact bytes are immutable in the
object store and are what replay and download return.
"""

from __future__ import annotations

from hocwacht.core.config import Settings
from hocwacht.core.exceptions import StorageUnavailableError
from hocwacht.models.event import (
    PAYLOAD_STORAGE_INLINE,
    PAYLOAD_STORAGE_OBJECT,
    Event,
)
from hocwacht.services.storage.backend import (
    StorageBackend,
    StorageError,
    payload_object_key,
    sha256_hex,
)
from hocwacht.utils.time import ensure_utc, utcnow


def preview_text(raw_body: bytes, limit: int) -> str:
    """Return a UTF-8-safe prefix of the payload for storage in Postgres."""
    return raw_body[:limit].decode("utf-8", errors="replace")


async def persist_event_payload(
    *,
    event: Event,
    raw_body: bytes,
    storage: StorageBackend,
    settings: Settings,
) -> str | None:
    """Store the payload according to the threshold and return the object key.

    The returned key is the object that must be deleted if the enclosing
    transaction rolls back.  ``None`` means the payload stayed inline.
    """
    size = len(raw_body)
    event.payload_size_bytes = size
    event.payload_checksum = sha256_hex(raw_body)
    event.payload_storage_type = PAYLOAD_STORAGE_INLINE

    if size <= settings.payload_object_threshold_bytes:
        return None

    received_at = ensure_utc(event.created_at or utcnow())
    key = payload_object_key(
        org_id=event.org_id, received_at=received_at, event_id=event.id
    )
    try:
        await storage.put_object(key, raw_body)
    except StorageError as exc:
        # Fail the request rather than committing an event whose payload only
        # exists in memory.  The caller releases the idempotency claim.
        raise StorageUnavailableError(
            "Event payload could not be stored; retry the webhook"
        ) from exc

    event.payload_storage_type = PAYLOAD_STORAGE_OBJECT
    event.payload_object_key = key
    event.payload = preview_text(raw_body, settings.event_payload_preview_bytes)
    # The original bytes live in the object store now; keep Postgres bounded.
    event.raw_body = b""
    return key
