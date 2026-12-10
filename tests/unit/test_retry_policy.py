"""Retry policy tests.

The retry policy is pure: given the failed attempt number, the destination's
policy, and the delay bounds, it returns the next retry time (or ``None`` when
no retry should be scheduled).  Jitter is made deterministic in tests by
injecting a ``random_value`` in the range ``[0, 1]``.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from hocwacht.services.delivery.retry_policy import (
    compute_retry_delay,
    next_retry_at,
)

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("attempt", "policy", "expected"),
    [
        (1, "none", None),
        (2, "none", None),
        (1, "fixed", 2),
        (5, "fixed", 2),
        (1, "exponential", 2),
        (2, "exponential", 4),
        (3, "exponential", 8),
        (4, "exponential", 16),
        (8, "exponential", 256),
        (20, "exponential", 300),
        (1, "unknown", None),
    ],
)
def test_delay_for_each_policy(attempt: int, policy: str, expected: int | None) -> None:
    delay = compute_retry_delay(
        attempt,
        policy,
        base_delay=2,
        max_delay=300,
        jitter=False,
    )

    assert delay == expected


def test_exponential_backoff_is_capped_at_max_delay() -> None:
    delay = compute_retry_delay(
        100,
        "exponential",
        base_delay=2,
        max_delay=30,
        jitter=False,
    )

    assert delay == 30


@pytest.mark.parametrize(
    ("random_value", "expected"), [(0.0, 0.0), (0.5, 4.0), (1.0, 8.0)]
)
def test_full_jitter_scales_the_delay_between_zero_and_the_cap(
    random_value: float, expected: float
) -> None:
    delay = compute_retry_delay(
        3,
        "exponential",
        base_delay=2,
        max_delay=300,
        jitter=True,
        random_value=random_value,
    )

    assert delay == expected


def test_jitter_is_not_applied_when_disabled() -> None:
    delay = compute_retry_delay(
        3,
        "exponential",
        base_delay=2,
        max_delay=300,
        jitter=False,
        random_value=0.25,
    )

    assert delay == 8


@pytest.mark.parametrize("random_value", [-0.1, 1.1])
def test_jitter_random_value_must_be_a_fraction(random_value: float) -> None:
    with pytest.raises(ValueError):
        compute_retry_delay(
            1,
            "fixed",
            base_delay=2,
            max_delay=30,
            jitter=True,
            random_value=random_value,
        )


def test_attempt_numbers_start_at_one() -> None:
    with pytest.raises(ValueError):
        compute_retry_delay(
            0,
            "fixed",
            base_delay=2,
            max_delay=30,
            jitter=False,
        )


def test_next_retry_at_returns_an_absolute_utc_time() -> None:
    retry_at = next_retry_at(
        2,
        "exponential",
        base_delay=10,
        max_delay=300,
        jitter=False,
        now=NOW,
    )

    assert retry_at == NOW + timedelta(seconds=20)
    assert retry_at.tzinfo is UTC


def test_next_retry_at_is_none_when_retries_are_disabled() -> None:
    assert (
        next_retry_at(
            1,
            "none",
            base_delay=10,
            max_delay=300,
            jitter=False,
            now=NOW,
        )
        is None
    )
