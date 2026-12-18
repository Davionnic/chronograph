"""Core domain enumerations for ChronoGraph workflows, runs, steps, and events."""

from __future__ import annotations

from enum import StrEnum


class NodeType(StrEnum):
    """Supported executable node kinds inside a ChronoGraph DAG."""

    LLM_AGENT = "llm_agent"
    TRANSFORM = "transform"
    HTTP_TOOL = "http_tool"
    ROUTER_BRANCH = "router_branch"
    HUMAN_GATE = "human_gate"
    AGGREGATOR = "aggregator"


class RunStatus(StrEnum):
    """Lifecycle states of a durable workflow run."""

    PENDING = "pending"
    RUNNING = "running"
    WAITING_APPROVAL = "waiting_approval"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class StepStatus(StrEnum):
    """Lifecycle states of an individual node execution checkpoint."""

    PENDING = "pending"
    RUNNING = "running"
    RETRYING = "retrying"
    WAITING_APPROVAL = "waiting_approval"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    SKIPPED = "skipped"
    REPLAYED = "replayed"


class EventType(StrEnum):
    """Append-only event log event types."""

    RUN_STARTED = "run_started"
    STEP_STARTED = "step_started"
    STEP_RETRYING = "step_retrying"
    STEP_SUCCEEDED = "step_succeeded"
    STEP_FAILED = "step_failed"
    STEP_REPLAYED = "step_replayed"
    APPROVAL_REQUESTED = "approval_requested"
    APPROVAL_GRANTED = "approval_granted"
    APPROVAL_REJECTED = "approval_rejected"
    RUN_FORKED = "run_forked"
    RUN_COMPLETED = "run_completed"
    RUN_FAILED = "run_failed"
