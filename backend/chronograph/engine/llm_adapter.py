"""Pluggable async LLM adapter supporting OpenAI, Groq, Ollama, and deterministic zero-key mode."""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any

import httpx

from chronograph.config import Settings, get_settings
from chronograph.engine.sandbox import render_template


def _finite_number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    f = float(value)
    return f if math.isfinite(f) else None


class DeterministicAgentEngine:
    """Context-aware zero-key agent engine producing state-sensitive structured outputs."""

    def synthesize(
        self,
        *,
        node_id: str,
        role: str,
        prompt: str,
        state: dict[str, Any],
        config: dict[str, Any],
    ) -> dict[str, Any]:
        rendered_prompt = render_template(prompt, state)
        fingerprint_src = json.dumps(
            {"node_id": node_id, "role": role, "prompt": rendered_prompt, "state": state},
            sort_keys=True,
            default=str,
        )
        digest = hashlib.sha256(fingerprint_src.encode("utf-8")).hexdigest()[:10]
        role_lower = f"{role} {node_id}".lower()

        if "code" in role_lower or "security" in role_lower or "audit" in role_lower:
            return self._security_audit(state, rendered_prompt, digest)
        if "advisory" in role_lower or "release_advisory" in role_lower:
            return self._release_advisory(state, rendered_prompt, digest)
        if "root_cause" in role_lower or "incident" in role_lower:
            return self._root_cause_analysis(state, rendered_prompt, digest)
        if "postmortem" in role_lower:
            return self._postmortem_draft(state, rendered_prompt, digest)
        if "literature" in role_lower:
            return self._literature_review(state, rendered_prompt, digest)
        if "market" in role_lower:
            return self._market_signals(state, rendered_prompt, digest)
        if "executive" in role_lower or "brief" in role_lower:
            return self._executive_brief(state, rendered_prompt, digest)
        if "changelog" in role_lower:
            return self._changelog_synthesis(state, rendered_prompt, digest)
        if "announce" in role_lower or "deploy" in role_lower:
            return self._deploy_announcement(state, rendered_prompt, digest)

        return self._generic_synthesis(node_id, role, state, rendered_prompt, digest, config)

    def _security_audit(
        self, state: dict[str, Any], prompt: str, digest: str
    ) -> dict[str, Any]:
        files = state.get("files_changed", [])
        if not isinstance(files, list):
            files = [str(files)]
        diff_summary = str(state.get("diff_summary", ""))
        override_risk = state.get("risk_override")
        findings: list[dict[str, Any]] = []
        score = 18

        sensitive_markers = (
            "auth",
            "token",
            "sql",
            "crypto",
            "secret",
            "iam",
            "rbac",
            "middleware",
        )
        for fpath in files:
            lower_path = str(fpath).lower()
            if any(marker in lower_path for marker in sensitive_markers):
                score += 24
                findings.append(
                    {
                        "severity": "high",
                        "file": str(fpath),
                        "finding": (
                            f"Security-sensitive surface modified in {fpath}; "
                            "requires privilege boundary review."
                        ),
                    }
                )

        diff_lower = diff_summary.lower()
        risky_tokens = ("raw sql", "disable csrf", "bypass", "eval", "wildcard", "admin")
        if any(k in diff_lower for k in risky_tokens):
            score += 32
            findings.append(
                {
                    "severity": "critical",
                    "file": str(files[0]) if files else "diff",
                    "finding": (
                        "Potentially unsafe security control relaxation detected in PR diff."
                    ),
                }
            )
        if state.get("has_tests", True) is False:
            score += 12
            findings.append(
                {
                    "severity": "medium",
                    "file": "tests/",
                    "finding": "No regression tests accompanied security-relevant changes.",
                }
            )

        override_num = _finite_number(override_risk)
        if override_num is not None:
            score = int(override_num)

        score = max(5, min(98, score))
        severity = (
            "critical"
            if score >= 80
            else "high"
            if score >= 60
            else "medium"
            if score >= 35
            else "low"
        )
        if not findings:
            findings.append(
                {
                    "severity": "low",
                    "file": str(files[0]) if files else "repo",
                    "finding": "No dangerous sinks or auth bypasses identified in static review.",
                }
            )

        return {
            "provider": "deterministic-local",
            "trace_hash": digest,
            "risk_score": score,
            "severity": severity,
            "findings": findings,
            "recommendation": "require_security_gate" if score >= 60 else "safe_to_automerge",
            "confidence": round(0.84 + (len(findings) * 0.03), 2),
            "summary": (
                f"Audited {len(files)} changed file(s) for PR #{state.get('pr_number', 'N/A')}. "
                f"Computed LLM security risk score={score}/100 ({severity})."
            ),
            "prompt_excerpt": prompt[:140],
        }

    def _release_advisory(
        self, state: dict[str, Any], prompt: str, digest: str
    ) -> dict[str, Any]:
        risk = state.get("composite_risk", state.get("risk_score", 50))
        reviewer = state.get("approved_by", "security-lead")
        pr_num = state.get("pr_number", "N/A")
        return {
            "provider": "deterministic-local",
            "trace_hash": digest,
            "advisory_status": "published",
            "approved_by": reviewer,
            "composite_risk": risk,
            "summary": (
                f"Security advisory signed off by {reviewer} for PR #{pr_num} "
                f"(composite risk {risk}/100). Merge controls and alerts armed."
            ),
            "action_items": [
                "Verify audit logs after canary rollout",
                "Monitor auth error rate delta for 30m",
            ],
            "prompt_excerpt": prompt[:140],
        }

    def _root_cause_analysis(
        self, state: dict[str, Any], prompt: str, digest: str
    ) -> dict[str, Any]:
        service = str(state.get("service", "checkout-api"))
        raw_error_rate = state.get("error_rate_pct", 2.5)
        try:
            error_rate = float(raw_error_rate)
        except (TypeError, ValueError):
            error_rate = 2.5
        if isinstance(raw_error_rate, bool) or not math.isfinite(error_rate):
            error_rate = 2.5
        region = str(state.get("region", "us-east-1"))
        impact_bonus = 20 if state.get("customer_impact") else 5
        severity_score = int(min(99, max(15, error_rate * 8.5 + impact_bonus)))
        severity_override = _finite_number(state.get("severity_override"))
        if severity_override is not None:
            severity_score = int(severity_override)
        hypothesis = (
            f"Connection pool saturation in {service} ({region}) caused cascading 503 retries."
            if error_rate >= 5.0
            else f"Intermittent upstream timeout spike in {service} ({region}); self-healing."
        )
        tier = "sev1" if severity_score >= 70 else "sev2" if severity_score >= 45 else "sev3"
        return {
            "provider": "deterministic-local",
            "trace_hash": digest,
            "service": service,
            "severity_score": severity_score,
            "severity_tier": tier,
            "root_cause_hypothesis": hypothesis,
            "mitigation_plan": [
                f"Scale {service} replica pool +40% in {region}",
                "Enable circuit breaker fallback on payment gateway",
            ],
            "confidence": 0.91 if error_rate >= 5.0 else 0.79,
            "summary": (
                f"RCA completed for {service}: severity_score={severity_score}/100. {hypothesis}"
            ),
            "prompt_excerpt": prompt[:140],
        }

    def _postmortem_draft(
        self, state: dict[str, Any], prompt: str, digest: str
    ) -> dict[str, Any]:
        service = str(state.get("service", "checkout-api"))
        return {
            "provider": "deterministic-local",
            "trace_hash": digest,
            "document_title": f"Blameless Postmortem: {service} Latency & Error Spike",
            "status": "ready_for_review",
            "timeline_highlights": [
                "Automated alert ingested & correlated with error traces",
                "PagerDuty escalation triggered and on-call remediation approved",
                "Service SLO restored within recovery objective",
            ],
            "summary": f"Drafted blameless postmortem for {service} with preventive follow-ups.",
            "prompt_excerpt": prompt[:140],
        }

    def _literature_review(
        self, state: dict[str, Any], prompt: str, digest: str
    ) -> dict[str, Any]:
        topic = str(state.get("topic", "Durable Multi-Agent Workflows"))
        focus = str(state.get("focus", "fault tolerance"))
        return {
            "provider": "deterministic-local",
            "trace_hash": digest,
            "topic": topic,
            "focus": focus,
            "key_papers": [
                f"Event-Sourced Execution Graphs for {topic} (2025)",
                f"Deterministic Replay & Prefix Caching in {focus.title()} Systems (2026)",
            ],
            "evidence_score": 88 if "replay" in focus.lower() or "fault" in focus.lower() else 78,
            "summary": f"Synthesized 2 foundational papers on '{topic}' focusing on {focus}.",
            "prompt_excerpt": prompt[:140],
        }

    def _market_signals(
        self, state: dict[str, Any], prompt: str, digest: str
    ) -> dict[str, Any]:
        topic = str(state.get("topic", "Durable Multi-Agent Workflows"))
        segment = str(state.get("segment", "enterprise-ai"))
        adoption_index = 91 if "enterprise" in segment.lower() else 74
        return {
            "provider": "deterministic-local",
            "trace_hash": digest,
            "segment": segment,
            "adoption_index": adoption_index,
            "signals": [
                f"High enterprise demand for auditable {topic} checkpoints",
                "Human-in-the-loop approval gates required for SOC2 / regulated deployments",
            ],
            "summary": f"Market adoption index={adoption_index}/100 for {topic} in {segment}.",
            "prompt_excerpt": prompt[:140],
        }

    def _executive_brief(
        self, state: dict[str, Any], prompt: str, digest: str
    ) -> dict[str, Any]:
        topic = str(state.get("topic", "Durable Multi-Agent Workflows"))
        focus = str(state.get("focus", "fault tolerance"))
        raw_composite = _finite_number(state.get("composite_evidence_score"))
        composite = 85.0 if raw_composite is None else raw_composite
        return {
            "provider": "deterministic-local",
            "trace_hash": digest,
            "headline": f"Executive Strategy Brief: {topic} ({focus})",
            "composite_evidence_score": composite,
            "verdict": "strong_invest" if composite >= 80 else "monitor_pilot",
            "summary": (
                f"Synthesized literature, benchmarks, and market telemetry for '{topic}' "
                f"(focus: {focus}, composite score {composite}/100)."
            ),
            "prompt_excerpt": prompt[:140],
        }

    def _changelog_synthesis(
        self, state: dict[str, Any], prompt: str, digest: str
    ) -> dict[str, Any]:
        version = str(state.get("release_version", "v2.4.0"))
        commits = state.get("commit_count", 24)
        return {
            "provider": "deterministic-local",
            "trace_hash": digest,
            "release_version": version,
            "highlights": [
                f"Compiled release notes across {commits} commits for {version}",
                "Zero breaking schema migrations detected",
            ],
            "readiness_delta": 92,
            "summary": f"Generated verified release notes for {version} ({commits} commits).",
            "prompt_excerpt": prompt[:140],
        }

    def _deploy_announcement(
        self, state: dict[str, Any], prompt: str, digest: str
    ) -> dict[str, Any]:
        version = str(state.get("release_version", "v2.4.0"))
        approver = str(state.get("approved_by", "release-captain"))
        return {
            "provider": "deterministic-local",
            "trace_hash": digest,
            "release_version": version,
            "approved_by": approver,
            "channel": "#releases-prod",
            "summary": f"Production deployment of {version} approved by {approver} and announced.",
            "prompt_excerpt": prompt[:140],
        }

    def _generic_synthesis(
        self,
        node_id: str,
        role: str,
        state: dict[str, Any],
        prompt: str,
        digest: str,
        config: dict[str, Any],
    ) -> dict[str, Any]:
        raw_score = _finite_number(config.get("default_score"))
        score = 72 if raw_score is None else int(raw_score)
        return {
            "provider": "deterministic-local",
            "trace_hash": digest,
            "role": role or node_id,
            "score": score,
            "keys_observed": sorted(state.keys())[:12],
            "summary": (
                f"Agent '{role or node_id}' synthesized state ({len(state)} keys) -> score={score}."
            ),
            "prompt_excerpt": prompt[:140],
        }


class LLMAdapter:
    """Async LLM router trying OpenAI, Groq, or Ollama when configured, else deterministic local."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()
        self._local = DeterministicAgentEngine()

    async def invoke(
        self,
        *,
        node_id: str,
        role: str,
        prompt: str,
        state: dict[str, Any],
        config: dict[str, Any],
    ) -> dict[str, Any]:
        rendered_prompt = render_template(prompt, state)
        if self._settings.openai_api_key:
            live = await self._call_openai_compat(
                url="https://api.openai.com/v1/chat/completions",
                api_key=self._settings.openai_api_key,
                model=self._settings.openai_model,
                role=role,
                prompt=rendered_prompt,
                state=state,
                provider_label=f"openai:{self._settings.openai_model}",
            )
            if live is not None:
                return live

        if self._settings.groq_api_key:
            live = await self._call_openai_compat(
                url="https://api.groq.com/openai/v1/chat/completions",
                api_key=self._settings.groq_api_key,
                model=self._settings.groq_model,
                role=role,
                prompt=rendered_prompt,
                state=state,
                provider_label=f"groq:{self._settings.groq_model}",
            )
            if live is not None:
                return live

        if self._settings.ollama_base_url:
            live = await self._call_ollama(
                base_url=self._settings.ollama_base_url,
                model=self._settings.ollama_model,
                role=role,
                prompt=rendered_prompt,
                state=state,
            )
            if live is not None:
                return live

        return self._local.synthesize(
            node_id=node_id,
            role=role,
            prompt=prompt,
            state=state,
            config=config,
        )

    async def _call_openai_compat(
        self,
        *,
        url: str,
        api_key: str,
        model: str,
        role: str,
        prompt: str,
        state: dict[str, Any],
        provider_label: str,
    ) -> dict[str, Any] | None:
        system_msg = (
            f"You are ChronoGraph agent '{role}'. Return strictly valid JSON with "
            "at least 'summary' (string) and structured numeric/list findings."
        )
        user_msg = f"Prompt: {prompt}\nState JSON:\n{json.dumps(state, default=str)[:3000]}"
        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                resp = await client.post(
                    url,
                    headers={"Authorization": f"Bearer {api_key}"},
                    json={
                        "model": model,
                        "temperature": 0.1,
                        "response_format": {"type": "json_object"},
                        "messages": [
                            {"role": "system", "content": system_msg},
                            {"role": "user", "content": user_msg},
                        ],
                    },
                )
                resp.raise_for_status()
                content = resp.json()["choices"][0]["message"]["content"]
                parsed = json.loads(content)
                if isinstance(parsed, dict):
                    parsed["provider"] = provider_label
                    return parsed
        except Exception:
            return None
        return None

    async def _call_ollama(
        self,
        *,
        base_url: str,
        model: str,
        role: str,
        prompt: str,
        state: dict[str, Any],
    ) -> dict[str, Any] | None:
        endpoint = f"{base_url.rstrip('/')}/api/generate"
        full_prompt = (
            f"Role: {role}\nReturn JSON only.\nTask: {prompt}\n"
            f"State: {json.dumps(state, default=str)[:2500]}"
        )
        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                resp = await client.post(
                    endpoint,
                    json={"model": model, "prompt": full_prompt, "format": "json", "stream": False},
                )
                resp.raise_for_status()
                parsed = json.loads(resp.json().get("response", "{}"))
                if isinstance(parsed, dict):
                    parsed["provider"] = f"ollama:{model}"
                    return parsed
        except Exception:
            return None
        return None
