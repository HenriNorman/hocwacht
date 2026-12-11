"""Opaque keyset pagination cursors."""

from __future__ import annotations

import base64
import binascii
import json
from datetime import datetime
from uuid import UUID

from hocwacht.utils.time import ensure_utc


def encode_event_cursor(received_at: datetime, event_id: UUID) -> str:
    """Encode the last ``(received_at, id)`` pair as a URL-safe cursor."""
    raw = json.dumps(
        {
            "received_at": ensure_utc(received_at).isoformat(),
            "id": str(event_id),
        },
        separators=(",", ":"),
    ).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_event_cursor(cursor: str) -> tuple[datetime, UUID]:
    """Decode a cursor or raise :class:`ValueError` for malformed input."""
    padding = "=" * (-len(cursor) % 4)
    try:
        raw = base64.urlsafe_b64decode(cursor + padding)
        data = json.loads(raw)
        received_at = datetime.fromisoformat(str(data["received_at"]))
        event_id = UUID(str(data["id"]))
    except (ValueError, KeyError, TypeError, binascii.Error) as exc:
        raise ValueError("Invalid event cursor") from exc
    return ensure_utc(received_at), event_id


def encode_audit_cursor(created_at: datetime, entry_id: UUID) -> str:
    """Encode the last ``(created_at, id)`` audit pair as a URL-safe cursor."""
    raw = json.dumps(
        {
            "created_at": ensure_utc(created_at).isoformat(),
            "id": str(entry_id),
        },
        separators=(",", ":"),
    ).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_audit_cursor(cursor: str) -> tuple[datetime, UUID]:
    """Decode an audit cursor or raise :class:`ValueError` when malformed."""
    padding = "=" * (-len(cursor) % 4)
    try:
        raw = base64.urlsafe_b64decode(cursor + padding)
        data = json.loads(raw)
        created_at = datetime.fromisoformat(str(data["created_at"]))
        entry_id = UUID(str(data["id"]))
    except (ValueError, KeyError, TypeError, binascii.Error) as exc:
        raise ValueError("Invalid audit cursor") from exc
    return ensure_utc(created_at), entry_id
