"""Pure retry scheduling policy.

The failed attempt number is one-based: the first attempt that fails is ``1``.
Exponential backoff doubles the base delay for each subsequent attempt and is
capped by ``max_delay``.  Full jitter scales the computed delay by a random
fraction, which avoids a thundering herd when many deliveries fail together.

No I/O happens here.  ``random_value`` and ``now`` are injectable so the policy
can be exhaustively tested and reused by workers and tests.
"""

from __future__ import annotations

import random
from datetime import datetime, timedelta

from hocwacht.utils.time import utcnow

POLICY_NONE = "none"
POLICY_FIXED = "fixed"
POLICY_EXPONENTIAL = "exponential"


def compute_retry_delay(
    attempt_number: int,
    policy: str,
    base_delay: float,
    max_delay: float,
    jitter: bool,
    *,
    random_value: float | None = None,
) -> float | None:
    """Return the delay in seconds before the next attempt.

    ``None`` means no retry should be scheduled.  ``attempt_number`` is the
    attempt that just failed and must be at least one.
    """
    if attempt_number < 1:
        raise ValueError("attempt_number must be at least 1")
    if base_delay < 0:
        raise ValueError("base_delay must not be negative")
    if max_delay < 0:
        raise ValueError("max_delay must not be negative")

    normalised = (policy or "").strip().lower()
    if normalised == POLICY_NONE or not normalised:
        return None
    if normalised == POLICY_FIXED:
        delay = float(base_delay)
    elif normalised == POLICY_EXPONENTIAL:
        delay = float(base_delay) * (2 ** (attempt_number - 1))
    else:
        # An unknown policy is safer as "do not retry" than as an implicit
        # exponential retry storm.
        return None

    if max_delay and delay > max_delay:
        delay = float(max_delay)

    if jitter:
        fraction = random.random() if random_value is None else random_value
        if fraction < 0 or fraction > 1:
            raise ValueError("random_value must be between 0 and 1")
        delay *= fraction

    return delay


def next_retry_at(
    attempt_number: int,
    policy: str,
    base_delay: float,
    max_delay: float,
    jitter: bool,
    *,
    now: datetime | None = None,
    random_value: float | None = None,
) -> datetime | None:
    """Return the absolute UTC time for the next attempt, or ``None``."""
    delay = compute_retry_delay(
        attempt_number,
        policy,
        base_delay=base_delay,
        max_delay=max_delay,
        jitter=jitter,
        random_value=random_value,
    )
    if delay is None:
        return None
    return (now or utcnow()) + timedelta(seconds=delay)
