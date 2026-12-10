"""Classify delivery failures as retryable, permanent, or poison.

A retryable failure may succeed later (timeout, connection error, 5xx, 408,
429).  A permanent failure will not (most 4xx and redirects).  A poison error
means the task or its stored data cannot be processed at all.
"""

from __future__ import annotations

from enum import StrEnum

import httpx


class FailureKind(StrEnum):
    """How a delivery attempt ended."""

    SUCCESS = "success"
    RETRYABLE = "retryable"
    PERMANENT = "permanent"
    POISON = "poison"


class PoisonDeliveryError(Exception):
    """The delivery payload or its references cannot be processed."""


_RETRYABLE_STATUS_CODES = frozenset({408, 429})
_RETRYABLE_EXCEPTIONS = (
    httpx.TimeoutException,
    httpx.TransportError,
    TimeoutError,
    ConnectionError,
)


def classify_status_code(status_code: int) -> FailureKind:
    """Classify an HTTP response status code."""
    if 200 <= status_code < 300:
        return FailureKind.SUCCESS
    if status_code in _RETRYABLE_STATUS_CODES:
        return FailureKind.RETRYABLE
    if 500 <= status_code < 600:
        return FailureKind.RETRYABLE
    return FailureKind.PERMANENT


def classify_exception(exc: BaseException) -> FailureKind:
    """Classify an exception raised while preparing or sending a delivery."""
    if isinstance(exc, PoisonDeliveryError):
        return FailureKind.POISON
    if isinstance(exc, _RETRYABLE_EXCEPTIONS):
        return FailureKind.RETRYABLE
    # Unknown failures are treated as transient.  The attempt cap still bounds
    # the damage, and a permanent classification would silently drop work.
    return FailureKind.RETRYABLE
