"""Celery task modules.

Importing a task module registers its tasks on the shared Celery application.
"""

from __future__ import annotations

from hocwacht.workers.tasks import cleanup_tasks, delivery_tasks

__all__ = ["cleanup_tasks", "delivery_tasks"]
