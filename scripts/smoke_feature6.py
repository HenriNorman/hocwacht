"""Feature 6 live smoke test for the Docker Compose stack.

Uses only the standard library.  It relies on the ``mock-destination`` Compose
service (``docker compose --profile smoke up -d``) to produce deterministic
responses:

* ``/retry-then-success`` returns ``500``, ``500``, then ``200``;
* ``/permanent`` returns ``400``;
* ``/always-503`` always returns ``503``.

The script drives deliveries through the public API, then reads delivery IDs
from PostgreSQL through ``docker compose exec`` because there is no
organization-wide delivery listing endpoint yet.
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import subprocess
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


def sql_scalar(query: str) -> str:
    user = os.environ.get("HOCWACHT_POSTGRES_USER", "postgres")
    database = os.environ.get("HOCWACHT_POSTGRES_DB", "hocwacht")
    result = subprocess.run(
        [
            "docker",
            "compose",
            "exec",
            "-T",
            "postgres",
            "psql",
            "-U",
            user,
            "-d",
            database,
            "-tAc",
            query,
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def create_source(base_url: str, api_key: str) -> dict[str, Any]:
    status, body = request(
        base_url,
        "POST",
        "/v1/sources",
        api_key=api_key,
        body=json.dumps({"name": "Smoke delivery source"}).encode(),
        headers={"Content-Type": "application/json"},
    )
    check("create source -> 201", status == 201)
    return body


def create_destination(
    base_url: str,
    api_key: str,
    *,
    name: str,
    url: str,
    max_attempts: int,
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
                "max_attempts": max_attempts,
            }
        ).encode(),
        headers={"Content-Type": "application/json"},
    )
    check(f"create destination {name} -> 201", status == 201)
    return body


def create_rule(
    base_url: str,
    api_key: str,
    *,
    name: str,
    destination_id: str,
    event_type_pattern: str,
    priority: int,
) -> None:
    status, _ = request(
        base_url,
        "POST",
        "/v1/routing-rules",
        api_key=api_key,
        body=json.dumps(
            {
                "name": name,
                "destination_id": destination_id,
                "event_type_pattern": event_type_pattern,
                "priority": priority,
            }
        ).encode(),
        headers={"Content-Type": "application/json"},
    )
    check(f"create rule {name} -> 201", status == 201)


def send_event(
    base_url: str,
    source: dict[str, Any],
    event_type: str,
) -> dict[str, Any]:
    body = json.dumps(
        {
            "id": f"evt_{uuid.uuid4().hex}",
            "type": event_type,
            "data": {"amount": 42, "status": "smoke"},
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


def delivery_id_for_event(event_id: str) -> str:
    event_uuid = uuid.UUID(event_id)
    value = sql_scalar(
        "SELECT id FROM deliveries "
        f"WHERE event_id = '{event_uuid}' "
        "ORDER BY created_at ASC LIMIT 1"
    )
    check(f"delivery row exists for event {event_uuid}", bool(value))
    return str(uuid.UUID(value))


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


def get_dead_letter(
    base_url: str, api_key: str, delivery_id: str
) -> dict[str, Any] | None:
    status, body = request(base_url, "GET", "/v1/dead-letter", api_key=api_key)
    check("list dead-letter entries -> 200", status == 200)
    for item in body["items"]:
        if item["delivery_id"] == delivery_id:
            return item
    return None


def run(base_url: str, api_key: str, mock_url: str) -> None:
    source = create_source(base_url, api_key)
    retry_destination = create_destination(
        base_url,
        api_key,
        name="Smoke retry destination",
        url=f"{mock_url}/retry-then-success",
        max_attempts=3,
    )
    permanent_destination = create_destination(
        base_url,
        api_key,
        name="Smoke permanent destination",
        url=f"{mock_url}/permanent",
        max_attempts=5,
    )
    dead_destination = create_destination(
        base_url,
        api_key,
        name="Smoke dead-letter destination",
        url=f"{mock_url}/always-503",
        max_attempts=2,
    )
    create_rule(
        base_url,
        api_key,
        name="Smoke retry rule",
        destination_id=retry_destination["id"],
        event_type_pattern="retry.*",
        priority=1,
    )
    create_rule(
        base_url,
        api_key,
        name="Smoke permanent rule",
        destination_id=permanent_destination["id"],
        event_type_pattern="permanent.*",
        priority=2,
    )
    create_rule(
        base_url,
        api_key,
        name="Smoke dead-letter rule",
        destination_id=dead_destination["id"],
        event_type_pattern="dead.*",
        priority=3,
    )

    # 500 -> 500 -> 200 succeeds on the third attempt.
    retry_event = send_event(base_url, source, "retry.succeeded")
    retry_id = delivery_id_for_event(retry_event["event_id"])
    delivered = poll(
        "retry delivery",
        lambda: get_delivery(base_url, api_key, retry_id),
        lambda delivery: delivery["status"] == "delivered",
    )
    check("retry delivery delivered", delivered["status"] == "delivered")
    check("retry delivery used 3 attempts", delivered["attempts"] == 3)
    check("delivered_at is set", delivered["delivered_at"] is not None)
    check("next_attempt_at is cleared", delivered["next_attempt_at"] is None)

    retry_attempts = get_attempts(base_url, api_key, retry_id)
    check(
        "retry attempt numbers are ordered and gapless",
        [item["attempt_number"] for item in retry_attempts] == [1, 2, 3],
    )
    check(
        "retry response statuses are 500,500,200",
        [item["response_status_code"] for item in retry_attempts] == [500, 500, 200],
    )
    check(
        "retry outcomes are retryable,retryable,success",
        [item["outcome"] for item in retry_attempts]
        == ["retryable", "retryable", "success"],
    )

    # A permanent 400 fails once and never dead-letters.
    permanent_event = send_event(base_url, source, "permanent.failed")
    permanent_id = delivery_id_for_event(permanent_event["event_id"])
    failed = poll(
        "permanent delivery",
        lambda: get_delivery(base_url, api_key, permanent_id),
        lambda delivery: delivery["status"] == "failed",
    )
    check("permanent failure status is failed", failed["status"] == "failed")
    check("permanent failure used one attempt", failed["attempts"] == 1)
    check("permanent failure has no retry time", failed["next_attempt_at"] is None)
    check(
        "permanent failure has no dead-letter entry",
        get_dead_letter(base_url, api_key, permanent_id) is None,
    )
    permanent_attempts = get_attempts(base_url, api_key, permanent_id)
    check(
        "permanent attempt is classified permanent",
        [item["outcome"] for item in permanent_attempts] == ["permanent"],
    )

    # Exhausted retries land in dead-letter.
    dead_event = send_event(base_url, source, "dead.failed")
    dead_id = delivery_id_for_event(dead_event["event_id"])
    dead_lettered = poll(
        "dead-letter delivery",
        lambda: get_delivery(base_url, api_key, dead_id),
        lambda delivery: delivery["status"] == "dead_lettered",
    )
    check(
        "exhausted delivery is dead_lettered",
        dead_lettered["status"] == "dead_lettered",
    )
    check("exhausted delivery used max attempts", dead_lettered["attempts"] == 2)
    check(
        "dead-lettered attempt numbers are ordered and gapless",
        [item["attempt_number"] for item in get_attempts(base_url, api_key, dead_id)]
        == [1, 2],
    )

    entry = poll(
        "dead-letter entry",
        lambda: get_dead_letter(base_url, api_key, dead_id),
        lambda value: value is not None,
    )
    check("dead-letter reason is max_attempts", entry["reason"] == "max_attempts")
    check("dead-letter records two attempts", entry["attempts"] == 2)

    retried = request(
        base_url,
        "POST",
        f"/v1/dead-letter/{entry['id']}/retry",
        api_key=api_key,
    )
    check("retry dead-letter -> 200", retried[0] == 200)
    check("retry requeues the delivery", retried[1]["status"] == "queued")
    check("retry resets the attempt budget", retried[1]["attempts"] == 0)
    check(
        "consumed dead-letter entry -> 404",
        request(base_url, "GET", f"/v1/dead-letter/{entry['id']}", api_key=api_key)[0]
        == 404,
    )

    again = poll(
        "retried delivery dead-lettered again",
        lambda: get_delivery(base_url, api_key, dead_id),
        lambda delivery: (
            delivery["status"] == "dead_lettered" and delivery["attempts"] == 2
        ),
    )
    check("manual retry restarts the budget", again["attempts"] == 2)
    check(
        "attempt numbers continue after manual retry",
        [item["attempt_number"] for item in get_attempts(base_url, api_key, dead_id)]
        == [1, 2, 3, 4],
    )

    second_entry = poll(
        "second dead-letter entry",
        lambda: get_dead_letter(base_url, api_key, dead_id),
        lambda value: value is not None,
    )
    dismissed = request(
        base_url,
        "DELETE",
        f"/v1/dead-letter/{second_entry['id']}",
        api_key=api_key,
    )
    check("dismiss dead-letter -> 204", dismissed[0] == 204)
    check(
        "dismissed dead-letter entry -> 404",
        request(
            base_url,
            "GET",
            f"/v1/dead-letter/{second_entry['id']}",
            api_key=api_key,
        )[0]
        == 404,
    )
    check(
        "dismissing leaves the delivery dead_lettered",
        get_delivery(base_url, api_key, dead_id)["status"] == "dead_lettered",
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
    except (SmokeFailure, subprocess.CalledProcessError) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1
    except urllib.error.URLError as exc:
        print(f"FAIL: cannot reach the API: {exc}", file=sys.stderr)
        return 1
    print("Feature 6 smoke test passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
