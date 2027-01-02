"""Registry of all 6 ChronoGraph node executors with deterministic zero-key behavior."""

from __future__ import annotations

import asyncio
import math
from typing import Any
from urllib.parse import urlsplit

import httpx

from chronograph.domain.enums import NodeType
from chronograph.domain.errors import NodeExecutionError
from chronograph.domain.types import EdgeSpec, NodeResult, NodeSpec
from chronograph.engine.llm_adapter import LLMAdapter
from chronograph.engine.sandbox import SAFE_HELPERS, SafeExpressionEvaluator, render_template
from chronograph.schemas.analytics import ExecutorInfoRead


def _assert_finite_json(value: Any, node_id: str) -> None:
    if isinstance(value, float) and not math.isfinite(value):
        raise NodeExecutionError(
            "Transform expression produced a non-finite float value.",
            node_id=node_id,
            retryable=False,
        )
    if isinstance(value, dict):
        for v in value.values():
            _assert_finite_json(v, node_id)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _assert_finite_json(item, node_id)


def _parse_non_negative_int(
    value: Any, *, default: int, field_name: str, node_id: str
) -> int:
    if value is None:
        return default
    if isinstance(value, bool):
        raise NodeExecutionError(
            f"Invalid '{field_name}' value: boolean is not allowed.",
            node_id=node_id,
            retryable=False,
        )
    try:
        if isinstance(value, float) and (not math.isfinite(value) or not value.is_integer()):
            raise ValueError("must be a finite integer")
        parsed = int(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise NodeExecutionError(
            f"Invalid '{field_name}' value: expected a non-negative integer.",
            node_id=node_id,
            retryable=False,
        ) from exc
    if parsed < 0:
        raise NodeExecutionError(
            f"Invalid '{field_name}' value: must be >= 0.",
            node_id=node_id,
            retryable=False,
        )
    return parsed


class NodeExecutorRegistry:
    """Dispatches DAG nodes to concrete async executors for every supported NodeType."""

    def __init__(
        self,
        *,
        llm_adapter: LLMAdapter | None = None,
        evaluator: SafeExpressionEvaluator | None = None,
    ) -> None:
        self._llm = llm_adapter or LLMAdapter()
        self._evaluator = evaluator or SafeExpressionEvaluator()

    async def execute(
        self,
        *,
        node: NodeSpec,
        state: dict[str, Any],
        outgoing_edges: list[EdgeSpec],
        predecessor_ids: list[str],
        attempt: int,
    ) -> NodeResult:
        """Execute a single DAG node and return its structured NodeResult."""
        if node.node_type == NodeType.LLM_AGENT:
            return await self._exec_llm_agent(node, state)
        if node.node_type == NodeType.TRANSFORM:
            return await self._exec_transform(node, state)
        if node.node_type == NodeType.HTTP_TOOL:
            return await self._exec_http_tool(node, state, attempt)
        if node.node_type == NodeType.ROUTER_BRANCH:
            return await self._exec_router_branch(node, state, outgoing_edges)
        if node.node_type == NodeType.HUMAN_GATE:
            return await self._exec_human_gate(node, state)
        if node.node_type == NodeType.AGGREGATOR:
            return await self._exec_aggregator(node, state, predecessor_ids)
        raise NodeExecutionError(
            f"Unsupported node type '{node.node_type}'.",
            node_id=node.id,
            retryable=False,
        )

    async def _exec_llm_agent(self, node: NodeSpec, state: dict[str, Any]) -> NodeResult:
        role = str(node.config.get("role", node.id))
        prompt = str(node.config.get("prompt", f"Analyze workflow state for {node.display_label}."))
        output_key = str(node.config.get("output_key", node.id))
        result = await self._llm.invoke(
            node_id=node.id,
            role=role,
            prompt=prompt,
            state=state,
            config=node.config,
        )
        updates: dict[str, Any] = {output_key: result}
        promote = node.config.get("promote_keys", [])
        if isinstance(promote, list):
            for key in promote:
                if key in result:
                    updates[str(key)] = result[key]
        return NodeResult(output=result, state_updates=updates)

    async def _exec_transform(self, node: NodeSpec, state: dict[str, Any]) -> NodeResult:
        expressions = node.config.get("expressions", {})
        static_values = node.config.get("set", {})
        output_key = str(node.config.get("output_key", node.id))

        computed: dict[str, Any] = {}
        working_state = dict(state)

        if isinstance(static_values, dict):
            for key, val in static_values.items():
                rendered = render_template(val, working_state) if isinstance(val, str) else val
                _assert_finite_json(rendered, node.id)
                computed[str(key)] = rendered
                working_state[str(key)] = rendered

        if isinstance(expressions, dict):
            for key, expr in expressions.items():
                value = self._evaluator.evaluate(str(expr), working_state)
                _assert_finite_json(value, node.id)
                computed[str(key)] = value
                working_state[str(key)] = value

        updates = dict(computed)
        updates[output_key] = computed
        return NodeResult(output=computed, state_updates=updates)

    async def _exec_http_tool(
        self, node: NodeSpec, state: dict[str, Any], attempt: int
    ) -> NodeResult:
        tool_name = str(node.config.get("tool_name", node.id))
        output_key = str(node.config.get("output_key", node.id))
        latency_ms = _parse_non_negative_int(
            node.config.get("simulated_latency_ms", 12),
            default=12,
            field_name="simulated_latency_ms",
            node_id=node.id,
        )
        if latency_ms > 0:
            await asyncio.sleep(min(latency_ms, 250) / 1000.0)

        # Controlled chaos fault injection for testing retries, backoff, and Dead-Letter Queue.
        fail_times_cfg = _parse_non_negative_int(
            node.config.get("fail_times", 0),
            default=0,
            field_name="fail_times",
            node_id=node.id,
        )
        state_fail_node = state.get("fail_node")
        state_fail_times = (
            _parse_non_negative_int(
                state.get("fail_times", 0),
                default=0,
                field_name="fail_times",
                node_id=node.id,
            )
            if state_fail_node in (None, node.id)
            else 0
        )
        effective_fail_times = max(fail_times_cfg, state_fail_times)

        force_fail = bool(node.config.get("force_fail", False))
        if state.get("simulate_failure") is True and state.get("fail_node") in (None, node.id):
            force_fail = True
        if state.get("simulate_failure") is False:
            force_fail = False
            effective_fail_times = 0

        if force_fail:
            raise NodeExecutionError(
                f"HTTP tool '{tool_name}' encountered persistent upstream 503 Service Unavailable.",
                node_id=node.id,
                retryable=True,
            )
        if effective_fail_times > 0 and attempt <= effective_fail_times:
            raise NodeExecutionError(
                f"HTTP tool '{tool_name}' transient timeout "
                f"on attempt {attempt}/{effective_fail_times}.",
                node_id=node.id,
                retryable=True,
            )

        live_url = node.config.get("live_url")
        if isinstance(live_url, str) and live_url.startswith(("http://", "https://")):
            raw_method = node.config.get("method", "GET")
            if raw_method is None:
                method = "GET"
            elif isinstance(raw_method, str) and raw_method.strip():
                method = raw_method.strip().upper()
            else:
                raise NodeExecutionError(
                    "Invalid HTTP 'method' configuration.",
                    node_id=node.id,
                    retryable=False,
                )
            template_parts = urlsplit(live_url)
            resolved_url = render_template(live_url, state)
            resolved_parts = urlsplit(resolved_url)
            if (
                resolved_parts.scheme not in {"http", "https"}
                or not resolved_parts.netloc
                or resolved_parts.scheme != template_parts.scheme
                or resolved_parts.netloc != template_parts.netloc
            ):
                raise NodeExecutionError(
                    f"Rendered live HTTP URL '{resolved_url}' failed host/scheme validation.",
                    node_id=node.id,
                    retryable=False,
                )
            try:
                async with httpx.AsyncClient(timeout=8.0) as client:
                    resp = await client.request(method, resolved_url)
                    resp.raise_for_status()
                    ctype = (resp.headers.get("content-type") or "").lower()
                    payload = (
                        resp.json()
                        if "application/json" in ctype
                        else {"body": resp.text[:500]}
                    )
                _assert_finite_json(payload, node.id)
                output = {"tool": tool_name, "status_code": resp.status_code, "data": payload}
                return NodeResult(output=output, state_updates={output_key: output})
            except NodeExecutionError:
                raise
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code
                raise NodeExecutionError(
                    f"Live HTTP call to '{resolved_url}' returned HTTP {status}.",
                    node_id=node.id,
                    retryable=(status == 429 or status >= 500),
                ) from exc
            except Exception as exc:
                raise NodeExecutionError(
                    f"Live HTTP call to '{resolved_url}' failed: {exc}",
                    node_id=node.id,
                    retryable=True,
                ) from exc

        # Rich deterministic tool simulator responding directly to state fields.
        output = self._simulate_tool_response(tool_name, state, attempt)
        updates: dict[str, Any] = {output_key: output}
        promoted_keys = (
            "scan_score",
            "cve_risk",
            "telemetry_score",
            "benchmark_score",
            "log_anomaly_score",
        )
        for promoted in promoted_keys:
            if promoted in output:
                updates[promoted] = output[promoted]
        return NodeResult(output=output, state_updates=updates)

    def _simulate_tool_response(
        self, tool_name: str, state: dict[str, Any], attempt: int
    ) -> dict[str, Any]:
        lower = tool_name.lower()
        if "static" in lower or "scan" in lower:
            files = state.get("files_changed", [])
            file_count = len(files) if isinstance(files, list) else 1
            sensitive = sum(
                1
                for f in (files if isinstance(files, list) else [])
                if any(k in str(f).lower() for k in ("auth", "sql", "crypto", "secret", "rbac"))
            )
            scan_score = min(95, 15 + file_count * 6 + sensitive * 22)
            raw_scan = state.get("scan_score_override")
            if (
                isinstance(raw_scan, (int, float))
                and not isinstance(raw_scan, bool)
                and math.isfinite(raw_scan)
            ):
                scan_score = int(raw_scan)
            return {
                "tool": tool_name,
                "status_code": 200,
                "attempt": attempt,
                "files_scanned": file_count,
                "issues_found": sensitive * 2,
                "scan_score": scan_score,
                "summary": (
                    f"Static analyzer scanned {file_count} file(s); scan_score={scan_score}/100."
                ),
            }
        if "cve" in lower or "dep" in lower:
            deps = state.get("dependencies_changed", [])
            dep_count = len(deps) if isinstance(deps, list) else 0
            cve_risk = min(95, 10 + dep_count * 26)
            raw_cve = state.get("cve_risk_override")
            if (
                isinstance(raw_cve, (int, float))
                and not isinstance(raw_cve, bool)
                and math.isfinite(raw_cve)
            ):
                cve_risk = int(raw_cve)
            return {
                "tool": tool_name,
                "status_code": 200,
                "attempt": attempt,
                "dependencies_checked": dep_count,
                "advisories": [f"CVE-2026-10{i + 1}" for i in range(min(dep_count, 3))],
                "cve_risk": cve_risk,
                "summary": f"Checked {dep_count} dependency change(s); cve_risk={cve_risk}/100.",
            }
        if "log" in lower or "correlat" in lower:
            raw_error_rate = state.get("error_rate_pct", 2.0)
            try:
                error_rate = float(raw_error_rate)
            except (TypeError, ValueError):
                error_rate = 2.0
            if not math.isfinite(error_rate):
                error_rate = 2.0
            anomaly_score = int(min(98, max(12, error_rate * 9.0)))
            top_err = (
                "UpstreamTimeoutError: pool exhausted"
                if error_rate >= 5.0
                else "RetryableReadTimeout"
            )
            svc = state.get("service", "service")
            return {
                "tool": tool_name,
                "status_code": 200,
                "attempt": attempt,
                "matched_traces": int(error_rate * 14) + 3,
                "log_anomaly_score": anomaly_score,
                "top_error": top_err,
                "summary": f"Correlated traces for {svc}; anomaly={anomaly_score}/100.",
            }
        if "pagerduty" in lower or "escalat" in lower:
            alert_id = state.get("alert_id", "9001")
            return {
                "tool": tool_name,
                "status_code": 202,
                "attempt": attempt,
                "incident_key": f"PD-{alert_id}",
                "paged_team": "sre-oncall-primary",
                "summary": f"Paged sre-oncall-primary for incident {alert_id}.",
            }
        if "benchmark" in lower:
            focus = str(state.get("focus", "latency"))
            score = 89 if "latency" in focus.lower() or "replay" in focus.lower() else 81
            return {
                "tool": tool_name,
                "status_code": 200,
                "attempt": attempt,
                "benchmark_score": score,
                "p99_speedup": "4.8x" if score >= 85 else "2.4x",
                "summary": f"Collected benchmark telemetry for focus='{focus}' ({score}/100).",
            }
        if "canary" in lower or "telemetry" in lower:
            error_budget_ok = bool(state.get("canary_healthy", True))
            telemetry_score = 94 if error_budget_ok else 42
            return {
                "tool": tool_name,
                "status_code": 200,
                "attempt": attempt,
                "canary_healthy": error_budget_ok,
                "p99_ms": 48 if error_budget_ok else 412,
                "telemetry_score": telemetry_score,
                "summary": (
                    f"Canary telemetry healthy={error_budget_ok} (score={telemetry_score}/100)."
                ),
            }
        return {
            "tool": tool_name,
            "status_code": 200,
            "attempt": attempt,
            "summary": f"HTTP tool '{tool_name}' succeeded on attempt {attempt}.",
        }

    async def _exec_router_branch(
        self,
        node: NodeSpec,
        state: dict[str, Any],
        outgoing_edges: list[EdgeSpec],
    ) -> NodeResult:
        selected: list[str] = []
        evaluations: list[dict[str, Any]] = []
        default_targets: list[str] = []

        for edge in outgoing_edges:
            if not edge.condition or edge.condition.lower() == "default":
                default_targets.append(edge.target)
                continue
            matched = self._evaluator.evaluate_bool(edge.condition, state)
            evaluations.append(
                {
                    "target": edge.target,
                    "condition": edge.condition,
                    "matched": matched,
                }
            )
            if matched:
                selected.append(edge.target)

        if not selected and default_targets:
            selected.extend(default_targets)

        output_key = str(node.config.get("output_key", node.id))
        output = {
            "selected_targets": selected,
            "evaluations": evaluations,
            "fallback_used": bool(not any(e["matched"] for e in evaluations) and selected),
        }
        return NodeResult(
            output=output,
            state_updates={output_key: output, "last_route_targets": selected},
            selected_targets=selected,
        )

    async def _exec_human_gate(self, node: NodeSpec, state: dict[str, Any]) -> NodeResult:
        prompt_template = str(
            node.config.get(
                "prompt",
                f"Human approval required at gate '{node.display_label}' before continuing.",
            )
        )
        rendered_prompt = render_template(prompt_template, state)
        output = {
            "gate": node.id,
            "prompt": rendered_prompt,
            "awaiting_reviewer": True,
        }
        return NodeResult(
            output=output,
            state_updates={},
            pause_for_approval=True,
            approval_prompt=rendered_prompt,
        )

    async def _exec_aggregator(
        self,
        node: NodeSpec,
        state: dict[str, Any],
        predecessor_ids: list[str],
    ) -> NodeResult:
        sources = node.config.get("sources")
        source_keys = (
            [str(s) for s in sources] if isinstance(sources, list) else list(predecessor_ids)
        )
        output_key = str(node.config.get("output_key", node.id))
        metric_key = str(node.config.get("metric_key", "composite_score"))

        merged_branches: dict[str, Any] = {}
        numeric_scores: list[float] = []
        summaries: list[str] = []

        for src in source_keys:
            val = state.get(src)
            if val is not None:
                merged_branches[src] = val
                if isinstance(val, dict):
                    for candidate in (
                        "risk_score",
                        "scan_score",
                        "cve_risk",
                        "severity_score",
                        "log_anomaly_score",
                        "evidence_score",
                        "benchmark_score",
                        "adoption_index",
                        "telemetry_score",
                        "readiness_delta",
                        "score",
                    ):
                        candidate_val = val.get(candidate)
                        if (
                            isinstance(candidate_val, (int, float))
                            and not isinstance(candidate_val, bool)
                            and math.isfinite(candidate_val)
                        ):
                            numeric_scores.append(float(candidate_val))
                    if isinstance(val.get("summary"), str):
                        summaries.append(val["summary"])

        # Optional safe expression override (e.g. weighted score formula)
        formula = node.config.get("formula")
        if isinstance(formula, str) and formula.strip():
            raw_formula = self._evaluator.evaluate(formula, state)
            if (
                not isinstance(raw_formula, (int, float))
                or isinstance(raw_formula, bool)
                or not math.isfinite(raw_formula)
            ):
                raise NodeExecutionError(
                    "Aggregator formula must evaluate to a finite number.",
                    retryable=False,
                )
            composite = round(float(raw_formula), 2)
        elif numeric_scores:
            composite = round(sum(numeric_scores) / len(numeric_scores), 2)
        else:
            composite = 0.0

        # Allow explicit state override during time-travel fork debugging.
        override_field = f"{metric_key}_override"
        raw_override = state.get(override_field)
        if (
            isinstance(raw_override, (int, float))
            and not isinstance(raw_override, bool)
            and math.isfinite(raw_override)
        ):
            composite = round(float(raw_override), 2)

        output = {
            "sources_merged": list(merged_branches.keys()),
            "branch_count": len(merged_branches),
            metric_key: composite,
            "summaries": summaries,
            "summary": (
                f"Aggregated {len(merged_branches)} upstream branch(es) -> "
                f"{metric_key}={composite}."
            ),
        }
        updates: dict[str, Any] = {
            output_key: output,
            metric_key: composite,
        }
        return NodeResult(output=output, state_updates=updates)

    def list_executors(self) -> list[ExecutorInfoRead]:
        """Return self-documenting metadata for all 6 built-in node executors."""
        helpers = sorted(SAFE_HELPERS.keys())
        return [
            ExecutorInfoRead(
                node_type=NodeType.LLM_AGENT,
                display_name="LLM Agent",
                category="Reasoning",
                description=(
                    "Executes an autonomous reasoning agent using live OpenAI/Groq/Ollama APIs "
                    "when configured, or ChronoGraph's deterministic zero-key context synthesizer."
                ),
                config_schema={
                    "role": "string (agent persona)",
                    "prompt": "string (safe {state.key} template)",
                    "output_key": "string (optional state target key)",
                    "promote_keys": "list[string] (optional fields hoisted to top-level state)",
                },
                sandbox_helpers=helpers,
                example_yaml=(
                    "- id: llm_code_audit\n"
                    "  node_type: llm_agent\n"
                    "  config:\n"
                    "    role: security_auditor\n"
                    "    prompt: 'Audit PR #{pr_number} changes for security regressions.'"
                ),
            ),
            ExecutorInfoRead(
                node_type=NodeType.TRANSFORM,
                display_name="AST Transform",
                category="Data",
                description=(
                    "Evaluates whitelisted Python AST expressions over workflow state without "
                    "eval() to compute derived flags, normalized payloads, and outputs."
                ),
                config_schema={
                    "set": "mapping of key -> static or {template} value",
                    "expressions": "mapping of key -> SafeExpressionEvaluator AST expression",
                    "output_key": "string",
                },
                sandbox_helpers=helpers,
                example_yaml=(
                    "- id: ingest_pr\n"
                    "  node_type: transform\n"
                    "  config:\n"
                    "    expressions:\n"
                    "      file_count: \"len(state['files_changed'])\"\n"
                    "      is_large_pr: \"len(state['files_changed']) >= 5\""
                ),
            ),
            ExecutorInfoRead(
                node_type=NodeType.HTTP_TOOL,
                display_name="HTTP Tool",
                category="Integration",
                description=(
                    "Calls external REST endpoints or deterministic local tool simulators with "
                    "exponential backoff retries, chaos fault injection, and DLQ capture."
                ),
                config_schema={
                    "tool_name": "string",
                    "live_url": "optional https:// endpoint",
                    "simulated_latency_ms": "int",
                    "fail_times": "int (transient retry test)",
                    "force_fail": "bool (DLQ exhaustion test)",
                },
                sandbox_helpers=helpers,
                example_yaml=(
                    "- id: static_scan\n"
                    "  node_type: http_tool\n"
                    "  retry_policy:\n"
                    "    max_retries: 2\n"
                    "    base_backoff_ms: 30\n"
                    "  config:\n"
                    "    tool_name: static_security_scanner"
                ),
            ),
            ExecutorInfoRead(
                node_type=NodeType.ROUTER_BRANCH,
                display_name="Router Branch",
                category="Control Flow",
                description=(
                    "Evaluates conditional outgoing DAG edges via SafeExpressionEvaluator, "
                    "activating matching paths and cleanly marking unselected branches SKIPPED."
                ),
                config_schema={
                    "output_key": "string (optional routing diagnostics key)",
                },
                sandbox_helpers=helpers,
                example_yaml=(
                    "- id: risk_router\n"
                    "  node_type: router_branch\n"
                    "edges:\n"
                    "  - source: risk_router\n"
                    "    target: security_lead_gate\n"
                    "    condition: \"state['composite_risk'] >= 55\""
                ),
            ),
            ExecutorInfoRead(
                node_type=NodeType.HUMAN_GATE,
                display_name="Human Approval Gate",
                category="Governance",
                description=(
                    "Durably suspends a workflow run in WAITING_APPROVAL status, creates an "
                    "ApprovalRequest snapshot, and resumes downstream nodes upon human sign-off."
                ),
                config_schema={
                    "prompt": "string (approval prompt supporting {state.key} interpolation)",
                },
                sandbox_helpers=helpers,
                example_yaml=(
                    "- id: security_lead_gate\n"
                    "  node_type: human_gate\n"
                    "  config:\n"
                    "    prompt: 'Approve PR #{pr_number} (risk={composite_risk}/100)?'"
                ),
            ),
            ExecutorInfoRead(
                node_type=NodeType.AGGREGATOR,
                display_name="Fan-In Aggregator",
                category="Fan-In",
                description=(
                    "Merges parallel fan-out branch checkpoints, computes composite scores or "
                    "custom AST formulas, and consolidates summaries for downstream decisions."
                ),
                config_schema={
                    "sources": "optional list[node_id] (defaults to all predecessors)",
                    "metric_key": "string (e.g. composite_risk)",
                    "formula": "optional SafeExpressionEvaluator formula",
                },
                sandbox_helpers=helpers,
                example_yaml=(
                    "- id: risk_aggregator\n"
                    "  node_type: aggregator\n"
                    "  config:\n"
                    "    metric_key: composite_risk"
                ),
            ),
        ]
