"""Celery task modules.

Importing a task module registers its tasks on the shared Celery application.
"""

from __future__ import annotations

from hocwacht.workers.tasks import delivery_tasks

__all__ = ["delivery_tasks"]
