"""Shared FastAPI dependencies and serialization helpers for ChronoGraph routes."""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from chronograph.db.models import (
    ApprovalRequest,
    DeadLetterItem,
    ExecutionEvent,
    StepExecution,
    WorkflowDefinition,
    WorkflowRun,
)
from chronograph.domain.enums import EventType, NodeType, RunStatus, StepStatus
from chronograph.engine.dag_compiler import (
    compile_dag,
    compiled_dag_to_layout,
    spec_to_graph_read,
)
from chronograph.engine.event_bus import ExecutionEventBus, get_event_bus
from chronograph.engine.executors import NodeExecutorRegistry
from chronograph.engine.orchestrator import DurableOrchestrator
from chronograph.engine.state_diff import compute_state_diff
from chronograph.schemas.run import (
    ApprovalRequestRead,
    DeadLetterItemRead,
    ExecutionEventRead,
    RunDetailRead,
    RunSummaryRead,
    StepExecutionRead,
)
from chronograph.schemas.workflow import WorkflowDetailRead, WorkflowSummaryRead

_registry = NodeExecutorRegistry()
_orchestrator = DurableOrchestrator(registry=_registry, event_bus=get_event_bus())


def get_registry() -> NodeExecutorRegistry:
    """Return shared NodeExecutorRegistry dependency."""
    return _registry


def get_orchestrator() -> DurableOrchestrator:
    """Return shared DurableOrchestrator dependency."""
    return _orchestrator


def get_bus() -> ExecutionEventBus:
    """Return shared ExecutionEventBus dependency."""
    return get_event_bus()


def serialize_workflow_summary(wf: WorkflowDefinition) -> WorkflowSummaryRead:
    """Build WorkflowSummaryRead from an ORM WorkflowDefinition."""
    compiled = compile_dag(json.loads(wf.graph_json))
    return WorkflowSummaryRead(
        slug=wf.slug,
        name=wf.name,
        description=wf.description,
        version=wf.version,
        is_active=wf.is_active,
        node_count=len(compiled.spec.nodes),
        edge_count=len(compiled.spec.edges),
        layer_count=len(compiled.layers),
        created_at=wf.created_at,
        updated_at=wf.updated_at,
    )


def serialize_workflow_detail(wf: WorkflowDefinition) -> WorkflowDetailRead:
    """Build WorkflowDetailRead including computed SVG layout coordinates."""
    raw_graph = json.loads(wf.graph_json)
    compiled = compile_dag(raw_graph)
    return WorkflowDetailRead(
        slug=wf.slug,
        name=wf.name,
        description=wf.description,
        version=wf.version,
        is_active=wf.is_active,
        yaml_source=wf.yaml_source,
        graph=spec_to_graph_read(compiled.spec),
        layout=compiled_dag_to_layout(compiled),
        default_input=compiled.spec.default_input,
        created_at=wf.created_at,
        updated_at=wf.updated_at,
    )


def serialize_run_summary(run: WorkflowRun) -> RunSummaryRead:
    """Build compact RunSummaryRead from a WorkflowRun row."""
    return RunSummaryRead(
        run_id=run.run_id,
        workflow_slug=run.workflow_slug,
        status=RunStatus(run.status),
        parent_run_id=run.parent_run_id,
        forked_from_node=run.forked_from_node,
        total_duration_ms=run.total_duration_ms,
        replayed_steps=run.replayed_steps,
        executed_steps=run.executed_steps,
        error_message=run.error_message,
        created_at=run.created_at,
        updated_at=run.updated_at,
    )


def serialize_approval(item: ApprovalRequest) -> ApprovalRequestRead:
    """Build ApprovalRequestRead from an ApprovalRequest row."""
    return ApprovalRequestRead(
        id=item.id,
        run_id=item.run_id,
        workflow_slug=item.workflow_slug,
        node_id=item.node_id,
        prompt=item.prompt,
        state_preview=json.loads(item.state_preview_json),
        status=item.status,
        reviewer=item.reviewer,
        comment=item.comment,
        created_at=item.created_at,
        resolved_at=item.resolved_at,
    )


def serialize_dlq_item(item: DeadLetterItem) -> DeadLetterItemRead:
    """Build DeadLetterItemRead from a DeadLetterItem row."""
    return DeadLetterItemRead(
        id=item.id,
        run_id=item.run_id,
        workflow_slug=item.workflow_slug,
        node_id=item.node_id,
        attempts=item.attempts,
        error_message=item.error_message,
        payload=json.loads(item.payload_json),
        resolved=item.resolved,
        created_at=item.created_at,
        resolved_at=item.resolved_at,
    )


async def build_run_detail(session: AsyncSession, run: WorkflowRun) -> RunDetailRead:
    """Assemble full RunDetailRead with SVG layout, step state diffs, events, and parent diff."""
    wf_stmt = select(WorkflowDefinition).where(WorkflowDefinition.slug == run.workflow_slug)
    wf = (await session.execute(wf_stmt)).scalar_one()
    compiled = compile_dag(json.loads(wf.graph_json))

    steps_stmt = (
        select(StepExecution)
        .where(StepExecution.run_id == run.run_id)
        .order_by(StepExecution.id.asc())
    )
    step_rows = list((await session.execute(steps_stmt)).scalars().all())

    events_stmt = (
        select(ExecutionEvent)
        .where(ExecutionEvent.run_id == run.run_id)
        .order_by(ExecutionEvent.seq.asc())
    )
    event_rows = list((await session.execute(events_stmt)).scalars().all())

    approvals_stmt = (
        select(ApprovalRequest)
        .where(ApprovalRequest.run_id == run.run_id)
        .order_by(ApprovalRequest.id.asc())
    )
    approval_rows = list((await session.execute(approvals_stmt)).scalars().all())

    steps_read: list[StepExecutionRead] = []
    for step in step_rows:
        before_snap: dict[str, Any] = json.loads(step.input_snapshot_json)
        output_snap: dict[str, Any] = json.loads(step.output_snapshot_json)
        state_after: dict[str, Any] = json.loads(step.state_after_json)
        diff = compute_state_diff(before_snap, state_after)
        steps_read.append(
            StepExecutionRead(
                id=step.id,
                run_id=step.run_id,
                node_id=step.node_id,
                node_type=NodeType(step.node_type),
                status=StepStatus(step.status),
                attempt=step.attempt,
                input_snapshot=before_snap,
                output_snapshot=output_snap,
                state_after=state_after,
                state_diff=diff,
                duration_ms=step.duration_ms,
                replayed=step.replayed,
                error_message=step.error_message,
                started_at=step.started_at,
                finished_at=step.finished_at,
            )
        )

    events_read = [
        ExecutionEventRead(
            id=ev.id,
            run_id=ev.run_id,
            seq=ev.seq,
            event_type=EventType(ev.event_type),
            node_id=ev.node_id,
            payload=json.loads(ev.payload_json),
            created_at=ev.created_at,
        )
        for ev in event_rows
    ]

    state_dict: dict[str, Any] = json.loads(run.state_json)
    state_diff_from_parent = None
    if run.parent_run_id:
        parent_stmt = select(WorkflowRun).where(WorkflowRun.run_id == run.parent_run_id)
        parent = (await session.execute(parent_stmt)).scalar_one_or_none()
        if parent is not None:
            parent_state = json.loads(parent.state_json)
            state_diff_from_parent = compute_state_diff(parent_state, state_dict)

    return RunDetailRead(
        run_id=run.run_id,
        workflow_slug=run.workflow_slug,
        status=RunStatus(run.status),
        input_data=json.loads(run.input_json),
        state=state_dict,
        output=json.loads(run.output_json) if run.output_json is not None else None,
        parent_run_id=run.parent_run_id,
        forked_from_node=run.forked_from_node,
        total_duration_ms=run.total_duration_ms,
        replayed_steps=run.replayed_steps,
        executed_steps=run.executed_steps,
        error_message=run.error_message,
        created_at=run.created_at,
        updated_at=run.updated_at,
        layout=compiled_dag_to_layout(compiled),
        steps=steps_read,
        events=events_read,
        approvals=[serialize_approval(a) for a in approval_rows],
        state_diff_from_parent=state_diff_from_parent,
    )
