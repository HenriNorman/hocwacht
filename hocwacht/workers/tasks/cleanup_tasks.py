"""Payload retention Celery task.

Beat runs this periodically.  It deletes expired payload objects, marks their
events ``purged``, and removes unreferenced objects older than the orphan
grace period.
"""

from __future__ import annotations

import asyncio

import structlog

from hocwacht.core.config import get_settings
from hocwacht.db.session import build_engine, build_session_factory
from hocwacht.services.storage.factory import build_storage_backend
from hocwacht.services.storage.retention import purge_expired_payloads
from hocwacht.workers.celery_app import celery

logger = structlog.get_logger(__name__)


@celery.task(name="hocwacht.purge_payloads")
def purge_payloads() -> dict[str, int]:
    """Run one retention pass over every organization."""
    return asyncio.run(_purge_payloads())


async def _purge_payloads() -> dict[str, int]:
    settings = get_settings()
    storage = build_storage_backend(settings)
    engine = build_engine(settings)
    try:
        session_factory = build_session_factory(engine)
        async with session_factory() as session:
            result = await purge_expired_payloads(
                session,
                storage,
                default_retention_days=settings.payload_retention_days,
                batch_size=settings.payload_retention_batch_size,
                orphan_grace_seconds=settings.payload_orphan_grace_seconds,
            )
        logger.info(
            "payload_retention_completed",
            organizations=result.organizations,
            purged_events=result.purged_events,
            deleted_orphans=result.deleted_orphans,
            failures=result.failures,
        )
        return {
            "organizations": result.organizations,
            "purged_events": result.purged_events,
            "deleted_orphans": result.deleted_orphans,
            "failures": result.failures,
        }
    finally:
        await storage.close()
        await engine.dispose()
