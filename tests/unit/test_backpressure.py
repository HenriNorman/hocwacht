"""Process admission control tests."""

from __future__ import annotations

import pytest

from hocwacht.core.backpressure import OverloadGuard


def test_guard_admits_up_to_the_limit() -> None:
    guard = OverloadGuard(2)

    assert guard.try_acquire() is True
    assert guard.try_acquire() is True
    assert guard.try_acquire() is False
    assert guard.in_flight == 2


def test_guard_releases_slots() -> None:
    guard = OverloadGuard(1)
    assert guard.try_acquire() is True

    guard.release()
    assert guard.in_flight == 0
    assert guard.try_acquire() is True


def test_guard_release_is_idempotent() -> None:
    guard = OverloadGuard(1)

    guard.release()
    guard.release()

    assert guard.in_flight == 0


def test_guard_rejects_a_non_positive_limit() -> None:
    with pytest.raises(ValueError):
        OverloadGuard(0)
