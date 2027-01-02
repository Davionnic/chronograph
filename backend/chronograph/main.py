"""FastAPI application entrypoint with async lifespan initialization and demo seeding."""

from __future__ import annotations

import math
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from chronograph import __version__
from chronograph.api import (
    analytics_router,
    approvals_router,
    runs_router,
    workflows_router,
    ws_router,
)
from chronograph.config import get_settings
from chronograph.db.session import dispose_engine, get_session_factory, init_db
from chronograph.seed import seed_demo_data


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Initialize SQLite/SQLAlchemy tables and idempotently seed demo workflows & runs."""
    await init_db()
    settings = get_settings()
    if settings.auto_seed:
        factory = get_session_factory()
        async with factory() as session:
            await seed_demo_data(session)
    yield
    await dispose_engine()


def _json_safe(value: Any) -> Any:
    if isinstance(value, float) and not math.isfinite(value):
        return repr(value)
    if isinstance(value, Exception):
        return str(value)
    if isinstance(value, dict):
        return {k: _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    return value


def create_app() -> FastAPI:
    """Create and configure the ChronoGraph FastAPI application."""
    application = FastAPI(
        title="ChronoGraph API",
        version=__version__,
        description=(
            "Durable Multi-Agent DAG Workflow Orchestrator, Event-Sourced Checkpoints "
            "& Time-Travel State Debugger."
        ),
        lifespan=lifespan,
    )

    application.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @application.get("/health", tags=["system"])
    async def health_check() -> dict[str, str]:
        return {
            "status": "ok",
            "service": "chronograph",
            "version": __version__,
        }

    application.include_router(workflows_router)
    application.include_router(runs_router)
    application.include_router(approvals_router)
    application.include_router(analytics_router)
    application.include_router(ws_router)

    @application.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        return JSONResponse(status_code=422, content={"detail": _json_safe(exc.errors())})

    return application


app = create_app()
