"""Workflow run execution, inspection, time-travel fork, and HITL approval routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from chronograph.api.deps import build_run_detail, get_orchestrator, serialize_run_summary
from chronograph.db.models import WorkflowRun
from chronograph.db.session import get_db_session
from chronograph.domain.enums import RunStatus
from chronograph.domain.errors import DAGValidationError
from chronograph.engine.orchestrator import DurableOrchestrator
from chronograph.schemas.run import (
    ApprovalDecisionRequest,
    ForkRunRequest,
    RunCreateRequest,
    RunDetailRead,
    RunSummaryRead,
)

router = APIRouter(prefix="/api/v1/runs", tags=["runs"])


@router.get("", response_model=list[RunSummaryRead])
async def list_runs(
    workflow_slug: str | None = Query(default=None),
    run_status: RunStatus | None = Query(default=None, alias="status"),
    limit: int = Query(default=100, ge=1, le=500),
    session: AsyncSession = Depends(get_db_session),
) -> list[RunSummaryRead]:
    """List durable workflow runs ordered newest-first with optional filters."""
    stmt = select(WorkflowRun).order_by(WorkflowRun.id.desc()).limit(limit)
    if workflow_slug:
        stmt = stmt.where(WorkflowRun.workflow_slug == workflow_slug)
    if run_status is not None:
        stmt = stmt.where(WorkflowRun.status == run_status.value)
    rows = list((await session.execute(stmt)).scalars().all())
    return [serialize_run_summary(row) for row in rows]


@router.post("", response_model=RunDetailRead, status_code=status.HTTP_201_CREATED)
async def create_run(
    payload: RunCreateRequest,
    session: AsyncSession = Depends(get_db_session),
    orchestrator: DurableOrchestrator = Depends(get_orchestrator),
) -> RunDetailRead:
    """Start and execute a new durable workflow run."""
    try:
        run = await orchestrator.start_and_run(
            session,
            workflow_slug=payload.workflow_slug,
            input_data=payload.input_data,
        )
    except DAGValidationError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return await build_run_detail(session, run)


@router.get("/{run_id}", response_model=RunDetailRead)
async def get_run(
    run_id: str,
    session: AsyncSession = Depends(get_db_session),
) -> RunDetailRead:
    """Inspect a run's DAG overlay, step checkpoints, state diffs, and append-only event ledger."""
    stmt = select(WorkflowRun).where(WorkflowRun.run_id == run_id)
    run = (await session.execute(stmt)).scalar_one_or_none()
    if run is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Run '{run_id}' not found.",
        )
    return await build_run_detail(session, run)


@router.post("/{run_id}/fork", response_model=RunDetailRead, status_code=status.HTTP_201_CREATED)
async def fork_run(
    run_id: str,
    payload: ForkRunRequest,
    session: AsyncSession = Depends(get_db_session),
    orchestrator: DurableOrchestrator = Depends(get_orchestrator),
) -> RunDetailRead:
    """Time-Travel Fork from a node, replaying upstream ancestors at 0ms with state_patch."""
    try:
        child = await orchestrator.fork_run(
            session,
            source_run_id=run_id,
            from_node_id=payload.from_node_id,
            state_patch=payload.state_patch,
        )
    except DAGValidationError as exc:
        msg = str(exc)
        code = (
            status.HTTP_404_NOT_FOUND
            if "not found" in msg.lower()
            else status.HTTP_422_UNPROCESSABLE_ENTITY
        )
        raise HTTPException(status_code=code, detail=msg) from exc
    return await build_run_detail(session, child)


@router.post("/{run_id}/approve", response_model=RunDetailRead)
async def approve_run(
    run_id: str,
    payload: ApprovalDecisionRequest,
    session: AsyncSession = Depends(get_db_session),
    orchestrator: DurableOrchestrator = Depends(get_orchestrator),
) -> RunDetailRead:
    """Approve a paused HUMAN_GATE and resume downstream execution."""
    try:
        run = await orchestrator.approve_run(
            session,
            run_id=run_id,
            reviewer=payload.reviewer,
            comment=payload.comment,
            node_id=payload.node_id,
            state_patch=payload.state_patch,
        )
    except DAGValidationError as exc:
        msg = str(exc)
        code = status.HTTP_404_NOT_FOUND if "not found" in msg.lower() else status.HTTP_409_CONFLICT
        raise HTTPException(status_code=code, detail=msg) from exc
    return await build_run_detail(session, run)


@router.post("/{run_id}/reject", response_model=RunDetailRead)
async def reject_run(
    run_id: str,
    payload: ApprovalDecisionRequest,
    session: AsyncSession = Depends(get_db_session),
    orchestrator: DurableOrchestrator = Depends(get_orchestrator),
) -> RunDetailRead:
    """Reject a paused HUMAN_GATE and cancel the workflow run."""
    try:
        run = await orchestrator.reject_run(
            session,
            run_id=run_id,
            reviewer=payload.reviewer,
            comment=payload.comment,
            node_id=payload.node_id,
        )
    except DAGValidationError as exc:
        msg = str(exc)
        code = status.HTTP_404_NOT_FOUND if "not found" in msg.lower() else status.HTTP_409_CONFLICT
        raise HTTPException(status_code=code, detail=msg) from exc
    return await build_run_detail(session, run)
