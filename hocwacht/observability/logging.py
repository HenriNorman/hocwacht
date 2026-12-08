"""Observability logging helpers.

The canonical implementation lives in :mod:`hocwacht.core.logging`; this
module exists as the stable observability import path for future instrumentation.
"""

from __future__ import annotations

from hocwacht.core.logging import configure_logging

__all__ = ["configure_logging"]
