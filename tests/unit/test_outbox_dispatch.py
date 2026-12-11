"""Outbox drain-loop tests.

Beat triggers the dispatcher frequently, but a single run must be able to
enqueue more than one page.  Otherwise the page size and tick cadence become a
hard delivery-throughput ceiling that extra workers cannot lift.
"""

from __future__ import annotations

from typing import Any

from hocwacht.services.delivery import outbox_dispatcher


async def test_dispatch_backlog_drains_until_a_short_page(
    monkeypatch: Any,
) -> None:
    pages = iter([100, 100, 37])
    limits: list[int] = []

    async def fake_dispatch_pending(
        session: Any,
        *,
        limit: int = 100,
        enqueue: Any = None,
        now: Any = None,
        publisher: Any = None,
    ) -> int:
        limits.append(limit)
        return next(pages)

    monkeypatch.setattr(outbox_dispatcher, "dispatch_pending", fake_dispatch_pending)

    total, batches = await outbox_dispatcher.dispatch_backlog(
        object(), limit=100, max_batches=50
    )

    assert total == 237
    assert batches == 3
    assert limits == [100, 100, 100]


async def test_dispatch_backlog_stops_at_the_per_run_cap(
    monkeypatch: Any,
) -> None:
    calls = 0

    async def always_full(
        session: Any,
        *,
        limit: int = 100,
        enqueue: Any = None,
        now: Any = None,
        publisher: Any = None,
    ) -> int:
        nonlocal calls
        calls += 1
        return limit

    monkeypatch.setattr(outbox_dispatcher, "dispatch_pending", always_full)

    total, batches = await outbox_dispatcher.dispatch_backlog(
        object(), limit=10, max_batches=4
    )

    assert total == 40
    assert batches == 4
    assert calls == 4


async def test_dispatch_backlog_stops_when_the_outbox_is_empty(
    monkeypatch: Any,
) -> None:
    calls = 0

    async def empty(
        session: Any,
        *,
        limit: int = 100,
        enqueue: Any = None,
        now: Any = None,
        publisher: Any = None,
    ) -> int:
        nonlocal calls
        calls += 1
        return 0

    monkeypatch.setattr(outbox_dispatcher, "dispatch_pending", empty)

    total, batches = await outbox_dispatcher.dispatch_backlog(
        object(), limit=10, max_batches=4
    )

    assert (total, batches) == (0, 1)
    assert calls == 1
