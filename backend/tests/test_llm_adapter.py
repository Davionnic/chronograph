"""Unit tests for DeterministicAgentEngine numeric override validation."""

from __future__ import annotations

from chronograph.engine.llm_adapter import DeterministicAgentEngine


def test_security_audit_ignores_boolean_risk_override() -> None:
    engine = DeterministicAgentEngine()
    base = engine.synthesize(
        node_id="llm_code_audit",
        role="security auditor",
        prompt="Audit diff",
        state={"files_changed": ["README.md"], "has_tests": True},
        config={},
    )
    with_true = engine.synthesize(
        node_id="llm_code_audit",
        role="security auditor",
        prompt="Audit diff",
        state={"files_changed": ["README.md"], "has_tests": True, "risk_override": True},
        config={},
    )
    with_false = engine.synthesize(
        node_id="llm_code_audit",
        role="security auditor",
        prompt="Audit diff",
        state={"files_changed": ["README.md"], "has_tests": True, "risk_override": False},
        config={},
    )
    with_num = engine.synthesize(
        node_id="llm_code_audit",
        role="security auditor",
        prompt="Audit diff",
        state={"files_changed": ["README.md"], "has_tests": True, "risk_override": 73},
        config={},
    )
    assert with_true["risk_score"] == base["risk_score"]
    assert with_false["risk_score"] == base["risk_score"]
    assert with_num["risk_score"] == 73


def test_root_cause_analysis_ignores_boolean_severity_override() -> None:
    engine = DeterministicAgentEngine()
    base = engine.synthesize(
        node_id="root_cause_agent",
        role="incident analyst",
        prompt="Analyze outage",
        state={"service": "billing", "error_rate_pct": 4.0, "customer_impact": True},
        config={},
    )
    with_true = engine.synthesize(
        node_id="root_cause_agent",
        role="incident analyst",
        prompt="Analyze outage",
        state={
            "service": "billing",
            "error_rate_pct": 4.0,
            "customer_impact": True,
            "severity_override": True,
        },
        config={},
    )
    with_false = engine.synthesize(
        node_id="root_cause_agent",
        role="incident analyst",
        prompt="Analyze outage",
        state={
            "service": "billing",
            "error_rate_pct": 4.0,
            "customer_impact": True,
            "severity_override": False,
        },
        config={},
    )
    with_num = engine.synthesize(
        node_id="root_cause_agent",
        role="incident analyst",
        prompt="Analyze outage",
        state={
            "service": "billing",
            "error_rate_pct": 4.0,
            "customer_impact": True,
            "severity_override": 82.9,
        },
        config={},
    )
    assert with_true["severity_score"] == base["severity_score"]
    assert with_false["severity_score"] == base["severity_score"]
    assert with_num["severity_score"] == 82


def test_executive_brief_and_generic_synthesis_handle_bad_numbers() -> None:
    engine = DeterministicAgentEngine()
    for bad in (None, "high", float("nan"), float("inf"), True):
        brief = engine.synthesize(
            node_id="executive_brief",
            role="strategist",
            prompt="Brief",
            state={"composite_evidence_score": bad},
            config={},
        )
        assert brief["composite_evidence_score"] == 85.0
        assert brief["verdict"] == "strong_invest"

        generic = engine.synthesize(
            node_id="custom_node",
            role="analyst",
            prompt="Synthesize",
            state={},
            config={"default_score": bad},
        )
        assert generic["score"] == 72


def test_deterministic_engine_handles_non_finite_error_rate_and_overrides() -> None:
    engine = DeterministicAgentEngine()
    base_audit = engine.synthesize(
        node_id="llm_code_audit",
        role="security auditor",
        prompt="Audit diff",
        state={"files_changed": ["README.md"], "has_tests": True},
        config={},
    )
    for bad in (float("nan"), float("inf"), float("-inf")):
        res = engine.synthesize(
            node_id="llm_code_audit",
            role="security auditor",
            prompt="Audit diff",
            state={"files_changed": ["README.md"], "has_tests": True, "risk_override": bad},
            config={},
        )
        assert res["risk_score"] == base_audit["risk_score"]

    base_rca = engine.synthesize(
        node_id="root_cause_agent",
        role="incident analyst",
        prompt="Analyze outage",
        state={"service": "billing", "error_rate_pct": 2.5, "customer_impact": True},
        config={},
    )
    for bad_rate in (float("nan"), float("inf"), "oops", None, True):
        res = engine.synthesize(
            node_id="root_cause_agent",
            role="incident analyst",
            prompt="Analyze outage",
            state={"service": "billing", "error_rate_pct": bad_rate, "customer_impact": True},
            config={},
        )
        assert res["severity_score"] == base_rca["severity_score"]

    for bad_override in (float("nan"), float("inf")):
        res = engine.synthesize(
            node_id="root_cause_agent",
            role="incident analyst",
            prompt="Analyze outage",
            state={
                "service": "billing",
                "error_rate_pct": 2.5,
                "customer_impact": True,
                "severity_override": bad_override,
            },
            config={},
        )
        assert res["severity_score"] == base_rca["severity_score"]
