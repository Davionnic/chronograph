"""Core immutable dataclasses describing compiled DAG topologies and node results."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from chronograph.domain.enums import NodeType
from chronograph.domain.errors import (
    ChronoGraphError,
    DAGCycleError,
    DAGValidationError,
    NodeExecutionError,
    SandboxViolationError,
)

__all__ = [
    "ChronoGraphError",
    "DAGCycleError",
    "DAGValidationError",
    "SandboxViolationError",
    "NodeExecutionError",
    "RetryPolicy",
    "NodeSpec",
    "EdgeSpec",
    "WorkflowGraphSpec",
    "NodeLayout",
    "CompiledDAG",
    "NodeResult",
]


@dataclass(frozen=True)
class RetryPolicy:
    """Retry configuration for an individual node."""

    max_retries: int = 3
    base_backoff_ms: int = 40


@dataclass(frozen=True)
class NodeSpec:
    """Declarative specification for a single DAG node."""

    id: str
    node_type: NodeType
    label: str = ""
    config: dict[str, Any] = field(default_factory=dict)
    retry_policy: RetryPolicy | None = None

    @property
    def display_label(self) -> str:
        return self.label or self.id.replace("_", " ").title()


@dataclass(frozen=True)
class EdgeSpec:
    """Directed dependency edge between two DAG nodes with optional route condition."""

    source: str
    target: str
    condition: str | None = None
    label: str = ""


@dataclass(frozen=True)
class WorkflowGraphSpec:
    """Validated workflow graph specification."""

    nodes: list[NodeSpec]
    edges: list[EdgeSpec]
    slug: str = ""
    name: str = ""
    description: str = ""
    default_input: dict[str, Any] = field(default_factory=dict)

    def node_map(self) -> dict[str, NodeSpec]:
        return {node.id: node for node in self.nodes}


@dataclass(frozen=True)
class NodeLayout:
    """Deterministic canvas coordinates for rendering a node on the SVG DAG canvas."""

    node_id: str
    layer: int
    row: int
    x: float
    y: float


@dataclass(frozen=True)
class CompiledDAG:
    """Topologically sorted DAG with adjacency maps, layers, and SVG coordinates."""

    spec: WorkflowGraphSpec
    nodes_by_id: dict[str, NodeSpec]
    topological_order: list[str]
    layers: list[list[str]]
    node_ranks: dict[str, int]
    adjacency: dict[str, list[EdgeSpec]]
    predecessors: dict[str, list[EdgeSpec]]
    layouts: dict[str, NodeLayout]
    canvas_width: float
    canvas_height: float

    def ancestors(self, node_id: str) -> set[str]:
        """Return the set of all strict transitive upstream predecessors of node_id."""
        if node_id not in self.nodes_by_id:
            raise DAGValidationError(f"Unknown node_id '{node_id}' in workflow DAG.")
        visited: set[str] = set()
        stack: list[str] = [edge.source for edge in self.predecessors.get(node_id, [])]
        while stack:
            current = stack.pop()
            if current in visited:
                continue
            visited.add(current)
            for edge in self.predecessors.get(current, []):
                if edge.source not in visited:
                    stack.append(edge.source)
        return visited

    def descendants(self, node_id: str) -> set[str]:
        """Return the set of all strict transitive downstream nodes from node_id."""
        if node_id not in self.nodes_by_id:
            raise DAGValidationError(f"Unknown node_id '{node_id}' in workflow DAG.")
        visited: set[str] = set()
        stack: list[str] = [edge.target for edge in self.adjacency.get(node_id, [])]
        while stack:
            current = stack.pop()
            if current in visited:
                continue
            visited.add(current)
            for edge in self.adjacency.get(current, []):
                if edge.target not in visited:
                    stack.append(edge.target)
        return visited


@dataclass
class NodeResult:
    """Execution output returned by a node executor handler."""

    output: dict[str, Any] = field(default_factory=dict)
    state_updates: dict[str, Any] = field(default_factory=dict)
    selected_targets: list[str] | None = None
    pause_for_approval: bool = False
    approval_prompt: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
