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


@pytest.mark.asyncio
async def test_executors_ignore_non_finite_numeric_overrides() -> None:
    registry = NodeExecutorRegistry()
    scan_node = NodeSpec(
        id="scan",
        node_type=NodeType.HTTP_TOOL,
        label="Static Scan",
        config={"tool_name": "static_scan", "simulated_latency_ms": 0},
    )
    cve_node = NodeSpec(
        id="cve",
        node_type=NodeType.HTTP_TOOL,
        label="CVE Check",
        config={"tool_name": "cve_check", "simulated_latency_ms": 0},
    )
    agg_node = NodeSpec(
        id="agg",
        node_type=NodeType.AGGREGATOR,
        label="Aggregate",
        config={"metric_key": "composite_risk"},
    )
    base_scan = await registry.execute(
        node=scan_node, state={}, outgoing_edges=[], predecessor_ids=[], attempt=1
    )
    base_cve = await registry.execute(
        node=cve_node, state={}, outgoing_edges=[], predecessor_ids=[], attempt=1
    )
    for bad in (float("nan"), float("inf"), float("-inf")):
        res_scan = await registry.execute(
            node=scan_node,
            state={"scan_score_override": bad},
            outgoing_edges=[],
            predecessor_ids=[],
            attempt=1,
        )
        assert res_scan.output["scan_score"] == base_scan.output["scan_score"]
        res_cve = await registry.execute(
            node=cve_node,
            state={"cve_risk_override": bad},
            outgoing_edges=[],
            predecessor_ids=[],
            attempt=1,
        )
        assert res_cve.output["cve_risk"] == base_cve.output["cve_risk"]
        res_agg = await registry.execute(
            node=agg_node,
            state={"composite_risk_override": bad},
            outgoing_edges=[],
            predecessor_ids=[],
            attempt=1,
        )
        assert res_agg.output["composite_risk"] == 0.0


@pytest.mark.asyncio
async def test_aggregator_skips_non_finite_scores_and_rejects_bad_formula() -> None:
    registry = NodeExecutorRegistry()
    agg_node = NodeSpec(
        id="agg",
        node_type=NodeType.AGGREGATOR,
        label="Aggregate",
        config={"metric_key": "composite_risk"},
    )
    res = await registry.execute(
        node=agg_node,
        state={
            "a": {"score": float("nan")},
            "b": {"score": float("inf")},
            "c": {"score": 50},
        },
        outgoing_edges=[],
        predecessor_ids=["a", "b", "c"],
        attempt=1,
    )
    assert res.output["composite_risk"] == 50.0

    formula_node = NodeSpec(
        id="agg_f",
        node_type=NodeType.AGGREGATOR,
        label="Aggregate Formula",
        config={"metric_key": "composite_risk", "formula": "state['val']"},
    )
    for bad in (float("nan"), float("inf"), True):
        with pytest.raises(NodeExecutionError, match="finite number"):
            await registry.execute(
                node=formula_node,
                state={"val": bad},
                outgoing_edges=[],
                predecessor_ids=[],
                attempt=1,
            )


@pytest.mark.asyncio
async def test_transform_rejects_non_finite_float_outputs() -> None:
    registry = NodeExecutorRegistry()
    for expr in ("1e308 * 10", "float('nan')", "[1, float('inf')]"):
        node = NodeSpec(
            id="tx_bad",
            node_type=NodeType.TRANSFORM,
            label="Transform",
            config={"expressions": {"bad": expr}},
        )
        with pytest.raises(NodeExecutionError, match="non-finite float") as exc_info:
            await registry.execute(
                node=node,
                state={},
                outgoing_edges=[],
                predecessor_ids=[],
                attempt=1,
            )
        assert exc_info.value.retryable is False


@pytest.mark.asyncio
async def test_transform_rejects_non_finite_float_in_set_config() -> None:
    from chronograph.engine.dag_compiler import compile_dag

    spec = compile_dag(
        "nodes:\n"
        "  - id: tx_set_bad\n"
        "    node_type: transform\n"
        "    config:\n"
        "      set:\n"
        "        bad: .nan\n"
    )
    registry = NodeExecutorRegistry()
    with pytest.raises(NodeExecutionError, match="non-finite float") as exc_info:
        await registry.execute(
            node=spec.nodes_by_id["tx_set_bad"],
            state={},
            outgoing_edges=[],
            predecessor_ids=[],
            attempt=1,
        )
    assert exc_info.value.retryable is False


@pytest.mark.asyncio
async def test_exec_http_tool_handles_null_and_rejects_invalid_fault_config() -> None:
    registry = NodeExecutorRegistry()
    node_null = NodeSpec(
        id="tool_null",
        node_type=NodeType.HTTP_TOOL,
        label="Tool",
        config={"tool_name": "generic_probe", "simulated_latency_ms": None, "fail_times": None},
    )
    res = await registry.execute(
        node=node_null,
        state={"fail_times": None},
        outgoing_edges=[],
        predecessor_ids=[],
        attempt=1,
    )
    assert res.output["status_code"] == 200

    for bad in (True, "bad", -1, 1.5):
        bad_node = NodeSpec(
            id="tool_bad",
            node_type=NodeType.HTTP_TOOL,
            label="Tool",
            config={"tool_name": "generic_probe", "simulated_latency_ms": 0, "fail_times": bad},
        )
        with pytest.raises(NodeExecutionError, match="fail_times") as exc_info:
            await registry.execute(
                node=bad_node, state={}, outgoing_edges=[], predecessor_ids=[], attempt=1
            )
        assert exc_info.value.retryable is False


@pytest.mark.asyncio
async def test_exec_http_tool_live_url_netloc_method_and_finite_json(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import httpx

    registry = NodeExecutorRegistry()
    seen_methods: list[str] = []

    async def _fake_request(self: httpx.AsyncClient, method: str, url: str) -> httpx.Response:
        seen_methods.append(method)
        return httpx.Response(
            200,
            text='{"ok": true}' if "ok" in url else '{"val": NaN}',
            headers={"content-type": "application/json"},
            request=httpx.Request(method, url),
        )

    monkeypatch.setattr(httpx.AsyncClient, "request", _fake_request)

    port_node = NodeSpec(
        id="http_port",
        node_type=NodeType.HTTP_TOOL,
        label="Tool",
        config={"live_url": "https://api.example.com{suffix}", "simulated_latency_ms": 0},
    )
    with pytest.raises(NodeExecutionError, match="host/scheme") as exc_info:
        await registry.execute(
            node=port_node,
            state={"suffix": ":9999/hook"},
            outgoing_edges=[],
            predecessor_ids=[],
            attempt=1,
        )
    assert exc_info.value.retryable is False
    assert seen_methods == []

    ok_node = NodeSpec(
        id="http_ok",
        node_type=NodeType.HTTP_TOOL,
        label="Tool",
        config={
            "live_url": "https://api.example.com/ok",
            "method": None,
            "simulated_latency_ms": 0,
        },
    )
    res = await registry.execute(
        node=ok_node, state={}, outgoing_edges=[], predecessor_ids=[], attempt=1
    )
    assert res.output["status_code"] == 200
    assert seen_methods == ["GET"]

    nan_node = NodeSpec(
        id="http_nan",
        node_type=NodeType.HTTP_TOOL,
        label="Tool",
        config={"live_url": "https://api.example.com/nan", "simulated_latency_ms": 0},
    )
    with pytest.raises(NodeExecutionError, match="non-finite float") as exc_info:
        await registry.execute(
            node=nan_node, state={}, outgoing_edges=[], predecessor_ids=[], attempt=1
        )
    assert exc_info.value.retryable is False
