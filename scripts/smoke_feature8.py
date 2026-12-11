"""Feature 8 live smoke test for the Docker Compose stack.

Receives a 5 MiB webhook, confirms the payload is object-backed, downloads the
exact bytes through the short-lived stream link, and replays the event so the
worker must read the object and verify its checksum.  When a second
organization's API key is supplied, the script also confirms that org cannot
read the payload.

The script only uses the standard library.
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import sys
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable
from typing import Any

DEFAULT_MOCK_URL = "http://mock-destination:8080"
POLL_TIMEOUT_SECONDS = 180
LARGE_BODY_BYTES = 5 * 1024 * 1024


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


def create_source(base_url: str, api_key: str) -> dict[str, Any]:
    status, body = request(
        base_url,
        "POST",
        "/v1/sources",
        api_key=api_key,
        body=json.dumps(
            {"name": "Smoke payload source", "max_payload_bytes": 8_000_000}
        ).encode(),
        headers={"Content-Type": "application/json"},
    )
    check("create source -> 201", status == 201)
    return body


def create_destination(
    base_url: str, api_key: str, *, name: str, url: str
) -> dict[str, Any]:
    status, body = request(
        base_url,
        "POST",
        "/v1/destinations",
        api_key=api_key,
        body=json.dumps(
            {
                "name": name,
                "url": url,
                "method": "POST",
                "timeout_seconds": 10,
                "retry_policy": "exponential",
                "max_attempts": 2,
            }
        ).encode(),
        headers={"Content-Type": "application/json"},
    )
    check(f"create destination {name} -> 201", status == 201)
    return body


def create_rule(
    base_url: str, api_key: str, *, destination_id: str, event_type_pattern: str
) -> None:
    status, _ = request(
        base_url,
        "POST",
        "/v1/routing-rules",
        api_key=api_key,
        body=json.dumps(
            {
                "name": "Smoke payload rule",
                "destination_id": destination_id,
                "event_type_pattern": event_type_pattern,
                "priority": 1,
            }
        ).encode(),
        headers={"Content-Type": "application/json"},
    )
    check("create payload rule -> 201", status == 201)


def large_body() -> bytes:
    return json.dumps(
        {
            "id": f"evt_{uuid.uuid4().hex}",
            "type": "smoke8.large",
            "data": {"blob": "x" * LARGE_BODY_BYTES},
        }
    ).encode()


def get_event(base_url: str, api_key: str, event_id: str) -> dict[str, Any]:
    status, body = request(base_url, "GET", f"/v1/events/{event_id}", api_key=api_key)
    check(f"get event {event_id} -> 200", status == 200)
    return body


def delivery_by_mode(event: dict[str, Any], mode: str) -> dict[str, Any] | None:
    for delivery in event["deliveries"]:
        if delivery["delivery_mode"] == mode:
            return delivery
    return None


def wait_for_mode(
    base_url: str, api_key: str, event_id: str, mode: str
) -> dict[str, Any]:
    event = poll(
        f"{mode} delivery",
        lambda: get_event(base_url, api_key, event_id),
        lambda body: (
            delivery_by_mode(body, mode) is not None
            and delivery_by_mode(body, mode)["status"] == "delivered"
        ),
    )
    delivery = delivery_by_mode(event, mode)
    assert delivery is not None
    return delivery


def run(
    base_url: str,
    api_key: str,
    mock_url: str,
    *,
    other_org_key: str | None = None,
) -> None:
    source = create_source(base_url, api_key)
    destination = create_destination(
        base_url,
        api_key,
        name="Smoke payload destination",
        url=f"{mock_url}/success",
    )
    create_rule(
        base_url,
        api_key,
        destination_id=destination["id"],
        event_type_pattern="smoke8.*",
    )

    body = large_body()
    status, accepted = request(
        base_url,
        "POST",
        f"/v1/webhooks/{source['id']}",
        body=body,
        headers=generic_headers(body, source["signing_secret"]),
    )
    check("5 MiB webhook -> 202", status == 202)
    event_id = accepted["event_id"]

    status, meta = request(
        base_url, "GET", f"/v1/events/{event_id}/payload", api_key=api_key
    )
    check("payload metadata -> 200", status == 200)
    check("payload is object-backed", meta["storage_type"] == "object")
    check("payload size matches", meta["size_bytes"] == len(body))
    check("payload checksum is sha-256", len(meta["checksum"] or "") == 64)
    check(
        "payload object key uses the tenant layout",
        (meta["object_key"] or "").startswith("hocwacht/")
        and (meta["object_key"] or "").endswith(f"/{event_id}.json"),
    )
    check("payload preview is bounded", 0 < len(meta["preview"]) <= 512)
    check("inline payload is hidden", meta["payload"] is None)
    check("payload is downloadable", meta["downloadable"] is True)

    detail = get_event(base_url, api_key, event_id)
    check("event detail storage type", detail["payload_storage_type"] == "object")
    check("event detail size", detail["payload_size_bytes"] == len(body))
    check("event detail checksum", len(detail["payload_checksum"] or "") == 64)

    status, link = request(
        base_url, "GET", f"/v1/events/{event_id}/payload/download", api_key=api_key
    )
    check("download link -> 200", status == 200)
    check("download uses streaming mode", link["mode"] == "stream")
    check("download expires quickly", link["expires_in_seconds"] <= 60)

    status, downloaded = request_raw(link["url"], "GET")
    check("download content -> 200", status == 200)
    check("downloaded bytes match the original", downloaded == body)
    check(
        "downloaded checksum matches",
        hashlib.sha256(downloaded).hexdigest() == meta["checksum"],
    )

    live = wait_for_mode(base_url, api_key, event_id, "live")
    check("live delivery used the object", live["dead_lettered"] is False)

    status, replay = request(
        base_url,
        "POST",
        f"/v1/events/{event_id}/replay",
        api_key=api_key,
        body=json.dumps(
            {"destination_id": destination["id"], "mode": "replay"}
        ).encode(),
        headers={"Content-Type": "application/json"},
    )
    check("replay -> 201", status == 201)
    replay_id = replay["id"]
    replayed = poll(
        "replay delivery",
        lambda: request(
            base_url, "GET", f"/v1/deliveries/{replay_id}", api_key=api_key
        )[1],
        lambda delivery: delivery["status"] == "delivered",
    )
    check(
        "replay read the original object",
        replayed["status"] == "delivered" and replayed["last_error"] is None,
    )

    if other_org_key is not None:
        status, _ = request(
            base_url,
            "GET",
            f"/v1/events/{event_id}/payload",
            api_key=other_org_key,
        )
        check("other org cannot read payload metadata", status == 404)
        status, _ = request(
            base_url,
            "GET",
            f"/v1/events/{event_id}/payload/download",
            api_key=other_org_key,
        )
        check("other org cannot mint a download link", status == 404)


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
    print("Feature 8 smoke test passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
