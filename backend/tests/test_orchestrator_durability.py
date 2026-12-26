"""Tests for DurableOrchestrator fan-out/fan-in waves, retries, DLQ, routing, and HITL gates."""

from __future__ import annotations

import json

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from chronograph.db.models import ApprovalRequest, DeadLetterItem, ExecutionEvent, StepExecution
from chronograph.domain.enums import EventType, RunStatus, StepStatus
from chronograph.engine.orchestrator import DurableOrchestrator


async def test_fanout_fanin_parallel_execution_and_monotonic_events(
    db_session: AsyncSession, orchestrator: DurableOrchestrator
) -> None:
    run = await orchestrator.start_and_run(
        db_session,
        "research-fanout-synthesis",
        {
            "topic": "Event-Sourced Orchestrators",
            "focus": "fault tolerance",
            "segment": "enterprise-ai",
        },
    )
    assert run.status == RunStatus.SUCCEEDED.value
    assert run.executed_steps == 6
    assert run.replayed_steps == 0

    events = list(
        (
            await db_session.execute(
                select(ExecutionEvent)
                .where(ExecutionEvent.run_id == run.run_id)
                .order_by(ExecutionEvent.seq.asc())
            )
        )
        .scalars()
        .all()
    )
    seqs = [e.seq for e in events]
    assert seqs == list(range(1, len(events) + 1))
    assert events[0].event_type == EventType.RUN_STARTED.value
    assert events[-1].event_type == EventType.RUN_COMPLETED.value

    # Verify wave_size == 3 on the parallel fan-out layer
    fanout_starts = [
        json.loads(e.payload_json)
        for e in events
        if e.event_type == EventType.STEP_STARTED.value
        and e.node_id in {"literature_agent", "benchmark_collector", "market_signals_agent"}
    ]
    assert len(fanout_starts) == 3
    assert all(p["wave_size"] == 3 for p in fanout_starts)


async def test_router_branch_marks_unselected_downstream_skipped(
    db_session: AsyncSession, orchestrator: DurableOrchestrator
) -> None:
    run = await orchestrator.start_and_run(
        db_session,
        "pr-security-review",
        {
            "pr_number": 101,
            "repository": "web/ui",
            "files_changed": ["README.md"],
            "dependencies_changed": [],
            "diff_summary": "Minor typo fix.",
            "has_tests": True,
        },
    )
    assert run.status == RunStatus.SUCCEEDED.value
    steps = {
        s.node_id: s
        for s in (
            await db_session.execute(
                select(StepExecution).where(StepExecution.run_id == run.run_id)
            )
        )
        .scalars()
        .all()
    }
    assert steps["auto_approve_merge"].status == StepStatus.SUCCEEDED.value
    assert steps["security_lead_gate"].status == StepStatus.SKIPPED.value
    assert steps["release_advisory"].status == StepStatus.SKIPPED.value


async def test_transient_tool_failure_recovers_via_retries_and_backoff(
    db_session: AsyncSession, orchestrator: DurableOrchestrator
) -> None:
    run = await orchestrator.start_and_run(
        db_session,
        "incident-escalation-triage",
        {
            "alert_id": "ALT-501",
            "service": "billing-api",
            "region": "us-west-2",
            "error_rate_pct": 2.0,
            "customer_impact": False,
            "fail_node": "log_correlator",
            "fail_times": 2,
        },
    )
    assert run.status == RunStatus.SUCCEEDED.value

    step = (
        await db_session.execute(
            select(StepExecution).where(
                StepExecution.run_id == run.run_id,
                StepExecution.node_id == "log_correlator",
            )
        )
    ).scalar_one()
    assert step.attempt == 3
    assert step.status == StepStatus.SUCCEEDED.value

    retry_events = list(
        (
            await db_session.execute(
                select(ExecutionEvent).where(
                    ExecutionEvent.run_id == run.run_id,
                    ExecutionEvent.event_type == EventType.STEP_RETRYING.value,
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(retry_events) == 2


async def test_retry_exhaustion_fails_run_and_captures_dead_letter_item(
    db_session: AsyncSession, orchestrator: DurableOrchestrator
) -> None:
    run = await orchestrator.start_and_run(
        db_session,
        "incident-escalation-triage",
        {
            "alert_id": "ALT-502",
            "service": "payments-core",
            "region": "us-east-1",
            "error_rate_pct": 8.0,
            "customer_impact": True,
            "simulate_failure": True,
            "fail_node": "log_correlator",
        },
    )
    assert run.status == RunStatus.FAILED.value
    assert run.error_message is not None and "log_correlator" in run.error_message

    dlq_item = (
        await db_session.execute(
            select(DeadLetterItem).where(DeadLetterItem.run_id == run.run_id)
        )
    ).scalar_one()
    assert dlq_item.node_id == "log_correlator"
    assert dlq_item.attempts == 3  # 1 initial + 2 retries configured on log_correlator
    assert dlq_item.resolved is False


async def test_human_gate_pauses_and_resumes_on_approval(
    db_session: AsyncSession, orchestrator: DurableOrchestrator
) -> None:
    paused = await orchestrator.start_and_run(
        db_session,
        "release-approval-pipeline",
        {
            "release_version": "v3.1.0",
            "environment": "prod-eu",
            "commit_count": 18,
            "canary_healthy": True,
        },
    )
    assert paused.status == RunStatus.WAITING_APPROVAL.value

    approval = (
        await db_session.execute(
            select(ApprovalRequest).where(ApprovalRequest.run_id == paused.run_id)
        )
    ).scalar_one()
    assert approval.status == "pending"
    assert approval.node_id == "prod_release_gate"

    completed = await orchestrator.approve_run(
        db_session,
        paused.run_id,
        reviewer="release-captain",
        comment="Canary p99 looks solid.",
    )
    assert completed.status == RunStatus.SUCCEEDED.value
    final_state = json.loads(completed.state_json)
    assert final_state["approved_by"] == "release-captain"
    assert "deploy_announce" in final_state


async def test_human_gate_rejection_cancels_run(
    db_session: AsyncSession, orchestrator: DurableOrchestrator
) -> None:
    paused = await orchestrator.start_and_run(
        db_session,
        "release-approval-pipeline",
        {
            "release_version": "v3.2.0",
            "environment": "prod-us",
            "commit_count": 40,
            "canary_healthy": False,
        },
    )
    assert paused.status == RunStatus.WAITING_APPROVAL.value

    cancelled = await orchestrator.reject_run(
        db_session,
        paused.run_id,
        reviewer="sre-lead",
        comment="Canary latency too high; aborting deploy.",
    )
    assert cancelled.status == RunStatus.CANCELLED.value

    approval = (
        await db_session.execute(
            select(ApprovalRequest).where(ApprovalRequest.run_id == paused.run_id)
        )
    ).scalar_one()
    assert approval.status == "rejected"
    assert approval.reviewer == "sre-lead"


async def test_double_approve_raises_validation_error(
    db_session: AsyncSession, orchestrator: DurableOrchestrator
) -> None:
    import pytest

    from chronograph.domain.errors import DAGValidationError

    paused = await orchestrator.start_and_run(
        db_session,
        "release-approval-pipeline",
        {
            "release_version": "v3.3.0",
            "environment": "prod",
            "commit_count": 5,
            "canary_healthy": True,
        },
    )
    await orchestrator.approve_run(db_session, paused.run_id, reviewer="lead")
    with pytest.raises(DAGValidationError, match="not waiting for approval"):
        await orchestrator.approve_run(db_session, paused.run_id, reviewer="lead")


async def test_reject_run_cancels_sibling_pending_approvals_on_parallel_gates(
    db_session: AsyncSession, orchestrator: DurableOrchestrator
) -> None:
    from chronograph.db.models import WorkflowDefinition

    graph = {
        "nodes": [
            {"id": "start", "type": "transform", "config": {"set": {"started": True}}},
            {"id": "gate_a", "type": "human_gate", "config": {"prompt": "Approve A?"}},
            {"id": "gate_b", "type": "human_gate", "config": {"prompt": "Approve B?"}},
            {"id": "finish", "type": "transform", "config": {"set": {"done": True}}},
        ],
        "edges": [
            {"source": "start", "target": "gate_a"},
            {"source": "start", "target": "gate_b"},
            {"source": "gate_a", "target": "finish"},
            {"source": "gate_b", "target": "finish"},
        ],
    }
    wf = WorkflowDefinition(
        slug="parallel-reject-test",
        name="Parallel Reject Test",
        description="Two parallel human gates",
        version=1,
        graph_json=json.dumps(graph),
    )
    db_session.add(wf)
    await db_session.commit()

    paused = await orchestrator.start_and_run(db_session, wf.slug, {})
    assert paused.status == RunStatus.WAITING_APPROVAL.value

    approvals_before = list(
        (
            await db_session.execute(
                select(ApprovalRequest).where(
                    ApprovalRequest.run_id == paused.run_id,
                    ApprovalRequest.status == "pending",
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(approvals_before) == 2

    cancelled = await orchestrator.reject_run(
        db_session, paused.run_id, reviewer="sec-lead", comment="denied"
    )
    assert cancelled.status == RunStatus.CANCELLED.value

    approvals_after = list(
        (
            await db_session.execute(
                select(ApprovalRequest).where(ApprovalRequest.run_id == paused.run_id)
            )
        )
        .scalars()
        .all()
    )
    assert all(a.status != "pending" for a in approvals_after)
    assert {a.status for a in approvals_after} == {"rejected", "cancelled"}

    steps_after = list(
        (
            await db_session.execute(
                select(StepExecution).where(StepExecution.run_id == paused.run_id)
            )
        )
        .scalars()
        .all()
    )
    assert all(s.status != StepStatus.WAITING_APPROVAL.value for s in steps_after)


async def test_parallel_human_gates_wait_for_all_approvals(
    db_session: AsyncSession, orchestrator: DurableOrchestrator
) -> None:
    from chronograph.db.models import WorkflowDefinition

    graph = {
        "nodes": [
            {"id": "start", "type": "transform", "config": {"set": {"started": True}}},
            {"id": "gate_a", "type": "human_gate", "config": {"prompt": "Approve A"}},
            {"id": "gate_b", "type": "human_gate", "config": {"prompt": "Approve B"}},
            {"id": "finish", "type": "transform", "config": {"set": {"finished": True}}},
        ],
        "edges": [
            {"source": "start", "target": "gate_a"},
            {"source": "start", "target": "gate_b"},
            {"source": "gate_a", "target": "finish"},
            {"source": "gate_b", "target": "finish"},
        ],
    }
    db_session.add(
        WorkflowDefinition(
            slug="parallel-gates-test",
            name="Parallel Gates Test",
            description="Verify parallel HUMAN_GATE approval flow",
            graph_json=json.dumps(graph),
        )
    )
    await db_session.commit()

    paused = await orchestrator.start_and_run(db_session, "parallel-gates-test", {})
    assert paused.status == RunStatus.WAITING_APPROVAL.value

    pending = list(
        (
            await db_session.execute(
                select(ApprovalRequest).where(
                    ApprovalRequest.run_id == paused.run_id,
                    ApprovalRequest.status == "pending",
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(pending) == 2

    still_waiting = await orchestrator.approve_run(db_session, paused.run_id, reviewer="lead-a")
    assert still_waiting.status == RunStatus.WAITING_APPROVAL.value

    finished = await orchestrator.approve_run(db_session, paused.run_id, reviewer="lead-b")
    assert finished.status == RunStatus.SUCCEEDED.value
    assert json.loads(finished.state_json)["finished"] is True


async def test_failed_sibling_wave_does_not_create_orphaned_approval(
    db_session: AsyncSession, orchestrator: DurableOrchestrator
) -> None:
    from chronograph.db.models import WorkflowDefinition

    graph = {
        "nodes": [
            {"id": "start", "type": "transform", "config": {"set": {"started": True}}},
            {"id": "gate_a", "type": "human_gate", "config": {"prompt": "Should not persist"}},
            {"id": "boom", "type": "http_tool", "config": {"tool": "http_probe"}},
        ],
        "edges": [
            {"source": "start", "target": "gate_a"},
            {"source": "start", "target": "boom"},
        ],
    }
    db_session.add(
        WorkflowDefinition(
            slug="gate-and-fail-test",
            name="Gate and Fail Test",
            description="Ensure failed sibling wave skips pending ApprovalRequest",
            graph_json=json.dumps(graph),
        )
    )
    await db_session.commit()

    failed = await orchestrator.start_and_run(
        db_session,
        "gate-and-fail-test",
        {"simulate_failure": True, "fail_node": "boom"},
    )
    assert failed.status == RunStatus.FAILED.value
    approvals = list(
        (
            await db_session.execute(
                select(ApprovalRequest).where(ApprovalRequest.run_id == failed.run_id)
            )
        )
        .scalars()
        .all()
    )
    assert approvals == []
    gate_step = (
        await db_session.execute(
            select(StepExecution).where(
                StepExecution.run_id == failed.run_id,
                StepExecution.node_id == "gate_a",
            )
        )
    ).scalar_one()
    assert gate_step.status == StepStatus.SKIPPED.value


async def test_downstream_failure_after_gate_approval_cancels_sibling_pending_gate(
    db_session: AsyncSession, orchestrator: DurableOrchestrator
) -> None:
    from chronograph.db.models import WorkflowDefinition

    graph = {
        "nodes": [
            {"id": "start", "type": "transform", "config": {"set": {"started": True}}},
            {"id": "gate_a", "type": "human_gate", "config": {"prompt": "Approve A"}},
            {"id": "gate_b", "type": "human_gate", "config": {"prompt": "Approve B"}},
            {"id": "boom", "type": "http_tool", "config": {"tool": "http_probe"}},
        ],
        "edges": [
            {"source": "start", "target": "gate_a"},
            {"source": "start", "target": "gate_b"},
            {"source": "gate_a", "target": "boom"},
        ],
    }
    db_session.add(
        WorkflowDefinition(
            slug="gate-sibling-fail-test",
            name="Gate Sibling Fail Test",
            description="Downstream failure cancels sibling pending approval",
            graph_json=json.dumps(graph),
        )
    )
    await db_session.commit()

    paused = await orchestrator.start_and_run(
        db_session,
        "gate-sibling-fail-test",
        {"simulate_failure": True, "fail_node": "boom"},
    )
    assert paused.status == RunStatus.WAITING_APPROVAL.value

    failed = await orchestrator.approve_run(db_session, paused.run_id, reviewer="lead-a")
    assert failed.status == RunStatus.FAILED.value
    pending_after = list(
        (
            await db_session.execute(
                select(ApprovalRequest).where(
                    ApprovalRequest.run_id == failed.run_id,
                    ApprovalRequest.status == "pending",
                )
            )
        )
        .scalars()
        .all()
    )
    assert pending_after == []


async def test_approve_and_reject_can_target_specific_parallel_gate(
    db_session: AsyncSession, orchestrator: DurableOrchestrator
) -> None:
    from chronograph.db.models import WorkflowDefinition

    graph = {
        "nodes": [
            {"id": "start", "type": "transform", "config": {"set": {"started": True}}},
            {"id": "gate_a", "type": "human_gate", "config": {"prompt": "Approve A"}},
            {"id": "gate_b", "type": "human_gate", "config": {"prompt": "Approve B"}},
            {"id": "finish", "type": "transform", "config": {"set": {"done": True}}},
        ],
        "edges": [
            {"source": "start", "target": "gate_a"},
            {"source": "start", "target": "gate_b"},
            {"source": "gate_a", "target": "finish"},
            {"source": "gate_b", "target": "finish"},
        ],
    }
    db_session.add(
        WorkflowDefinition(
            slug="parallel-target-gate-test",
            name="Parallel Target Gate Test",
            description="Verify node_id targeting on parallel gates",
            graph_json=json.dumps(graph),
        )
    )
    await db_session.commit()

    paused = await orchestrator.start_and_run(db_session, "parallel-target-gate-test", {})
    await orchestrator.approve_run(db_session, paused.run_id, reviewer="lead-b", node_id="gate_b")
    approvals = {
        a.node_id: a.status
        for a in (
            await db_session.execute(
                select(ApprovalRequest).where(ApprovalRequest.run_id == paused.run_id)
            )
        )
        .scalars()
        .all()
    }
    assert approvals == {"gate_a": "pending", "gate_b": "approved"}

    paused2 = await orchestrator.start_and_run(db_session, "parallel-target-gate-test", {})
    await orchestrator.reject_run(db_session, paused2.run_id, reviewer="lead-b", node_id="gate_b")
    approvals2 = {
        a.node_id: a.status
        for a in (
            await db_session.execute(
                select(ApprovalRequest).where(ApprovalRequest.run_id == paused2.run_id)
            )
        )
        .scalars()
        .all()
    }
    assert approvals2 == {"gate_a": "cancelled", "gate_b": "rejected"}


async def test_approve_run_keeps_pending_when_workflow_cannot_compile(
    db_session: AsyncSession, orchestrator: DurableOrchestrator
) -> None:
    import pytest

    from chronograph.db.models import WorkflowDefinition
    from chronograph.domain.errors import DAGValidationError

    paused = await orchestrator.start_and_run(
        db_session,
        "release-approval-pipeline",
        {
            "release_version": "v3.9.0",
            "environment": "prod",
            "commit_count": 3,
            "canary_healthy": True,
        },
    )
    assert paused.status == RunStatus.WAITING_APPROVAL.value

    wf = (
        await db_session.execute(
            select(WorkflowDefinition).where(WorkflowDefinition.slug == "release-approval-pipeline")
        )
    ).scalar_one()
    wf.graph_json = json.dumps(
        {
            "nodes": [
                {"id": "a", "type": "transform"},
                {"id": "b", "type": "transform"},
            ],
            "edges": [
                {"source": "a", "target": "b"},
                {"source": "b", "target": "a"},
            ],
        }
    )
    await db_session.commit()

    with pytest.raises(DAGValidationError):
        await orchestrator.approve_run(db_session, paused.run_id, reviewer="lead")

    await db_session.refresh(paused)
    assert paused.status == RunStatus.WAITING_APPROVAL.value
    approval = (
        await db_session.execute(
            select(ApprovalRequest).where(ApprovalRequest.run_id == paused.run_id)
        )
    ).scalar_one()
    assert approval.status == "pending"
