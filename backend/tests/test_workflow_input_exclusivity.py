"""Tests for mutually exclusive yaml_source and graph workflow inputs."""

from __future__ import annotations

import pytest
from httpx import AsyncClient

SAMPLE_GRAPH = {
    "nodes": [{"id": "step1", "node_type": "transform"}],
    "edges": [],
}
SAMPLE_YAML = "nodes:\n  - id: step1\n    node_type: transform\nedges: []\n"


@pytest.mark.asyncio
async def test_validate_rejects_both_yaml_and_graph(api_client: AsyncClient) -> None:
    resp = await api_client.post(
        "/api/v1/workflows/validate",
        json={"yaml_source": SAMPLE_YAML, "graph": SAMPLE_GRAPH},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["valid"] is False
    assert "only one" in body["errors"][0].lower()


@pytest.mark.asyncio
async def test_create_rejects_both_yaml_and_graph(api_client: AsyncClient) -> None:
    resp = await api_client.post(
        "/api/v1/workflows",
        json={"slug": "ambiguous", "yaml_source": SAMPLE_YAML, "graph": SAMPLE_GRAPH},
    )
    assert resp.status_code == 422
    assert "only one" in resp.json()["detail"].lower()


@pytest.mark.asyncio
async def test_create_with_whitespace_yaml_and_graph_generates_valid_yaml(
    api_client: AsyncClient,
) -> None:
    from chronograph.engine.dag_compiler import compile_dag

    resp = await api_client.post(
        "/api/v1/workflows",
        json={"slug": "ws-yaml-gen", "yaml_source": "   \n  ", "graph": SAMPLE_GRAPH},
    )
    assert resp.status_code == 201
    yaml_text = resp.json()["yaml_source"]
    assert yaml_text.strip() != ""
    compiled = compile_dag(yaml_text)
    assert [n.id for n in compiled.spec.nodes] == ["step1"]
