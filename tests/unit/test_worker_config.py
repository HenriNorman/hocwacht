"""Celery worker configuration tests.

These settings are what make a killed worker safe: tasks are acknowledged only
after they finish, a lost worker's task is rejected back to the broker, and
SIGTERM gives in-flight deliveries time to complete.
"""

from __future__ import annotations

from hocwacht.workers.celery_app import celery


def test_worker_uses_late_acknowledgement_and_rejects_lost_tasks() -> None:
    assert celery.conf.task_acks_late is True
    assert celery.conf.task_reject_on_worker_lost is True
    assert celery.conf.worker_prefetch_multiplier == 1


def test_worker_has_a_graceful_shutdown_window() -> None:
    assert celery.conf.worker_soft_shutdown_timeout > 0


def test_beat_runs_the_outbox_dispatcher_and_retry_scanner() -> None:
    schedules = celery.conf.beat_schedule
    assert "dispatch-outbox" in schedules
    assert "scan-deliveries" in schedules
    assert "purge-payloads" in schedules
    assert schedules["dispatch-outbox"]["task"] == "hocwacht.dispatch_outbox"
    assert schedules["scan-deliveries"]["task"] == "hocwacht.scan_deliveries"
    assert schedules["purge-payloads"]["task"] == "hocwacht.purge_payloads"
