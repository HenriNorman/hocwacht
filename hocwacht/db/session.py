"""Database engine and session factory construction.

Engines and session factories are created by the application lifespan and
stored on ``app.state``.  No module-level session is ever shared between
requests or worker tasks.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from hocwacht.core.config import Settings


def build_engine(settings: Settings) -> AsyncEngine:
    """Create the async SQLAlchemy engine for this application instance."""
    connect_args: dict[str, Any] = {}
    if settings.database_url.startswith("postgresql"):
        # Keep a stuck dependency from blocking readiness for too long.
        connect_args["connect_timeout"] = max(
            1, int(settings.readiness_timeout_seconds)
        )

    return create_async_engine(
        settings.database_url,
        echo=settings.database_echo,
        pool_pre_ping=True,
        pool_size=settings.database_pool_size,
        max_overflow=settings.database_max_overflow,
        pool_timeout=settings.database_pool_timeout_seconds,
        pool_recycle=settings.database_pool_recycle_seconds,
        connect_args=connect_args,
    )


def build_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """Create a request-scoped session factory bound to ``engine``."""
    return async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        autoflush=False,
        expire_on_commit=False,
    )
