"""Regression tests for strict DAG field parsing in dag_compiler."""

from __future__ import annotations

import pytest

from chronograph.domain.errors import DAGValidationError
from chronograph.engine.dag_compiler import compile_dag


@pytest.mark.parametrize("bad_id", [None, True, False, "", "   "])
def test_rejects_missing_or_boolean_node_id(bad_id: object) -> None:
    spec = {"nodes": [{"id": bad_id, "node_type": "transform"}], "edges": []}
    with pytest.raises(DAGValidationError, match="missing a non-empty 'id'"):
        compile_dag(spec)


@pytest.mark.parametrize("bad_config", [[], False, 0, ""])
def test_rejects_falsy_non_mapping_node_config(bad_config: object) -> None:
    spec = {
        "nodes": [{"id": "n1", "node_type": "transform", "config": bad_config}],
        "edges": [],
    }
    with pytest.raises(DAGValidationError, match="config must be a mapping"):
        compile_dag(spec)


@pytest.mark.parametrize("bad_input", [[], False, 0, ""])
def test_rejects_falsy_non_mapping_default_input(bad_input: object) -> None:
    spec = {
        "nodes": [{"id": "n1", "node_type": "transform"}],
        "edges": [],
        "default_input": bad_input,
    }
    with pytest.raises(DAGValidationError, match="'default_input' must be an object"):
        compile_dag(spec)


def test_allows_omitted_or_null_config_and_default_input() -> None:
    compiled = compile_dag(
        {
            "nodes": [{"id": "n1", "node_type": "transform", "config": None}],
            "edges": [],
            "default_input": None,
        }
    )
    assert compiled.spec.nodes[0].config == {}
    assert compiled.spec.default_input == {}
