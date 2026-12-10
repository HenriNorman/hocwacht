"""Failure classification tests.

Classification decides whether a failed HTTP attempt is worth retrying.  It is
deliberately conservative: only timeouts, connection failures, 5xx, 408, and
429 are retried.  Every other 4xx is permanent, and a poison error never
retries.
"""

from __future__ import annotations

import pytest

from hocwacht.services.delivery.failure_classification import (
    FailureKind,
    PoisonDeliveryError,
    classify_exception,
    classify_status_code,
)


@pytest.mark.parametrize("status_code", [200, 201, 204, 299])
def test_2xx_is_success(status_code: int) -> None:
    assert classify_status_code(status_code) is FailureKind.SUCCESS


@pytest.mark.parametrize("status_code", [408, 429])
def test_408_and_429_are_retryable(status_code: int) -> None:
    assert classify_status_code(status_code) is FailureKind.RETRYABLE


@pytest.mark.parametrize("status_code", [500, 502, 503, 504, 599])
def test_5xx_is_retryable(status_code: int) -> None:
    assert classify_status_code(status_code) is FailureKind.RETRYABLE


@pytest.mark.parametrize(
    "status_code",
    [300, 301, 302, 400, 401, 403, 404, 409, 422, 499],
)
def test_other_statuses_are_permanent(status_code: int) -> None:
    assert classify_status_code(status_code) is FailureKind.PERMANENT


def test_timeout_is_retryable() -> None:
    import httpx

    assert classify_exception(httpx.ReadTimeout("slow")) is FailureKind.RETRYABLE


def test_connection_error_is_retryable() -> None:
    import httpx

    assert classify_exception(httpx.ConnectError("refused")) is FailureKind.RETRYABLE


def test_builtin_timeout_is_retryable() -> None:
    assert classify_exception(TimeoutError()) is FailureKind.RETRYABLE


def test_unknown_exception_defaults_to_retryable() -> None:
    assert classify_exception(RuntimeError("boom")) is FailureKind.RETRYABLE


def test_poison_errors_are_never_retried() -> None:
    assert classify_exception(PoisonDeliveryError("bad payload")) is FailureKind.POISON
