"""Reproducible ingestion/delivery load test.

This is a thin, dependency-light harness around the public API.  It measures
what the Feature 10 brief asks for:

* ingestion latency p50/p95/p99
* end-to-end delivery latency (event created -> delivery delivered)
* worker throughput (deliveries per second)
* queue depth (outbox + in-flight deliveries, sampled during the run)
* observed Postgres connection usage

Example against the Docker development stack::

    python scripts/load_test.py \
        --api-key "$HOCWACHT_API_KEY" \
        --duration 30 --concurrency 20 \
        --destination-url http://mock-destination:8080/success

The destination and routing rule are created once for a dedicated source, so
re-running the script does not accumulate unused configuration.  The API key
must belong to an owner or admin who can create sources, destinations, and
rules.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import hmac
import json
import math
import os
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import httpx
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

DEFAULT_DATABASE_URL = os.environ.get(
    "HOCWACHT_LOAD_DATABASE_URL",
    "postgresql+psycopg://postgres:postgres@localhost:5432/hocwacht",
)


@dataclass
class Sample:
    in_flight: int = 0
    outbox_pending: int = 0
    deliveries_open: int = 0
    db_connections: int = 0


@dataclass
class Stats:
    latencies_ms: list[float] = field(default_factory=list)
    statuses: dict[int, int] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    samples: list[Sample] = field(default_factory=list)

    def record(self, status: int, latency_ms: float) -> None:
        self.latencies_ms.append(latency_ms)
        self.statuses[status] = self.statuses.get(status, 0) + 1


def _percentile(values: list[float], percentile: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = max(0, math.ceil(percentile / 100 * len(ordered)) - 1)
    return ordered[index]


def _sign(body: bytes, secret: str) -> dict[str, str]:
    timestamp = int(time.time())
    digest = hmac.new(
        secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256
    ).hexdigest()
    return {
        "Content-Type": "application/json",
        "X-Hocwacht-Timestamp": str(timestamp),
        "X-Hocwacht-Signature": f"sha256={digest}",
    }


def _request(
    client: httpx.Client, method: str, path: str, api_key: str, **kwargs: Any
) -> Any:
    response = client.request(
        method,
        path,
        headers={"Authorization": f"Bearer {api_key}"},
        **kwargs,
    )
    if response.status_code >= 400:
        raise SystemExit(
            f"{method} {path} failed: {response.status_code} {response.text}"
        )
    return response.json() if response.content else None


def _ensure_source(
    client: httpx.Client,
    api_key: str,
    source_id: str | None,
    signing_secret: str | None,
) -> tuple[str, str, str]:
    """Return ``(source_id, signing_secret, organization_id)``."""
    if source_id:
        if not signing_secret:
            raise SystemExit(
                "--signing-secret is required with --source-id "
                "(or set HOCWACHT_LOAD_SIGNING_SECRET)"
            )
        principal = _request(client, "GET", "/v1/principal", api_key)
        return source_id, signing_secret, principal["org"]["id"]

    source = _request(
        client,
        "POST",
        "/v1/sources",
        api_key,
        json={"name": f"load-test-{uuid4().hex[:8]}"},
    )
    principal = _request(client, "GET", "/v1/principal", api_key)
    return source["id"], source["signing_secret"], principal["org"]["id"]


def _ensure_destination(
    client: httpx.Client, api_key: str, destination_id: str | None, url: str
) -> str:
    if destination_id:
        return destination_id
    destination = _request(
        client,
        "POST",
        "/v1/destinations",
        api_key,
        json={
            "name": f"load-test-{uuid4().hex[:8]}",
            "url": url,
            "method": "POST",
            "timeout_seconds": 5,
            "retry_policy": "fixed",
            "max_attempts": 3,
        },
    )
    return destination["id"]


def _ensure_rule(
    client: httpx.Client, api_key: str, source_id: str, destination_id: str
) -> None:
    _request(
        client,
        "POST",
        "/v1/routing-rules",
        api_key,
        json={
            "name": f"load-test-{uuid4().hex[:8]}",
            "source_id": source_id,
            "destination_id": destination_id,
            "event_type_pattern": "load.test",
            "conditions": [],
            "priority": 0,
            "enabled": True,
        },
    )


def _sample(engine: Engine, org_id: str, source_id: str, start: datetime) -> Sample:
    with engine.connect() as connection:
        outbox = connection.execute(
            text(
                "SELECT count(*) FROM outbox_events "
                "WHERE org_id = :org AND status = 'pending'"
            ),
            {"org": org_id},
        ).scalar_one()
        open_deliveries = connection.execute(
            text(
                "SELECT count(*) FROM deliveries "
                "WHERE org_id = :org AND status IN "
                "('pending', 'queued', 'delivering')"
            ),
            {"org": org_id},
        ).scalar_one()
        db_connections = connection.execute(
            text(
                "SELECT count(*) FROM pg_stat_activity "
                "WHERE datname = current_database() "
                "AND application_name <> 'hocwacht-load-test'"
            )
        ).scalar_one()
        in_flight = connection.execute(
            text(
                "SELECT count(*) FROM events "
                "WHERE org_id = :org AND source_id = :source "
                "AND created_at >= :start"
            ),
            {"org": org_id, "source": source_id, "start": start},
        ).scalar_one()
    return Sample(
        in_flight=int(in_flight),
        outbox_pending=int(outbox),
        deliveries_open=int(open_deliveries),
        db_connections=int(db_connections),
    )


async def _sampler(
    engine: Engine,
    org_id: str,
    source_id: str,
    start: datetime,
    stats: Stats,
    stop: asyncio.Event,
) -> None:
    while not stop.is_set():
        try:
            stats.samples.append(
                await asyncio.to_thread(_sample, engine, org_id, source_id, start)
            )
        except Exception as exc:  # noqa: BLE001 - sampling must not abort load
            stats.errors.append(f"sample: {type(exc).__name__}: {exc}")
        try:
            await asyncio.wait_for(stop.wait(), timeout=1.0)
        except TimeoutError:
            pass


async def _worker(
    client: httpx.AsyncClient,
    url: str,
    secret: str,
    deadline: float,
    interval: float,
    stats: Stats,
) -> None:
    sequence = 0
    while time.monotonic() < deadline:
        sequence += 1
        event_id = f"evt_load_{uuid4().hex}"
        body = json.dumps(
            {
                "id": event_id,
                "type": "load.test",
                "data": {"sequence": sequence, "value": 42},
            }
        ).encode()
        started = time.perf_counter()
        try:
            response = await client.post(url, content=body, headers=_sign(body, secret))
            latency_ms = (time.perf_counter() - started) * 1000
            stats.record(response.status_code, latency_ms)
            if response.status_code >= 500:
                stats.errors.append(f"{response.status_code}: {response.text[:200]}")
        except Exception as exc:  # noqa: BLE001 - a load tool reports, never crashes
            stats.errors.append(f"{type(exc).__name__}: {exc}")
        if interval > 0:
            await asyncio.sleep(interval)


def _drain_stats(
    engine: Engine, org_id: str, source_id: str, started_at: datetime
) -> dict[str, Any]:
    filters = {
        "org": org_id,
        "source": source_id,
        "start": started_at,
    }
    with engine.connect() as connection:
        row = connection.execute(
            text(
                "SELECT count(*) AS delivered, "
                "       min(e.created_at) AS first_event, "
                "       max(d.delivered_at) AS last_delivery, "
                "       avg(extract(epoch FROM (d.delivered_at - e.created_at))) AS avg_seconds "
                "FROM deliveries d JOIN events e ON e.id = d.event_id "
                "WHERE d.org_id = :org AND e.source_id = :source "
                "AND e.created_at >= :start "
                "AND d.delivery_mode = 'live' AND d.status = 'delivered'"
            ),
            filters,
        ).one()
        open_deliveries = connection.execute(
            text(
                "SELECT count(*) FROM deliveries d JOIN events e ON e.id = d.event_id "
                "WHERE d.org_id = :org AND e.source_id = :source "
                "AND e.created_at >= :start "
                "AND d.delivery_mode = 'live' "
                "AND d.status IN ('pending', 'queued', 'delivering')"
            ),
            filters,
        ).scalar_one()
        latencies = (
            connection.execute(
                text(
                    "SELECT extract(epoch FROM (d.delivered_at - e.created_at)) "
                    "FROM deliveries d JOIN events e ON e.id = d.event_id "
                    "WHERE d.org_id = :org AND e.source_id = :source "
                    "AND e.created_at >= :start "
                    "AND d.delivery_mode = 'live' AND d.status = 'delivered'"
                ),
                filters,
            )
            .scalars()
            .all()
        )
    seconds = sorted(float(value) for value in latencies)
    throughput = 0.0
    if row.delivered and row.first_event and row.last_delivery:
        window = (row.last_delivery - row.first_event).total_seconds()
        throughput = row.delivered / window if window > 0 else 0.0
    return {
        "delivered": int(row.delivered or 0),
        "open": int(open_deliveries or 0),
        "avg_e2e_ms": round(float(row.avg_seconds or 0) * 1000, 2),
        "p50_e2e_ms": round(_percentile(seconds, 50) * 1000, 2),
        "p95_e2e_ms": round(_percentile(seconds, 95) * 1000, 2),
        "p99_e2e_ms": round(_percentile(seconds, 99) * 1000, 2),
        "throughput_per_second": round(throughput, 2),
    }


async def run(args: argparse.Namespace) -> dict[str, Any]:
    with httpx.Client(base_url=args.base_url, timeout=30) as client:
        source_id, secret, org_id = _ensure_source(
            client,
            args.api_key,
            args.source_id,
            args.signing_secret or os.environ.get("HOCWACHT_LOAD_SIGNING_SECRET"),
        )
        destination_id = _ensure_destination(
            client, args.api_key, args.destination_id, args.destination_url
        )
        _ensure_rule(client, args.api_key, source_id, destination_id)

    engine = create_engine(
        args.database_url,
        pool_pre_ping=True,
        connect_args={"application_name": "hocwacht-load-test"},
    )
    stats = Stats()
    started_at = datetime.now(UTC)
    stop = asyncio.Event()
    sampler = asyncio.create_task(
        _sampler(engine, org_id, source_id, started_at, stats, stop)
    )

    interval = (args.concurrency / args.rate) if args.rate > 0 else 0.0
    deadline = time.monotonic() + args.duration
    limits = httpx.Limits(
        max_connections=args.concurrency,
        max_keepalive_connections=args.concurrency,
    )
    async with httpx.AsyncClient(
        base_url=args.base_url, timeout=30, limits=limits
    ) as client:
        url = f"/v1/webhooks/{source_id}"
        await asyncio.gather(
            *[
                _worker(client, url, secret, deadline, interval, stats)
                for _ in range(args.concurrency)
            ]
        )

    drain_deadline = time.monotonic() + args.drain_timeout
    drained = _drain_stats(engine, org_id, source_id, started_at)
    while drained["open"] > 0 and time.monotonic() < drain_deadline:
        await asyncio.sleep(1)
        drained = _drain_stats(engine, org_id, source_id, started_at)

    stop.set()
    await sampler
    engine.dispose()

    if not stats.latencies_ms:
        raise SystemExit("No requests completed; check the API key and base URL")

    total = len(stats.latencies_ms)
    result = {
        "config": {
            "base_url": args.base_url,
            "duration_seconds": args.duration,
            "concurrency": args.concurrency,
            "rate": args.rate or None,
            "source_id": source_id,
            "destination_id": destination_id,
        },
        "ingestion": {
            "requests": total,
            "rps": round(total / args.duration, 2),
            "p50_ms": round(_percentile(stats.latencies_ms, 50), 2),
            "p95_ms": round(_percentile(stats.latencies_ms, 95), 2),
            "p99_ms": round(_percentile(stats.latencies_ms, 99), 2),
            "statuses": {
                str(key): value for key, value in sorted(stats.statuses.items())
            },
        },
        "delivery": drained,
        "queue": {
            "max_outbox_pending": max(
                (sample.outbox_pending for sample in stats.samples), default=0
            ),
            "max_deliveries_open": max(
                (sample.deliveries_open for sample in stats.samples), default=0
            ),
            "samples": len(stats.samples),
        },
        "database": {
            "max_connections": max(
                (sample.db_connections for sample in stats.samples), default=0
            ),
        },
        "errors": stats.errors[:10],
    }
    return result


def _print_markdown(result: dict[str, Any]) -> None:
    ingestion = result["ingestion"]
    delivery = result["delivery"]
    print("| Metric | Value |")
    print("| --- | --- |")
    print(f"| Ingestion requests | {ingestion['requests']} |")
    print(f"| Ingestion throughput | {ingestion['rps']} req/s |")
    print(f"| Ingestion p50 | {ingestion['p50_ms']} ms |")
    print(f"| Ingestion p95 | {ingestion['p95_ms']} ms |")
    print(f"| Ingestion p99 | {ingestion['p99_ms']} ms |")
    print(f"| Delivered | {delivery['delivered']} |")
    print(f"| End-to-end p50 | {delivery['p50_e2e_ms']} ms |")
    print(f"| End-to-end p95 | {delivery['p95_e2e_ms']} ms |")
    print(f"| End-to-end p99 | {delivery['p99_e2e_ms']} ms |")
    print(f"| Worker throughput | {delivery['throughput_per_second']} deliveries/s |")
    print(f"| Max outbox depth | {result['queue']['max_outbox_pending']} |")
    print(f"| Max open deliveries | {result['queue']['max_deliveries_open']} |")
    print(f"| Max DB connections | {result['database']['max_connections']} |")
    print(f"| Status codes | {ingestion['statuses']} |")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--api-key", default=os.environ.get("HOCWACHT_LOAD_API_KEY"))
    parser.add_argument("--duration", type=int, default=30)
    parser.add_argument("--concurrency", type=int, default=20)
    parser.add_argument(
        "--rate",
        type=float,
        default=0,
        help="Total requests per second; 0 means as fast as possible.",
    )
    parser.add_argument(
        "--destination-url",
        default=os.environ.get(
            "HOCWACHT_LOAD_DESTINATION_URL",
            "http://mock-destination:8080/success",
        ),
    )
    parser.add_argument("--destination-id", default=None)
    parser.add_argument("--source-id", default=None)
    parser.add_argument("--signing-secret", default=None)
    parser.add_argument("--database-url", default=DEFAULT_DATABASE_URL)
    parser.add_argument("--drain-timeout", type=int, default=60)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    if not args.api_key:
        parser.error("--api-key or HOCWACHT_LOAD_API_KEY is required")
    if args.source_id and not args.signing_secret:
        parser.error("--signing-secret is required with --source-id")

    result = asyncio.run(run(args))
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        _print_markdown(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
