"""Analytics overview, node executor catalog, and Server-Sent Events (SSE) stream routes."""

from __future__ import annotations

import asyncio
import json
from collections import defaultdict
from collections.abc import AsyncIterator

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from chronograph.api.deps import get_bus, get_registry
from chronograph.config import get_settings
from chronograph.db.models import (
    ApprovalRequest,
    DeadLetterItem,
    WorkflowDefinition,
    WorkflowRun,
)
from chronograph.db.session import get_db_session
from chronograph.domain.enums import RunStatus
from chronograph.engine.event_bus import ExecutionEventBus
from chronograph.engine.executors import NodeExecutorRegistry
from chronograph.schemas.analytics import (
    ExecutorInfoRead,
    OverviewMetricsRead,
    WorkflowRunCountRead,
)

router = APIRouter(prefix="/api/v1", tags=["analytics-and-tools"])


@router.get("/tools", response_model=list[ExecutorInfoRead])
async def list_tools(
    registry: NodeExecutorRegistry = Depends(get_registry),
) -> list[ExecutorInfoRead]:
    """List all built-in ChronoGraph DAG node executors and sandbox helper catalog."""
    return registry.list_executors()


@router.get("/analytics/overview", response_model=OverviewMetricsRead)
async def get_analytics_overview(
    session: AsyncSession = Depends(get_db_session),
) -> OverviewMetricsRead:
    """Compute live orchestrator KPIs, status distribution, and time-travel replay savings."""
    workflows = list((await session.execute(select(WorkflowDefinition))).scalars().all())
    runs = list((await session.execute(select(WorkflowRun))).scalars().all())
    approvals = list((await session.execute(select(ApprovalRequest))).scalars().all())
    dlq_items = list((await session.execute(select(DeadLetterItem))).scalars().all())

    status_counts: dict[str, int] = defaultdict(int)
    per_wf: dict[str, dict[str, int]] = defaultdict(
        lambda: {"total": 0, "succeeded": 0, "failed": 0, "forked": 0}
    )

    total_executed = 0
    total_replayed = 0
    total_duration = 0
    forked_runs = 0

    for run in runs:
        status_counts[run.status] += 1
        total_executed += run.executed_steps
        total_replayed += run.replayed_steps
        total_duration += run.total_duration_ms
        bucket = per_wf[run.workflow_slug]
        bucket["total"] += 1
        if run.status == RunStatus.SUCCEEDED.value:
            bucket["succeeded"] += 1
        elif run.status == RunStatus.FAILED.value:
            bucket["failed"] += 1
        if run.parent_run_id:
            forked_runs += 1
            bucket["forked"] += 1

    total_steps = total_executed + total_replayed
    replay_savings_pct = (
        round((total_replayed / total_steps) * 100.0, 1) if total_steps > 0 else 0.0
    )
    avg_duration = round(total_duration / len(runs), 1) if runs else 0.0

    workflow_run_counts = [
        WorkflowRunCountRead(
            workflow_slug=slug,
            total=stats["total"],
            succeeded=stats["succeeded"],
            failed=stats["failed"],
            forked=stats["forked"],
        )
        for slug, stats in sorted(per_wf.items())
    ]

    pending_approvals = sum(1 for a in approvals if a.status == "pending")
    unresolved_dlq = sum(1 for d in dlq_items if not d.resolved)

    return OverviewMetricsRead(
        total_workflows=len(workflows),
        total_runs=len(runs),
        succeeded_runs=status_counts.get(RunStatus.SUCCEEDED.value, 0),
        failed_runs=status_counts.get(RunStatus.FAILED.value, 0),
        waiting_approval_runs=status_counts.get(RunStatus.WAITING_APPROVAL.value, 0),
        forked_runs=forked_runs,
        pending_approvals=pending_approvals,
        unresolved_dlq=unresolved_dlq,
        total_steps_executed=total_executed,
        total_steps_replayed=total_replayed,
        replay_savings_pct=replay_savings_pct,
        avg_run_duration_ms=avg_duration,
        llm_provider=get_settings().active_llm_provider,
        status_breakdown=dict(status_counts),
        workflow_run_counts=workflow_run_counts,
    )


@router.get("/stream/events")
async def stream_events(
    request: Request,
    bus: ExecutionEventBus = Depends(get_bus),
) -> StreamingResponse:
    """Global Server-Sent Events stream publishing live step and workflow lifecycle events."""

    async def _generator() -> AsyncIterator[str]:
        yield f"event: connected\ndata: {json.dumps({'status': 'connected'})}\n\n"
        sub = bus.subscribe_all()
        try:
            while True:
                if await request.is_disconnected():
                    break
                try:
                    event = await asyncio.wait_for(sub.__anext__(), timeout=15.0)
                    yield f"event: execution\ndata: {json.dumps(event)}\n\n"
                except TimeoutError:
                    yield ": heartbeat\n\n"
        except asyncio.CancelledError:
            return
        finally:
            await sub.aclose()  # type: ignore[attr-defined]

    return StreamingResponse(
        _generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive"},
    )
