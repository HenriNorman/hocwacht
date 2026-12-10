"""Feature 7 live smoke test for the Docker Compose stack.

Exercises event pagination and filters, event detail, replay lineage and
idempotency, and test-mode isolation against the public API.  The mock
destination's ``/success`` route always returns ``200`` so the worker can
deliver live, replay, and test deliveries deterministically.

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
    request_ = urllib.request.Request(base_url + path, data=body, method=method)
    if api_key is not None:
        request_.add_header("Authorization", f"Bearer {api_key}")
    for name, value in (headers or {}).items():
        request_.add_header(name, value)

    try:
        with urllib.request.urlopen(request_) as response:
            raw = response.read()
            return response.status, json.loads(raw) if raw else None
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        return exc.code, json.loads(raw) if raw else None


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
        body=json.dumps({"name": "Smoke replay source"}).encode(),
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
                "timeout_seconds": 5,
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
                "name": "Smoke replay rule",
                "destination_id": destination_id,
                "event_type_pattern": event_type_pattern,
                "priority": 1,
            }
        ).encode(),
        headers={"Content-Type": "application/json"},
    )
    check("create replay rule -> 201", status == 201)


def send_event(
    base_url: str, source: dict[str, Any], event_type: str, *, amount: int
) -> dict[str, Any]:
    body = json.dumps(
        {
            "id": f"evt_{uuid.uuid4().hex}",
            "type": event_type,
            "data": {"amount": amount, "status": "smoke"},
        }
    ).encode()
    status, accepted = request(
        base_url,
        "POST",
        f"/v1/webhooks/{source['id']}",
        body=body,
        headers=generic_headers(body, source["signing_secret"]),
    )
    check(f"{event_type} webhook -> 202", status == 202)
    return accepted


def list_events(base_url: str, api_key: str, params: str = "") -> dict[str, Any]:
    status, body = request(base_url, "GET", f"/v1/events{params}", api_key=api_key)
    check(f"list events{params or ''} -> 200", status == 200)
    return body


def get_event(base_url: str, api_key: str, event_id: str) -> dict[str, Any]:
    status, body = request(base_url, "GET", f"/v1/events/{event_id}", api_key=api_key)
    check(f"get event {event_id} -> 200", status == 200)
    return body


def get_delivery(base_url: str, api_key: str, delivery_id: str) -> dict[str, Any]:
    status, body = request(
        base_url, "GET", f"/v1/deliveries/{delivery_id}", api_key=api_key
    )
    check(f"get delivery {delivery_id} -> 200", status == 200)
    return body


def get_attempts(base_url: str, api_key: str, delivery_id: str) -> list[dict[str, Any]]:
    status, body = request(
        base_url,
        "GET",
        f"/v1/deliveries/{delivery_id}/attempts",
        api_key=api_key,
    )
    check(f"get attempts for {delivery_id} -> 200", status == 200)
    return body["items"]


def delivery_by_mode(event: dict[str, Any], mode: str) -> dict[str, Any] | None:
    for delivery in event["deliveries"]:
        if delivery["delivery_mode"] == mode:
            return delivery
    return None


def wait_for_mode(
    base_url: str, api_key: str, event_id: str, mode: str
) -> tuple[dict[str, Any], dict[str, Any]]:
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
    return event, delivery


def run(base_url: str, api_key: str, mock_url: str) -> None:
    source = create_source(base_url, api_key)
    destination = create_destination(
        base_url,
        api_key,
        name="Smoke replay destination",
        url=f"{mock_url}/success",
    )
    create_rule(
        base_url,
        api_key,
        destination_id=destination["id"],
        event_type_pattern="smoke7.*",
    )

    events = [
        send_event(base_url, source, f"smoke7.event{index}", amount=index)
        for index in range(1, 4)
    ]
    event_ids = [event["event_id"] for event in events]

    # Wait for every live delivery, which also exercises the event detail
    # delivery summaries.
    for event_id in event_ids:
        event, delivery = wait_for_mode(base_url, api_key, event_id, "live")
        check("live delivery has one stored attempt", delivery["attempt_count"] >= 1)
        check("live delivery is not dead-lettered", delivery["dead_lettered"] is False)
        check("event payload is present", event["payload"]["data"]["status"] == "smoke")
        check("event payload preview is present", bool(event["payload_preview"]))

    # Keyset pagination: two pages of two, then the remaining page.
    source_filter = f"source_id={source['id']}"
    first = list_events(base_url, api_key, f"?limit=2&{source_filter}")
    check("first page has two events", len(first["items"]) == 2)
    check("first page signals more", first["has_more"] is True)
    check("first page includes a cursor", bool(first["next_cursor"]))
    check("list does not include the full payload", "payload" not in first["items"][0])

    seen = [item["id"] for item in first["items"]]
    cursor = first["next_cursor"]
    while cursor is not None:
        page = list_events(
            base_url, api_key, f"?limit=2&{source_filter}&cursor={cursor}"
        )
        seen.extend(item["id"] for item in page["items"])
        cursor = page["next_cursor"]

    check(
        "pagination returns every event exactly once", sorted(seen) == sorted(event_ids)
    )

    # Filters.
    by_source = list_events(base_url, api_key, f"?{source_filter}")
    check("source filter returns all three events", len(by_source["items"]) == 3)

    by_type = list_events(
        base_url, api_key, f"?event_type=smoke7.event1&{source_filter}"
    )
    check("event_type filter returns one event", len(by_type["items"]) == 1)
    check("event_type filter matches", by_type["items"][0]["id"] == event_ids[0])

    by_status = list_events(base_url, api_key, f"?status=received&{source_filter}")
    check("status filter returns all three events", len(by_status["items"]) == 3)

    by_delivery = list_events(
        base_url, api_key, f"?delivery_status=delivered&{source_filter}"
    )
    check(
        "delivery_status filter returns all three events",
        len(by_delivery["items"]) == 3,
    )

    invalid = request(
        base_url, "GET", "/v1/events?cursor=not-a-cursor", api_key=api_key
    )
    check("invalid cursor -> 400", invalid[0] == 400)
    check("invalid cursor code", invalid[1]["code"] == "invalid_cursor")

    target_event_id = event_ids[0]
    before = get_event(base_url, api_key, target_event_id)
    before_payload = before["payload"]
    live_delivery = delivery_by_mode(before, "live")
    assert live_delivery is not None
    live_delivery_id = live_delivery["id"]

    status, history = request(
        base_url,
        "GET",
        f"/v1/events/{target_event_id}/deliveries",
        api_key=api_key,
    )
    check("list event deliveries -> 200", status == 200)
    check("event history has one live delivery", history["total"] == 1)

    idempotency_headers = {
        "Content-Type": "application/json",
        "Idempotency-Key": f"smoke7-{uuid.uuid4().hex}",
    }
    replay_body = json.dumps(
        {"destination_id": destination["id"], "mode": "replay"}
    ).encode()
    status, replay = request(
        base_url,
        "POST",
        f"/v1/events/{target_event_id}/replay",
        api_key=api_key,
        body=replay_body,
        headers=idempotency_headers,
    )
    check("replay -> 201", status == 201)
    check("replay mode", replay["delivery_mode"] == "replay")
    check("replay lineage", replay["replay_of_delivery_id"] == live_delivery_id)
    replay_id = replay["id"]

    status, duplicate = request(
        base_url,
        "POST",
        f"/v1/events/{target_event_id}/replay",
        api_key=api_key,
        body=replay_body,
        headers=idempotency_headers,
    )
    check("duplicate replay -> 200", status == 200)
    check("duplicate replay returns the same delivery", duplicate["id"] == replay_id)

    replayed = poll(
        "replay delivery",
        lambda: get_delivery(base_url, api_key, replay_id),
        lambda delivery: delivery["status"] == "delivered",
    )
    check("replay delivery delivered", replayed["status"] == "delivered")
    check(
        "replay keeps its lineage",
        replayed["replay_of_delivery_id"] == live_delivery_id,
    )

    after_replay = get_event(base_url, api_key, target_event_id)
    check(
        "original event payload is unchanged", after_replay["payload"] == before_payload
    )
    check(
        "replay adds a delivery without removing the live one",
        sum(
            1
            for delivery in after_replay["deliveries"]
            if delivery["delivery_mode"] == "live"
        )
        == 1,
    )
    check(
        "replay delivery is visible in event history",
        any(delivery["id"] == replay_id for delivery in after_replay["deliveries"]),
    )

    status, test_delivery = request(
        base_url,
        "POST",
        f"/v1/events/{target_event_id}/test",
        api_key=api_key,
        body=json.dumps({"destination_id": destination["id"], "mode": "test"}).encode(),
        headers={"Content-Type": "application/json"},
    )
    check("test delivery -> 201", status == 201)
    check("test mode", test_delivery["delivery_mode"] == "test")
    check(
        "test delivery has no replay lineage",
        test_delivery["replay_of_delivery_id"] is None,
    )

    test_id = test_delivery["id"]
    tested = poll(
        "test delivery",
        lambda: get_delivery(base_url, api_key, test_id),
        lambda delivery: delivery["status"] == "delivered",
    )
    check("test delivery delivered without network", tested["attempts"] == 1)
    test_attempts = get_attempts(base_url, api_key, test_id)
    check(
        "test attempt is marked test",
        [item["outcome"] for item in test_attempts] == ["test"],
    )
    check(
        "test attempt has no response status",
        test_attempts[0]["response_status_code"] is None,
    )

    after_test = get_event(base_url, api_key, target_event_id)
    check(
        "test mode does not create a live delivery",
        sum(
            1
            for delivery in after_test["deliveries"]
            if delivery["delivery_mode"] == "live"
        )
        == 1,
    )
    check(
        "test delivery is visible in event history",
        any(delivery["id"] == test_id for delivery in after_test["deliveries"]),
    )
    check(
        "original live delivery is still delivered",
        get_delivery(base_url, api_key, live_delivery_id)["status"] == "delivered",
    )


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
    args = parser.parse_args()

    try:
        run(args.base_url.rstrip("/"), args.api_key, args.mock_url.rstrip("/"))
    except (SmokeFailure, urllib.error.URLError) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1
    print("Feature 7 smoke test passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
