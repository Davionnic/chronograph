"""Pydantic v2 schemas for analytics overview metrics and node executor registry."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from chronograph.domain.enums import NodeType


class WorkflowRunCountRead(BaseModel):
    """Per-workflow execution breakdown for analytics charts."""

    workflow_slug: str
    total: int
    succeeded: int
    failed: int
    forked: int


class OverviewMetricsRead(BaseModel):
    """Top-level orchestrator telemetry and replay savings metrics."""

    total_workflows: int
    total_runs: int
    succeeded_runs: int
    failed_runs: int
    waiting_approval_runs: int
    forked_runs: int
    pending_approvals: int
    unresolved_dlq: int
    total_steps_executed: int
    total_steps_replayed: int
    replay_savings_pct: float
    avg_run_duration_ms: float
    llm_provider: str
    status_breakdown: dict[str, int] = Field(default_factory=dict)
    workflow_run_counts: list[WorkflowRunCountRead] = Field(default_factory=list)


class ExecutorInfoRead(BaseModel):
    """Documentation metadata for a registered ChronoGraph node executor."""

    node_type: NodeType
    display_name: str
    category: str
    description: str
    config_schema: dict[str, Any] = Field(default_factory=dict)
    sandbox_helpers: list[str] = Field(default_factory=list)
    example_yaml: str
