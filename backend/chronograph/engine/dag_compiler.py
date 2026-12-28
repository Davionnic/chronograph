"""DAG parser, Kahn topological compiler, cycle detector, and SVG layout calculator."""

from __future__ import annotations

from collections import deque
from typing import Any

import yaml

from chronograph.domain.enums import NodeType
from chronograph.domain.errors import DAGCycleError, DAGValidationError, SandboxViolationError
from chronograph.domain.types import (
    CompiledDAG,
    EdgeSpec,
    NodeLayout,
    NodeSpec,
    RetryPolicy,
    WorkflowGraphSpec,
)
from chronograph.engine.sandbox import SafeExpressionEvaluator
from chronograph.schemas.workflow import (
    DAGLayoutRead,
    EdgeSpecRead,
    LayoutEdgeRead,
    LayoutNodeRead,
    NodeSpecRead,
    RetryPolicySchema,
    WorkflowGraphRead,
)

NODE_WIDTH = 210.0
NODE_HEIGHT = 84.0
LAYER_GAP_X = 270.0
ROW_GAP_Y = 128.0
PADDING_X = 80.0
PADDING_Y = 76.0


def _opt_str(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _parse_retry_value(value: Any, node_id: str, field: str, upper: int) -> int:
    """Parse one retry_policy field, rejecting values the API response schema cannot serialize."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise DAGValidationError(
            f"Node '{node_id}' retry_policy.{field} must be an integer, got {value!r}."
        )
    if not 0 <= value <= upper:
        raise DAGValidationError(
            f"Node '{node_id}' retry_policy.{field} must be between 0 and {upper}, got {value}."
        )
    return value


def parse_workflow_yaml(yaml_text: str) -> WorkflowGraphSpec:
    """Parse a YAML workflow blueprint into a WorkflowGraphSpec."""
    if not yaml_text or not yaml_text.strip():
        raise DAGValidationError("Workflow YAML source is empty.")
    try:
        raw = yaml.safe_load(yaml_text)
    except yaml.YAMLError as exc:
        raise DAGValidationError(f"Invalid YAML syntax: {exc}") from exc
    if not isinstance(raw, dict):
        raise DAGValidationError("Workflow YAML root must be a mapping object.")
    return parse_workflow_dict(raw)


def parse_workflow_dict(raw: dict[str, Any]) -> WorkflowGraphSpec:
    """Parse a Python dictionary (from JSON or YAML) into a WorkflowGraphSpec."""
    if not isinstance(raw, dict):
        raise DAGValidationError("Workflow specification must be a JSON object.")

    raw_graph = raw.get("graph")
    graph_section: dict[str, Any] = raw_graph if isinstance(raw_graph, dict) else raw
    raw_nodes = graph_section.get("nodes")
    raw_edges = graph_section.get("edges", [])

    if not isinstance(raw_nodes, list) or len(raw_nodes) == 0:
        raise DAGValidationError("Workflow must define a non-empty 'nodes' list.")
    if not isinstance(raw_edges, list):
        raise DAGValidationError("Workflow 'edges' must be a list.")

    nodes: list[NodeSpec] = []
    seen_ids: set[str] = set()
    for idx, item in enumerate(raw_nodes):
        if not isinstance(item, dict):
            raise DAGValidationError(f"Node entry at index {idx} must be an object.")
        raw_id = item.get("id")
        if raw_id is None or isinstance(raw_id, bool):
            raise DAGValidationError(f"Node at index {idx} is missing a non-empty 'id'.")
        node_id = str(raw_id).strip()
        if not node_id:
            raise DAGValidationError(f"Node at index {idx} is missing a non-empty 'id'.")
        if node_id in seen_ids:
            raise DAGValidationError(f"Duplicate node id '{node_id}' in workflow.")
        seen_ids.add(node_id)

        raw_type = item.get("node_type") or item.get("type")
        if not raw_type:
            raise DAGValidationError(f"Node '{node_id}' is missing 'node_type'.")
        try:
            node_type = NodeType(str(raw_type))
        except ValueError as exc:
            valid = ", ".join(t.value for t in NodeType)
            raise DAGValidationError(
                f"Node '{node_id}' has unsupported node_type '{raw_type}'. Valid types: {valid}."
            ) from exc

        raw_config = item.get("config")
        if raw_config is None:
            config: dict[str, Any] = {}
        elif isinstance(raw_config, dict):
            config = raw_config
        else:
            raise DAGValidationError(f"Node '{node_id}' config must be a mapping.")

        retry_policy: RetryPolicy | None = None
        raw_retry = item.get("retry_policy")
        if raw_retry is not None:
            if not isinstance(raw_retry, dict):
                raise DAGValidationError(f"Node '{node_id}' retry_policy must be a mapping.")
            max_retries = _parse_retry_value(
                raw_retry.get("max_retries", 3), node_id, "max_retries", 10
            )
            base_backoff_ms = _parse_retry_value(
                raw_retry.get("base_backoff_ms", 40), node_id, "base_backoff_ms", 10_000
            )
            retry_policy = RetryPolicy(
                max_retries=max_retries,
                base_backoff_ms=base_backoff_ms,
            )

        nodes.append(
            NodeSpec(
                id=node_id,
                node_type=node_type,
                label=_opt_str(item.get("label")),
                config=dict(config),
                retry_policy=retry_policy,
            )
        )

    edges: list[EdgeSpec] = []
    seen_edges: set[tuple[str, str]] = set()
    for idx, item in enumerate(raw_edges):
        if not isinstance(item, dict):
            raise DAGValidationError(f"Edge entry at index {idx} must be an object.")
        raw_source = item["source"] if "source" in item else item.get("from")
        raw_target = item["target"] if "target" in item else item.get("to")
        if raw_source is not None and not isinstance(raw_source, str):
            raise DAGValidationError(f"Edge at index {idx} has non-string 'source'.")
        if raw_target is not None and not isinstance(raw_target, str):
            raise DAGValidationError(f"Edge at index {idx} has non-string 'target'.")
        source = (raw_source or "").strip()
        target = (raw_target or "").strip()
        if not source or not target:
            raise DAGValidationError(f"Edge at index {idx} must specify 'source' and 'target'.")
        if source not in seen_ids:
            raise DAGValidationError(f"Edge references unknown source node '{source}'.")
        if target not in seen_ids:
            raise DAGValidationError(f"Edge references unknown target node '{target}'.")
        if source == target:
            raise DAGCycleError(
                f"Self-loop cycle detected on node '{source}'.",
                cycle_nodes=[source],
            )
        pair = (source, target)
        if pair in seen_edges:
            raise DAGValidationError(f"Duplicate edge '{source} -> {target}'.")
        seen_edges.add(pair)

        raw_condition = item.get("condition")
        if raw_condition is not None and not isinstance(raw_condition, str):
            raise DAGValidationError(f"Edge '{source} -> {target}' condition must be a string.")
        condition = raw_condition.strip() if isinstance(raw_condition, str) else None
        if condition == "":
            condition = None

        edges.append(
            EdgeSpec(
                source=source,
                target=target,
                condition=condition,
                label=_opt_str(item.get("label")),
            )
        )

    raw_default_input = raw.get("default_input")
    if raw_default_input is None:
        default_input: dict[str, Any] = {}
    elif isinstance(raw_default_input, dict):
        default_input = raw_default_input
    else:
        raise DAGValidationError("'default_input' must be an object if provided.")

    return WorkflowGraphSpec(
        nodes=nodes,
        edges=edges,
        slug=_opt_str(raw.get("slug")),
        name=_opt_str(raw.get("name")),
        description=_opt_str(raw.get("description")),
        default_input=dict(default_input),
    )


def compile_dag(spec_or_raw: WorkflowGraphSpec | dict[str, Any] | str) -> CompiledDAG:
    """Validate and compile a workflow into topological layers and deterministic SVG layout."""
    if isinstance(spec_or_raw, str):
        spec = parse_workflow_yaml(spec_or_raw)
    elif isinstance(spec_or_raw, dict):
        spec = parse_workflow_dict(spec_or_raw)
    else:
        spec = spec_or_raw

    nodes_by_id = spec.node_map()
    if len(nodes_by_id) != len(spec.nodes):
        raise DAGValidationError("Duplicate node IDs detected in workflow spec.")

    adjacency: dict[str, list[EdgeSpec]] = {n.id: [] for n in spec.nodes}
    predecessors: dict[str, list[EdgeSpec]] = {n.id: [] for n in spec.nodes}
    in_degree: dict[str, int] = {n.id: 0 for n in spec.nodes}
    node_order_index: dict[str, int] = {n.id: i for i, n in enumerate(spec.nodes)}

    evaluator = SafeExpressionEvaluator()
    for node in spec.nodes:
        if node.node_type == NodeType.TRANSFORM:
            exprs = node.config.get("expressions")
            if exprs is not None and not isinstance(exprs, dict):
                raise DAGValidationError(
                    f"Node '{node.id}' 'expressions' must be a mapping."
                )
            if isinstance(exprs, dict):
                for key, expr in exprs.items():
                    if not isinstance(expr, str):
                        raise DAGValidationError(
                            f"Node '{node.id}' expression '{key}' must be a string."
                        )
                    try:
                        evaluator.validate(expr)
                    except SandboxViolationError as exc:
                        raise DAGValidationError(
                            f"Node '{node.id}' has invalid expression '{key}': {exc}"
                        ) from exc
        elif node.node_type == NodeType.AGGREGATOR:
            formula = node.config.get("formula")
            if formula is not None and not isinstance(formula, str):
                raise DAGValidationError(
                    f"Node '{node.id}' aggregator 'formula' must be a string."
                )
            if isinstance(formula, str) and formula.strip():
                try:
                    evaluator.validate(formula)
                except SandboxViolationError as exc:
                    raise DAGValidationError(
                        f"Node '{node.id}' has invalid aggregator formula: {exc}"
                    ) from exc

    seen_edges: set[tuple[str, str]] = set()
    for edge in spec.edges:
        if edge.condition and edge.condition.lower() != "default":
            try:
                evaluator.validate(edge.condition)
            except SandboxViolationError as exc:
                raise DAGValidationError(
                    f"Edge '{edge.source} -> {edge.target}' has invalid condition: {exc}"
                ) from exc
        if edge.source not in nodes_by_id or edge.target not in nodes_by_id:
            raise DAGValidationError(
                f"Edge '{edge.source} -> {edge.target}' references an undefined node."
            )
        if edge.source == edge.target:
            raise DAGCycleError(
                f"Self-loop cycle detected on node '{edge.source}'.",
                cycle_nodes=[edge.source],
            )
        pair = (edge.source, edge.target)
        if pair in seen_edges:
            raise DAGValidationError(f"Duplicate edge '{edge.source} -> {edge.target}'.")
        seen_edges.add(pair)
        adjacency[edge.source].append(edge)
        predecessors[edge.target].append(edge)
        in_degree[edge.target] += 1

    # Kahn's algorithm with longest-path rank computation for crisp layered visualization.
    initial_ready = [n.id for n in spec.nodes if in_degree[n.id] == 0]
    queue: deque[str] = deque(initial_ready)
    topo_order: list[str] = []
    node_ranks: dict[str, int] = {nid: 0 for nid in initial_ready}

    while queue:
        current = queue.popleft()
        topo_order.append(current)
        current_rank = node_ranks[current]
        for edge in adjacency[current]:
            target = edge.target
            candidate_rank = current_rank + 1
            if candidate_rank > node_ranks.get(target, 0):
                node_ranks[target] = candidate_rank
            in_degree[target] -= 1
            if in_degree[target] == 0:
                queue.append(target)

    if len(topo_order) != len(spec.nodes):
        cycle_nodes = [nid for nid, deg in in_degree.items() if deg > 0]
        joined = ", ".join(cycle_nodes)
        raise DAGCycleError(
            f"Cycle detected in workflow DAG involving nodes: {joined}",
            cycle_nodes=cycle_nodes,
        )

    max_rank = max(node_ranks.values(), default=0)
    layers: list[list[str]] = [[] for _ in range(max_rank + 1)]
    for node_id in topo_order:
        layers[node_ranks[node_id]].append(node_id)

    # Stabilize vertical ordering inside each layer using original spec order.
    for layer in layers:
        layer.sort(key=lambda nid: node_order_index[nid])

    max_rows = max((len(layer) for layer in layers), default=1)
    canvas_width = PADDING_X * 2 + max(len(layers) - 1, 0) * LAYER_GAP_X + NODE_WIDTH
    canvas_height = PADDING_Y * 2 + max(max_rows - 1, 0) * ROW_GAP_Y + NODE_HEIGHT

    layouts: dict[str, NodeLayout] = {}
    for layer_idx, layer_nodes in enumerate(layers):
        layer_span_y = (len(layer_nodes) - 1) * ROW_GAP_Y + NODE_HEIGHT
        start_y = (canvas_height - layer_span_y) / 2.0
        x_coord = PADDING_X + layer_idx * LAYER_GAP_X
        for row_idx, node_id in enumerate(layer_nodes):
            y_coord = start_y + row_idx * ROW_GAP_Y
            layouts[node_id] = NodeLayout(
                node_id=node_id,
                layer=layer_idx,
                row=row_idx,
                x=round(x_coord, 1),
                y=round(y_coord, 1),
            )

    return CompiledDAG(
        spec=spec,
        nodes_by_id=nodes_by_id,
        topological_order=topo_order,
        layers=layers,
        node_ranks=node_ranks,
        adjacency=adjacency,
        predecessors=predecessors,
        layouts=layouts,
        canvas_width=round(canvas_width, 1),
        canvas_height=round(canvas_height, 1),
    )


def spec_to_graph_dict(spec: WorkflowGraphSpec) -> dict[str, Any]:
    """Serialize a WorkflowGraphSpec into a canonical JSON-compatible dictionary."""
    return {
        "nodes": [
            {
                "id": node.id,
                "node_type": node.node_type.value,
                "label": node.display_label,
                "config": node.config,
                "retry_policy": (
                    {
                        "max_retries": node.retry_policy.max_retries,
                        "base_backoff_ms": node.retry_policy.base_backoff_ms,
                    }
                    if node.retry_policy is not None
                    else None
                ),
            }
            for node in spec.nodes
        ],
        "edges": [
            {
                "source": edge.source,
                "target": edge.target,
                "condition": edge.condition,
                "label": edge.label,
            }
            for edge in spec.edges
        ],
        "default_input": spec.default_input,
    }


def spec_to_graph_read(spec: WorkflowGraphSpec) -> WorkflowGraphRead:
    """Convert WorkflowGraphSpec into a Pydantic WorkflowGraphRead schema."""
    return WorkflowGraphRead(
        nodes=[
            NodeSpecRead(
                id=node.id,
                node_type=node.node_type,
                label=node.display_label,
                config=node.config,
                retry_policy=(
                    RetryPolicySchema(
                        max_retries=node.retry_policy.max_retries,
                        base_backoff_ms=node.retry_policy.base_backoff_ms,
                    )
                    if node.retry_policy is not None
                    else None
                ),
            )
            for node in spec.nodes
        ],
        edges=[
            EdgeSpecRead(
                source=edge.source,
                target=edge.target,
                condition=edge.condition,
                label=edge.label,
            )
            for edge in spec.edges
        ],
    )


def compiled_dag_to_layout(compiled: CompiledDAG) -> DAGLayoutRead:
    """Convert CompiledDAG layout metadata into a Pydantic DAGLayoutRead schema."""
    layout_nodes: list[LayoutNodeRead] = []
    for node_id in compiled.topological_order:
        node = compiled.nodes_by_id[node_id]
        pos = compiled.layouts[node_id]
        layout_nodes.append(
            LayoutNodeRead(
                id=node.id,
                label=node.display_label,
                node_type=node.node_type,
                layer=pos.layer,
                row=pos.row,
                x=pos.x,
                y=pos.y,
                config=node.config,
                retry_policy=(
                    RetryPolicySchema(
                        max_retries=node.retry_policy.max_retries,
                        base_backoff_ms=node.retry_policy.base_backoff_ms,
                    )
                    if node.retry_policy is not None
                    else None
                ),
            )
        )
    layout_edges = [
        LayoutEdgeRead(
            source=edge.source,
            target=edge.target,
            condition=edge.condition,
            label=edge.label,
        )
        for edge in compiled.spec.edges
    ]
    return DAGLayoutRead(
        width=compiled.canvas_width,
        height=compiled.canvas_height,
        layer_count=len(compiled.layers),
        nodes=layout_nodes,
        edges=layout_edges,
    )
