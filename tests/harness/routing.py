"""Routing test helpers.

These helpers exercise the public API for sources, destinations, and rules so
ingestion tests can stay close to real client behaviour.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from typing import Any

from fastapi.testclient import TestClient

from tests.harness.tenancy import Tenant, auth_header

PUBLIC_URL = "https://93.184.216.34/hook"


def create_source(
    client: TestClient, tenant: Tenant, *, name: str = "Webhook source"
) -> dict[str, Any]:
    response = client.post(
        "/v1/sources", json={"name": name}, headers=auth_header(tenant)
    )
    assert response.status_code == 201, response.text
    return response.json()


def create_destination(
    client: TestClient,
    tenant: Tenant,
    *,
    name: str = "Destination",
    url: str = PUBLIC_URL,
    method: str = "POST",
    timeout_seconds: int = 10,
    retry_policy: str = "exponential",
    max_attempts: int = 5,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    response = client.post(
        "/v1/destinations",
        json={
            "name": name,
            "url": url,
            "method": method,
            "timeout_seconds": timeout_seconds,
            "retry_policy": retry_policy,
            "max_attempts": max_attempts,
            "headers": headers,
        },
        headers=auth_header(tenant),
    )
    assert response.status_code == 201, response.text
    return response.json()


def create_rule(
    client: TestClient,
    tenant: Tenant,
    destination_id: str,
    *,
    name: str = "Routing rule",
    source_id: str | None = None,
    event_type_pattern: str = "*",
    conditions: list[dict[str, Any]] | None = None,
    priority: int = 0,
    stop_on_match: bool = False,
    enabled: bool = True,
    expect: int = 201,
) -> dict[str, Any]:
    response = client.post(
        "/v1/routing-rules",
        json={
            "name": name,
            "source_id": source_id,
            "destination_id": destination_id,
            "event_type_pattern": event_type_pattern,
            "conditions": conditions or [],
            "priority": priority,
            "stop_on_match": stop_on_match,
            "enabled": enabled,
        },
        headers=auth_header(tenant),
    )
    assert response.status_code == expect, response.text
    return response.json()


def generic_headers(
    body: bytes,
    secret: str,
    *,
    timestamp: int | None = None,
    idempotency_key: str | None = None,
    content_type: str = "application/json",
) -> dict[str, str]:
    ts = int(time.time()) if timestamp is None else timestamp
    digest = hmac.new(
        secret.encode(), f"{ts}.".encode() + body, hashlib.sha256
    ).hexdigest()
    headers = {
        "Content-Type": content_type,
        "X-Hocwacht-Timestamp": str(ts),
        "X-Hocwacht-Signature": f"sha256={digest}",
    }
    if idempotency_key is not None:
        headers["Idempotency-Key"] = idempotency_key
    return headers


def event_body(
    *,
    event_id: str = "evt_route",
    event_type: str = "payment.succeeded",
    status: str = "paid",
    amount: int = 100,
    extra: dict[str, Any] | None = None,
) -> bytes:
    payload: dict[str, Any] = {
        "id": event_id,
        "type": event_type,
        "data": {"status": status, "amount": amount},
    }
    if extra:
        payload.update(extra)
    return json.dumps(payload).encode()


def send_webhook(
    client: TestClient,
    source: dict[str, Any],
    body: bytes,
    *,
    headers: dict[str, str] | None = None,
) -> Any:
    return client.post(
        f"/v1/webhooks/{source['id']}",
        content=body,
        headers=headers or generic_headers(body, source["signing_secret"]),
    )
