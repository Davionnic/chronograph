"""Shared pytest fixtures providing isolated SQLite databases and async FastAPI clients."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from chronograph.config import clear_settings_cache
from chronograph.db.session import dispose_engine, get_session_factory, init_db
from chronograph.engine.orchestrator import DurableOrchestrator
from chronograph.main import create_app
from chronograph.seed import seed_demo_data, seed_workflows


@pytest.fixture
async def db_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[AsyncSession]:
    """Provide an isolated SQLite database session with workflows seeded."""
    db_file = tmp_path / "test_chronograph.db"
    db_url = f"sqlite+aiosqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("CHRONOGRAPH_DATABASE_URL", db_url)
    monkeypatch.setenv("CHRONOGRAPH_AUTO_SEED", "false")
    monkeypatch.setenv("CHRONOGRAPH_BASE_BACKOFF_MS", "5")
    clear_settings_cache()

    await dispose_engine()
    await init_db(db_url)
    factory = get_session_factory(db_url)
    async with factory() as session:
        await seed_workflows(session)
        yield session
    await dispose_engine()
    clear_settings_cache()


@pytest.fixture
def orchestrator() -> DurableOrchestrator:
    """Return a fresh DurableOrchestrator bound to current test settings."""
    return DurableOrchestrator()


@pytest.fixture
async def api_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[AsyncClient]:
    """Provide an AsyncClient wired to a seeded isolated FastAPI application."""
    db_file = tmp_path / "api_chronograph.db"
    db_url = f"sqlite+aiosqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("CHRONOGRAPH_DATABASE_URL", db_url)
    monkeypatch.setenv("CHRONOGRAPH_AUTO_SEED", "true")
    monkeypatch.setenv("CHRONOGRAPH_BASE_BACKOFF_MS", "5")
    clear_settings_cache()

    await dispose_engine()
    await init_db(db_url)
    factory = get_session_factory(db_url)
    async with factory() as session:
        await seed_demo_data(session)

    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client
    await dispose_engine()
    clear_settings_cache()
