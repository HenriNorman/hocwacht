"""Version 1 API router."""

from __future__ import annotations

from fastapi import APIRouter

from hocwacht.api.v1.endpoints import (
    api_keys,
    audit_logs,
    dead_letter,
    deliveries,
    destinations,
    events,
    principal,
    routing_rules,
    sources,
    stream,
    webhooks,
)

router = APIRouter()
router.include_router(principal.router)
router.include_router(api_keys.router)
router.include_router(sources.router)
router.include_router(destinations.router)
router.include_router(routing_rules.router)
router.include_router(webhooks.router)
router.include_router(events.router)
router.include_router(deliveries.router)
router.include_router(dead_letter.router)
router.include_router(audit_logs.router)
router.include_router(stream.router)
