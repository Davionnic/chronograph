"""Regression tests for NodeExecutorRegistry HTTP tool validation and retries."""

from __future__ import annotations

from unittest import mock

import httpx
import pytest

from chronograph.domain.enums import NodeType
from chronograph.domain.errors import NodeExecutionError
from chronograph.domain.types import NodeSpec
from chronograph.engine.executors import NodeExecutorRegistry


def _http_node(live_url: str) -> NodeSpec:
    return NodeSpec(
        id="call_api",
        node_type=NodeType.HTTP_TOOL,
        label="Call API",
        config={"tool_name": "api", "live_url": live_url, "simulated_latency_ms": 0},
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status_code", "expected_retryable"),
    [(400, False), (404, False), (429, True), (503, True)],
)
async def test_exec_http_tool_retryability_matches_http_status(
    status_code: int, expected_retryable: bool
) -> None:
    req = httpx.Request("GET", "https://api.example.com/status")
    resp = httpx.Response(status_code, request=req)
    registry = NodeExecutorRegistry()
    with (
        mock.patch.object(httpx.AsyncClient, "request", return_value=resp),
        pytest.raises(NodeExecutionError) as exc_info,
    ):
        await registry.execute(
            node=_http_node("https://api.example.com/status"),
            state={},
            outgoing_edges=[],
            predecessor_ids=[],
            attempt=1,
        )
    assert exc_info.value.retryable is expected_retryable


@pytest.mark.asyncio
async def test_exec_http_tool_rejects_rendered_host_override() -> None:
    registry = NodeExecutorRegistry()
    with (
        mock.patch.object(httpx.AsyncClient, "request") as request_mock,
        pytest.raises(NodeExecutionError, match="host/scheme validation") as exc_info,
    ):
        await registry.execute(
            node=_http_node("https://api.example.com{suffix}"),
            state={"suffix": "@evil.invalid/hook"},
            outgoing_edges=[],
            predecessor_ids=[],
            attempt=1,
        )
    assert exc_info.value.retryable is False
    request_mock.assert_not_called()


@pytest.mark.asyncio
async def test_exec_http_tool_log_simulator_handles_non_finite_error_rate() -> None:
    registry = NodeExecutorRegistry()
    node = NodeSpec(
        id="logs",
        node_type=NodeType.HTTP_TOOL,
        label="Log Correlator",
        config={"tool_name": "log_correlator", "simulated_latency_ms": 0},
    )
    for bad in (float("nan"), float("inf"), "not-a-number"):
        res = await registry.execute(
            node=node,
            state={"error_rate_pct": bad},
            outgoing_edges=[],
            predecessor_ids=[],
            attempt=1,
        )
        assert res.output["log_anomaly_score"] == 18
