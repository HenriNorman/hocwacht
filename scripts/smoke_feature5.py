"""Feature 5 live smoke test for the Docker Compose stack.

Uses only the standard library.  It creates sources, destinations, and routing
rules through the public API, sends signed webhooks, and leaves deliveries and
outbox rows for the CI shell to count in PostgreSQL.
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
from typing import Any

PUBLIC_URL = "https://93.184.216.34/hook"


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


def create_source(base_url: str, api_key: str) -> dict[str, Any]:
    status, body = request(
        base_url,
        "POST",
        "/v1/sources",
        api_key=api_key,
        body=json.dumps({"name": "Smoke routing source"}).encode(),
        headers={"Content-Type": "application/json"},
    )
    check("create source -> 201", status == 201)
    return body


def create_destination(
    base_url: str, api_key: str, name: str, url: str = PUBLIC_URL
) -> dict[str, Any]:
    status, body = request(
        base_url,
        "POST",
        "/v1/destinations",
        api_key=api_key,
        body=json.dumps({"name": name, "url": url}).encode(),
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
    priority: int,
) -> dict[str, Any]:
    status, body = request(
        base_url,
        "POST",
        "/v1/routing-rules",
        api_key=api_key,
        body=json.dumps(
            {
                "name": name,
                "destination_id": destination_id,
                "event_type_pattern": "payment.*",
                "conditions": [{"field": "data.amount", "op": "gt", "value": 50}],
                "priority": priority,
            }
        ).encode(),
        headers={"Content-Type": "application/json"},
    )
    check(f"create rule {name} -> 201", status == 201)
    return body


def send_webhook(
    base_url: str,
    source: dict[str, Any],
    body: bytes,
) -> tuple[int, Any]:
    return request(
        base_url,
        "POST",
        f"/v1/webhooks/{source['id']}",
        body=body,
        headers=generic_headers(body, source["signing_secret"]),
    )


def run(base_url: str, api_key: str, destination_url: str = PUBLIC_URL) -> None:
    source = create_source(base_url, api_key)
    first = create_destination(base_url, api_key, "Smoke first", destination_url)
    second = create_destination(base_url, api_key, "Smoke second", destination_url)
    first_rule = create_rule(
        base_url,
        api_key,
        name="Smoke first rule",
        destination_id=first["id"],
        priority=1,
    )
    create_rule(
        base_url,
        api_key,
        name="Smoke second rule",
        destination_id=second["id"],
        priority=2,
    )

    body = json.dumps(
        {
            "id": "evt_smoke_route",
            "type": "payment.succeeded",
            "data": {"amount": 100, "status": "paid"},
        }
    ).encode()

    status, accepted = send_webhook(base_url, source, body)
    check("signed matching webhook -> 202", status == 202)
    check("matching event accepted", accepted["status"] == "accepted")

    status, duplicate = send_webhook(base_url, source, body)
    check("duplicate webhook -> 200", status == 200)
    check(
        "duplicate keeps event id",
        duplicate["event_id"] == accepted["event_id"],
    )

    other = json.dumps(
        {"id": "evt_smoke_other", "type": "invoice.paid", "data": {"amount": 100}}
    ).encode()
    status, _ = send_webhook(base_url, source, other)
    check("non-matching webhook -> 202", status == 202)

    missing = request(
        base_url,
        "PATCH",
        f"/v1/routing-rules/{first_rule['id']}",
        api_key=api_key,
        body=json.dumps({"priority": 3}).encode(),
        headers={"Content-Type": "application/json"},
    )
    check("patch without If-Match -> 428", missing[0] == 428)

    stale = request(
        base_url,
        "PATCH",
        f"/v1/routing-rules/{first_rule['id']}",
        api_key=api_key,
        body=json.dumps({"priority": 3}).encode(),
        headers={"Content-Type": "application/json", "If-Match": '"99"'},
    )
    check("stale If-Match -> 412", stale[0] == 412)

    updated = request(
        base_url,
        "PATCH",
        f"/v1/routing-rules/{first_rule['id']}",
        api_key=api_key,
        body=json.dumps({"priority": 3, "stop_on_match": False}).encode(),
        headers={"Content-Type": "application/json", "If-Match": '"1"'},
    )
    check("patch with If-Match -> 200", updated[0] == 200)
    check("rule version bumped", updated[1]["version"] == 2)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("api_key", help="Bootstrap API key with owner access")
    parser.add_argument(
        "--base-url",
        default="http://127.0.0.1:8000",
        help="API base URL (default: http://127.0.0.1:8000)",
    )
    parser.add_argument(
        "--destination-url",
        default=PUBLIC_URL,
        help=f"Destination URL (default: {PUBLIC_URL})",
    )
    args = parser.parse_args()

    try:
        run(
            args.base_url.rstrip("/"),
            args.api_key,
            args.destination_url,
        )
    except SmokeFailure as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1
    print("Feature 5 smoke test passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
