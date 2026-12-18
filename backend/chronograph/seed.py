"""Idempotent demo seeder populating 4 multi-agent DAG blueprints and 11 real durable runs."""

from __future__ import annotations

import json

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from chronograph.db.models import WorkflowDefinition, WorkflowRun
from chronograph.engine.dag_compiler import compile_dag, spec_to_graph_dict
from chronograph.engine.orchestrator import DurableOrchestrator

WORKFLOW_BLUEPRINTS: list[str] = [
    """slug: pr-security-review
name: PR Security Review Pipeline
description: Parallel static analysis, LLM audit, and CVE triage with human security sign-off.
default_input:
  pr_number: 482
  repository: core/auth-gateway
  author: dev-alex
  files_changed:
    - src/auth/jwt_middleware.py
    - src/db/sql_queries.py
    - tests/test_jwt.py
  dependencies_changed:
    - pyjwt==2.9.0
  diff_summary: Refactored JWT middleware and added raw SQL lookup path for session revocation.
  has_tests: true
nodes:
  - id: ingest_pr
    label: Ingest PR Diff
    node_type: transform
    config:
      expressions:
        file_count: "len(state['files_changed'])"
        dep_count: "len(get(state, 'dependencies_changed', []))"
        touches_auth: "contains(lower(str(state['files_changed'])), 'auth')"
  - id: static_scan
    label: Static Analyzer
    node_type: http_tool
    retry_policy:
      max_retries: 2
      base_backoff_ms: 25
    config:
      tool_name: static_security_scanner
      simulated_latency_ms: 14
  - id: llm_code_audit
    label: LLM Code Auditor
    node_type: llm_agent
    config:
      role: security_code_auditor
      prompt: "Audit PR #{pr_number} in {repository} across {file_count} changed files."
      promote_keys: [risk_score, severity]
  - id: dep_cve_check
    label: Dependency CVE Check
    node_type: http_tool
    retry_policy:
      max_retries: 2
      base_backoff_ms: 25
    config:
      tool_name: dep_cve_scanner
      simulated_latency_ms: 12
  - id: risk_aggregator
    label: Composite Risk Aggregator
    node_type: aggregator
    config:
      sources: [static_scan, llm_code_audit, dep_cve_check]
      metric_key: composite_risk
  - id: risk_router
    label: Risk Policy Router
    node_type: router_branch
  - id: auto_approve_merge
    label: Auto-Approve Merge
    node_type: transform
    config:
      set:
        merge_decision: auto_approved
        advisory_status: cleared_automatically
      expressions:
        final_summary: "'PR #' + str(state['pr_number']) + ' auto-approved'"
  - id: security_lead_gate
    label: Security Lead Gate
    node_type: human_gate
    config:
      prompt: "High risk ({composite_risk}/100) on PR #{pr_number} ({repository}). Approve?"
  - id: release_advisory
    label: Publish Security Advisory
    node_type: llm_agent
    config:
      role: release_advisory_writer
      prompt: "Draft security sign-off advisory for PR #{pr_number} approved by {approved_by}."
edges:
  - source: ingest_pr
    target: static_scan
  - source: ingest_pr
    target: llm_code_audit
  - source: ingest_pr
    target: dep_cve_check
  - source: static_scan
    target: risk_aggregator
  - source: llm_code_audit
    target: risk_aggregator
  - source: dep_cve_check
    target: risk_aggregator
  - source: risk_aggregator
    target: risk_router
  - source: risk_router
    target: auto_approve_merge
    condition: "state['composite_risk'] < 52"
    label: "risk < 52"
  - source: risk_router
    target: security_lead_gate
    condition: "state['composite_risk'] >= 52"
    label: "risk >= 52"
  - source: security_lead_gate
    target: release_advisory
""",
    """slug: incident-escalation-triage
name: Incident Escalation & Triage
description: Parallel trace correlation and AI root-cause diagnosis with escalation and retries.
default_input:
  alert_id: ALT-9042
  service: checkout-api
  region: us-east-1
  error_rate_pct: 8.6
  customer_impact: true
nodes:
  - id: parse_alert
    label: Normalize Alert Payload
    node_type: transform
    config:
      expressions:
        is_high_error_rate: "state['error_rate_pct'] >= 5.0"
        alert_tag: "upper(state['service']) + ':' + state['region']"
  - id: log_correlator
    label: Log & Trace Correlator
    node_type: http_tool
    retry_policy:
      max_retries: 2
      base_backoff_ms: 20
    config:
      tool_name: log_correlator_api
      simulated_latency_ms: 15
  - id: root_cause_agent
    label: Root Cause Agent
    node_type: llm_agent
    config:
      role: incident_root_cause_analyst
      prompt: "Diagnose {service} in {region} with error_rate={error_rate_pct}%."
      promote_keys: [severity_score, severity_tier]
  - id: triage_synthesis
    label: Triage Synthesis
    node_type: aggregator
    config:
      sources: [log_correlator, root_cause_agent]
      metric_key: incident_severity
  - id: severity_router
    label: Severity Router
    node_type: router_branch
  - id: auto_ticket
    label: Auto-File Low-Sev Ticket
    node_type: transform
    config:
      set:
        escalation_action: jira_backlog_ticket
      expressions:
        ticket_summary: "'Tracked alert ' + state['alert_id']"
  - id: pagerduty_escalate
    label: PagerDuty Escalation
    node_type: http_tool
    retry_policy:
      max_retries: 2
      base_backoff_ms: 20
    config:
      tool_name: pagerduty_escalation
      simulated_latency_ms: 12
  - id: oncall_approval
    label: On-Call Remediation Gate
    node_type: human_gate
    config:
      prompt: "Approve failover & scale-up for {service} ({region}, sev={incident_severity}/100)?"
  - id: postmortem_draft
    label: Draft Postmortem
    node_type: llm_agent
    config:
      role: postmortem_writer
      prompt: "Draft blameless postmortem for {service} incident {alert_id}."
edges:
  - source: parse_alert
    target: log_correlator
  - source: parse_alert
    target: root_cause_agent
  - source: log_correlator
    target: triage_synthesis
  - source: root_cause_agent
    target: triage_synthesis
  - source: triage_synthesis
    target: severity_router
  - source: severity_router
    target: auto_ticket
    condition: "state['incident_severity'] < 55"
    label: "sev < 55"
  - source: severity_router
    target: pagerduty_escalate
    condition: "state['incident_severity'] >= 55"
    label: "sev >= 55"
  - source: pagerduty_escalate
    target: oncall_approval
  - source: oncall_approval
    target: postmortem_draft
""",
    """slug: research-fanout-synthesis
name: Research Fan-Out & Executive Brief
description: 3-way parallel research fan-out combining papers, benchmarks, and market signals.
default_input:
  topic: Durable Multi-Agent DAG Orchestrators
  focus: fault tolerance and time-travel replay
  segment: enterprise-ai
nodes:
  - id: parse_topic
    label: Parse Research Brief
    node_type: transform
    config:
      expressions:
        topic_slug: "lower(state['topic'])"
        focus_length: "len(state['focus'])"
  - id: literature_agent
    label: Literature Agent
    node_type: llm_agent
    config:
      role: literature_reviewer
      prompt: "Review key distributed systems papers on {topic} ({focus})."
  - id: benchmark_collector
    label: Benchmark Collector
    node_type: http_tool
    retry_policy:
      max_retries: 2
      base_backoff_ms: 20
    config:
      tool_name: benchmark_telemetry_api
      simulated_latency_ms: 14
  - id: market_signals_agent
    label: Market Signals Agent
    node_type: llm_agent
    config:
      role: market_analyst
      prompt: "Analyze {segment} adoption trends for {topic}."
  - id: evidence_aggregator
    label: Evidence Fan-In
    node_type: aggregator
    config:
      sources: [literature_agent, benchmark_collector, market_signals_agent]
      metric_key: composite_evidence_score
  - id: executive_brief
    label: Executive Brief Agent
    node_type: llm_agent
    config:
      role: executive_brief_synthesizer
      prompt: "Compose executive strategy memo for {topic} (score={composite_evidence_score})."
edges:
  - source: parse_topic
    target: literature_agent
  - source: parse_topic
    target: benchmark_collector
  - source: parse_topic
    target: market_signals_agent
  - source: literature_agent
    target: evidence_aggregator
  - source: benchmark_collector
    target: evidence_aggregator
  - source: market_signals_agent
    target: evidence_aggregator
  - source: evidence_aggregator
    target: executive_brief
""",
    """slug: release-approval-pipeline
name: Production Release Approval Pipeline
description: Validates canary telemetry and changelogs in parallel before a production human gate.
default_input:
  release_version: v2.8.0
  environment: prod-us-west
  commit_count: 34
  canary_healthy: true
nodes:
  - id: build_manifest
    label: Build Release Manifest
    node_type: transform
    config:
      expressions:
        release_tag: "upper(state['release_version']) + '@' + state['environment']"
        large_release: "state['commit_count'] >= 25"
  - id: canary_telemetry
    label: Canary Telemetry Probe
    node_type: http_tool
    retry_policy:
      max_retries: 2
      base_backoff_ms: 20
    config:
      tool_name: canary_telemetry_probe
      simulated_latency_ms: 12
  - id: changelog_agent
    label: Changelog Synthesizer
    node_type: llm_agent
    config:
      role: changelog_agent
      prompt: "Synthesize verified release notes for {release_version} ({commit_count} commits)."
  - id: readiness_score
    label: Readiness Aggregator
    node_type: aggregator
    config:
      sources: [canary_telemetry, changelog_agent]
      metric_key: release_readiness
  - id: prod_release_gate
    label: Prod Release Gate
    node_type: human_gate
    config:
      prompt: "Release {release_version} readiness={release_readiness}/100. Promote to prod?"
  - id: deploy_announce
    label: Deploy & Announce
    node_type: llm_agent
    config:
      role: deploy_announcer
      prompt: "Announce production rollout of {release_version} approved by {approved_by}."
edges:
  - source: build_manifest
    target: canary_telemetry
  - source: build_manifest
    target: changelog_agent
  - source: canary_telemetry
    target: readiness_score
  - source: changelog_agent
    target: readiness_score
  - source: readiness_score
    target: prod_release_gate
  - source: prod_release_gate
    target: deploy_announce
""",
]


async def seed_workflows(session: AsyncSession) -> int:
    """Idempotently ensure all built-in DAG workflow definitions exist."""
    created = 0
    for yaml_text in WORKFLOW_BLUEPRINTS:
        compiled = compile_dag(yaml_text)
        slug = compiled.spec.slug
        stmt = select(WorkflowDefinition).where(WorkflowDefinition.slug == slug)
        existing = (await session.execute(stmt)).scalar_one_or_none()
        if existing is not None:
            continue
        wf = WorkflowDefinition(
            slug=slug,
            name=compiled.spec.name,
            description=compiled.spec.description,
            version=1,
            graph_json=json.dumps(spec_to_graph_dict(compiled.spec)),
            yaml_source=yaml_text,
            is_active=True,
        )
        session.add(wf)
        created += 1
    if created > 0:
        await session.commit()
    return created


async def seed_demo_data(
    session: AsyncSession,
    orchestrator: DurableOrchestrator | None = None,
) -> dict[str, int]:
    """Seed workflows and realistic historical durable runs on first boot (strictly idempotent)."""
    workflows_created = await seed_workflows(session)
    existing_runs = int(
        (await session.execute(select(func.count(WorkflowRun.id)))).scalar_one()
    )
    if existing_runs > 0:
        return {"workflows_created": workflows_created, "runs_created": 0}

    engine = orchestrator or DurableOrchestrator()
    runs_created = 0

    # 1. Low-risk PR -> Auto-approved path
    await engine.start_and_run(
        session,
        "pr-security-review",
        {
            "pr_number": 471,
            "repository": "web/docs-portal",
            "author": "maya",
            "files_changed": ["docs/quickstart.md", "src/ui/badge.tsx"],
            "dependencies_changed": [],
            "diff_summary": "Updated quickstart documentation and status badge styling.",
            "has_tests": True,
        },
    )
    runs_created += 1

    # 2. High-risk PR -> Pauses at Security Lead Gate -> Approved & completed
    high_risk_run = await engine.start_and_run(
        session,
        "pr-security-review",
        {
            "pr_number": 482,
            "repository": "core/auth-gateway",
            "author": "dev-alex",
            "files_changed": [
                "src/auth/jwt_middleware.py",
                "src/db/sql_queries.py",
                "src/rbac/policy_engine.py",
            ],
            "dependencies_changed": ["pyjwt==2.9.0", "cryptography==43.0.1"],
            "diff_summary": "Updated JWT validation and added raw SQL session lookup.",
            "has_tests": True,
        },
    )
    await engine.approve_run(
        session,
        high_risk_run.run_id,
        reviewer="alice.sec@chronograph.dev",
        comment="Parameterized SQL verified; approved for canary rollout.",
    )
    runs_created += 1

    # 3. Time-Travel Fork of high_risk_run from risk_router with lowered composite_risk
    await engine.fork_run(
        session,
        source_run_id=high_risk_run.run_id,
        from_node_id="risk_router",
        state_patch={"composite_risk": 24, "time_travel_note": "Simulated post-remediation score"},
    )
    runs_created += 1

    # 4. Active WAITING_APPROVAL PR run ready for live human sign-off in ApprovalQueue!
    await engine.start_and_run(
        session,
        "pr-security-review",
        {
            "pr_number": 495,
            "repository": "core/iam-broker",
            "author": "jordan",
            "files_changed": ["src/auth/token_issuer.py", "src/crypto/signer.py"],
            "dependencies_changed": ["authlib==1.3.2"],
            "diff_summary": "Rotated asymmetric signing key derivation and bypass fallback flag.",
            "has_tests": False,
        },
    )
    runs_created += 1

    # 5. Research 3-way parallel fan-out -> Succeeded
    research_run = await engine.start_and_run(
        session,
        "research-fanout-synthesis",
        {
            "topic": "Durable Multi-Agent DAG Orchestrators",
            "focus": "fault tolerance",
            "segment": "enterprise-ai",
        },
    )
    runs_created += 1

    # 6. Time-Travel Fork of research_run from evidence_aggregator with patched focus
    await engine.fork_run(
        session,
        source_run_id=research_run.run_id,
        from_node_id="evidence_aggregator",
        state_patch={
            "focus": "deterministic prefix replay caching",
            "composite_evidence_score_override": 94.5,
        },
    )
    runs_created += 1

    # 7. Incident low-severity -> Auto-ticket branch
    await engine.start_and_run(
        session,
        "incident-escalation-triage",
        {
            "alert_id": "ALT-8810",
            "service": "search-indexer",
            "region": "eu-central-1",
            "error_rate_pct": 1.8,
            "customer_impact": False,
        },
    )
    runs_created += 1

    # 8. Incident high-severity -> PagerDuty -> On-call approval -> Postmortem
    sev1_run = await engine.start_and_run(
        session,
        "incident-escalation-triage",
        {
            "alert_id": "ALT-9042",
            "service": "checkout-api",
            "region": "us-east-1",
            "error_rate_pct": 11.4,
            "customer_impact": True,
        },
    )
    await engine.approve_run(
        session,
        sev1_run.run_id,
        reviewer="sre-captain",
        comment="Failover cluster healthy; authorized scale-up.",
    )
    runs_created += 1

    # 9. Incident with transient tool failures (2 retries -> recovers cleanly!)
    await engine.start_and_run(
        session,
        "incident-escalation-triage",
        {
            "alert_id": "ALT-9115",
            "service": "billing-ledger",
            "region": "us-west-2",
            "error_rate_pct": 2.4,
            "customer_impact": False,
            "fail_node": "log_correlator",
            "fail_times": 2,
        },
    )
    runs_created += 1

    # 10. Incident with persistent tool failure -> exhausts retries -> creates live DLQ item!
    await engine.start_and_run(
        session,
        "incident-escalation-triage",
        {
            "alert_id": "ALT-9199",
            "service": "payments-gateway",
            "region": "us-east-1",
            "error_rate_pct": 9.2,
            "customer_impact": True,
            "simulate_failure": True,
            "fail_node": "log_correlator",
        },
    )
    runs_created += 1

    # 11. Release pipeline paused at active prod_release_gate for live UI approval!
    await engine.start_and_run(
        session,
        "release-approval-pipeline",
        {
            "release_version": "v2.8.0",
            "environment": "prod-us-west",
            "commit_count": 34,
            "canary_healthy": True,
        },
    )
    runs_created += 1

    return {"workflows_created": workflows_created, "runs_created": runs_created}
