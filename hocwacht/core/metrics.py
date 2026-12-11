"""Prometheus metrics.

Labels are deliberately low-cardinality: provider/status, delivery outcome and
mode, and dead-letter reason.  Event IDs, delivery IDs, and raw destination
URLs are never used as labels.
"""

from __future__ import annotations

from prometheus_client import Counter, Gauge, Histogram

WEBHOOKS_RECEIVED = Counter(
    "hocwacht_webhooks_received_total",
    "Webhook requests accepted or recognised as duplicates.",
    ["provider", "status"],
)

DELIVERIES = Counter(
    "hocwacht_deliveries_total",
    "Delivery attempts grouped by terminal outcome and mode.",
    ["outcome", "mode"],
)

DELIVERY_DURATION = Histogram(
    "hocwacht_delivery_duration_seconds",
    "Outbound delivery request duration in seconds.",
    ["outcome"],
    buckets=(0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0),
)

RETRY_QUEUE_DEPTH = Gauge(
    "hocwacht_retry_queue_depth",
    "Deliveries claimed by the most recent retry-scanner pass.",
)

INGEST_INFLIGHT = Gauge(
    "hocwacht_ingest_inflight",
    "Webhook ingestions currently admitted by this API process.",
)

INGEST_REJECTED = Counter(
    "hocwacht_ingest_rejected_total",
    "Webhook ingestions shed because the process admission limit was reached.",
)

DEAD_LETTER = Counter(
    "hocwacht_dead_letter_total",
    "Deliveries moved to the dead-letter queue.",
    ["reason"],
)


def record_webhook_received(*, provider: str, status: str) -> None:
    WEBHOOKS_RECEIVED.labels(provider=provider, status=status).inc()


def record_delivery(*, outcome: str, mode: str) -> None:
    DELIVERIES.labels(outcome=outcome, mode=mode).inc()


def observe_delivery_duration(*, outcome: str, seconds: float) -> None:
    DELIVERY_DURATION.labels(outcome=outcome).observe(max(0.0, seconds))


def set_retry_queue_depth(depth: int) -> None:
    RETRY_QUEUE_DEPTH.set(max(0, depth))


def record_dead_letter(*, reason: str) -> None:
    DEAD_LETTER.labels(reason=reason).inc()


def set_ingest_inflight(count: int) -> None:
    INGEST_INFLIGHT.set(max(0, count))


def record_ingest_rejected() -> None:
    INGEST_REJECTED.inc()


__all__ = [
    "DEAD_LETTER",
    "DELIVERIES",
    "DELIVERY_DURATION",
    "INGEST_INFLIGHT",
    "INGEST_REJECTED",
    "RETRY_QUEUE_DEPTH",
    "WEBHOOKS_RECEIVED",
    "observe_delivery_duration",
    "record_dead_letter",
    "record_delivery",
    "record_ingest_rejected",
    "record_webhook_received",
    "set_ingest_inflight",
    "set_retry_queue_depth",
]
