"""Feature 3 live smoke test for the Docker Compose stack.

Exercises source and destination endpoints against a running API.  It uses
literal public IP addresses so the SSRF checks never depend on DNS or external
network access, which keeps the CI job deterministic.

Usage:
    python scripts/smoke_feature3.py <api-key> [--base-url URL]
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from typing import Any

PUBLIC_DESTINATION = "https://93.184.216.34/hook"


class SmokeFailure(RuntimeError):
    """Raised when a smoke-test assertion fails."""


def request(
    base_url: str,
    api_key: str,
    method: str,
    path: str,
    *,
    body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], Any]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    request_ = urllib.request.Request(base_url + path, data=data, method=method)
    request_.add_header("Authorization", f"Bearer {api_key}")
    if data is not None:
        request_.add_header("Content-Type", "application/json")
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


def check(label: str, condition: bool) -> None:
    if not condition:
        raise SmokeFailure(label)
    print(f"ok: {label}")


def run(base_url: str, api_key: str) -> None:
    def call(
        method: str,
        path: str,
        *,
        body: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, str], Any]:
        return request(base_url, api_key, method, path, body=body, headers=headers)

    status, headers, source = call("POST", "/v1/sources", body={"name": "Smoke Events"})
    check("create source -> 201", status == 201)
    check("source returns a secret once", bool(source.get("signing_secret")))
    check(
        "source version and ETag are 1",
        source["version"] == 1 and headers.get("etag") == '"1"',
    )
    check(
        "source response has no ciphertext",
        "signing_secret_encrypted" not in json.dumps(source),
    )
    source_id = source["id"]
    first_secret = source["signing_secret"]

    status, _, fetched = call("GET", f"/v1/sources/{source_id}")
    check("get source -> 200", status == 200)
    check("get source hides the secret", "signing_secret" not in fetched)

    status, headers, rotated = call("POST", f"/v1/sources/{source_id}/rotate-secret")
    check(
        "rotate secret -> version 2",
        status == 200 and rotated["version"] == 2 and headers.get("etag") == '"2"',
    )
    check(
        "rotation issues a new secret",
        rotated["signing_secret"] != first_secret,
    )

    status, _, body = call(
        "PATCH", f"/v1/sources/{source_id}", body={"name": "Renamed"}
    )
    check("PATCH without If-Match -> 428", status == 428)

    status, _, body = call(
        "PATCH",
        f"/v1/sources/{source_id}",
        body={"name": "Renamed"},
        headers={"If-Match": '"99"'},
    )
    check("PATCH with stale ETag -> 412", status == 412)

    status, headers, patched = call(
        "PATCH",
        f"/v1/sources/{source_id}",
        body={"name": "Renamed"},
        headers={"If-Match": '"2"'},
    )
    check(
        "PATCH with current ETag -> version 3",
        status == 200 and patched["version"] == 3 and headers.get("etag") == '"3"',
    )

    for unsafe in (
        "http://127.0.0.1/hook",
        "http://localhost/hook",
        "http://169.254.169.254/latest/meta-data",
    ):
        status, _, body = call(
            "POST", "/v1/destinations", body={"name": "Unsafe", "url": unsafe}
        )
        check(
            f"reject {unsafe} -> 422",
            status == 422
            and body is not None
            and body.get("code") == "unsafe_destination_url",
        )

    secret_header = "Bearer destination-super-secret"
    status, headers, destination = call(
        "POST",
        "/v1/destinations",
        body={
            "name": "Smoke destination",
            "url": PUBLIC_DESTINATION,
            "method": "POST",
            "retry_policy": "exponential",
            "max_attempts": 5,
            "headers": {"Authorization": secret_header},
        },
    )
    check("create destination -> 201", status == 201)
    check(
        "destination version and ETag are 1",
        destination["version"] == 1 and headers.get("etag") == '"1"',
    )
    check(
        "destination exposes only header names",
        destination["header_names"] == ["Authorization"],
    )
    check(
        "destination hides header values",
        secret_header not in json.dumps(destination),
    )
    destination_id = destination["id"]

    status, headers, updated = call(
        "PATCH",
        f"/v1/destinations/{destination_id}",
        body={"timeout_seconds": 20},
        headers={"If-Match": '"1"'},
    )
    check(
        "destination PATCH -> version 2",
        status == 200
        and updated["version"] == 2
        and updated["timeout_seconds"] == 20
        and headers.get("etag") == '"2"',
    )
    check(
        "destination headers survive an unrelated PATCH",
        updated["header_names"] == ["Authorization"],
    )

    status, _, _ = call("DELETE", f"/v1/sources/{source_id}")
    check("delete source -> 204", status == 204)
    status, _, _ = call("GET", f"/v1/sources/{source_id}")
    check("deleted source -> 404", status == 404)

    status, _, _ = call("DELETE", f"/v1/destinations/{destination_id}")
    check("delete destination -> 204", status == 204)
    status, _, _ = call("GET", f"/v1/destinations/{destination_id}")
    check("deleted destination -> 404", status == 404)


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
    print("Feature 3 smoke test passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
