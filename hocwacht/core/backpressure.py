"""Process-level admission control for webhook ingestion.

A webhook causes several pieces of work (signature verification, routing,
object upload, database commit).  Under a burst, queueing every request would
grow memory and latency without bound.  Instead, each API process admits a
bounded number of concurrent ingestions and sheds the rest immediately with
``429 Too Many Requests`` and ``Retry-After``.

The limit is per process on purpose: it needs no shared counter and it scales
linearly with API replicas.  Cross-process backlog is visible through the
outbox and retry-queue metrics.
"""

from __future__ import annotations

import threading

from hocwacht.core.metrics import record_ingest_rejected, set_ingest_inflight


class OverloadGuard:
    """A non-blocking bounded counter."""

    def __init__(self, limit: int) -> None:
        if limit < 1:
            raise ValueError("Overload limit must be at least 1")
        self._limit = limit
        self._in_flight = 0
        self._lock = threading.Lock()

    @property
    def limit(self) -> int:
        return self._limit

    @property
    def in_flight(self) -> int:
        with self._lock:
            return self._in_flight

    def try_acquire(self) -> bool:
        """Reserve one slot, returning ``False`` when the limit is reached."""
        with self._lock:
            if self._in_flight >= self._limit:
                rejected = True
            else:
                self._in_flight += 1
                rejected = False
            current = self._in_flight
        if rejected:
            record_ingest_rejected()
        set_ingest_inflight(current)
        return not rejected

    def release(self) -> None:
        """Return one slot.  Safe even if the counter is already zero."""
        with self._lock:
            if self._in_flight > 0:
                self._in_flight -= 1
            current = self._in_flight
        set_ingest_inflight(current)


__all__ = ["OverloadGuard"]
