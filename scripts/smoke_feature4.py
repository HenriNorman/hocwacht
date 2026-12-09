"""Feature 4 live smoke test for the Docker Compose stack.

Creates a source through the admin API, then sends signed webhooks to the
ingestion endpoint.  It uses only the standard library and a deterministic
body so it is safe for CI.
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
) -> tuple[int, dict[str, str], Any]:
    request_ = urllib.request.Request(base_url + path, data=body, method=method)
    if api_key is not None:
        request_.add_header("Authorization", f"Bearer {api_key}")
    for name, value in (headers or {}).items():
        request_.add_header(name, value)

    try:
        with urllib.request.urlopen(request_) as response:
            raw = response.read()
            return (
                response.status,
                {key.lower(): value for key, value in response.headers.items()},
                json.loads(raw) if raw else None,
            )
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        return (
            exc.code,
            {key.lower(): value for key, value in exc.headers.items()},
            json.loads(raw) if raw else None,
        )


def generic_headers(
    body: bytes, secret: str, *, content_type: str = "application/json"
) -> dict[str, str]:
    timestamp = int(time.time())
    digest = hmac.new(
        secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256
    ).hexdigest()
    return {
        "Content-Type": content_type,
        "X-Hocwacht-Timestamp": str(timestamp),
        "X-Hocwacht-Signature": f"sha256={digest}",
    }


def check(label: str, condition: bool) -> None:
    if not condition:
        raise SmokeFailure(label)
    print(f"ok: {label}")


def run(base_url: str, api_key: str) -> None:
    status, _, source = request(
        base_url,
        "POST",
        "/v1/sources",
        api_key=api_key,
        body=json.dumps({"name": "Smoke webhook"}).encode(),
        headers={"Content-Type": "application/json"},
    )
    check("create source -> 201", status == 201)
    source_id = source["id"]
    secret = source["signing_secret"]

    body = json.dumps({"id": "evt_smoke_1", "type": "smoke.test", "value": 42}).encode()
    headers = generic_headers(body, secret)

    status, _, accepted = request(
        base_url, "POST", f"/v1/webhooks/{source_id}", body=body, headers=headers
    )
    check("signed webhook -> 202", status == 202)
    check("new event is accepted", accepted["status"] == "accepted")
    event_id = accepted["event_id"]

    status, _, duplicate = request(
        base_url, "POST", f"/v1/webhooks/{source_id}", body=body, headers=headers
    )
    check("duplicate -> 200", status == 200)
    check("duplicate keeps the event id", duplicate["event_id"] == event_id)
    check("duplicate status is duplicate", duplicate["status"] == "duplicate")

    status, _, invalid = request(
        base_url,
        "POST",
        f"/v1/webhooks/{source_id}",
        body=body,
        headers=generic_headers(body, "wrong-secret"),
    )
    check("invalid signature -> 401", status == 401)
    check("invalid signature code", invalid["code"] == "unauthenticated")

    malformed = b'{"broken":'
    status, _, malformed_body = request(
        base_url,
        "POST",
        f"/v1/webhooks/{source_id}",
        body=malformed,
        headers=generic_headers(malformed, secret),
    )
    check("malformed JSON -> 400", status == 400)
    check("malformed JSON code", malformed_body["code"] == "invalid_payload")

    status, _, wrong_type = request(
        base_url,
        "POST",
        f"/v1/webhooks/{source_id}",
        body=body,
        headers=generic_headers(body, secret, content_type="text/plain"),
    )
    check("non-JSON content type -> 415", status == 415)
    check("content type code", wrong_type["code"] == "unsupported_media_type")

    status, _, tiny_source = request(
        base_url,
        "POST",
        "/v1/sources",
        api_key=api_key,
        body=json.dumps(
            {"name": "Smoke webhook tiny", "max_payload_bytes": 64}
        ).encode(),
        headers={"Content-Type": "application/json"},
    )
    check("create limited source -> 201", status == 201)
    big_body = json.dumps({"id": "evt_big", "padding": "x" * 200}).encode()
    status, _, oversized = request(
        base_url,
        "POST",
        f"/v1/webhooks/{tiny_source['id']}",
        body=big_body,
        headers=generic_headers(big_body, tiny_source["signing_secret"]),
    )
    check("oversized body -> 413", status == 413)
    check("oversized code", oversized["code"] == "payload_too_large")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("api_key", help="Bootstrap API key with owner access")
    parser.add_argument(
        "--base-url",
        default="http://127.0.0.1:8000",
        help="API base URL (default: http://127.0.0.1:8000)",
    )
    args = parser.parse_args()

    try:
        run(args.base_url.rstrip("/"), args.api_key)
    except SmokeFailure as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1
    print("Feature 4 smoke test passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
