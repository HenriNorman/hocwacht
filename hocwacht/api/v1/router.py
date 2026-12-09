"""Version 1 API router."""

from __future__ import annotations

from fastapi import APIRouter

from hocwacht.api.v1.endpoints import api_keys, principal

router = APIRouter()
router.include_router(principal.router)
router.include_router(api_keys.router)
