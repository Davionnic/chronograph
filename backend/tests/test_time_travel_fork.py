"""Tests for Time-Travel Fork prefix replay, state patching, lineage, and DLQ fork recovery."""

from __future__ import annotations

import json

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from chronograph.db.models import DeadLetterItem, ExecutionEvent, StepExecution
from chronograph.domain.enums import EventType, RunStatus, StepStatus
from chronograph.domain.errors import DAGValidationError
from chronograph.engine.orchestrator import DurableOrchestrator


async def test_time_travel_fork_replays_ancestors_at_zero_ms_and_flips_branch(
    db_session: AsyncSession, orchestrator: DurableOrchestrator
) -> None:
    # 1. High-risk parent run goes through security_lead_gate
    parent = await orchestrator.start_and_run(
        db_session,
        "pr-security-review",
        {
            "pr_number": 601,
            "repository": "core/auth-gateway",
            "files_changed": ["src/auth/jwt_middleware.py", "src/db/sql_queries.py"],
            "dependencies_changed": ["pyjwt==2.9.0", "cryptography==43.0.1"],
            "diff_summary": "Raw SQL lookup in auth middleware.",
            "has_tests": False,
        },
    )
    assert parent.status == RunStatus.WAITING_APPROVAL.value
    parent = await orchestrator.approve_run(db_session, parent.run_id, reviewer="sec-lead")
    assert parent.status == RunStatus.SUCCEEDED.value

    # 2. Fork from risk_router with composite_risk patched to 15 -> skips human gate!
    child = await orchestrator.fork_run(
        db_session,
        source_run_id=parent.run_id,
        from_node_id="risk_router",
        state_patch={"composite_risk": 15},
    )
    assert child.status == RunStatus.SUCCEEDED.value
    assert child.parent_run_id == parent.run_id
    assert child.forked_from_node == "risk_router"
    # Ancestors: ingest_pr, static_scan, llm_code_audit, dep_cve_check, risk_aggregator
    assert child.replayed_steps == 5
    assert child.executed_steps == 2  # risk_router + auto_approve_merge

    steps = {
        s.node_id: s
        for s in (
            await db_session.execute(
                select(StepExecution).where(StepExecution.run_id == child.run_id)
            )
        )
        .scalars()
        .all()
    }
    ancestors = (
        "ingest_pr",
        "static_scan",
        "llm_code_audit",
        "dep_cve_check",
        "risk_aggregator",
    )
    for ancestor in ancestors:
        assert steps[ancestor].status == StepStatus.REPLAYED.value
        assert steps[ancestor].replayed is True
        assert steps[ancestor].duration_ms == 0

    assert steps["risk_router"].status == StepStatus.SUCCEEDED.value
    assert steps["auto_approve_merge"].status == StepStatus.SUCCEEDED.value
    assert steps["security_lead_gate"].status == StepStatus.SKIPPED.value
    assert steps["release_advisory"].status == StepStatus.SKIPPED.value

    events = list(
        (
            await db_session.execute(
                select(ExecutionEvent)
                .where(ExecutionEvent.run_id == child.run_id)
                .order_by(ExecutionEvent.seq.asc())
            )
        )
        .scalars()
        .all()
    )
    assert events[0].event_type == EventType.RUN_FORKED.value
    replayed_events = [e for e in events if e.event_type == EventType.STEP_REPLAYED.value]
    assert len(replayed_events) == 5


async def test_time_travel_fork_mutates_downstream_llm_output_from_patched_state(
    db_session: AsyncSession, orchestrator: DurableOrchestrator
) -> None:
    parent = await orchestrator.start_and_run(
        db_session,
        "research-fanout-synthesis",
        {
            "topic": "Durable Multi-Agent Workflows",
            "focus": "cost analysis",
            "segment": "startups",
        },
    )
    assert parent.status == RunStatus.SUCCEEDED.value

    child = await orchestrator.fork_run(
        db_session,
        source_run_id=parent.run_id,
        from_node_id="executive_brief",
        state_patch={"focus": "zero-ms prefix replay", "composite_evidence_score": 96.0},
    )
    assert child.status == RunStatus.SUCCEEDED.value
    assert child.replayed_steps == 5
    assert child.executed_steps == 1

    child_state = json.loads(child.state_json)
    assert "zero-ms prefix replay" in child_state["executive_brief"]["headline"]
    assert child_state["executive_brief"]["verdict"] == "strong_invest"


async def test_time_travel_fork_preserves_bool_vs_int_state_changes(
    db_session: AsyncSession, orchestrator: DurableOrchestrator
) -> None:
    parent = await orchestrator.start_and_run(
        db_session,
        "research-fanout-synthesis",
        {"topic": "Strict Diff", "focus": "types", "segment": "enterprise"},
    )
    steps = list(
        (
            await db_session.execute(
                select(StepExecution).where(StepExecution.run_id == parent.run_id)
            )
        )
        .scalars()
        .all()
    )
    parse_step = next(s for s in steps if s.node_id == "parse_topic")
    before = json.loads(parse_step.input_snapshot_json)
    after = json.loads(parse_step.state_after_json)
    before["flag"] = 0
    after["flag"] = False
    parse_step.input_snapshot_json = json.dumps(before)
    parse_step.state_after_json = json.dumps(after)
    await db_session.commit()

    child = await orchestrator.fork_run(
        db_session,
        source_run_id=parent.run_id,
        from_node_id="executive_brief",
    )
    assert json.loads(child.state_json)["flag"] is False


async def test_chained_fork_preserves_ancestor_state_patch(
    db_session: AsyncSession, orchestrator: DurableOrchestrator
) -> None:
    gen0 = await orchestrator.start_and_run(
        db_session,
        "research-fanout-synthesis",
        {"topic": "Chained Fork", "focus": "base", "segment": "enterprise"},
    )
    gen1 = await orchestrator.fork_run(
        db_session,
        source_run_id=gen0.run_id,
        from_node_id="evidence_aggregator",
        state_patch={"focus": "gen1-patched", "composite_evidence_score": 97.0},
    )
    gen2 = await orchestrator.fork_run(
        db_session,
        source_run_id=gen1.run_id,
        from_node_id="executive_brief",
    )
    gen2_state = json.loads(gen2.state_json)
    assert gen2_state["focus"] == "gen1-patched"
    assert "gen1-patched" in gen2_state["executive_brief"]["headline"]


async def test_time_travel_fork_from_root_node_replays_zero_steps(
    db_session: AsyncSession, orchestrator: DurableOrchestrator
) -> None:
    parent = await orchestrator.start_and_run(
        db_session,
        "research-fanout-synthesis",
        {"topic": "Agents", "focus": "safety", "segment": "enterprise"},
    )
    child = await orchestrator.fork_run(
        db_session,
        source_run_id=parent.run_id,
        from_node_id="parse_topic",
        state_patch={"topic": "Auditable Agents"},
    )
    assert child.replayed_steps == 0
    assert child.executed_steps == 6
    assert json.loads(child.state_json)["topic"] == "Auditable Agents"


async def test_time_travel_fork_rejects_unknown_node_or_run(
    db_session: AsyncSession, orchestrator: DurableOrchestrator
) -> None:
    parent = await orchestrator.start_and_run(
        db_session,
        "research-fanout-synthesis",
        {"topic": "DAGs", "focus": "speed", "segment": "enterprise"},
    )
    with pytest.raises(DAGValidationError, match="unknown node 'nonexistent'"):
        await orchestrator.fork_run(db_session, parent.run_id, "nonexistent")

    with pytest.raises(DAGValidationError, match="not found"):
        await orchestrator.fork_run(db_session, "run-does-not-exist", "parse_topic")


async def test_dlq_retry_recovers_failed_run_via_time_travel_fork(
    db_session: AsyncSession, orchestrator: DurableOrchestrator
) -> None:
    failed = await orchestrator.start_and_run(
        db_session,
        "incident-escalation-triage",
        {
            "alert_id": "ALT-777",
            "service": "checkout-api",
            "region": "us-east-1",
            "error_rate_pct": 1.5,
            "customer_impact": False,
            "simulate_failure": True,
            "fail_node": "log_correlator",
        },
    )
    assert failed.status == RunStatus.FAILED.value

    dlq_item = (
        await db_session.execute(
            select(DeadLetterItem).where(DeadLetterItem.run_id == failed.run_id)
        )
    ).scalar_one()
    assert dlq_item.resolved is False

    recovered = await orchestrator.retry_dlq_item(db_session, dlq_item.id)
    assert recovered.status == RunStatus.SUCCEEDED.value
    assert recovered.parent_run_id == failed.run_id
    assert recovered.forked_from_node == "log_correlator"
    assert recovered.replayed_steps == 1  # parse_alert replayed @ 0ms!

    await db_session.refresh(dlq_item)
    assert dlq_item.resolved is True
    assert dlq_item.resolved_at is not None


async def test_chained_time_travel_fork_preserves_lineage(
    db_session: AsyncSession, orchestrator: DurableOrchestrator
) -> None:
    gen0 = await orchestrator.start_and_run(
        db_session,
        "research-fanout-synthesis",
        {"topic": "Gen0", "focus": "base", "segment": "enterprise"},
    )
    gen1 = await orchestrator.fork_run(
        db_session,
        source_run_id=gen0.run_id,
        from_node_id="evidence_aggregator",
        state_patch={"focus": "gen1-replay"},
    )
    gen2 = await orchestrator.fork_run(
        db_session,
        source_run_id=gen1.run_id,
        from_node_id="executive_brief",
        state_patch={"focus": "gen2-replay"},
    )
    assert gen1.parent_run_id == gen0.run_id
    assert gen2.parent_run_id == gen1.run_id
    assert gen2.replayed_steps == 5
    assert json.loads(gen2.state_json)["focus"] == "gen2-replay"


async def test_fork_run_does_not_leak_non_ancestor_sibling_state(
    db_session: AsyncSession, orchestrator: DurableOrchestrator
) -> None:
    parent = await orchestrator.start_and_run(
        db_session,
        "research-fanout-synthesis",
        {"topic": "Sibling Isolation", "focus": "fault tolerance", "segment": "enterprise"},
    )
    assert parent.status == RunStatus.SUCCEEDED.value

    # Fork from evidence_aggregator; replayed sibling steps stay isolated in state_after_json
    steps = {
        s.node_id: s
        for s in (
            await db_session.execute(
                select(StepExecution).where(StepExecution.run_id == parent.run_id)
            )
        )
        .scalars()
        .all()
    }
    lit_after = json.loads(steps["literature_agent"].state_after_json)
    bench_after = json.loads(steps["benchmark_collector"].state_after_json)
    market_after = json.loads(steps["market_signals_agent"].state_after_json)
    assert "benchmark_collector" not in lit_after
    assert "market_signals_agent" not in lit_after
    assert "literature_agent" not in bench_after
    assert "literature_agent" not in market_after

    # Build a synthetic workflow with start -> [branch_a, branch_b], branch_a -> after_a
    from chronograph.db.models import WorkflowDefinition

    graph = {
        "nodes": [
            {"id": "start", "type": "transform", "config": {"set": {"started": True}}},
            {"id": "branch_a", "type": "transform", "config": {"set": {"only_a": "yes"}}},
            {"id": "branch_b", "type": "transform", "config": {"set": {"only_b": "secret"}}},
            {"id": "after_a", "type": "transform", "config": {"set": {"done_a": True}}},
        ],
        "edges": [
            {"source": "start", "target": "branch_a"},
            {"source": "start", "target": "branch_b"},
            {"source": "branch_a", "target": "after_a"},
        ],
    }
    wf = WorkflowDefinition(
        slug="sibling-isolation-test",
        name="Sibling Isolation Test",
        description="Test fork isolation between sibling branches",
        graph_json=json.dumps(graph),
    )
    db_session.add(wf)
    await db_session.commit()

    src = await orchestrator.start_and_run(db_session, "sibling-isolation-test", {})
    assert src.status == RunStatus.SUCCEEDED.value
    src_state = json.loads(src.state_json)
    assert src_state["only_a"] == "yes"
    assert src_state["only_b"] == "secret"

    child = await orchestrator.fork_run(
        db_session, source_run_id=src.run_id, from_node_id="after_a"
    )
    assert child.status == RunStatus.SUCCEEDED.value
    child_steps = {
        s.node_id: s
        for s in (
            await db_session.execute(
                select(StepExecution).where(StepExecution.run_id == child.run_id)
            )
        )
        .scalars()
        .all()
    }
    # after_a runs in the child's first wave using only reconstructed ancestor state (not branch_b).
    after_a_input = json.loads(child_steps["after_a"].input_snapshot_json)
    assert after_a_input["only_a"] == "yes"
    assert "only_b" not in after_a_input


async def test_fork_run_after_approved_gate_excludes_parallel_sibling_state(
    db_session: AsyncSession, orchestrator: DurableOrchestrator
) -> None:
    from chronograph.db.models import WorkflowDefinition

    graph = {
        "nodes": [
            {"id": "start", "type": "transform", "config": {"set": {"root": True}}},
            {"id": "gate", "type": "human_gate", "config": {"prompt": "Approve?"}},
            {"id": "sibling", "type": "transform", "config": {"set": {"sibling_secret": "nope"}}},
            {"id": "after_gate", "type": "transform", "config": {"set": {"finished": True}}},
        ],
        "edges": [
            {"source": "start", "target": "gate"},
            {"source": "start", "target": "sibling"},
            {"source": "gate", "target": "after_gate"},
        ],
    }
    wf = WorkflowDefinition(
        slug="gate-sibling-isolation-test",
        name="Gate Sibling Isolation Test",
        description="Approved human gate must not absorb sibling outputs on fork",
        graph_json=json.dumps(graph),
    )
    db_session.add(wf)
    await db_session.commit()

    paused = await orchestrator.start_and_run(db_session, wf.slug, {})
    assert paused.status == RunStatus.WAITING_APPROVAL.value

    src = await orchestrator.approve_run(
        db_session, paused.run_id, reviewer="reviewer-a", comment="ok"
    )
    assert src.status == RunStatus.SUCCEEDED.value

    child = await orchestrator.fork_run(
        db_session, source_run_id=src.run_id, from_node_id="after_gate"
    )
    child_steps = {
        s.node_id: s
        for s in (
            await db_session.execute(
                select(StepExecution).where(StepExecution.run_id == child.run_id)
            )
        )
        .scalars()
        .all()
    }
    after_input = json.loads(child_steps["after_gate"].input_snapshot_json)
    assert after_input["approved_by"] == "reviewer-a"
    assert after_input["gate"]["decision"] == "approved"
    assert "sibling_secret" not in after_input
