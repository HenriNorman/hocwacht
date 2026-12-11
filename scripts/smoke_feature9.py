"""Feature 9 live smoke test for the Docker Compose stack.

Exercises full-text event search, the tenant-isolated audit API, a live SSE
stream (received → queued → delivered), the Prometheus endpoint, and proof that
a second organization cannot subscribe to this organization's stream.

The script only uses the standard library.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import hmac
import json
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections.abc import Callable
from typing import Any, Self

DEFAULT_MOCK_URL = "http://mock-destination:8080"
POLL_TIMEOUT_SECONDS = 180
METRIC_NAMES = (
    "hocwacht_webhooks_received_total",
    "hocwacht_deliveries_total",
    "hocwacht_delivery_duration_seconds",
    "hocwacht_retry_queue_depth",
    "hocwacht_dead_letter_total",
)


class SmokeFailure(RuntimeError):
    """Raised when a smoke-test assertion fails."""


def request(
    base_url: str,
    method: str,
    path: str,
    *,
    api_key: str | None = None,
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, Any]:
    status, raw = request_raw(
        base_url + path,
        method,
        api_key=api_key,
        body=body,
        headers=headers,
    )
    return status, json.loads(raw) if raw else None


def request_raw(
    url: str,
    method: str,
    *,
    api_key: str | None = None,
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, bytes]:
    request_ = urllib.request.Request(url, data=body, method=method)
    if api_key is not None:
        request_.add_header("Authorization", f"Bearer {api_key}")
    for name, value in (headers or {}).items():
        request_.add_header(name, value)

    try:
        with urllib.request.urlopen(request_) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def generic_headers(body: bytes, secret: str) -> dict[str, str]:
    timestamp = int(time.time())
    digest = hmac.new(
        secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256
    ).hexdigest()
    return {
        "Content-Type": "application/json",
        "X-Hocwacht-Timestamp": str(timestamp),
        "X-Hocwacht-Signature": f"sha256={digest}",
    }


def check(label: str, condition: bool) -> None:
    if not condition:
        raise SmokeFailure(label)
    print(f"ok: {label}")


def poll(
    label: str,
    read: Callable[[], Any],
    predicate: Callable[[Any], bool],
    *,
    timeout: float = POLL_TIMEOUT_SECONDS,
) -> Any:
    deadline = time.monotonic() + timeout
    last: Any = None
    while time.monotonic() < deadline:
        last = read()
        if predicate(last):
            return last
        time.sleep(1)
    raise SmokeFailure(f"timed out waiting for {label}; last value: {last!r}")


class SSEClient:
    """Read one Server-Sent Events response on a background thread."""

    def __init__(self, url: str) -> None:
        self._url = url
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._response: Any = None
        self._thread: threading.Thread | None = None
        self._error: Exception | None = None
        self.events: list[dict[str, Any]] = []
        self.status: int | None = None
        self.content_type: str | None = None

    def __enter__(self) -> Self:
        self._response = urllib.request.urlopen(self._url, timeout=30)
        self.status = int(self._response.status)
        self.content_type = self._response.headers.get("Content-Type")

        def run() -> None:
            try:
                for raw in self._response:
                    if self._stop.is_set():
                        return
                    line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
                    if not line.startswith("data: "):
                        continue
                    try:
                        payload = json.loads(line[len("data: ") :])
                    except ValueError:
                        continue
                    with self._lock:
                        self.events.append(payload)
            except Exception as exc:  # noqa: BLE001 - surfaced after join
                if not self._stop.is_set():
                    self._error = exc

        self._thread = threading.Thread(target=run, daemon=True)
        self._thread.start()
        return self

    def snapshot(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self.events)

    def wait_for(
        self, predicate: Callable[[list[dict[str, Any]]], bool], timeout: float
    ) -> list[dict[str, Any]]:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            events = self.snapshot()
            if predicate(events):
                return events
            time.sleep(0.2)
        return self.snapshot()

    def __exit__(self, *_exc: object) -> None:
        self._stop.set()
        if self._response is not None:
            with contextlib.suppress(Exception):
                self._response.close()
        if self._thread is not None:
            self._thread.join(timeout=5)
        if self._error is not None:
            raise SmokeFailure(f"SSE reader failed: {self._error!r}")


def create_source(base_url: str, api_key: str) -> dict[str, Any]:
    status, body = request(
        base_url,
        "POST",
        "/v1/sources",
        api_key=api_key,
        body=json.dumps({"name": "Smoke Feature 9 source"}).encode(),
        headers={"Content-Type": "application/json"},
    )
    check("create source -> 201", status == 201)
    return body


def create_destination(base_url: str, api_key: str, url: str) -> dict[str, Any]:
    status, body = request(
        base_url,
        "POST",
        "/v1/destinations",
        api_key=api_key,
        body=json.dumps(
            {
                "name": "Smoke Feature 9 destination",
                "url": url,
                "method": "POST",
                "timeout_seconds": 10,
                "retry_policy": "exponential",
                "max_attempts": 2,
            }
        ).encode(),
        headers={"Content-Type": "application/json"},
    )
    check("create destination -> 201", status == 201)
    return body


def create_rule(base_url: str, api_key: str, destination_id: str) -> None:
    status, _ = request(
        base_url,
        "POST",
        "/v1/routing-rules",
        api_key=api_key,
        body=json.dumps(
            {
                "name": "Smoke Feature 9 rule",
                "destination_id": destination_id,
                "event_type_pattern": "issues.*",
                "priority": 1,
            }
        ).encode(),
        headers={"Content-Type": "application/json"},
    )
    check("create rule -> 201", status == 201)


def send_event(
    base_url: str,
    source: dict[str, Any],
    *,
    event_type: str,
    extra: dict[str, Any] | None = None,
) -> str:
    payload: dict[str, Any] = {
        "id": f"evt_{uuid.uuid4().hex}",
        "type": event_type,
        "title": "Database outage in eu-west",
        "data": {"message": "deploy finished"},
    }
    payload.update(extra or {})
    body = json.dumps(payload).encode()
    status, accepted = request(
        base_url,
        "POST",
        f"/v1/webhooks/{source['id']}",
        body=body,
        headers=generic_headers(body, source["signing_secret"]),
    )
    check(f"{event_type} webhook -> 202", status == 202)
    return accepted["event_id"]


def stream_token(base_url: str, api_key: str) -> str:
    status, body = request(base_url, "POST", "/v1/stream/token", api_key=api_key)
    check("mint stream token -> 200", status == 200)
    check("stream token is short-lived", body["expires_in_seconds"] <= 60)
    return body["token"]


def search(base_url: str, api_key: str, query: str) -> list[dict[str, Any]]:
    status, body = request(
        base_url,
        "GET",
        f"/v1/events?q={urllib.parse.quote(query)}",
        api_key=api_key,
    )
    check(f"search {query!r} -> 200", status == 200)
    return body["items"]


def run(
    base_url: str,
    api_key: str,
    mock_url: str,
    *,
    other_org_key: str | None = None,
) -> None:
    source = create_source(base_url, api_key)
    destination = create_destination(base_url, api_key, f"{mock_url}/success")
    create_rule(base_url, api_key, destination["id"])

    token = stream_token(base_url, api_key)
    stream_url = f"{base_url}/v1/stream/events?token={urllib.parse.quote(token)}"
    other_stream: SSEClient | None = None
    if other_org_key is not None:
        other_token = stream_token(base_url, other_org_key)
        other_stream = SSEClient(
            f"{base_url}/v1/stream/events?token={urllib.parse.quote(other_token)}"
        ).__enter__()
        check("other org SSE -> 200", other_stream.status == 200)
        check(
            "other org SSE is event-stream",
            (other_stream.content_type or "").startswith("text/event-stream"),
        )

    try:
        with SSEClient(stream_url) as stream:
            check("SSE -> 200", stream.status == 200)
            check(
                "SSE is event-stream",
                (stream.content_type or "").startswith("text/event-stream"),
            )

            event_id = send_event(base_url, source, event_type="issues.opened")

            events = stream.wait_for(
                lambda seen: (
                    {"event.received", "delivery.queued", "delivery.succeeded"}
                    <= {event.get("type") for event in seen}
                ),
                timeout=POLL_TIMEOUT_SECONDS,
            )
            seen_types = {event.get("type") for event in events}
            check("stream shows event.received", "event.received" in seen_types)
            check("stream shows delivery.queued", "delivery.queued" in seen_types)
            check("stream shows delivery.succeeded", "delivery.succeeded" in seen_types)

        results = search(base_url, api_key, "issues.opened")
        check(
            "search finds the event",
            any(item["id"] == event_id for item in results),
        )
        check(
            "search finds payload text",
            any(item["id"] == event_id for item in search(base_url, api_key, "outage")),
        )

        send_event(
            base_url,
            source,
            event_type="issues.opened",
            extra={"token": "super-secret-stream-marker"},
        )
        check(
            "search never exposes credential-like fields",
            search(base_url, api_key, "super-secret-stream-marker") == [],
        )

        status, audits = request(
            base_url,
            "GET",
            f"/v1/audit-logs?resource_id={event_id}&limit=50",
            api_key=api_key,
        )
        check("audit list -> 200", status == 200)
        check(
            "audit list shows the event",
            any(item["action"] == "event.received" for item in audits["items"]),
        )

        if other_org_key is not None:
            status, other_audits = request(
                base_url,
                "GET",
                f"/v1/audit-logs?resource_id={event_id}&limit=50",
                api_key=other_org_key,
            )
            check("other org audit list -> 200", status == 200)
            check("audit history is tenant isolated", other_audits["items"] == [])

        status, metrics = request_raw(f"{base_url}/metrics", "GET")
        check("metrics -> 200", status == 200)
        text = metrics.decode("utf-8")
        for name in METRIC_NAMES:
            check(f"metrics exposes {name}", name in text)

        if other_stream is not None:
            # The other organization must never receive this tenant's event.
            time.sleep(5)
            leaked = [
                event
                for event in other_stream.snapshot()
                if event.get("type") == "event.received"
                and event.get("data", {}).get("event_id") == event_id
            ]
            check("cross-org stream is impossible", leaked == [])
    finally:
        if other_stream is not None:
            other_stream.__exit__(None, None, None)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("api_key", help="Bootstrap API key with owner access")
    parser.add_argument(
        "--base-url",
        default="http://127.0.0.1:8000",
        help="API base URL (default: http://127.0.0.1:8000)",
    )
    parser.add_argument(
        "--mock-url",
        default=DEFAULT_MOCK_URL,
        help=f"Mock destination base URL (default: {DEFAULT_MOCK_URL})",
    )
    parser.add_argument(
        "--other-org-key",
        default=None,
        help="Optional API key for a second organization to test isolation",
    )
    args = parser.parse_args()

    try:
        run(
            args.base_url.rstrip("/"),
            args.api_key,
            args.mock_url.rstrip("/"),
            other_org_key=args.other_org_key,
        )
    except (SmokeFailure, urllib.error.URLError) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1
    print("Feature 9 smoke test passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
