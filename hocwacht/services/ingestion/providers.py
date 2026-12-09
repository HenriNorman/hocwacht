"""Provider adapters.

Each provider exposes its metadata in a different place.  Adapters translate
that into a single :class:`NormalizedEvent` so the ingestion endpoint stays
provider-agnostic.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from hocwacht.core.signatures import SignatureProvider
from hocwacht.utils.time import utcnow

_DEFAULT_EVENT_TYPE = "webhook.received"
_MAX_EVENT_TYPE_LENGTH = 255
_MAX_EXTERNAL_ID_LENGTH = 255


@dataclass(frozen=True, slots=True)
class NormalizedEvent:
    """Provider-independent event metadata."""

    provider: SignatureProvider
    external_event_id: str | None
    event_type: str
    occurred_at: datetime
    payload: Any


def normalize_event(
    provider: SignatureProvider,
    *,
    raw_body: bytes,
    headers: Mapping[str, Any],
    payload: Any,
    now: datetime | None = None,
) -> NormalizedEvent:
    """Normalise provider metadata into a common shape.

    ``raw_body`` is accepted for adapters that may need it later; none of the
    current adapters hash or parse it again.
    """
    del raw_body
    current = now or utcnow()
    values = {str(key).lower(): str(value) for key, value in headers.items()}

    if provider is SignatureProvider.GITHUB:
        return _normalize_github(values, payload, current)
    if provider is SignatureProvider.STRIPE:
        return _normalize_stripe(payload, current)
    return _normalize_generic(payload, current)


def _normalize_generic(payload: Any, now: datetime) -> NormalizedEvent:
    data = payload if isinstance(payload, Mapping) else {}
    return NormalizedEvent(
        provider=SignatureProvider.GENERIC,
        external_event_id=_bounded_text(
            _first(data, "id", "event_id", "external_event_id"),
            _MAX_EXTERNAL_ID_LENGTH,
        ),
        event_type=_event_type(_first(data, "type", "event_type", "event")),
        occurred_at=_occurred_at(
            _first(
                data,
                "occurred_at",
                "created_at",
                "timestamp",
                "created",
            ),
            default=now,
        ),
        payload=payload,
    )


def _normalize_github(
    headers: Mapping[str, str], payload: Any, now: datetime
) -> NormalizedEvent:
    return NormalizedEvent(
        provider=SignatureProvider.GITHUB,
        external_event_id=_bounded_text(
            headers.get("x-github-delivery"), _MAX_EXTERNAL_ID_LENGTH
        ),
        event_type=_event_type(headers.get("x-github-event")),
        occurred_at=now,
        payload=payload,
    )


def _normalize_stripe(payload: Any, now: datetime) -> NormalizedEvent:
    data = payload if isinstance(payload, Mapping) else {}
    return NormalizedEvent(
        provider=SignatureProvider.STRIPE,
        external_event_id=_bounded_text(data.get("id"), _MAX_EXTERNAL_ID_LENGTH),
        event_type=_event_type(data.get("type")),
        occurred_at=_occurred_at(data.get("created"), default=now),
        payload=payload,
    )


def _first(data: Mapping[str, Any], *keys: str) -> Any:
    for key in keys:
        value = data.get(key)
        if value is not None:
            return value
    return None


def _bounded_text(value: Any, limit: int) -> str | None:
    if not isinstance(value, str):
        return None
    candidate = value.strip()
    if not candidate:
        return None
    if len(candidate) <= limit:
        return candidate
    return hashlib.sha256(candidate.encode("utf-8")).hexdigest()


def _event_type(value: Any) -> str:
    if isinstance(value, str) and value.strip():
        return value.strip()[:_MAX_EVENT_TYPE_LENGTH]
    return _DEFAULT_EVENT_TYPE


def _occurred_at(value: Any, *, default: datetime) -> datetime:
    parsed = _parse_datetime(value)
    return parsed or default


def _parse_datetime(value: Any) -> datetime | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return _from_timestamp(float(value))

    if not isinstance(value, str):
        return None
    candidate = value.strip()
    if not candidate:
        return None

    try:
        return _ensure_utc(datetime.fromisoformat(candidate))
    except ValueError:
        pass

    try:
        return _from_timestamp(float(candidate))
    except ValueError:
        return None


def _from_timestamp(value: float) -> datetime | None:
    try:
        return datetime.fromtimestamp(value, UTC)
    except (OverflowError, OSError, ValueError):
        return None


def _ensure_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)
