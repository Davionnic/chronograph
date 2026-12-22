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
