"""Webhook signature verification tests.

Signatures are computed over the exact raw bytes received.  These tests keep
the body as bytes and never round-trip it through JSON.
"""

from __future__ import annotations

import hashlib
import hmac
import time

import pytest

from hocwacht.core.exceptions import AuthenticationError
from hocwacht.core.signatures import SignatureProvider, verify_signature

SECRET = "whsec_test_secret"
BODY = b'{"id":"evt_1","type":"payment.succeeded"}'
TOLERANCE = 300


def _generic_headers(
    body: bytes = BODY,
    secret: str = SECRET,
    *,
    timestamp: int | None = None,
    prefix: str = "sha256=",
) -> dict[str, str]:
    ts = int(time.time()) if timestamp is None else timestamp
    digest = hmac.new(
        secret.encode(), f"{ts}.".encode() + body, hashlib.sha256
    ).hexdigest()
    return {
        "X-Hocwacht-Timestamp": str(ts),
        "X-Hocwacht-Signature": f"{prefix}{digest}",
    }


def _github_headers(body: bytes = BODY, secret: str = SECRET) -> dict[str, str]:
    digest = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return {
        "X-Hub-Signature-256": f"sha256={digest}",
        "X-GitHub-Event": "push",
        "X-GitHub-Delivery": "delivery-1",
    }


def _stripe_headers(
    body: bytes = BODY,
    secret: str = SECRET,
    *,
    timestamp: int | None = None,
) -> dict[str, str]:
    ts = int(time.time()) if timestamp is None else timestamp
    digest = hmac.new(
        secret.encode(), f"{ts}.".encode() + body, hashlib.sha256
    ).hexdigest()
    return {"Stripe-Signature": f"t={ts},v1={digest}"}


def test_generic_signature_is_accepted() -> None:
    result = verify_signature(BODY, _generic_headers(), SECRET, TOLERANCE)

    assert result.provider is SignatureProvider.GENERIC
    assert result.timestamp is not None


def test_generic_accepts_a_bare_hex_digest() -> None:
    headers = _generic_headers(prefix="")

    result = verify_signature(BODY, headers, SECRET, TOLERANCE)

    assert result.provider is SignatureProvider.GENERIC


def test_generic_headers_are_case_insensitive() -> None:
    headers = {key.lower(): value for key, value in _generic_headers().items()}

    result = verify_signature(BODY, headers, SECRET, TOLERANCE)

    assert result.provider is SignatureProvider.GENERIC


def test_wrong_secret_is_rejected() -> None:
    with pytest.raises(AuthenticationError):
        verify_signature(BODY, _generic_headers(), "wrong-secret", TOLERANCE)


def test_body_tampering_is_rejected() -> None:
    headers = _generic_headers()

    with pytest.raises(AuthenticationError):
        verify_signature(BODY + b" ", headers, SECRET, TOLERANCE)


def test_expired_timestamp_is_rejected() -> None:
    headers = _generic_headers(timestamp=int(time.time()) - TOLERANCE - 1)

    with pytest.raises(AuthenticationError):
        verify_signature(BODY, headers, SECRET, TOLERANCE)


def test_future_timestamp_outside_tolerance_is_rejected() -> None:
    headers = _generic_headers(timestamp=int(time.time()) + TOLERANCE + 1)

    with pytest.raises(AuthenticationError):
        verify_signature(BODY, headers, SECRET, TOLERANCE)


def test_missing_timestamp_is_rejected() -> None:
    headers = _generic_headers()
    headers.pop("X-Hocwacht-Timestamp")

    with pytest.raises(AuthenticationError):
        verify_signature(BODY, headers, SECRET, TOLERANCE)


def test_missing_signature_is_rejected() -> None:
    with pytest.raises(AuthenticationError):
        verify_signature(
            BODY, {"X-Hocwacht-Timestamp": str(int(time.time()))}, SECRET, TOLERANCE
        )


def test_malformed_signature_is_rejected() -> None:
    headers = _generic_headers()
    headers["X-Hocwacht-Signature"] = "sha256=not-a-digest"

    with pytest.raises(AuthenticationError):
        verify_signature(BODY, headers, SECRET, TOLERANCE)


def test_github_signature_is_accepted() -> None:
    result = verify_signature(BODY, _github_headers(), SECRET, TOLERANCE)

    assert result.provider is SignatureProvider.GITHUB
    assert result.timestamp is None


def test_github_tampering_is_rejected() -> None:
    with pytest.raises(AuthenticationError):
        verify_signature(BODY + b"x", _github_headers(), SECRET, TOLERANCE)


def test_github_missing_signature_is_rejected() -> None:
    with pytest.raises(AuthenticationError):
        verify_signature(BODY, {"X-GitHub-Event": "push"}, SECRET, TOLERANCE)


def test_stripe_signature_is_accepted() -> None:
    result = verify_signature(BODY, _stripe_headers(), SECRET, TOLERANCE)

    assert result.provider is SignatureProvider.STRIPE
    assert result.timestamp is not None


def test_stripe_tampering_is_rejected() -> None:
    with pytest.raises(AuthenticationError):
        verify_signature(BODY + b"x", _stripe_headers(), SECRET, TOLERANCE)


def test_stripe_expired_timestamp_is_rejected() -> None:
    headers = _stripe_headers(timestamp=int(time.time()) - TOLERANCE - 1)

    with pytest.raises(AuthenticationError):
        verify_signature(BODY, headers, SECRET, TOLERANCE)


def test_stripe_accepts_any_matching_v1_signature() -> None:
    ts = int(time.time())
    good = hmac.new(
        SECRET.encode(), f"{ts}.".encode() + BODY, hashlib.sha256
    ).hexdigest()
    headers = {"Stripe-Signature": f"t={ts},v1=deadbeef,v1={good}"}

    result = verify_signature(BODY, headers, SECRET, TOLERANCE)

    assert result.provider is SignatureProvider.STRIPE


def test_missing_signature_headers_default_to_generic_and_fail() -> None:
    with pytest.raises(AuthenticationError):
        verify_signature(BODY, {"Content-Type": "application/json"}, SECRET, TOLERANCE)
