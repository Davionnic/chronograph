"""Pydantic v2 schemas for workflow runs, checkpoints, events, forks, approvals, and DLQ."""

from __future__ import annotations

import math
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field, field_validator

from chronograph.domain.enums import EventType, NodeType, RunStatus, StepStatus
from chronograph.schemas.workflow import DAGLayoutRead


def _assert_finite(value: Any) -> Any:
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("Non-finite float values (NaN, Infinity) are not allowed.")
    if isinstance(value, dict):
        for v in value.values():
            _assert_finite(v)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _assert_finite(item)
    return value


class StateChangeRead(BaseModel):
    """Before/after values for a mutated top-level state key."""

    before: Any
    after: Any


class StateDiffRead(BaseModel):
    """Structured state diff comparing state before vs after a checkpoint or fork."""

    added: dict[str, Any] = Field(default_factory=dict)
    removed: dict[str, Any] = Field(default_factory=dict)
    changed: dict[str, StateChangeRead] = Field(default_factory=dict)


class RunCreateRequest(BaseModel):
    """Request payload to start a durable workflow run."""

    workflow_slug: str = Field(min_length=1, max_length=120)
    input_data: dict[str, Any] = Field(default_factory=dict)

    @field_validator("input_data")
    @classmethod
    def _validate_finite_input(cls, value: dict[str, Any]) -> dict[str, Any]:
        _assert_finite(value)
        return value


class ForkRunRequest(BaseModel):
    """Request payload to time-travel fork a run from a target node with state overrides."""

    from_node_id: str = Field(min_length=1, max_length=120)
    state_patch: dict[str, Any] = Field(default_factory=dict)

    @field_validator("state_patch")
    @classmethod
    def _validate_finite_patch(cls, value: dict[str, Any]) -> dict[str, Any]:
        _assert_finite(value)
        return value


class ApprovalDecisionRequest(BaseModel):
    """Human reviewer decision payload for approving or rejecting a paused gate."""

    reviewer: str = Field(default="platform-reviewer", min_length=1, max_length=120)
    comment: str = Field(default="", max_length=1000)
    node_id: str | None = Field(default=None, min_length=1, max_length=120)
    state_patch: dict[str, Any] = Field(default_factory=dict)

    @field_validator("state_patch")
    @classmethod
    def _validate_finite_patch(cls, value: dict[str, Any]) -> dict[str, Any]:
        _assert_finite(value)
        return value


class DLQRetryRequest(BaseModel):
    """Request payload to recover a Dead-Letter Queue item via time-travel fork."""

    state_patch: dict[str, Any] = Field(default_factory=dict)

    @field_validator("state_patch")
    @classmethod
    def _validate_finite_patch(cls, value: dict[str, Any]) -> dict[str, Any]:
        _assert_finite(value)
        return value


class StepExecutionRead(BaseModel):
    """Detailed node execution checkpoint with input/output snapshots and state diff."""

    id: int
    run_id: str
    node_id: str
    node_type: NodeType
    status: StepStatus
    attempt: int
    input_snapshot: dict[str, Any] = Field(default_factory=dict)
    output_snapshot: dict[str, Any] = Field(default_factory=dict)
    state_after: dict[str, Any] = Field(default_factory=dict)
    state_diff: StateDiffRead = Field(default_factory=StateDiffRead)
    duration_ms: int
    replayed: bool
    error_message: str | None = None
    started_at: datetime
    finished_at: datetime | None = None


class ExecutionEventRead(BaseModel):
    """Immutable append-only execution event entry."""

    id: int
    run_id: str
    seq: int
    event_type: EventType
    node_id: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class ApprovalRequestRead(BaseModel):
    """Human-in-the-Loop gate request record."""

    id: int
    run_id: str
    workflow_slug: str
    node_id: str
    prompt: str
    state_preview: dict[str, Any] = Field(default_factory=dict)
    status: str
    reviewer: str | None = None
    comment: str | None = None
    created_at: datetime
    resolved_at: datetime | None = None


class DeadLetterItemRead(BaseModel):
    """Dead-Letter Queue failed step item."""

    id: int
    run_id: str
    workflow_slug: str
    node_id: str
    attempts: int
    error_message: str
    payload: dict[str, Any] = Field(default_factory=dict)
    resolved: bool
    created_at: datetime
    resolved_at: datetime | None = None


class RunSummaryRead(BaseModel):
    """Compact run summary for list and lineage navigation."""

    run_id: str
    workflow_slug: str
    status: RunStatus
    parent_run_id: str | None = None
    forked_from_node: str | None = None
    total_duration_ms: int
    replayed_steps: int
    executed_steps: int
    error_message: str | None = None
    created_at: datetime
    updated_at: datetime


class RunDetailRead(BaseModel):
    """Comprehensive run debugger response with DAG layout, checkpoints, events, and diffs."""

    run_id: str
    workflow_slug: str
    status: RunStatus
    input_data: dict[str, Any] = Field(default_factory=dict)
    state: dict[str, Any] = Field(default_factory=dict)
    output: dict[str, Any] | None = None
    parent_run_id: str | None = None
    forked_from_node: str | None = None
    total_duration_ms: int
    replayed_steps: int
    executed_steps: int
    error_message: str | None = None
    created_at: datetime
    updated_at: datetime
    layout: DAGLayoutRead
    steps: list[StepExecutionRead] = Field(default_factory=list)
    events: list[ExecutionEventRead] = Field(default_factory=list)
    approvals: list[ApprovalRequestRead] = Field(default_factory=list)
    state_diff_from_parent: StateDiffRead | None = None
