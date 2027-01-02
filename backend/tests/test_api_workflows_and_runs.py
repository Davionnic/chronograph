"""Integration tests for FastAPI workflows, runs, time-travel fork, HITL, DLQ, analytics, and WS."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from httpx import AsyncClient

from chronograph.config import clear_settings_cache
from chronograph.db.session import dispose_engine, get_session_factory, init_db
from chronograph.main import create_app
from chronograph.seed import seed_demo_data


async def test_health_and_seeded_workflows_endpoints(api_client: AsyncClient) -> None:
    health = await api_client.get("/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    wfs = await api_client.get("/api/v1/workflows")
    assert wfs.status_code == 200
    slugs = {w["slug"] for w in wfs.json()}
    assert {
        "pr-security-review",
        "incident-escalation-triage",
        "research-fanout-synthesis",
        "release-approval-pipeline",
    }.issubset(slugs)

    detail = await api_client.get("/api/v1/workflows/pr-security-review")
    assert detail.status_code == 200
    body = detail.json()
    assert body["layout"]["layer_count"] >= 5
    assert len(body["layout"]["nodes"]) == 9


async def test_validate_workflow_endpoint_detects_cycles_and_valid_yaml(
    api_client: AsyncClient,
) -> None:
    valid_yaml = """
slug: tiny-dag
nodes:
  - id: step_one
    node_type: transform
  - id: step_two
    node_type: llm_agent
edges:
  - source: step_one
    target: step_two
"""
    ok_resp = await api_client.post(
        "/api/v1/workflows/validate", json={"yaml_source": valid_yaml}
    )
    assert ok_resp.status_code == 200
    data = ok_resp.json()
    assert data["valid"] is True
    assert data["layers"] == [["step_one"], ["step_two"]]
    assert data["layout"] is not None

    cyclic_yaml = """
slug: bad-dag
nodes:
  - id: x
    node_type: transform
  - id: y
    node_type: transform
edges:
  - source: x
    target: y
  - source: y
    target: x
"""
    bad_resp = await api_client.post(
        "/api/v1/workflows/validate", json={"yaml_source": cyclic_yaml}
    )
    assert bad_resp.status_code == 200
    bad_data = bad_resp.json()
    assert bad_data["valid"] is False
    assert any("Cycle detected" in err for err in bad_data["errors"])


async def test_create_custom_workflow_and_run_via_api(api_client: AsyncClient) -> None:
    yaml_source = """
slug: custom-mini-pipeline
name: Custom Mini Pipeline
description: Validates custom blueprint deployment and execution.
nodes:
  - id: prep
    node_type: transform
    config:
      expressions:
        doubled: "state['value'] * 2"
  - id: summarize
    node_type: llm_agent
    config:
      role: summarizer
      prompt: "Summarize doubled={doubled}."
edges:
  - source: prep
    target: summarize
"""
    create_resp = await api_client.post("/api/v1/workflows", json={"yaml_source": yaml_source})
    assert create_resp.status_code == 201
    assert create_resp.json()["slug"] == "custom-mini-pipeline"

    run_resp = await api_client.post(
        "/api/v1/runs",
        json={"workflow_slug": "custom-mini-pipeline", "input_data": {"value": 21}},
    )
    assert run_resp.status_code == 201
    run_detail = run_resp.json()
    assert run_detail["status"] == "succeeded"
    assert run_detail["state"]["doubled"] == 42
    assert len(run_detail["steps"]) == 2
    assert "doubled" in run_detail["steps"][0]["state_diff"]["added"]


async def test_fork_endpoint_returns_replayed_steps_and_parent_state_diff(
    api_client: AsyncClient,
) -> None:
    parent_resp = await api_client.post(
        "/api/v1/runs",
        json={
            "workflow_slug": "research-fanout-synthesis",
            "input_data": {
                "topic": "Distributed Checkpoints",
                "focus": "baseline",
                "segment": "enterprise",
            },
        },
    )
    assert parent_resp.status_code == 201
    parent_id = parent_resp.json()["run_id"]

    fork_resp = await api_client.post(
        f"/api/v1/runs/{parent_id}/fork",
        json={
            "from_node_id": "executive_brief",
            "state_patch": {"focus": "time-travel-override"},
        },
    )
    assert fork_resp.status_code == 201
    forked = fork_resp.json()
    assert forked["parent_run_id"] == parent_id
    assert forked["replayed_steps"] == 5
    assert forked["state_diff_from_parent"] is not None
    assert "focus" in forked["state_diff_from_parent"]["changed"]


async def test_approvals_queue_and_approve_reject_endpoints(api_client: AsyncClient) -> None:
    pending_resp = await api_client.get("/api/v1/approvals?status=pending")
    assert pending_resp.status_code == 200
    pending = pending_resp.json()
    assert len(pending) >= 2

    target_run_id = pending[0]["run_id"]
    approve_resp = await api_client.post(
        f"/api/v1/runs/{target_run_id}/approve",
        json={"reviewer": "api-reviewer", "comment": "Looks great"},
    )
    assert approve_resp.status_code == 200
    assert approve_resp.json()["status"] == "succeeded"

    second_run_id = pending[1]["run_id"]
    reject_resp = await api_client.post(
        f"/api/v1/runs/{second_run_id}/reject",
        json={"reviewer": "api-reviewer", "comment": "Hold release"},
    )
    assert reject_resp.status_code == 200
    assert reject_resp.json()["status"] == "cancelled"


async def test_dlq_list_and_retry_endpoint(api_client: AsyncClient) -> None:
    dlq_resp = await api_client.get("/api/v1/dlq?resolved=false")
    assert dlq_resp.status_code == 200
    items = dlq_resp.json()
    assert len(items) >= 1

    item_id = items[0]["id"]
    retry_resp = await api_client.post(
        f"/api/v1/dlq/{item_id}/retry",
        json={"state_patch": {"simulate_failure": False}},
    )
    assert retry_resp.status_code == 200
    recovered = retry_resp.json()
    assert recovered["parent_run_id"] == items[0]["run_id"]
    assert recovered["replayed_steps"] >= 1
    assert recovered["status"] in ("succeeded", "waiting_approval")


async def test_tools_and_analytics_overview_endpoints(api_client: AsyncClient) -> None:
    tools_resp = await api_client.get("/api/v1/tools")
    assert tools_resp.status_code == 200
    node_types = {t["node_type"] for t in tools_resp.json()}
    assert node_types == {
        "llm_agent",
        "transform",
        "http_tool",
        "router_branch",
        "human_gate",
        "aggregator",
    }

    overview_resp = await api_client.get("/api/v1/analytics/overview")
    assert overview_resp.status_code == 200
    ov = overview_resp.json()
    assert ov["total_workflows"] >= 4
    assert ov["total_runs"] >= 11
    assert ov["total_steps_replayed"] > 0
    assert ov["replay_savings_pct"] > 0.0
    assert ov["llm_provider"] == "deterministic-local"


async def test_missing_run_and_workflow_return_404(api_client: AsyncClient) -> None:
    assert (await api_client.get("/api/v1/workflows/does-not-exist")).status_code == 404
    assert (await api_client.get("/api/v1/runs/run-missing")).status_code == 404


def test_websocket_run_stream_delivers_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    db_file = tmp_path / "ws_chronograph.db"
    db_url = f"sqlite+aiosqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("CHRONOGRAPH_DATABASE_URL", db_url)
    monkeypatch.setenv("CHRONOGRAPH_AUTO_SEED", "false")
    clear_settings_cache()

    async def _prep() -> str:
        await dispose_engine()
        await init_db(db_url)
        factory = get_session_factory(db_url)
        async with factory() as session:
            await seed_demo_data(session)
        return "ok"

    asyncio.run(_prep())
    app = create_app()
    with TestClient(app) as client:
        runs = client.get("/api/v1/runs").json()
        run_id = runs[0]["run_id"]
        with client.websocket_connect(f"/ws/runs/{run_id}") as ws:
            msg = ws.receive_json()
            assert msg["type"] == "snapshot"
            assert msg["run_id"] == run_id
            assert len(msg["events"]) >= 2
            assert len(msg["steps"]) >= 1

    asyncio.run(dispose_engine())
    clear_settings_cache()


@pytest.mark.asyncio
@pytest.mark.parametrize("bad_slug", ["   ", "---", "!!!"])
async def test_create_workflow_rejects_non_alphanumeric_slug_without_overwriting_default(
    api_client: AsyncClient, bad_slug: str
) -> None:
    graph = {"nodes": [{"id": "s1", "node_type": "transform"}], "edges": []}
    base = await api_client.post(
        "/api/v1/workflows", json={"slug": "custom-workflow", "graph": graph}
    )
    assert base.status_code == 201
    v1 = base.json()["version"]

    bad = await api_client.post("/api/v1/workflows", json={"slug": bad_slug, "graph": graph})
    assert bad.status_code == 422

    after = await api_client.get("/api/v1/workflows/custom-workflow")
    assert after.status_code == 200
    assert after.json()["version"] == v1


@pytest.mark.asyncio
async def test_run_and_patch_endpoints_reject_non_finite_floats(api_client: AsyncClient) -> None:
    raw_run = '{"workflow_slug":"research-fanout-synthesis","input_data":{"score":NaN}}'
    bad_run = await api_client.post(
        "/api/v1/runs",
        content=raw_run.encode("utf-8"),
        headers={"content-type": "application/json"},
    )
    assert bad_run.status_code == 422

    base = await api_client.post(
        "/api/v1/runs",
        json={"workflow_slug": "research-fanout-synthesis", "input_data": {"topic": "finite"}},
    )
    assert base.status_code == 201
    run_id = base.json()["run_id"]

    raw_patch = '{"from_node_id":"executive_brief","state_patch":{"x":Infinity}}'
    bad_fork = await api_client.post(
        f"/api/v1/runs/{run_id}/fork",
        content=raw_patch.encode("utf-8"),
        headers={"content-type": "application/json"},
    )
    assert bad_fork.status_code == 422

    bad_approve = await api_client.post(
        f"/api/v1/runs/{run_id}/approve",
        content=b'{"reviewer":"r","state_patch":{"x":-Infinity}}',
        headers={"content-type": "application/json"},
    )
    assert bad_approve.status_code == 422

    bad_dlq = await api_client.post(
        "/api/v1/dlq/1/retry",
        content=b'{"state_patch":{"x":NaN}}',
        headers={"content-type": "application/json"},
    )
    assert bad_dlq.status_code == 422
    assert (await api_client.get(f"/api/v1/runs/{run_id}")).status_code == 200
