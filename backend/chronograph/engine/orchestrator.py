"""Durable event-sourced DAG orchestrator with retries, HITL gates, DLQ, and Time-Travel Fork."""

from __future__ import annotations

import asyncio
import copy
import json
import time
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from chronograph.config import Settings, get_settings
from chronograph.db.base import utc_now
from chronograph.db.models import (
    ApprovalRequest,
    DeadLetterItem,
    ExecutionEvent,
    StepExecution,
    WorkflowDefinition,
    WorkflowRun,
)
from chronograph.domain.enums import EventType, RunStatus, StepStatus
from chronograph.domain.errors import DAGValidationError, NodeExecutionError
from chronograph.domain.types import CompiledDAG, NodeResult, NodeSpec
from chronograph.engine.dag_compiler import compile_dag
from chronograph.engine.event_bus import ExecutionEventBus, get_event_bus
from chronograph.engine.executors import NodeExecutorRegistry
from chronograph.engine.state_diff import _json_equal, deep_merge


@dataclass
class _WaveExecutionOutcome:
    node: NodeSpec
    input_snapshot: dict[str, Any]
    attempts: int
    retry_errors: list[tuple[int, str, int]]
    duration_ms: int
    result: NodeResult | None = None
    error: str | None = None


class DurableOrchestrator:
    """Executes compiled DAGs in concurrent waves with durable checkpoints and time-travel forks."""

    def __init__(
        self,
        *,
        registry: NodeExecutorRegistry | None = None,
        event_bus: ExecutionEventBus | None = None,
        settings: Settings | None = None,
    ) -> None:
        self._registry = registry or NodeExecutorRegistry()
        self._event_bus = event_bus or get_event_bus()
        self._settings = settings or get_settings()

    async def start_and_run(
        self,
        session: AsyncSession,
        workflow_slug: str,
        input_data: dict[str, Any] | None = None,
    ) -> WorkflowRun:
        """Create a new WorkflowRun and execute it until completion, pause, or failure."""
        wf = await self._load_workflow(session, workflow_slug)
        compiled = self._compile_workflow(wf)
        payload = copy.deepcopy(input_data or {})

        run_id = f"run-{uuid.uuid4().hex[:12]}"
        run = WorkflowRun(
            run_id=run_id,
            workflow_slug=wf.slug,
            status=RunStatus.RUNNING.value,
            input_json=json.dumps(payload),
            state_json=json.dumps(payload),
            output_json=None,
            total_duration_ms=0,
            replayed_steps=0,
            executed_steps=0,
        )
        session.add(run)
        await session.flush()

        await self._append_event(
            session,
            run_id=run.run_id,
            event_type=EventType.RUN_STARTED,
            node_id=None,
            payload={"workflow_slug": wf.slug, "input_keys": sorted(payload.keys())},
        )
        await session.commit()

        return await self._drive_execution(session, run, compiled)

    async def approve_run(
        self,
        session: AsyncSession,
        run_id: str,
        *,
        reviewer: str = "platform-reviewer",
        comment: str = "",
        node_id: str | None = None,
        state_patch: dict[str, Any] | None = None,
    ) -> WorkflowRun:
        """Approve a paused HUMAN_GATE request and resume downstream DAG waves."""
        run = await self._load_run(session, run_id)
        if run.status != RunStatus.WAITING_APPROVAL.value:
            raise DAGValidationError(
                f"Run '{run_id}' is in status '{run.status}', not waiting for approval."
            )

        approval = await self._load_pending_approval(session, run_id, node_id=node_id)
        wf = await self._load_workflow(session, run.workflow_slug)
        compiled = self._compile_workflow(wf)

        approval.status = "approved"
        approval.reviewer = reviewer
        approval.comment = comment
        approval.resolved_at = utc_now()

        gate_output = {
            "gate": approval.node_id,
            "decision": "approved",
            "reviewer": reviewer,
            "comment": comment,
        }
        gate_updates: dict[str, Any] = {}
        if state_patch:
            gate_updates = deep_merge(gate_updates, state_patch)
        gate_updates["approved_by"] = reviewer
        gate_updates["approval_comment"] = comment
        gate_updates[approval.node_id] = gate_output

        state = deep_merge(json.loads(run.state_json), gate_updates)

        step = await self._load_step(session, run_id, approval.node_id)
        if step is not None:
            # Record only the gate's own delta on top of its input snapshot so
            # fork_run() never misattributes parallel sibling state to this gate.
            gate_input = json.loads(step.input_snapshot_json) if step.input_snapshot_json else {}
            gate_after = (
                deep_merge(gate_input, gate_updates)
                if isinstance(gate_input, dict)
                else gate_updates
            )
            step.status = StepStatus.SUCCEEDED.value
            step.output_snapshot_json = json.dumps(gate_output)
            step.state_after_json = json.dumps(gate_after)
            step.finished_at = utc_now()

        run.state_json = json.dumps(state)
        run.status = RunStatus.RUNNING.value

        await self._append_event(
            session,
            run_id=run.run_id,
            event_type=EventType.APPROVAL_GRANTED,
            node_id=approval.node_id,
            payload={
                "reviewer": reviewer,
                "comment": comment,
                "patched_keys": sorted((state_patch or {}).keys()),
            },
        )
        await self._append_event(
            session,
            run_id=run.run_id,
            event_type=EventType.STEP_SUCCEEDED,
            node_id=approval.node_id,
            payload={"reviewer": reviewer, "resumed": True},
        )
        await session.commit()
        return await self._drive_execution(session, run, compiled)

    async def reject_run(
        self,
        session: AsyncSession,
        run_id: str,
        *,
        reviewer: str = "platform-reviewer",
        comment: str = "",
        node_id: str | None = None,
    ) -> WorkflowRun:
        """Reject a pending HUMAN_GATE approval and cancel the workflow run."""
        run = await self._load_run(session, run_id)
        if run.status != RunStatus.WAITING_APPROVAL.value:
            raise DAGValidationError(
                f"Run '{run_id}' is in status '{run.status}', not waiting for approval."
            )

        stmt = (
            select(ApprovalRequest)
            .where(
                ApprovalRequest.run_id == run_id,
                ApprovalRequest.status == "pending",
            )
            .order_by(ApprovalRequest.id.asc())
        )
        pending = list((await session.execute(stmt)).scalars().all())
        if not pending:
            raise DAGValidationError(f"No pending approval request found for run '{run_id}'.")

        if node_id is not None:
            matching = [row for row in pending if row.node_id == node_id]
            if not matching:
                raise DAGValidationError(
                    f"No pending approval request found for run '{run_id}' at node '{node_id}'."
                )
            approval = matching[0]
            siblings = [row for row in pending if row.id != approval.id]
        else:
            approval = pending[0]
            siblings = pending[1:]

        now = utc_now()
        approval.status = "rejected"
        approval.reviewer = reviewer
        approval.comment = comment
        approval.resolved_at = now

        step = await self._load_step(session, run_id, approval.node_id)
        if step is not None:
            step.status = StepStatus.FAILED.value
            step.error_message = f"Rejected by {reviewer}: {comment or 'no comment'}"
            step.finished_at = now

        for sibling_approval in siblings:
            sibling_approval.status = "cancelled"
            sibling_approval.reviewer = reviewer
            sibling_approval.comment = f"Cancelled due to rejection at '{approval.node_id}'"
            sibling_approval.resolved_at = now
            sibling_step = await self._load_step(session, run_id, sibling_approval.node_id)
            if sibling_step is not None:
                sibling_step.status = StepStatus.SKIPPED.value
                sibling_step.error_message = sibling_approval.comment
                sibling_step.finished_at = now

        run.status = RunStatus.CANCELLED.value
        run.error_message = f"Approval rejected at '{approval.node_id}' by {reviewer}."

        await self._append_event(
            session,
            run_id=run.run_id,
            event_type=EventType.APPROVAL_REJECTED,
            node_id=approval.node_id,
            payload={"reviewer": reviewer, "comment": comment},
        )
        await session.commit()
        await session.refresh(run)
        return run

    async def fork_run(
        self,
        session: AsyncSession,
        source_run_id: str,
        from_node_id: str,
        state_patch: dict[str, Any] | None = None,
    ) -> WorkflowRun:
        """Time-Travel Fork: replay ancestors at 0ms, patch state, and re-run from node."""
        source_run = await self._load_run(session, source_run_id)
        wf = await self._load_workflow(session, source_run.workflow_slug)
        compiled = self._compile_workflow(wf)

        if from_node_id not in compiled.nodes_by_id:
            raise DAGValidationError(
                f"Cannot fork run '{source_run_id}': unknown node '{from_node_id}'."
            )

        ancestor_ids = compiled.ancestors(from_node_id)
        source_steps = await self._load_all_steps(session, source_run_id)
        source_step_map = {step.node_id: step for step in source_steps}

        # Collect inherited RUN_FORKED state_patch payloads along source_run's lineage
        # for nodes that are still in the replayed prefix of this fork.
        inherited_patches: dict[str, list[dict[str, Any]]] = {}
        active_nodes = set(ancestor_ids)
        cur_run: WorkflowRun | None = source_run
        visited_runs: set[str] = set()
        while (
            cur_run is not None
            and cur_run.parent_run_id is not None
            and cur_run.forked_from_node is not None
            and cur_run.run_id not in visited_runs
        ):
            visited_runs.add(cur_run.run_id)
            if cur_run.forked_from_node in active_nodes:
                fork_evt = (
                    await session.execute(
                        select(ExecutionEvent)
                        .where(
                            ExecutionEvent.run_id == cur_run.run_id,
                            ExecutionEvent.event_type == EventType.RUN_FORKED.value,
                        )
                        .order_by(ExecutionEvent.seq.asc())
                    )
                ).scalars().first()
                if fork_evt is not None:
                    fork_payload = json.loads(fork_evt.payload_json)
                    evt_patch = fork_payload.get("state_patch")
                    if isinstance(evt_patch, dict) and evt_patch:
                        inherited_patches.setdefault(cur_run.forked_from_node, []).append(
                            evt_patch
                        )
                active_nodes &= compiled.ancestors(cur_run.forked_from_node)
            if not active_nodes:
                break
            cur_run = (
                await session.execute(
                    select(WorkflowRun).where(WorkflowRun.run_id == cur_run.parent_run_id)
                )
            ).scalar_one_or_none()

        # Reconstruct exact state right before from_node_id from input + topological ancestors.
        reconstructed_state: dict[str, Any] = json.loads(source_run.input_json)
        replayed_nodes: list[str] = []
        skipped_ancestors: list[str] = []

        # Also preserve independent already-completed nodes outside descendants of from_node_id
        # ONLY if they are strict ancestors; strictly replay ancestors(from_node_id).
        for node_id in compiled.topological_order:
            if node_id not in ancestor_ids:
                continue
            for anc_patch in reversed(inherited_patches.get(node_id, [])):
                reconstructed_state = deep_merge(reconstructed_state, anc_patch)
            src_step = source_step_map.get(node_id)
            if src_step is None:
                continue
            if src_step.status == StepStatus.SKIPPED.value:
                skipped_ancestors.append(node_id)
                continue
            if src_step.status in (StepStatus.SUCCEEDED.value, StepStatus.REPLAYED.value):
                step_state_after = json.loads(src_step.state_after_json)
                if isinstance(step_state_after, dict):
                    step_input = json.loads(src_step.input_snapshot_json)
                    if isinstance(step_input, dict):
                        delta = {
                            k: v
                            for k, v in step_state_after.items()
                            if k not in step_input or not _json_equal(step_input[k], v)
                        }
                        reconstructed_state = deep_merge(reconstructed_state, delta)
                    else:
                        reconstructed_state = deep_merge(reconstructed_state, step_state_after)
                replayed_nodes.append(node_id)

        patch = copy.deepcopy(state_patch or {})
        patched_state = deep_merge(reconstructed_state, patch)

        child_run_id = f"run-{uuid.uuid4().hex[:12]}"
        child_run = WorkflowRun(
            run_id=child_run_id,
            workflow_slug=source_run.workflow_slug,
            status=RunStatus.RUNNING.value,
            input_json=source_run.input_json,
            state_json=json.dumps(patched_state),
            output_json=None,
            parent_run_id=source_run.run_id,
            forked_from_node=from_node_id,
            total_duration_ms=0,
            replayed_steps=len(replayed_nodes),
            executed_steps=0,
        )
        session.add(child_run)
        await session.flush()

        await self._append_event(
            session,
            run_id=child_run.run_id,
            event_type=EventType.RUN_FORKED,
            node_id=from_node_id,
            payload={
                "parent_run_id": source_run.run_id,
                "from_node_id": from_node_id,
                "replayed_nodes": replayed_nodes,
                "state_patch": patch,
            },
        )

        now = utc_now()
        for node_id in replayed_nodes:
            src_step = source_step_map[node_id]
            replayed_step = StepExecution(
                run_id=child_run.run_id,
                node_id=node_id,
                node_type=src_step.node_type,
                status=StepStatus.REPLAYED.value,
                attempt=src_step.attempt,
                input_snapshot_json=src_step.input_snapshot_json,
                output_snapshot_json=src_step.output_snapshot_json,
                state_after_json=src_step.state_after_json,
                duration_ms=0,
                replayed=True,
                error_message=None,
                started_at=now,
                finished_at=now,
            )
            session.add(replayed_step)
            await self._append_event(
                session,
                run_id=child_run.run_id,
                event_type=EventType.STEP_REPLAYED,
                node_id=node_id,
                payload={"source_run_id": source_run.run_id, "duration_ms": 0},
            )

        for node_id in skipped_ancestors:
            src_step = source_step_map[node_id]
            session.add(
                StepExecution(
                    run_id=child_run.run_id,
                    node_id=node_id,
                    node_type=src_step.node_type,
                    status=StepStatus.SKIPPED.value,
                    attempt=0,
                    input_snapshot_json="{}",
                    output_snapshot_json="{}",
                    state_after_json=json.dumps(reconstructed_state),
                    duration_ms=0,
                    replayed=True,
                    started_at=now,
                    finished_at=now,
                )
            )

        await session.commit()
        return await self._drive_execution(session, child_run, compiled)

    async def retry_dlq_item(
        self,
        session: AsyncSession,
        item_id: int,
        state_patch: dict[str, Any] | None = None,
    ) -> WorkflowRun:
        """Resolve a Dead-Letter Queue item by time-travel forking from the failed node."""
        stmt = select(DeadLetterItem).where(DeadLetterItem.id == item_id)
        item = (await session.execute(stmt)).scalar_one_or_none()
        if item is None:
            raise DAGValidationError(f"Dead-letter item {item_id} not found.")
        if item.resolved:
            raise RuntimeError(f"Dead-letter item {item_id} is already resolved.")

        # Default recovery clears simulated fault flags unless explicitly overridden by caller.
        effective_patch: dict[str, Any] = {"simulate_failure": False}
        if state_patch:
            effective_patch.update(state_patch)

        recovered_run = await self.fork_run(
            session,
            source_run_id=item.run_id,
            from_node_id=item.node_id,
            state_patch=effective_patch,
        )
        if recovered_run.status in (RunStatus.SUCCEEDED.value, RunStatus.WAITING_APPROVAL.value):
            item.resolved = True
            item.resolved_at = utc_now()
            await session.commit()
        return recovered_run

    async def _drive_execution(
        self,
        session: AsyncSession,
        run: WorkflowRun,
        compiled: CompiledDAG,
    ) -> WorkflowRun:
        """Execute remaining topological waves concurrently with durable checkpointing."""
        state: dict[str, Any] = json.loads(run.state_json)
        existing_steps = await self._load_all_steps(session, run.run_id)
        step_status: dict[str, str] = {s.node_id: s.status for s in existing_steps}
        active_edges: set[tuple[str, str]] = set()

        # Reconstruct active edges from previously executed or replayed steps.
        for step in existing_steps:
            if step.status in (StepStatus.SUCCEEDED.value, StepStatus.REPLAYED.value):
                out_edges = compiled.adjacency.get(step.node_id, [])
                node_spec = compiled.nodes_by_id[step.node_id]
                if node_spec.node_type.value == "router_branch":
                    out_payload = json.loads(step.output_snapshot_json)
                    chosen = set(out_payload.get("selected_targets", []))
                    for edge in out_edges:
                        if edge.target in chosen:
                            active_edges.add((edge.source, edge.target))
                else:
                    for edge in out_edges:
                        active_edges.add((edge.source, edge.target))

        while True:
            # Mark unvisited nodes whose predecessors finished without activating them.
            terminal_statuses = {
                StepStatus.SUCCEEDED.value,
                StepStatus.REPLAYED.value,
                StepStatus.FAILED.value,
                StepStatus.SKIPPED.value,
            }
            skipped_any = False
            for node_id in compiled.topological_order:
                if node_id in step_status:
                    continue
                pred_edges = compiled.predecessors.get(node_id, [])
                if not pred_edges:
                    continue
                if all(step_status.get(edge.source) in terminal_statuses for edge in pred_edges):
                    has_active_incoming = any(
                        (edge.source, node_id) in active_edges for edge in pred_edges
                    )
                    if not has_active_incoming:
                        now = utc_now()
                        step_status[node_id] = StepStatus.SKIPPED.value
                        node_spec = compiled.nodes_by_id[node_id]
                        session.add(
                            StepExecution(
                                run_id=run.run_id,
                                node_id=node_id,
                                node_type=node_spec.node_type.value,
                                status=StepStatus.SKIPPED.value,
                                attempt=0,
                                input_snapshot_json="{}",
                                output_snapshot_json=json.dumps({"reason": "branch_not_selected"}),
                                state_after_json=json.dumps(state),
                                duration_ms=0,
                                replayed=False,
                                started_at=now,
                                finished_at=now,
                            )
                        )
                        skipped_any = True
            if skipped_any:
                await session.commit()
                continue

            # Find all ready nodes for the next concurrent wave.
            ready_nodes: list[NodeSpec] = []
            for node_id in compiled.topological_order:
                if node_id in step_status:
                    continue
                pred_edges = compiled.predecessors.get(node_id, [])
                if not pred_edges:
                    ready_nodes.append(compiled.nodes_by_id[node_id])
                    continue
                preds_terminal = all(
                    step_status.get(edge.source) in terminal_statuses for edge in pred_edges
                )
                has_active_pred = any(
                    (edge.source, node_id) in active_edges for edge in pred_edges
                )
                if preds_terminal and has_active_pred:
                    ready_nodes.append(compiled.nodes_by_id[node_id])

            if not ready_nodes:
                break

            # Emit STEP_STARTED before concurrent wave execution.
            for node in ready_nodes:
                await self._append_event(
                    session,
                    run_id=run.run_id,
                    event_type=EventType.STEP_STARTED,
                    node_id=node.id,
                    payload={"node_type": node.node_type.value, "wave_size": len(ready_nodes)},
                )
            await session.commit()

            # Execute ready wave concurrently without mutating AsyncSession inside tasks.
            wave_snapshot = copy.deepcopy(state)
            outcomes = await asyncio.gather(
                *[
                    self._execute_node_with_retries(
                        node=node,
                        state=copy.deepcopy(wave_snapshot),
                        compiled=compiled,
                    )
                    for node in ready_nodes
                ]
            )

            paused_on_gate = False
            failed_outcome: _WaveExecutionOutcome | None = None
            pending_gate_outcomes: list[tuple[_WaveExecutionOutcome, str]] = []

            # Commit wave checkpoints deterministically in node order.
            for outcome in outcomes:
                node = outcome.node
                for retry_attempt, retry_err, backoff_ms in outcome.retry_errors:
                    await self._append_event(
                        session,
                        run_id=run.run_id,
                        event_type=EventType.STEP_RETRYING,
                        node_id=node.id,
                        payload={
                            "attempt": retry_attempt,
                            "backoff_ms": backoff_ms,
                            "error": retry_err,
                        },
                    )

                now = utc_now()
                if outcome.error is not None:
                    step_status[node.id] = StepStatus.FAILED.value
                    run.executed_steps += 1
                    run.total_duration_ms += outcome.duration_ms
                    session.add(
                        StepExecution(
                            run_id=run.run_id,
                            node_id=node.id,
                            node_type=node.node_type.value,
                            status=StepStatus.FAILED.value,
                            attempt=outcome.attempts,
                            input_snapshot_json=json.dumps(outcome.input_snapshot),
                            output_snapshot_json="{}",
                            state_after_json=json.dumps(state),
                            duration_ms=outcome.duration_ms,
                            replayed=False,
                            error_message=outcome.error,
                            started_at=now,
                            finished_at=now,
                        )
                    )
                    session.add(
                        DeadLetterItem(
                            run_id=run.run_id,
                            workflow_slug=run.workflow_slug,
                            node_id=node.id,
                            attempts=outcome.attempts,
                            error_message=outcome.error,
                            payload_json=json.dumps(outcome.input_snapshot),
                            resolved=False,
                        )
                    )
                    await self._append_event(
                        session,
                        run_id=run.run_id,
                        event_type=EventType.STEP_FAILED,
                        node_id=node.id,
                        payload={"attempts": outcome.attempts, "error": outcome.error},
                    )
                    failed_outcome = outcome
                    continue

                assert outcome.result is not None
                res = outcome.result
                if res.pause_for_approval:
                    prompt = res.approval_prompt or f"Approval required at '{node.id}'."
                    pending_gate_outcomes.append((outcome, prompt))
                    paused_on_gate = True
                    continue

                # Succeeded step: store isolated per-step state snapshot before sibling wave merges.
                step_state_after = (
                    deep_merge(wave_snapshot, res.state_updates)
                    if res.state_updates
                    else wave_snapshot
                )
                if res.state_updates:
                    state = deep_merge(state, res.state_updates)

                step_status[node.id] = StepStatus.SUCCEEDED.value
                run.executed_steps += 1
                run.total_duration_ms += outcome.duration_ms
                session.add(
                    StepExecution(
                        run_id=run.run_id,
                        node_id=node.id,
                        node_type=node.node_type.value,
                        status=StepStatus.SUCCEEDED.value,
                        attempt=outcome.attempts,
                        input_snapshot_json=json.dumps(outcome.input_snapshot),
                        output_snapshot_json=json.dumps(res.output),
                        state_after_json=json.dumps(step_state_after),
                        duration_ms=outcome.duration_ms,
                        replayed=False,
                        started_at=now,
                        finished_at=now,
                    )
                )

                out_edges = compiled.adjacency.get(node.id, [])
                if res.selected_targets is not None:
                    chosen = set(res.selected_targets)
                    for edge in out_edges:
                        if edge.target in chosen:
                            active_edges.add((edge.source, edge.target))
                else:
                    for edge in out_edges:
                        active_edges.add((edge.source, edge.target))

                await self._append_event(
                    session,
                    run_id=run.run_id,
                    event_type=EventType.STEP_SUCCEEDED,
                    node_id=node.id,
                    payload={
                        "duration_ms": outcome.duration_ms,
                        "attempts": outcome.attempts,
                        "updated_keys": sorted(res.state_updates.keys()),
                    },
                )

            run.state_json = json.dumps(state)

            if failed_outcome is not None:
                for gate_outcome, _prompt in pending_gate_outcomes:
                    gate_node = gate_outcome.node
                    step_status[gate_node.id] = StepStatus.SKIPPED.value
                    session.add(
                        StepExecution(
                            run_id=run.run_id,
                            node_id=gate_node.id,
                            node_type=gate_node.node_type.value,
                            status=StepStatus.SKIPPED.value,
                            attempt=gate_outcome.attempts,
                            input_snapshot_json=json.dumps(gate_outcome.input_snapshot),
                            output_snapshot_json="{}",
                            state_after_json=json.dumps(state),
                            duration_ms=gate_outcome.duration_ms,
                            replayed=False,
                            error_message=(
                                f"Skipped due to sibling failure at '{failed_outcome.node.id}'."
                            ),
                            started_at=now,
                            finished_at=now,
                        )
                    )
                pending_stmt = select(ApprovalRequest).where(
                    ApprovalRequest.run_id == run.run_id,
                    ApprovalRequest.status == "pending",
                )
                for pending_approval in (await session.execute(pending_stmt)).scalars().all():
                    pending_approval.status = "cancelled"
                    pending_approval.reviewer = "system"
                    pending_approval.comment = (
                        f"Cancelled due to failure at '{failed_outcome.node.id}'."
                    )
                    pending_approval.resolved_at = now
                    pending_step = await self._load_step(
                        session, run.run_id, pending_approval.node_id
                    )
                    if pending_step is not None and (
                        pending_step.status == StepStatus.WAITING_APPROVAL.value
                    ):
                        pending_step.status = StepStatus.SKIPPED.value
                        pending_step.error_message = pending_approval.comment
                        pending_step.finished_at = now
                run.status = RunStatus.FAILED.value
                run.error_message = (
                    f"Node '{failed_outcome.node.id}' failed: {failed_outcome.error}"
                )
                await self._append_event(
                    session,
                    run_id=run.run_id,
                    event_type=EventType.RUN_FAILED,
                    node_id=failed_outcome.node.id,
                    payload={"error": run.error_message},
                )
                await session.commit()
                await session.refresh(run)
                return run

            if paused_on_gate:
                gate_now = utc_now()
                for gate_outcome, prompt in pending_gate_outcomes:
                    gate_node = gate_outcome.node
                    assert gate_outcome.result is not None
                    step_status[gate_node.id] = StepStatus.WAITING_APPROVAL.value
                    run.executed_steps += 1
                    run.total_duration_ms += gate_outcome.duration_ms
                    session.add(
                        StepExecution(
                            run_id=run.run_id,
                            node_id=gate_node.id,
                            node_type=gate_node.node_type.value,
                            status=StepStatus.WAITING_APPROVAL.value,
                            attempt=gate_outcome.attempts,
                            input_snapshot_json=json.dumps(gate_outcome.input_snapshot),
                            output_snapshot_json=json.dumps(gate_outcome.result.output),
                            state_after_json=json.dumps(state),
                            duration_ms=gate_outcome.duration_ms,
                            replayed=False,
                            started_at=gate_now,
                            finished_at=None,
                        )
                    )
                    session.add(
                        ApprovalRequest(
                            run_id=run.run_id,
                            workflow_slug=run.workflow_slug,
                            node_id=gate_node.id,
                            prompt=prompt,
                            state_preview_json=json.dumps(state),
                            status="pending",
                        )
                    )
                    await self._append_event(
                        session,
                        run_id=run.run_id,
                        event_type=EventType.APPROVAL_REQUESTED,
                        node_id=gate_node.id,
                        payload={"prompt": prompt},
                    )
                run.status = RunStatus.WAITING_APPROVAL.value
                await session.commit()
                await session.refresh(run)
                return run

            await session.commit()

        if any(st == StepStatus.WAITING_APPROVAL.value for st in step_status.values()):
            run.status = RunStatus.WAITING_APPROVAL.value
            run.state_json = json.dumps(state)
            await session.commit()
            await session.refresh(run)
            return run

        # All reachable waves completed!
        run.status = RunStatus.SUCCEEDED.value
        run.state_json = json.dumps(state)
        run.output_json = json.dumps(state)
        await self._append_event(
            session,
            run_id=run.run_id,
            event_type=EventType.RUN_COMPLETED,
            node_id=None,
            payload={
                "executed_steps": run.executed_steps,
                "replayed_steps": run.replayed_steps,
                "total_duration_ms": run.total_duration_ms,
            },
        )
        await session.commit()
        await session.refresh(run)
        return run

    async def _execute_node_with_retries(
        self,
        *,
        node: NodeSpec,
        state: dict[str, Any],
        compiled: CompiledDAG,
    ) -> _WaveExecutionOutcome:
        max_retries = (
            node.retry_policy.max_retries
            if node.retry_policy is not None
            else self._settings.max_retries
        )
        base_backoff_ms = (
            node.retry_policy.base_backoff_ms
            if node.retry_policy is not None
            else self._settings.base_backoff_ms
        )

        input_snapshot = copy.deepcopy(state)
        retry_errors: list[tuple[int, str, int]] = []
        started = time.perf_counter()
        outgoing = compiled.adjacency.get(node.id, [])
        predecessors = [edge.source for edge in compiled.predecessors.get(node.id, [])]

        attempt = 0
        while True:
            attempt += 1
            try:
                result = await self._registry.execute(
                    node=node,
                    state=copy.deepcopy(state),
                    outgoing_edges=outgoing,
                    predecessor_ids=predecessors,
                    attempt=attempt,
                )
                elapsed_ms = max(1, int((time.perf_counter() - started) * 1000))
                return _WaveExecutionOutcome(
                    node=node,
                    input_snapshot=input_snapshot,
                    attempts=attempt,
                    retry_errors=retry_errors,
                    duration_ms=elapsed_ms,
                    result=result,
                )
            except NodeExecutionError as exc:
                if not exc.retryable or attempt > max_retries:
                    elapsed_ms = max(1, int((time.perf_counter() - started) * 1000))
                    return _WaveExecutionOutcome(
                        node=node,
                        input_snapshot=input_snapshot,
                        attempts=attempt,
                        retry_errors=retry_errors,
                        duration_ms=elapsed_ms,
                        error=str(exc),
                    )
                backoff_ms = base_backoff_ms * (2 ** (attempt - 1))
                retry_errors.append((attempt, str(exc), backoff_ms))
                if backoff_ms > 0:
                    await asyncio.sleep(min(backoff_ms, 500) / 1000.0)
            except Exception as exc:
                elapsed_ms = max(1, int((time.perf_counter() - started) * 1000))
                return _WaveExecutionOutcome(
                    node=node,
                    input_snapshot=input_snapshot,
                    attempts=attempt,
                    retry_errors=retry_errors,
                    duration_ms=elapsed_ms,
                    error=str(exc),
                )

    async def _append_event(
        self,
        session: AsyncSession,
        *,
        run_id: str,
        event_type: EventType,
        node_id: str | None,
        payload: dict[str, Any],
    ) -> ExecutionEvent:
        stmt = select(func.coalesce(func.max(ExecutionEvent.seq), 0)).where(
            ExecutionEvent.run_id == run_id
        )
        max_seq = int((await session.execute(stmt)).scalar_one())
        next_seq = max_seq + 1
        event = ExecutionEvent(
            run_id=run_id,
            seq=next_seq,
            event_type=event_type.value,
            node_id=node_id,
            payload_json=json.dumps(payload),
        )
        session.add(event)
        await session.flush()

        await self._event_bus.publish(
            {
                "id": event.id,
                "run_id": run_id,
                "seq": next_seq,
                "event_type": event_type.value,
                "node_id": node_id,
                "payload": payload,
                "created_at": event.created_at.isoformat(),
            }
        )
        return event

    async def _load_workflow(self, session: AsyncSession, slug: str) -> WorkflowDefinition:
        stmt = select(WorkflowDefinition).where(WorkflowDefinition.slug == slug)
        wf = (await session.execute(stmt)).scalar_one_or_none()
        if wf is None:
            raise DAGValidationError(f"Workflow '{slug}' not found.")
        return wf

    def _compile_workflow(self, wf: WorkflowDefinition) -> CompiledDAG:
        raw = json.loads(wf.graph_json)
        return compile_dag(raw)

    async def _load_run(self, session: AsyncSession, run_id: str) -> WorkflowRun:
        stmt = select(WorkflowRun).where(WorkflowRun.run_id == run_id)
        run = (await session.execute(stmt)).scalar_one_or_none()
        if run is None:
            raise DAGValidationError(f"Workflow run '{run_id}' not found.")
        return run

    async def _load_pending_approval(
        self, session: AsyncSession, run_id: str, node_id: str | None = None
    ) -> ApprovalRequest:
        stmt = select(ApprovalRequest).where(
            ApprovalRequest.run_id == run_id,
            ApprovalRequest.status == "pending",
        )
        if node_id is not None:
            stmt = stmt.where(ApprovalRequest.node_id == node_id)
        stmt = stmt.order_by(ApprovalRequest.id.asc())
        approval = (await session.execute(stmt)).scalars().first()
        if approval is None:
            raise DAGValidationError(f"No pending approval request found for run '{run_id}'.")
        return approval

    async def _load_step(
        self, session: AsyncSession, run_id: str, node_id: str
    ) -> StepExecution | None:
        stmt = (
            select(StepExecution)
            .where(StepExecution.run_id == run_id, StepExecution.node_id == node_id)
            .order_by(StepExecution.id.desc())
        )
        return (await session.execute(stmt)).scalar_one_or_none()

    async def _load_all_steps(
        self, session: AsyncSession, run_id: str
    ) -> list[StepExecution]:
        stmt = (
            select(StepExecution)
            .where(StepExecution.run_id == run_id)
            .order_by(StepExecution.id.asc())
        )
        return list((await session.execute(stmt)).scalars().all())
