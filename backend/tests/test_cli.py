"""Tests for the ChronoGraph Rich Typer CLI (validate, run --in-process, fork, demo)."""

from __future__ import annotations

import json
import re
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
