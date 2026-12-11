"""Celery application used by worker, beat and Flower containers."""

from __future__ import annotations

from typing import Any

from celery import Celery
from celery.signals import setup_logging

from hocwacht.core.config import get_settings
from hocwacht.core.logging import configure_logging

settings = get_settings()


@setup_logging.connect
def _configure_celery_logging(**_kwargs: Any) -> None:
    """Use the same JSON logging pipeline as the API."""
    configure_logging(settings)


celery = Celery(
    "hocwacht",
    broker=settings.broker_url,
    backend=settings.result_backend,
    include=["hocwacht.workers.tasks"],
)

celery.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_default_queue="hocwacht",
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    # SIGTERM lets in-flight tasks finish (warm shutdown) for this long.
    worker_soft_shutdown_timeout=int(settings.shutdown_timeout_seconds),
    worker_max_tasks_per_child=1_000,
    worker_send_task_events=True,
    task_send_sent_event=True,
    broker_connection_retry_on_startup=True,
    broker_transport_options={"visibility_timeout": 3_600},
    beat_schedule={
        "dispatch-outbox": {
            "task": "hocwacht.dispatch_outbox",
            "schedule": settings.outbox_dispatch_interval_seconds,
        },
        "scan-deliveries": {
            "task": "hocwacht.scan_deliveries",
            "schedule": settings.delivery_scan_interval_seconds,
        },
        "purge-payloads": {
            "task": "hocwacht.purge_payloads",
            "schedule": settings.payload_retention_interval_seconds,
        },
    },
)
