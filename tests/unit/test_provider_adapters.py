"""Provider adapter normalisation tests."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from hocwacht.core.signatures import SignatureProvider
from hocwacht.services.ingestion.providers import normalize_event


def test_generic_adapter_reads_provider_metadata() -> None:
    payload = {
        "id": "evt_123",
        "type": "payment.succeeded",
        "occurred_at": "2026-12-09T10:00:00Z",
        "data": {"amount": 42},
    }

    event = normalize_event(
        SignatureProvider.GENERIC,
        raw_body=b"{}",
        headers={},
        payload=payload,
    )

    assert event.provider is SignatureProvider.GENERIC
    assert event.external_event_id == "evt_123"
    assert event.event_type == "payment.succeeded"
    assert event.occurred_at == datetime(2026, 12, 9, 10, 0, tzinfo=UTC)
    assert event.payload == payload


def test_generic_adapter_uses_safe_defaults() -> None:
    before = datetime.now(UTC)

    event = normalize_event(
        SignatureProvider.GENERIC,
        raw_body=b"{}",
        headers={},
        payload={"hello": "world"},
    )

    assert event.external_event_id is None
    assert event.event_type == "webhook.received"
    assert event.occurred_at >= before - timedelta(seconds=1)


def test_generic_adapter_accepts_unix_timestamps() -> None:
    event = normalize_event(
        SignatureProvider.GENERIC,
        raw_body=b"{}",
        headers={},
        payload={"created": 1_700_000_000},
    )

    assert event.occurred_at == datetime.fromtimestamp(1_700_000_000, UTC)


def test_generic_adapter_handles_non_object_payloads() -> None:
    event = normalize_event(
        SignatureProvider.GENERIC,
        raw_body=b"[]",
        headers={},
        payload=["a", "b"],
    )

    assert event.external_event_id is None
    assert event.event_type == "webhook.received"
    assert event.payload == ["a", "b"]


def test_github_adapter_uses_delivery_and_event_headers() -> None:
    event = normalize_event(
        SignatureProvider.GITHUB,
        raw_body=b"{}",
        headers={
            "X-GitHub-Event": "push",
            "X-GitHub-Delivery": "delivery-123",
        },
        payload={"ref": "refs/heads/main"},
    )

    assert event.external_event_id == "delivery-123"
    assert event.event_type == "push"
    assert event.provider is SignatureProvider.GITHUB


def test_stripe_adapter_reads_event_id_type_and_created() -> None:
    event = normalize_event(
        SignatureProvider.STRIPE,
        raw_body=b"{}",
        headers={},
        payload={
            "id": "evt_stripe",
            "type": "invoice.paid",
            "created": 1_700_000_000,
        },
    )

    assert event.external_event_id == "evt_stripe"
    assert event.event_type == "invoice.paid"
    assert event.occurred_at == datetime.fromtimestamp(1_700_000_000, UTC)


def test_stripe_adapter_defaults_missing_created_to_now() -> None:
    before = datetime.now(UTC)

    event = normalize_event(
        SignatureProvider.STRIPE,
        raw_body=b"{}",
        headers={},
        payload={"id": "evt_stripe", "type": "invoice.paid"},
    )

    assert event.occurred_at >= before - timedelta(seconds=1)
