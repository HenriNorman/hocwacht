"""Bounded SSE bridging for the live event stream.

Each connection gets one reader task and one bounded queue.  If the client
cannot keep up, incoming messages are dropped and the stream emits an explicit
``stream.dropped`` notice rather than letting memory grow.  Heartbeats keep
proxies from closing an idle connection.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import AsyncIterator
from typing import Any, Protocol

import structlog

logger = structlog.get_logger(__name__)

_POLL_TIMEOUT_SECONDS = 0.5
_IDLE_SLEEP_SECONDS = 0.01


class PubSubLike(Protocol):
    async def get_message(
        self,
        *,
        ignore_subscribe_messages: bool = True,
        timeout: float | None = None,
    ) -> dict[str, Any] | None: ...


class RequestLike(Protocol):
    async def is_disconnected(self) -> bool: ...


def encode_sse(event: dict[str, Any]) -> str:
    """Serialize one envelope as an SSE ``message`` frame."""
    payload = json.dumps(event, separators=(",", ":"), ensure_ascii=False, default=str)
    return f"event: message\ndata: {payload}\n\n"


def heartbeat_frame() -> str:
    """Return an SSE comment used as a keep-alive."""
    return ": heartbeat\n\n"


def dropped_frame(dropped: int) -> str:
    """Return an explicit notice that slow-client backpressure dropped events."""
    return encode_sse(
        {
            "type": "stream.dropped",
            "dropped": dropped,
            "message": "client is too slow; events were dropped",
        }
    )


def _decode_message(message: dict[str, Any]) -> dict[str, Any] | None:
    payload = message.get("data")
    if isinstance(payload, bytes):
        payload = payload.decode("utf-8", errors="replace")
    if not isinstance(payload, str):
        return None
    try:
        decoded = json.loads(payload)
    except (TypeError, ValueError):
        return None
    return decoded if isinstance(decoded, dict) else None


async def _read_pubsub(
    pubsub: PubSubLike,
    queue: asyncio.Queue[dict[str, Any]],
    dropped: list[int],
) -> None:
    """Read Pub/Sub messages into the bounded queue, dropping on overflow."""
    while True:
        try:
            message = await pubsub.get_message(
                ignore_subscribe_messages=True,
                timeout=_POLL_TIMEOUT_SECONDS,
            )
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.warning("stream_pubsub_read_failed", exc_info=True)
            await asyncio.sleep(_IDLE_SLEEP_SECONDS)
            continue

        if message is None:
            await asyncio.sleep(_IDLE_SLEEP_SECONDS)
            continue

        event = _decode_message(message)
        if event is None:
            continue
        try:
            queue.put_nowait(event)
        except asyncio.QueueFull:
            dropped[0] += 1


async def stream_events(
    pubsub: PubSubLike,
    *,
    heartbeat_seconds: float,
    queue_size: int,
    request: RequestLike | None = None,
) -> AsyncIterator[str]:
    """Yield SSE frames until the client disconnects or the generator closes.

    ``request.is_disconnected`` is checked on every loop so a disconnected
    client tears down its reader task and queue promptly.
    """
    queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=queue_size)
    dropped = [0]
    reader = asyncio.create_task(_read_pubsub(pubsub, queue, dropped))
    try:
        while True:
            if request is not None and await request.is_disconnected():
                break

            if dropped[0]:
                count = dropped[0]
                dropped[0] = 0
                yield dropped_frame(count)
                continue

            try:
                event = await asyncio.wait_for(queue.get(), timeout=heartbeat_seconds)
            except TimeoutError:
                yield heartbeat_frame()
                continue

            yield encode_sse(event)
    finally:
        reader.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await reader


__all__ = [
    "PubSubLike",
    "RequestLike",
    "dropped_frame",
    "encode_sse",
    "heartbeat_frame",
    "stream_events",
]
