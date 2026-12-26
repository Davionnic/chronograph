"""Unit tests for the DAG parser, Kahn topological compiler, cycle detector, and SVG layout."""

from __future__ import annotations

import pytest

from chronograph.domain.errors import DAGCycleError, DAGValidationError
from chronograph.engine.dag_compiler import compile_dag, compiled_dag_to_layout

VALID_DIAMOND_YAML = """
slug: diamond-sample
name: Diamond Sample
nodes:
  - id: start
    node_type: transform
  - id: branch_a
    node_type: http_tool
  - id: branch_b
    node_type: llm_agent
  - id: merge
    node_type: aggregator
  - id: final
    node_type: llm_agent
edges:
  - source: start
    target: branch_a
  - source: start
    target: branch_b
  - source: branch_a
    target: merge
  - source: branch_b
    target: merge
  - source: merge
    target: final
"""


def test_compile_dag_computes_layers_and_ranks() -> None:
    compiled = compile_dag(VALID_DIAMOND_YAML)
    assert compiled.layers == [["start"], ["branch_a", "branch_b"], ["merge"], ["final"]]
    assert compiled.node_ranks == {
        "start": 0,
        "branch_a": 1,
        "branch_b": 1,
        "merge": 2,
        "final": 3,
    }


def test_compile_dag_ancestors_and_descendants() -> None:
    compiled = compile_dag(VALID_DIAMOND_YAML)
    assert compiled.ancestors("start") == set()
    assert compiled.ancestors("branch_a") == {"start"}
    assert compiled.ancestors("merge") == {"start", "branch_a", "branch_b"}
    assert compiled.ancestors("final") == {"start", "branch_a", "branch_b", "merge"}
    assert compiled.descendants("branch_a") == {"merge", "final"}


def test_compile_dag_detects_directed_cycle() -> None:
    cyclic_yaml = """
slug: cyclic-workflow
nodes:
  - id: a
    node_type: transform
  - id: b
    node_type: llm_agent
  - id: c
    node_type: aggregator
edges:
  - source: a
    target: b
  - source: b
    target: c
  - source: c
    target: a
"""
    with pytest.raises(DAGCycleError) as exc_info:
        compile_dag(cyclic_yaml)
    assert set(exc_info.value.cycle_nodes) == {"a", "b", "c"}


def test_compile_dag_detects_self_loop_cycle() -> None:
    self_loop = {
        "nodes": [{"id": "solo", "node_type": "transform"}],
        "edges": [{"source": "solo", "target": "solo"}],
    }
    with pytest.raises(DAGCycleError) as exc_info:
        compile_dag(self_loop)
    assert exc_info.value.cycle_nodes == ["solo"]


def test_compile_dag_rejects_duplicate_node_ids_and_missing_endpoints() -> None:
    duplicate = {
        "nodes": [
            {"id": "dup", "node_type": "transform"},
            {"id": "dup", "node_type": "llm_agent"},
        ],
        "edges": [],
    }
    with pytest.raises(DAGValidationError, match="Duplicate node id"):
        compile_dag(duplicate)

    missing_edge = {
        "nodes": [{"id": "a", "node_type": "transform"}],
        "edges": [{"source": "a", "target": "ghost"}],
    }
    with pytest.raises(DAGValidationError, match="unknown target node 'ghost'"):
        compile_dag(missing_edge)


def test_compile_dag_rejects_invalid_node_type() -> None:
    bad_type = {
        "nodes": [{"id": "a", "node_type": "shell_exec"}],
        "edges": [],
    }
    with pytest.raises(DAGValidationError, match="unsupported node_type"):
        compile_dag(bad_type)


def test_compile_dag_svg_layout_is_deterministic_and_layered() -> None:
    compiled_a = compile_dag(VALID_DIAMOND_YAML)
    compiled_b = compile_dag(VALID_DIAMOND_YAML)
    layout_a = compiled_dag_to_layout(compiled_a)
    layout_b = compiled_dag_to_layout(compiled_b)

    assert layout_a.model_dump() == layout_b.model_dump()
    coords = {node.id: (node.x, node.y) for node in layout_a.nodes}
    assert coords["start"][0] < coords["branch_a"][0] == coords["branch_b"][0] < coords["merge"][0]
    assert coords["branch_a"][1] < coords["branch_b"][1]
    assert layout_a.width > 800
    assert layout_a.height > 200


def test_compile_dag_treats_null_optional_strings_as_empty() -> None:
    compiled = compile_dag(
        {
            "slug": None,
            "name": None,
            "description": None,
            "nodes": [
                {"id": "a", "node_type": "transform", "label": None},
                {"id": "b", "node_type": "aggregator"},
            ],
            "edges": [{"source": "a", "target": "b", "label": None}],
        }
    )
    assert compiled.spec.slug == ""
    assert compiled.spec.name == ""
    assert compiled.spec.description == ""
    assert compiled.spec.nodes[0].label == ""
    assert compiled.spec.edges[0].label == ""


def test_compile_dag_validates_sandbox_expressions() -> None:
    bad_edge = {
        "nodes": [
            {"id": "a", "node_type": "router_branch"},
            {"id": "b", "node_type": "transform"},
        ],
        "edges": [{"source": "a", "target": "b", "condition": "__import__('os').system('id')"}],
    }
    with pytest.raises(DAGValidationError, match="invalid condition"):
        compile_dag(bad_edge)

    non_str_edge = {
        "nodes": [
            {"id": "a", "node_type": "router_branch"},
            {"id": "b", "node_type": "transform"},
        ],
        "edges": [{"source": "a", "target": "b", "condition": 123}],
    }
    with pytest.raises(DAGValidationError, match="must be a string"):
        compile_dag(non_str_edge)

    bad_transform = {
        "nodes": [
            {
                "id": "t",
                "node_type": "transform",
                "config": {"expressions": {"x": "eval('1+1')"}},
            }
        ],
        "edges": [],
    }
    with pytest.raises(DAGValidationError, match="invalid expression"):
        compile_dag(bad_transform)

    bad_agg = {
        "nodes": [
            {
                "id": "agg",
                "node_type": "aggregator",
                "config": {"formula": "open('/etc/passwd')"},
            }
        ],
        "edges": [],
    }
    with pytest.raises(DAGValidationError, match="invalid aggregator formula"):
        compile_dag(bad_agg)
