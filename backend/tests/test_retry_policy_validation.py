"""Workflow retry_policy values are validated instead of crashing or poisoning stored workflows."""

from __future__ import annotations

import pytest
from httpx import AsyncClient


def _graph(retry_policy: dict) -> dict:
    return {
        "nodes": [{"id": "a", "node_type": "llm_agent", "retry_policy": retry_policy}],
        "edges": [],
    }


@pytest.mark.parametrize(
    "retry_policy",
    [
        {"max_retries": "abc"},
        {"max_retries": None},
        {"max_retries": 1.5},
        {"max_retries": True},
        {"max_retries": [1]},
        {"max_retries": 50},
        {"max_retries": -1},
        {"base_backoff_ms": 99_999_999},
        {"base_backoff_ms": "soon"},
    ],
)
async def test_validate_reports_invalid_retry_policy(api_client: AsyncClient, retry_policy: dict):
    resp = await api_client.post("/api/v1/workflows/validate", json={"graph": _graph(retry_policy)})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["valid"] is False
    assert "retry_policy" in body["errors"][0]


async def test_create_rejects_out_of_range_retry_policy_and_keeps_list_readable(
    api_client: AsyncClient,
):
    resp = await api_client.post(
        "/api/v1/workflows", json={"slug": "too-many-retries", "graph": _graph({"max_retries": 50})}
    )
    assert resp.status_code == 422, resp.text
    listing = await api_client.get("/api/v1/workflows")
    assert listing.status_code == 200, listing.text
    assert all(w["slug"] != "too-many-retries" for w in listing.json())
    missing = await api_client.get("/api/v1/workflows/too-many-retries")
    assert missing.status_code == 404


async def test_boundary_retry_policy_is_accepted(api_client: AsyncClient):
    resp = await api_client.post(
        "/api/v1/workflows",
        json={
            "slug": "boundary-retries",
            "graph": _graph({"max_retries": 10, "base_backoff_ms": 10_000}),
        },
    )
    assert resp.status_code == 201, resp.text
    detail = await api_client.get("/api/v1/workflows/boundary-retries")
    assert detail.status_code == 200, detail.text
    assert detail.json()["graph"]["nodes"][0]["retry_policy"] == {
        "max_retries": 10,
        "base_backoff_ms": 10_000,
    }
