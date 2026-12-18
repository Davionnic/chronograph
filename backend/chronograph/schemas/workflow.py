"""Pydantic v2 schemas for workflow definitions, validation, and SVG DAG layouts."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from chronograph.domain.enums import NodeType


class RetryPolicySchema(BaseModel):
    """Per-node retry policy schema."""

    max_retries: int = Field(default=3, ge=0, le=10)
    base_backoff_ms: int = Field(default=40, ge=0, le=10_000)


class NodeSpecRead(BaseModel):
    """Serialized node specification."""

    id: str
    node_type: NodeType
    label: str
    config: dict[str, Any] = Field(default_factory=dict)
    retry_policy: RetryPolicySchema | None = None


class EdgeSpecRead(BaseModel):
    """Serialized directed edge specification."""

    source: str
    target: str
    condition: str | None = None
    label: str = ""


class WorkflowGraphRead(BaseModel):
    """Serialized workflow graph nodes and edges."""

    nodes: list[NodeSpecRead]
    edges: list[EdgeSpecRead]


class LayoutNodeRead(BaseModel):
    """DAG node enriched with deterministic SVG coordinates and layer/row rank."""

    id: str
    label: str
    node_type: NodeType
    layer: int
    row: int
    x: float
    y: float
    config: dict[str, Any] = Field(default_factory=dict)
    retry_policy: RetryPolicySchema | None = None


class LayoutEdgeRead(BaseModel):
    """DAG edge metadata for SVG Bezier curve rendering."""

    source: str
    target: str
    condition: str | None = None
    label: str = ""


class DAGLayoutRead(BaseModel):
    """Computed deterministic SVG canvas layout for a compiled workflow DAG."""

    width: float
    height: float
    layer_count: int
    nodes: list[LayoutNodeRead]
    edges: list[LayoutEdgeRead]


class WorkflowCreateRequest(BaseModel):
    """Request body for registering or updating a workflow from YAML or JSON graph."""

    slug: str | None = Field(default=None, min_length=2, max_length=120)
    name: str | None = Field(default=None, max_length=200)
    description: str | None = None
    yaml_source: str | None = None
    graph: dict[str, Any] | None = None


class WorkflowValidateRequest(BaseModel):
    """Request body for validating a YAML or JSON workflow DAG without persisting."""

    yaml_source: str | None = None
    graph: dict[str, Any] | None = None


class WorkflowValidateResponse(BaseModel):
    """Validation result including cycle errors, topological layers, and SVG preview layout."""

    valid: bool
    errors: list[str] = Field(default_factory=list)
    node_count: int = 0
    edge_count: int = 0
    layers: list[list[str]] = Field(default_factory=list)
    layout: DAGLayoutRead | None = None


class WorkflowSummaryRead(BaseModel):
    """Compact workflow summary for list views."""

    slug: str
    name: str
    description: str
    version: int
    is_active: bool
    node_count: int
    edge_count: int
    layer_count: int
    created_at: datetime
    updated_at: datetime


class WorkflowDetailRead(BaseModel):
    """Full workflow definition including YAML blueprint, graph spec, and SVG layout."""

    slug: str
    name: str
    description: str
    version: int
    is_active: bool
    yaml_source: str
    graph: WorkflowGraphRead
    layout: DAGLayoutRead
    default_input: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime
    updated_at: datetime
