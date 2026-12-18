"""Async SQLAlchemy engine, session factory, and schema initialization."""

from __future__ import annotations

from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from chronograph.config import get_settings
from chronograph.db.base import Base

_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None
_current_url: str | None = None


def get_engine(database_url: str | None = None) -> AsyncEngine:
    """Return or initialize the global async SQLAlchemy engine."""
    global _engine, _session_factory, _current_url
    url = database_url or get_settings().database_url
    if _engine is None or _current_url != url:
        _engine = create_async_engine(url, echo=False, future=True)
        _session_factory = async_sessionmaker(
            bind=_engine,
            class_=AsyncSession,
            expire_on_commit=False,
            autoflush=False,
        )
        _current_url = url
    return _engine


def get_session_factory(database_url: str | None = None) -> async_sessionmaker[AsyncSession]:
    """Return the configured async session factory with expire_on_commit=False."""
    get_engine(database_url)
    assert _session_factory is not None
    return _session_factory


async def init_db(database_url: str | None = None) -> None:
    """Import all ORM models and create missing database tables."""
    # Ensure every ORM model is registered on Base.metadata prior to create_all.
    from chronograph.db import models as _models  # noqa: F401

    engine = get_engine(database_url)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


async def dispose_engine() -> None:
    """Dispose the active async engine and reset cached singletons."""
    global _engine, _session_factory, _current_url
    if _engine is not None:
        await _engine.dispose()
    _engine = None
    _session_factory = None
    _current_url = None


async def get_db_session() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency yielding an async database session."""
    factory = get_session_factory()
    async with factory() as session:
        yield session
