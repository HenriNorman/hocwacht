"""Unit tests for stream channels, tokens, and the bounded SSE bridge."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from hocwacht.core.exceptions import StreamTokenError
from hocwacht.services.stream import (
    build_stream_event,
    dropped_frame,
    encode_sse,
    heartbeat_frame,
    issue_stream_token,
    org_channel,
    stream_events,
    verify_stream_token,
)


def test_channel_is_scoped_to_the_organization() -> None:
    org_id = uuid4()
    assert org_channel(org_id) == f"hocwacht:stream:{org_id}"


def test_build_stream_event_envelope() -> None:
    org_id = uuid4()
    event = build_stream_event(
        "event.received", org_id=org_id, data={"event_id": "abc"}
    )
    assert event["type"] == "event.received"
    assert event["org_id"] == str(org_id)
    assert event["data"] == {"event_id": "abc"}
    assert event["occurred_at"]


def test_sse_frames() -> None:
    assert heartbeat_frame() == ": heartbeat\n\n"
    frame = encode_sse({"type": "event.received", "data": {"id": "1"}})
    assert frame.startswith("event: message\ndata: ")
    assert frame.endswith("\n\n")
    assert json.loads(frame.split("data: ", 1)[1]) == {
        "type": "event.received",
        "data": {"id": "1"},
    }
    assert json.loads(dropped_frame(3).split("data: ", 1)[1])["dropped"] == 3


def test_stream_token_roundtrip() -> None:
    org_id = uuid4()
    token = issue_stream_token(secret="secret", org_id=org_id, ttl_seconds=60)
    claims = verify_stream_token(secret="secret", token=token)
    assert claims.org_id == org_id
    assert claims.expires_at > datetime.now(tz=UTC)


def test_stream_token_expires() -> None:
    token = issue_stream_token(
        secret="secret",
        org_id=uuid4(),
        ttl_seconds=60,
        now=datetime.now(tz=UTC) - timedelta(minutes=5),
    )
    with pytest.raises(StreamTokenError) as excinfo:
        verify_stream_token(secret="secret", token=token)
    assert excinfo.value.code == "stream_expired"


def test_stream_token_rejects_tampering_and_other_tenants() -> None:
    token = issue_stream_token(secret="secret", org_id=uuid4(), ttl_seconds=60)
    body, signature = token.split(".", 1)
    replacement = "0" if signature[-1] != "0" else "1"
    with pytest.raises(StreamTokenError) as excinfo:
        verify_stream_token(
            secret="secret", token=f"{body}.{signature[:-1]}{replacement}"
        )
    assert excinfo.value.code == "invalid_stream_token"

    with pytest.raises(StreamTokenError):
        verify_stream_token(secret="other-secret", token=token)

    with pytest.raises(StreamTokenError):
        verify_stream_token(secret="secret", token="not-a-token")


class _FakePubSub:
    def __init__(self, messages: list[dict[str, object]]) -> None:
        self._messages = list(messages)

    async def get_message(
        self,
        *,
        ignore_subscribe_messages: bool = True,
        timeout: float | None = None,
    ) -> dict[str, object] | None:
        del ignore_subscribe_messages, timeout
        if self._messages:
            return {"data": json.dumps(self._messages.pop(0))}
        return None


class _DisconnectedRequest:
    async def is_disconnected(self) -> bool:
        return True


def _assert_dropped(frames: list[str]) -> None:
    assert any('"type":"stream.dropped"' in frame for frame in frames)


async def test_stream_emits_heartbeat_when_idle() -> None:
    generator = stream_events(_FakePubSub([]), heartbeat_seconds=0.01, queue_size=4)
    try:
        frame = await asyncio.wait_for(anext(generator), timeout=1)
    finally:
        await generator.aclose()
    assert frame == heartbeat_frame()


async def test_stream_drops_events_when_the_client_is_slow() -> None:
    messages = [{"type": "event.received", "n": index} for index in range(10)]
    generator = stream_events(
        _FakePubSub(messages), heartbeat_seconds=0.05, queue_size=1
    )
    frames: list[str] = []
    try:
        frames.append(await asyncio.wait_for(anext(generator), timeout=1))
        # Do not consume for a moment so the reader fills the bounded queue and
        # then drops the remaining messages.
        await asyncio.sleep(0.05)
        for _ in range(10):
            frames.append(await asyncio.wait_for(anext(generator), timeout=1))
            if any('"type":"stream.dropped"' in frame for frame in frames):
                break
    finally:
        await generator.aclose()
    _assert_dropped(frames)


async def test_stream_stops_immediately_for_a_disconnected_client() -> None:
    generator = stream_events(
        _FakePubSub([]),
        heartbeat_seconds=0.01,
        queue_size=4,
        request=_DisconnectedRequest(),
    )
    frames = [frame async for frame in generator]
    assert frames == []
