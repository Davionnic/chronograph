"""Tests for the ChronoGraph Rich Typer CLI (validate, run --in-process, fork, demo)."""

from __future__ import annotations

import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from typer.testing import CliRunner

from chronograph.cli.main import app as cli_app
from chronograph.config import clear_settings_cache

runner = CliRunner()


def test_cli_validate_valid_and_cyclic_yaml(tmp_path: Path) -> None:
    valid_file = tmp_path / "valid.yaml"
    valid_file.write_text(
        """
slug: cli-valid
nodes:
  - id: a
    node_type: transform
  - id: b
    node_type: llm_agent
edges:
  - source: a
    target: b
""",
        encoding="utf-8",
    )
    ok = runner.invoke(cli_app, ["validate", str(valid_file)])
    assert ok.exit_code == 0
    assert "Valid DAG" in ok.stdout

    cyclic_file = tmp_path / "cyclic.yaml"
    cyclic_file.write_text(
        """
slug: cli-cyclic
nodes:
  - id: a
    node_type: transform
  - id: b
    node_type: transform
edges:
  - source: a
    target: b
  - source: b
    target: a
""",
        encoding="utf-8",
    )
    bad = runner.invoke(cli_app, ["validate", str(cyclic_file)])
    assert bad.exit_code == 1
    assert "Cycle detected" in bad.stdout


def test_cli_run_and_fork_in_process(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_file = tmp_path / "cli_run.db"
    monkeypatch.setenv("CHRONOGRAPH_DATABASE_URL", f"sqlite+aiosqlite:///{db_file.as_posix()}")
    monkeypatch.setenv("CHRONOGRAPH_BASE_BACKOFF_MS", "5")
    clear_settings_cache()

    run_res = runner.invoke(
        cli_app,
        [
            "run",
            "research-fanout-synthesis",
            "--input-json",
            json.dumps({"topic": "CLI Workflows", "focus": "speed", "segment": "enterprise"}),
            "--in-process",
        ],
    )
    assert run_res.exit_code == 0
    match = re.search(r"run-[0-9a-f]{12}", run_res.stdout)
    assert match is not None
    run_id = match.group(0)

    fork_res = runner.invoke(
        cli_app,
        [
            "fork",
            run_id,
            "--from-node",
            "executive_brief",
            "--patch-json",
            json.dumps({"focus": "zero-ms-replay"}),
            "--in-process",
        ],
    )
    assert fork_res.exit_code == 0
    assert "YES (0ms)" in fork_res.stdout
    clear_settings_cache()


def test_cli_run_from_yaml_file_in_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_file = tmp_path / "cli_yaml.db"
    monkeypatch.setenv("CHRONOGRAPH_DATABASE_URL", f"sqlite+aiosqlite:///{db_file.as_posix()}")
    clear_settings_cache()

    example_yaml = Path(__file__).resolve().parents[2] / "examples" / "pr_review_workflow.yaml"
    res = runner.invoke(cli_app, ["run", str(example_yaml), "--in-process"])
    assert res.exit_code == 0
    assert "pr-security-review-example" in res.stdout
    clear_settings_cache()


def test_cli_run_from_yaml_updates_existing_slug_in_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_file = tmp_path / "cli_yaml_update.db"
    monkeypatch.setenv("CHRONOGRAPH_DATABASE_URL", f"sqlite+aiosqlite:///{db_file.as_posix()}")
    clear_settings_cache()

    wf_file = tmp_path / "editable.yaml"
    wf_file.write_text(
        """
slug: editable-cli-wf
name: Editable v1
nodes:
  - id: first_step
    node_type: transform
edges: []
""",
        encoding="utf-8",
    )
    res1 = runner.invoke(cli_app, ["run", str(wf_file), "--in-process"])
    assert res1.exit_code == 0
    assert "first_step" in res1.stdout

    wf_file.write_text(
        """
slug: editable-cli-wf
name: Editable v2
nodes:
  - id: second_step
    node_type: transform
edges: []
""",
        encoding="utf-8",
    )
    res2 = runner.invoke(cli_app, ["run", str(wf_file), "--in-process"])
    assert res2.exit_code == 0
    assert "second_step" in res2.stdout
    assert "first_step" not in res2.stdout
    clear_settings_cache()


def test_cli_demo_end_to_end() -> None:
    res = runner.invoke(cli_app, ["demo"])
    assert res.exit_code == 0
    assert "Phase 2: Approved Parent Run Checkpoints" in res.stdout
    assert "Phase 3: Time-Travel Fork" in res.stdout
    assert "YES (0ms)" in res.stdout


def _plain(text: str) -> str:
    return re.sub(r"\x1b\[[0-9;]*m", "", text)


def _stub_post(monkeypatch: pytest.MonkeyPatch, status: int, body: dict) -> None:
    import httpx

    def fake_post(url: str, json: dict, timeout: float) -> httpx.Response:
        request = httpx.Request("POST", url)
        return httpx.Response(status, json=body, request=request)

    monkeypatch.setattr(httpx, "post", fake_post)


def test_cli_remote_run_reports_api_error_detail(monkeypatch: pytest.MonkeyPatch) -> None:
    _stub_post(monkeypatch, 404, {"detail": "Workflow 'missing' not found."})
    result = runner.invoke(cli_app, ["run", "missing"])
    assert result.exit_code == 1
    assert result.exception is None or isinstance(result.exception, SystemExit)
    assert "API request failed (404)" in _plain(result.stdout)
    assert "Workflow 'missing' not found." in _plain(result.stdout)


def test_cli_remote_fork_reports_api_error_detail(monkeypatch: pytest.MonkeyPatch) -> None:
    _stub_post(monkeypatch, 422, {"detail": "Node 'nope' is not part of this run."})
    result = runner.invoke(cli_app, ["fork", "run_1", "--from-node", "nope"])
    assert result.exit_code == 1
    assert "API request failed (422)" in _plain(result.stdout)
    assert "not part of this run" in _plain(result.stdout)


def test_cli_remote_run_reports_unreachable_server(monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx

    def fake_post(url: str, json: dict, timeout: float) -> httpx.Response:
        raise httpx.ConnectError("Connection refused", request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", fake_post)
    result = runner.invoke(cli_app, ["run", "any-workflow"])
    assert result.exit_code == 1
    assert "Could not reach the ChronoGraph API" in _plain(result.stdout)
    assert "--in-process" in _plain(result.stdout)


def _isolated_runs_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    db_file = tmp_path / name
    monkeypatch.setenv("CHRONOGRAPH_DATABASE_URL", f"sqlite+aiosqlite:///{db_file.as_posix()}")
    clear_settings_cache()


def test_cli_runs_lists_seeded_runs_in_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolated_runs_db(tmp_path, monkeypatch, "cli_runs.db")
    result = runner.invoke(cli_app, ["runs", "--in-process"], env={"COLUMNS": "200"})
    assert result.exit_code == 0, result.stdout
    out = _plain(result.stdout)
    assert "Workflow Runs (11)" in out
    assert "research-fanout-synthesis" in out
    assert "forked from" in out
    clear_settings_cache()


def test_cli_runs_filters_by_workflow_status_and_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolated_runs_db(tmp_path, monkeypatch, "cli_runs_filter.db")
    limited = runner.invoke(
        cli_app, ["runs", "--in-process", "--limit", "3"], env={"COLUMNS": "200"}
    )
    assert limited.exit_code == 0, limited.stdout
    assert "Workflow Runs (3)" in _plain(limited.stdout)

    failed = runner.invoke(
        cli_app, ["runs", "--in-process", "--status", "failed"], env={"COLUMNS": "200"}
    )
    assert failed.exit_code == 0, failed.stdout
    failed_out = _plain(failed.stdout)
    assert "Workflow Runs (1)" in failed_out
    assert "FAILED" in failed_out
    assert "SUCCEEDED" not in failed_out
    assert "WAITING_APPROVAL" not in failed_out

    missing = runner.invoke(
        cli_app,
        ["runs", "--in-process", "--workflow", "no-such-workflow"],
        env={"COLUMNS": "200"},
    )
    assert missing.exit_code == 0, missing.stdout
    assert "No workflow runs found" in _plain(missing.stdout)

    bad_status = runner.invoke(cli_app, ["runs", "--in-process", "--status", "paused"])
    assert bad_status.exit_code == 2
    clear_settings_cache()


def test_cli_runs_remote_reads_api(monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx

    captured: dict[str, object] = {}

    def fake_get(url: str, params: dict, timeout: float) -> httpx.Response:
        captured["url"] = url
        captured["params"] = params
        return httpx.Response(
            200,
            json=[
                {
                    "run_id": "run-abc123def456",
                    "workflow_slug": "research-fanout-synthesis",
                    "status": "succeeded",
                    "parent_run_id": None,
                    "forked_from_node": None,
                    "total_duration_ms": 42,
                    "executed_steps": 5,
                    "replayed_steps": 0,
                    "created_at": "2026-12-31T10:00:00",
                }
            ],
            request=httpx.Request("GET", url),
        )

    monkeypatch.setattr(httpx, "get", fake_get)
    result = runner.invoke(
        cli_app,
        ["runs", "--workflow", "research-fanout-synthesis", "--limit", "5"],
        env={"COLUMNS": "200"},
    )
    assert result.exit_code == 0, result.stdout
    assert captured["url"] == "http://127.0.0.1:8000/api/v1/runs"
    assert captured["params"] == {"limit": 5, "workflow_slug": "research-fanout-synthesis"}
    assert "run-abc123def456" in _plain(result.stdout)


def test_cli_runs_remote_unreachable_exits_cleanly(monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx

    def fake_get(url: str, params: dict, timeout: float) -> httpx.Response:
        raise httpx.ConnectError("Connection refused", request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx, "get", fake_get)
    result = runner.invoke(cli_app, ["runs"])
    assert result.exit_code == 1
    assert "Could not reach the ChronoGraph API" in _plain(result.stdout)
    assert "--in-process" in _plain(result.stdout)


def test_cli_workflows_lists_seeded_workflows_in_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolated_runs_db(tmp_path, monkeypatch, "cli_workflows.db")
    result = runner.invoke(cli_app, ["workflows", "--in-process"], env={"COLUMNS": "200"})
    assert result.exit_code == 0, result.stdout
    out = _plain(result.stdout)
    assert "Workflows (" in out
    assert "research-fanout-synthesis" in out
    assert "pr-security-review" in out
    assert "nodes=" in out
    assert "layers=" in out
    clear_settings_cache()


def test_cli_workflows_remote_reads_api(monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx

    captured: dict[str, object] = {}

    def fake_get(url: str, params: dict, timeout: float) -> httpx.Response:
        captured["url"] = url
        return httpx.Response(
            200,
            json=[
                {
                    "slug": "invoice-approval",
                    "name": "Invoice Approval",
                    "description": "Route invoices to finance for sign-off.",
                    "version": 3,
                    "is_active": False,
                    "node_count": 4,
                    "edge_count": 3,
                    "layer_count": 2,
                    "created_at": "2026-12-31T10:00:00",
                    "updated_at": "2026-12-31T10:00:00",
                }
            ],
            request=httpx.Request("GET", url),
        )

    monkeypatch.setattr(httpx, "get", fake_get)
    result = runner.invoke(cli_app, ["workflows"], env={"COLUMNS": "200"})
    assert result.exit_code == 0, result.stdout
    out = _plain(result.stdout)
    assert captured["url"] == "http://127.0.0.1:8000/api/v1/workflows"
    assert "invoice-approval  v3  inactive  nodes=4  edges=3  layers=2" in out
    assert "Route invoices to finance" in out


def test_cli_workflows_remote_unreachable_exits_cleanly(monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx

    def fake_get(url: str, params: dict, timeout: float) -> httpx.Response:
        raise httpx.ConnectError("Connection refused", request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx, "get", fake_get)
    result = runner.invoke(cli_app, ["workflows"])
    assert result.exit_code == 1
    assert "Could not reach the ChronoGraph API" in _plain(result.stdout)


def test_cli_approvals_lists_seeded_requests_in_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolated_runs_db(tmp_path, monkeypatch, "cli_approvals.db")
    result = runner.invoke(cli_app, ["approvals", "--in-process"], env={"COLUMNS": "200"})
    assert result.exit_code == 0, result.stdout
    out = _plain(result.stdout)
    assert "Approval Requests (4)" in out
    assert "PENDING" in out
    assert "reviewer=sre-captain" in out

    pending = runner.invoke(
        cli_app, ["approvals", "--in-process", "--status", "pending"], env={"COLUMNS": "200"}
    )
    assert pending.exit_code == 0, pending.stdout
    pending_out = _plain(pending.stdout)
    assert "Approval Requests (2)" in pending_out
    assert "APPROVED" not in pending_out
    clear_settings_cache()


def test_cli_approvals_rejects_unknown_status() -> None:
    result = runner.invoke(cli_app, ["approvals", "--in-process", "--status", "bogus"])
    assert result.exit_code == 2
    assert "Unknown approval status" in _plain(result.stdout)


def test_cli_approvals_remote_passes_status_filter(monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx

    captured: dict[str, object] = {}

    def fake_get(url: str, params: dict, timeout: float) -> httpx.Response:
        captured["url"] = url
        captured["params"] = dict(params)
        return httpx.Response(
            200,
            json=[
                {
                    "id": 7,
                    "run_id": "run-abc",
                    "workflow_slug": "release-approval-pipeline",
                    "node_id": "prod_release_gate",
                    "prompt": "Promote release v3.0.0 to prod?",
                    "state_preview": {},
                    "status": "rejected",
                    "reviewer": "release-manager",
                    "comment": "Canary error rate too high.",
                    "created_at": "2026-12-31T10:00:00",
                    "resolved_at": "2026-12-31T10:05:00",
                }
            ],
            request=httpx.Request("GET", url),
        )

    monkeypatch.setattr(httpx, "get", fake_get)
    result = runner.invoke(cli_app, ["approvals", "--status", "Rejected"], env={"COLUMNS": "200"})
    assert result.exit_code == 0, result.stdout
    out = _plain(result.stdout)
    assert captured["url"] == "http://127.0.0.1:8000/api/v1/approvals"
    assert captured["params"] == {"status": "rejected"}
    assert "#7" in out
    assert "REJECTED  run=run-abc" in out
    assert "reviewer=release-manager  comment=Canary error rate too high." in out


def test_cli_approvals_remote_unreachable_exits_cleanly(monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx

    def fake_get(url: str, params: dict, timeout: float) -> httpx.Response:
        raise httpx.ConnectError("Connection refused", request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx, "get", fake_get)
    result = runner.invoke(cli_app, ["approvals"])
    assert result.exit_code == 1
    assert "Could not reach the ChronoGraph API" in _plain(result.stdout)


def test_cli_dlq_lists_seeded_items_in_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolated_runs_db(tmp_path, monkeypatch, "cli_dlq.db")
    result = runner.invoke(cli_app, ["dlq", "--in-process"], env={"COLUMNS": "200"})
    assert result.exit_code == 0, result.stdout
    out = _plain(result.stdout)
    assert "Dead-Letter Queue (1)" in out
    assert "node=log_correlator" in out
    assert "attempts=3  unresolved" in out

    resolved = runner.invoke(
        cli_app, ["dlq", "--in-process", "--resolved"], env={"COLUMNS": "200"}
    )
    assert resolved.exit_code == 0, resolved.stdout
    assert "No dead-letter queue items found" in _plain(resolved.stdout)
    clear_settings_cache()


def test_cli_dlq_remote_passes_resolved_filter(monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx

    captured: dict[str, object] = {}

    def fake_get(url: str, params: dict, timeout: float) -> httpx.Response:
        captured["url"] = url
        captured["params"] = dict(params)
        return httpx.Response(
            200,
            json=[
                {
                    "id": 5,
                    "run_id": "run-dlq",
                    "workflow_slug": "research-fanout-synthesis",
                    "node_id": "paper_search",
                    "attempts": 4,
                    "error_message": "Search API timed out after 4 attempts.",
                    "payload": {},
                    "resolved": True,
                    "created_at": "2026-12-31T10:00:00",
                    "resolved_at": "2026-12-31T11:00:00",
                }
            ],
            request=httpx.Request("GET", url),
        )

    monkeypatch.setattr(httpx, "get", fake_get)
    result = runner.invoke(cli_app, ["dlq", "--resolved"], env={"COLUMNS": "200"})
    assert result.exit_code == 0, result.stdout
    out = _plain(result.stdout)
    assert captured["url"] == "http://127.0.0.1:8000/api/v1/dlq"
    assert captured["params"] == {"resolved": "true"}
    assert "#5" in out
    assert "attempts=4  resolved  run=run-dlq" in out
    assert "Search API timed out" in out


def test_cli_dlq_remote_unreachable_exits_cleanly(monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx

    def fake_get(url: str, params: dict, timeout: float) -> httpx.Response:
        raise httpx.ConnectError("Connection refused", request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx, "get", fake_get)
    result = runner.invoke(cli_app, ["dlq"])
    assert result.exit_code == 1
    assert "Could not reach the ChronoGraph API" in _plain(result.stdout)


def test_cli_inspect_run_exports_persisted_debugger_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import httpx

    _isolated_runs_db(tmp_path, monkeypatch, "cli_inspect.db")
    blueprint = tmp_path / "trace.yaml"
    blueprint.write_text(
        """
slug: trace-observability
nodes:
  - id: trace_step
    node_type: transform
    config:
      set:
        marker: persisted
edges: []
""",
        encoding="utf-8",
    )
    run = runner.invoke(
        cli_app,
        ["run", str(blueprint), "--in-process", "--input-json",
         '{"topic":"Trace observability"}'],
    )
    assert run.exit_code == 0, run.stdout
    match = re.search(r"run-[0-9a-f]{12}", run.stdout)
    assert match is not None
    run_id = match.group(0)

    report = runner.invoke(cli_app, ["inspect-run", run_id, "--in-process", "--json"])
    assert report.exit_code == 0, report.stdout
    payload = json.loads(report.stdout)
    assert payload["run_id"] == run_id
    assert payload["status"] == "succeeded"
    assert payload["input_data"]["topic"] == "Trace observability"
    assert payload["steps"]
    assert any(step["state_diff"]["added"] for step in payload["steps"])
    event_sequences = [event["seq"] for event in payload["events"]]
    assert event_sequences == sorted(set(event_sequences))
    assert payload["events"]

    report_again = runner.invoke(cli_app, ["inspect-run", run_id, "--in-process", "--json"])
    assert report_again.exit_code == 0, report_again.stdout
    assert json.loads(report_again.stdout) == payload

    summary = runner.invoke(cli_app, ["inspect-run", run_id, "--in-process"])
    assert summary.exit_code == 0, summary.stdout
    assert "Durable Run Checkpoints" in _plain(summary.stdout)
    assert f"Execution Events ({len(event_sequences)})" in _plain(summary.stdout)

    def fake_get(url: str, params: dict, timeout: float) -> httpx.Response:
        assert url == f"http://127.0.0.1:8000/api/v1/runs/{run_id}"
        assert params == {}
        return httpx.Response(200, json=payload, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx, "get", fake_get)
    remote = runner.invoke(cli_app, ["inspect-run", run_id, "--json"])
    assert remote.exit_code == 0, remote.stdout
    assert json.loads(remote.stdout) == payload
    clear_settings_cache()


def test_cli_inspect_missing_run_does_not_seed_demo_data(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolated_runs_db(tmp_path, monkeypatch, "cli_inspect_empty.db")
    result = runner.invoke(cli_app, ["inspect-run", "missing", "--in-process", "--json"])
    assert result.exit_code == 1
    assert "not found" in result.stderr
    with closing(sqlite3.connect(tmp_path / "cli_inspect_empty.db")) as conn:
        assert conn.execute("select count(*) from workflow_runs").fetchone()[0] == 0
    clear_settings_cache()


def test_cli_inspect_run_remote_not_found(monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx

    def fake_get(url: str, params: dict, timeout: float) -> httpx.Response:
        return httpx.Response(
            404, json={"detail": "Run 'missing' not found."}, request=httpx.Request("GET", url)
        )

    monkeypatch.setattr(httpx, "get", fake_get)
    result = runner.invoke(cli_app, ["inspect-run", "missing", "--json"])
    assert result.exit_code == 1
    assert "API request failed (404)" in _plain(result.stdout)

def test_cli_approval_decisions_resume_selected_gate_or_cancel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolated_runs_db(tmp_path, monkeypatch, "cli_decisions.db")
    blueprint = tmp_path / "approval.yaml"
    blueprint.write_text(
        """
slug: cli-approval
nodes:
  - id: gate_a
    node_type: human_gate
    config: {prompt: "Approve A?"}
  - id: gate_b
    node_type: human_gate
    config: {prompt: "Approve B?"}
  - id: finish
    node_type: transform
    config: {set: {done: true}}
edges:
  - {source: gate_a, target: finish}
  - {source: gate_b, target: finish}
""",
        encoding="utf-8",
    )

    def start() -> str:
        result = runner.invoke(cli_app, ["run", str(blueprint), "--in-process"])
        assert result.exit_code == 0, result.stdout
        match = re.search(r"run-[0-9a-f]{12}", result.stdout)
        assert match is not None
        return match.group(0)

    def inspect(run_id: str) -> dict:
        result = runner.invoke(cli_app, ["inspect-run", run_id, "--in-process", "--json"])
        assert result.exit_code == 0, result.stdout
        return json.loads(result.stdout)

    run_id = start()
    before = inspect(run_id)
    assert before["status"] == "waiting_approval"
    wrong_gate = runner.invoke(
        cli_app, ["approve", run_id, "--node", "missing", "--reviewer", "reviewer", "--in-process"]
    )
    assert wrong_gate.exit_code == 1
    assert "No pending approval request" in wrong_gate.stderr
    assert inspect(run_id) == before

    approved_b = runner.invoke(
        cli_app, ["approve", run_id, "--node", "gate_b", "--reviewer", "reviewer-b",
                  "--comment", "B cleared", "--patch-json", '{"approved_config":42}',
                  "--in-process"]
    )
    assert approved_b.exit_code == 0, approved_b.stdout
    after_b = inspect(run_id)
    assert after_b["status"] == "waiting_approval"
    approvals = {item["node_id"]: item for item in after_b["approvals"]}
    assert approvals["gate_a"]["status"] == "pending"
    assert approvals["gate_b"]["status"] == "approved"
    assert approvals["gate_b"]["reviewer"] == "reviewer-b"
    assert approvals["gate_b"]["comment"] == "B cleared"
    assert after_b["state"]["approved_config"] == 42

    approved_a = runner.invoke(
        cli_app, ["approve", run_id, "--node", "gate_a", "--reviewer", "reviewer-a", "--in-process"]
    )
    assert approved_a.exit_code == 0, approved_a.stdout
    resumed = inspect(run_id)
    assert resumed["status"] == "succeeded"
    assert resumed["state"]["done"] is True
    assert resumed["state"]["approved_config"] == 42

    other_run = start()
    rejection = runner.invoke(
        cli_app, ["reject", other_run, "--node", "gate_b", "--reviewer", "reviewer-b",
                  "--comment", "Not ready", "--in-process"]
    )
    assert rejection.exit_code == 0, rejection.stdout
    cancelled = inspect(other_run)
    assert cancelled["status"] == "cancelled"
    assert not cancelled["state"].get("done")
    approvals = {item["node_id"]: item for item in cancelled["approvals"]}
    assert approvals["gate_b"]["status"] == "rejected"
    assert approvals["gate_b"]["comment"] == "Not ready"
    assert approvals["gate_a"]["status"] == "cancelled"
    assert any(event["event_type"] == "approval_rejected" for event in cancelled["events"])
    clear_settings_cache()


@pytest.mark.parametrize(
    ("command", "extra_args", "status", "patch"),
    [
        ("approve", ["--patch-json", '{"flag":true}'], "succeeded", {"flag": True}),
        ("reject", [], "cancelled", {}),
    ],
)
def test_cli_approval_posts_exact_decision_payload(
    monkeypatch: pytest.MonkeyPatch, command: str, extra_args: list[str],
    status: str, patch: dict,
) -> None:
    import httpx

    def fake_post(url: str, json: dict, timeout: float) -> httpx.Response:
        assert url == f"http://127.0.0.1:8000/api/v1/runs/run-demo/{command}"
        assert json == {
            "reviewer": "reviewer", "comment": "reviewed", "node_id": "gate", "state_patch": patch,
        }
        return httpx.Response(
            200, request=httpx.Request("POST", url),
            json={"run_id": "run-demo", "status": status, "total_duration_ms": 1,
                  "replayed_steps": 0, "executed_steps": 1, "steps": []},
        )

    monkeypatch.setattr(httpx, "post", fake_post)
    result = runner.invoke(
        cli_app, [command, "run-demo", "--node", "gate", "--reviewer", "reviewer",
                  "--comment", "reviewed", *extra_args]
    )
    assert result.exit_code == 0, result.stdout
    assert status in _plain(result.stdout)


def test_cli_approval_rejects_invalid_patch_before_api(monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx

    def unexpected_post(*args: object, **kwargs: object) -> None:
        pytest.fail("Invalid approval must not contact the API")

    monkeypatch.setattr(httpx, "post", unexpected_post)
    for invalid in ("[]", '{"bad":NaN}'):
        result = runner.invoke(
            cli_app, ["approve", "run-demo", "--node", "gate", "--reviewer", "reviewer",
                      "--patch-json", invalid]
        )
        assert result.exit_code == 2
