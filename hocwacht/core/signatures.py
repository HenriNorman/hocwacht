"""Webhook signature verification.

Signatures are always computed over the exact bytes received.  The caller must
read the raw request body before parsing JSON and pass those bytes here
unchanged.

Supported schemes:

* ``generic`` - ``X-Hocwacht-Timestamp`` plus ``X-Hocwacht-Signature``
  (``sha256=<hex>`` or bare hex).  The signed value is
  ``<timestamp>.<raw body>``.
* ``github`` - ``X-Hub-Signature-256`` (``sha256=<hex>``) over the raw body.
  GitHub does not sign a timestamp, so tolerance does not apply.
* ``stripe`` - ``Stripe-Signature: t=<unix>,v1=<hex>[,v1=...]`` over
  ``<timestamp>.<raw body>``.

All comparisons use :func:`hmac.compare_digest`.  Every failure raises the same
:class:`AuthenticationError` so a caller cannot probe which part failed.
"""

from __future__ import annotations

import hashlib
import hmac
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from hocwacht.core.exceptions import AuthenticationError
from hocwacht.utils.time import utcnow


class SignatureProvider(StrEnum):
    """Webhook provider signature format."""

    GENERIC = "generic"
    GITHUB = "github"
    STRIPE = "stripe"


@dataclass(frozen=True, slots=True)
class VerifiedSignature:
    """The result of a successful signature check."""

    provider: SignatureProvider
    timestamp: datetime | None


def _lower_headers(headers: Mapping[str, Any]) -> dict[str, str]:
    """Normalise header names to lowercase, keeping the first value."""
    normalised: dict[str, str] = {}
    for key, value in headers.items():
        normalised.setdefault(str(key).lower(), str(value))
    return normalised


def detect_provider(headers: Mapping[str, Any]) -> SignatureProvider:
    """Infer the provider from its signature headers."""
    values = _lower_headers(headers)
    if "stripe-signature" in values:
        return SignatureProvider.STRIPE
    if "x-hub-signature-256" in values or "x-hub-signature" in values:
        return SignatureProvider.GITHUB
    return SignatureProvider.GENERIC


def verify_signature(
    raw_body: bytes,
    headers: Mapping[str, Any],
    secret: str,
    timestamp_tolerance: int,
    *,
    now: datetime | None = None,
) -> VerifiedSignature:
    """Verify a webhook signature and its timestamp.

    ``timestamp_tolerance`` is in seconds.  Pass ``now`` in tests to make the
    clock deterministic.
    """
    values = _lower_headers(headers)
    provider = detect_provider(values)

    if provider is SignatureProvider.STRIPE:
        return _verify_stripe(raw_body, values, secret, timestamp_tolerance, now)
    if provider is SignatureProvider.GITHUB:
        return _verify_github(raw_body, values, secret)
    return _verify_generic(raw_body, values, secret, timestamp_tolerance, now)


def _verify_generic(
    raw_body: bytes,
    headers: dict[str, str],
    secret: str,
    timestamp_tolerance: int,
    now: datetime | None,
) -> VerifiedSignature:
    raw_timestamp = headers.get("x-hocwacht-timestamp")
    signature = headers.get("x-hocwacht-signature")
    if not raw_timestamp or not signature:
        raise _invalid()

    timestamp = _parse_timestamp(raw_timestamp)
    _check_tolerance(timestamp, timestamp_tolerance, now)

    provided = _strip_algorithm(signature)
    expected = hmac.new(
        secret.encode("utf-8"),
        f"{raw_timestamp.strip()}.".encode() + raw_body,
        hashlib.sha256,
    ).hexdigest()
    if not _matches(expected, provided):
        raise _invalid()

    return VerifiedSignature(provider=SignatureProvider.GENERIC, timestamp=timestamp)


def _verify_github(
    raw_body: bytes, headers: dict[str, str], secret: str
) -> VerifiedSignature:
    signature = headers.get("x-hub-signature-256")
    algorithm = hashlib.sha256
    if signature is None:
        signature = headers.get("x-hub-signature")
        algorithm = hashlib.sha1
    if not signature:
        raise _invalid()

    provided = _strip_algorithm(signature)
    expected = hmac.new(secret.encode("utf-8"), raw_body, algorithm).hexdigest()
    if not _matches(expected, provided):
        raise _invalid()

    return VerifiedSignature(provider=SignatureProvider.GITHUB, timestamp=None)


def _verify_stripe(
    raw_body: bytes,
    headers: dict[str, str],
    secret: str,
    timestamp_tolerance: int,
    now: datetime | None,
) -> VerifiedSignature:
    signature = headers.get("stripe-signature")
    if not signature:
        raise _invalid()

    parsed: dict[str, list[str]] = {}
    for item in signature.split(","):
        name, separator, value = item.partition("=")
        if not separator:
            continue
        parsed.setdefault(name.strip(), []).append(value.strip())

    timestamps = parsed.get("t") or []
    raw_timestamp = timestamps[0] if timestamps else None
    candidates = parsed.get("v1") or []
    if not raw_timestamp or not candidates:
        raise _invalid()

    timestamp = _parse_timestamp(raw_timestamp)
    _check_tolerance(timestamp, timestamp_tolerance, now)

    expected = hmac.new(
        secret.encode("utf-8"),
        f"{raw_timestamp}.".encode() + raw_body,
        hashlib.sha256,
    ).hexdigest()
    if not any(_matches(expected, candidate) for candidate in candidates):
        raise _invalid()

    return VerifiedSignature(provider=SignatureProvider.STRIPE, timestamp=timestamp)


def _strip_algorithm(value: str) -> str:
    _, separator, digest = value.strip().partition("=")
    return digest.strip() if separator else value.strip()


def _matches(expected: str, provided: str) -> bool:
    return hmac.compare_digest(expected.encode("ascii"), provided.encode("ascii"))


def _parse_timestamp(value: str) -> datetime:
    try:
        seconds = int(value.strip())
    except ValueError as exc:
        raise _invalid() from exc
    try:
        return datetime.fromtimestamp(seconds, UTC)
    except (OverflowError, OSError, ValueError) as exc:
        raise _invalid() from exc


def _check_tolerance(timestamp: datetime, tolerance: int, now: datetime | None) -> None:
    current = now or utcnow()
    if abs((current - timestamp).total_seconds()) > tolerance:
        raise _invalid()


def _invalid() -> AuthenticationError:
    return AuthenticationError("Invalid webhook signature")
