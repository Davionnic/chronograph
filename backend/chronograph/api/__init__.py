"""API router registry."""

from chronograph.api.routes_analytics import router as analytics_router
from chronograph.api.routes_approvals import router as approvals_router
from chronograph.api.routes_runs import router as runs_router
from chronograph.api.routes_workflows import router as workflows_router
from chronograph.api.ws_stream import router as ws_router

__all__ = [
    "analytics_router",
    "approvals_router",
    "runs_router",
    "workflows_router",
    "ws_router",
]
