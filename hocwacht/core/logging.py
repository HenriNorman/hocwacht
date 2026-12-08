"""Structured logging configuration.

The application, Uvicorn and (optionally) SQLAlchemy all emit through the same
stdlib logging handler.  structlog renders the resulting lines as JSON by
default, which makes them suitable for container log collectors.
"""

from __future__ import annotations

import logging
import sys
from typing import Any

import structlog
from structlog.contextvars import get_contextvars, merge_contextvars
from structlog.dev import ConsoleRenderer
from structlog.processors import (
    JSONRenderer,
    StackInfoRenderer,
    TimeStamper,
    add_log_level,
    format_exc_info,
)
from structlog.stdlib import LoggerFactory, ProcessorFormatter, add_logger_name

from hocwacht.core.config import Settings


def _add_service_context(service: str, environment: str):
    """Return a processor that stamps every event with service metadata."""

    def processor(
        _logger: Any, _method_name: str, event_dict: dict[str, Any]
    ) -> dict[str, Any]:
        event_dict["service"] = service
        event_dict["environment"] = environment
        event_dict.setdefault("request_id", get_contextvars().get("request_id", "-"))
        return event_dict

    return processor


def configure_logging(settings: Settings) -> None:
    """Configure structlog and the standard library logging pipeline once."""
    level = getattr(logging, settings.log_level, logging.INFO)
    service_context = _add_service_context(settings.service_name, settings.environment)

    shared_processors = [
        merge_contextvars,
        add_log_level,
        add_logger_name,
        service_context,
        TimeStamper(fmt="iso", utc=True, key="timestamp"),
        StackInfoRenderer(),
        format_exc_info,
    ]

    structlog.configure(
        processors=[
            *shared_processors,
            # The stdlib formatter is responsible for the final rendering.
            ProcessorFormatter.wrap_for_formatter,
        ],
        wrapper_class=structlog.make_filtering_bound_logger(level),
        logger_factory=LoggerFactory(),
        cache_logger_on_first_use=True,
    )

    renderer: Any
    if settings.log_json:
        renderer = JSONRenderer(sort_keys=True)
    else:
        renderer = ConsoleRenderer(colors=sys.stdout.isatty())

    formatter = ProcessorFormatter(
        processor=renderer,
        foreign_pre_chain=shared_processors,
    )

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(formatter)

    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(level)

    # Uvicorn installs its own handlers before importing the app.  Replace them
    # so startup/shutdown messages use the same JSON formatter.  Access logs are
    # emitted by RequestContextMiddleware instead (with request_id attached).
    for logger_name in (
        "uvicorn",
        "uvicorn.error",
        "uvicorn.access",
        "sqlalchemy.engine",
        "alembic",
        "celery",
    ):
        logger = logging.getLogger(logger_name)
        logger.handlers.clear()
        logger.propagate = True
        if logger_name == "uvicorn.access":
            logger.disabled = True

    logging.getLogger("uvicorn.error").setLevel(level)
    logging.captureWarnings(True)
