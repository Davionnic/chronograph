"""Rich Typer CLI for ChronoGraph orchestration, DAG validation, and Time-Travel debugging."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
import typer
import uvicorn
from pydantic import ValidationError
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from sqlalchemy import select

from chronograph.db.models import StepExecution, WorkflowDefinition, WorkflowRun
from chronograph.db.session import dispose_engine, get_session_factory, init_db
from chronograph.domain.enums import RunStatus
from chronograph.domain.errors import ChronoGraphError
from chronograph.engine.dag_compiler import compile_dag, spec_to_graph_dict
from chronograph.engine.orchestrator import DurableOrchestrator
from chronograph.schemas.run import ApprovalDecisionRequest
from chronograph.seed import seed_demo_data, seed_workflows

app = typer.Typer(
    name="chronograph",
    help="ChronoGraph: Durable Multi-Agent DAG Orchestrator & Time-Travel State Debugger.",
    no_args_is_help=True,
)
console = Console()


def _post_api(url: str, payload: dict[str, Any], timeout: float) -> httpx.Response:
    """POST to the ChronoGraph API, turning transport and HTTP errors into clean CLI exits."""
    try:
        resp = httpx.post(url, json=payload, timeout=timeout)
        resp.raise_for_status()
    except httpx.HTTPStatusError as exc:
        try:
            detail = exc.response.json().get("detail", exc.response.text)
        except ValueError:
            detail = exc.response.text
        console.print(
            f"[bold red]API request failed ({exc.response.status_code}):[/bold red] {detail}"
        )
        raise typer.Exit(code=1) from exc
    except httpx.RequestError as exc:
        console.print(
            f"[bold red]Could not reach the ChronoGraph API at {url}:[/bold red] {exc}. "
            "Start it with 'chronograph serve' or use --in-process."
        )
        raise typer.Exit(code=1) from exc
    return resp


def _parse_json_arg(raw: str, option_name: str) -> dict[str, Any]:
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        console.print(f"[bold red]Invalid JSON for {option_name}:[/bold red] {exc}")
        raise typer.Exit(code=2) from exc
    if not isinstance(parsed, dict):
        console.print(f"[bold red]{option_name} must decode to a JSON object.[/bold red]")
        raise typer.Exit(code=2)
    return parsed


def _render_steps_table(
    *,
    title: str,
    run_id: str,
    status_label: str,
    replayed_steps: int,
    executed_steps: int,
    total_duration_ms: int,
    steps: list[dict[str, Any]],
) -> None:
    table = Table(title=title, show_header=True, header_style="bold cyan")
    table.add_column("Node ID", style="bold")
    table.add_column("Type")
    table.add_column("Status")
    table.add_column("Attempt", justify="right")
    table.add_column("Duration", justify="right")
    table.add_column("Replayed", justify="center")

    status_styles = {
        "succeeded": "green",
        "replayed": "cyan",
        "waiting_approval": "yellow",
        "failed": "red",
        "skipped": "dim",
    }

    for step in steps:
        st = str(step.get("status", ""))
        style = status_styles.get(st, "white")
        replayed = bool(step.get("replayed", False))
        table.add_row(
            str(step.get("node_id", "")),
            str(step.get("node_type", "")),
            f"[{style}]{st}[/{style}]",
            str(step.get("attempt", 1)),
            f"{step.get('duration_ms', 0)} ms",
            "[bold cyan]YES (0ms)[/bold cyan]" if replayed else "no",
        )

    console.print(
        Panel.fit(
            f"[bold]Run ID:[/bold] {run_id}   "
            f"[bold]Status:[/bold] {status_label}   "
            f"[bold]Executed:[/bold] {executed_steps}   "
            f"[bold]Replayed:[/bold] {replayed_steps}   "
            f"[bold]Total:[/bold] {total_duration_ms} ms",
            border_style="cyan",
        )
    )
    console.print(table)


@app.command()
def serve(
    host: str = typer.Option("127.0.0.1", help="Bind host address."),
    port: int = typer.Option(8000, help="Bind port number."),
    reload: bool = typer.Option(False, help="Enable uvicorn auto-reload."),
) -> None:
    """Start the ChronoGraph FastAPI + WebSocket server."""
    uvicorn.run("chronograph.main:app", host=host, port=port, reload=reload)


@app.command()
def seed() -> None:
    """Initialize database tables and idempotently seed demo DAG workflows and runs."""

    async def _seed() -> dict[str, int]:
        await init_db()
        factory = get_session_factory()
        async with factory() as session:
            return await seed_demo_data(session)

    summary = asyncio.run(_seed())
    console.print(
        f"[bold green]Seed complete:[/bold green] "
        f"{summary['workflows_created']} workflow(s) created, "
        f"{summary['runs_created']} run(s) created."
    )


@app.command()
def validate(
    yaml_path: Path = typer.Argument(
        ..., exists=True, readable=True, help="Path to workflow YAML."
    ),
) -> None:
    """Validate a YAML workflow blueprint, verifying acyclicity and topological layers."""
    yaml_text = yaml_path.read_text(encoding="utf-8")
    try:
        compiled = compile_dag(yaml_text)
    except ChronoGraphError as exc:
        console.print(f"[bold red]DAG validation failed:[/bold red] {exc}")
        raise typer.Exit(code=1) from exc

    dag_title = f"Valid DAG: {compiled.spec.slug or yaml_path.stem}"
    table = Table(title=dag_title, header_style="bold green")
    table.add_column("Layer", justify="right")
    table.add_column("Nodes (Parallel Wave)")
    for idx, layer in enumerate(compiled.layers):
        table.add_row(str(idx), ", ".join(layer))

    console.print(table)
    console.print(
        f"[green]OK[/green] {len(compiled.spec.nodes)} nodes, "
        f"{len(compiled.spec.edges)} edges, {len(compiled.layers)} topological layers."
    )


@app.command()
def run(
    workflow: str = typer.Argument(
        ..., help="Registered workflow slug or path to a YAML blueprint."
    ),
    input_json: str = typer.Option("{}", "--input-json", help="JSON input payload for the run."),
    in_process: bool = typer.Option(
        False,
        "--in-process",
        help="Execute directly in-process without needing a running HTTP server.",
    ),
    api_url: str = typer.Option("http://127.0.0.1:8000", "--api-url", help="ChronoGraph API URL."),
) -> None:
    """Execute a workflow DAG either against the REST API or directly --in-process."""
    payload = _parse_json_arg(input_json, "--input-json")
    wf_path = Path(workflow)

    if in_process:
        async def _run_in_process() -> tuple[Any, list[dict[str, Any]]]:
            await init_db()
            factory = get_session_factory()
            orchestrator = DurableOrchestrator()
            async with factory() as session:
                await seed_workflows(session)
                slug = workflow
                effective_input = dict(payload)

                if wf_path.is_file():
                    yaml_text = wf_path.read_text(encoding="utf-8")
                    compiled = compile_dag(yaml_text)
                    slug = compiled.spec.slug or wf_path.stem
                    if not effective_input and compiled.spec.default_input:
                        effective_input = dict(compiled.spec.default_input)
                    stmt = select(WorkflowDefinition).where(WorkflowDefinition.slug == slug)
                    existing = (await session.execute(stmt)).scalar_one_or_none()
                    if existing is None:
                        session.add(
                            WorkflowDefinition(
                                slug=slug,
                                name=compiled.spec.name or slug,
                                description=compiled.spec.description,
                                version=1,
                                graph_json=json.dumps(spec_to_graph_dict(compiled.spec)),
                                yaml_source=yaml_text,
                                is_active=True,
                            )
                        )
                    else:
                        existing.name = compiled.spec.name or slug
                        existing.description = compiled.spec.description
                        existing.version += 1
                        existing.graph_json = json.dumps(spec_to_graph_dict(compiled.spec))
                        existing.yaml_source = yaml_text
                        existing.is_active = True
                    await session.commit()
                else:
                    stmt = select(WorkflowDefinition).where(WorkflowDefinition.slug == slug)
                    wf_row = (await session.execute(stmt)).scalar_one_or_none()
                    if wf_row is not None and not effective_input:
                        parsed_graph = json.loads(wf_row.graph_json)
                        effective_input = dict(parsed_graph.get("default_input", {}))

                run_row = await orchestrator.start_and_run(session, slug, effective_input)
                steps_stmt = (
                    select(StepExecution)
                    .where(StepExecution.run_id == run_row.run_id)
                    .order_by(StepExecution.id.asc())
                )
                step_rows = list((await session.execute(steps_stmt)).scalars().all())
                steps_dicts = [
                    {
                        "node_id": s.node_id,
                        "node_type": s.node_type,
                        "status": s.status,
                        "attempt": s.attempt,
                        "duration_ms": s.duration_ms,
                        "replayed": s.replayed,
                    }
                    for s in step_rows
                ]
                return run_row, steps_dicts

        try:
            run_row, step_dicts = asyncio.run(_run_in_process())
        except ChronoGraphError as exc:
            console.print(f"[bold red]Execution failed:[/bold red] {exc}")
            raise typer.Exit(code=1) from exc

        _render_steps_table(
            title=f"ChronoGraph Run ({run_row.workflow_slug})",
            run_id=run_row.run_id,
            status_label=run_row.status,
            replayed_steps=run_row.replayed_steps,
            executed_steps=run_row.executed_steps,
            total_duration_ms=run_row.total_duration_ms,
            steps=step_dicts,
        )
        return

    # Remote REST mode
    slug = workflow
    if wf_path.is_file():
        yaml_text = wf_path.read_text(encoding="utf-8")
        resp = _post_api(
            f"{api_url.rstrip('/')}/api/v1/workflows",
            {"yaml_source": yaml_text},
            timeout=30.0,
        )
        wf_data = resp.json()
        slug = wf_data["slug"]
        if not payload:
            payload = wf_data.get("default_input", {})

    run_resp = _post_api(
        f"{api_url.rstrip('/')}/api/v1/runs",
        {"workflow_slug": slug, "input_data": payload},
        timeout=60.0,
    )
    detail = run_resp.json()
    _render_steps_table(
        title=f"ChronoGraph Run ({detail['workflow_slug']})",
        run_id=detail["run_id"],
        status_label=detail["status"],
        replayed_steps=detail["replayed_steps"],
        executed_steps=detail["executed_steps"],
        total_duration_ms=detail["total_duration_ms"],
        steps=detail["steps"],
    )


@app.command()
def fork(
    run_id: str = typer.Argument(..., help="Source run ID to rewind and time-travel fork."),
    from_node: str = typer.Option(..., "--from-node", help="Target node ID to re-execute from."),
    patch_json: str = typer.Option("{}", "--patch-json", help="JSON state overrides before node."),
    in_process: bool = typer.Option(
        False,
        "--in-process",
        help="Execute fork directly in-process against the configured database.",
    ),
    api_url: str = typer.Option("http://127.0.0.1:8000", "--api-url", help="ChronoGraph API URL."),
) -> None:
    """Time-Travel Fork a run from a checkpoint node, replaying upstream ancestors at 0ms."""
    patch = _parse_json_arg(patch_json, "--patch-json")

    if in_process:
        async def _fork_in_process() -> tuple[Any, list[dict[str, Any]]]:
            await init_db()
            factory = get_session_factory()
            orchestrator = DurableOrchestrator()
            async with factory() as session:
                child = await orchestrator.fork_run(
                    session,
                    source_run_id=run_id,
                    from_node_id=from_node,
                    state_patch=patch,
                )
                steps_stmt = (
                    select(StepExecution)
                    .where(StepExecution.run_id == child.run_id)
                    .order_by(StepExecution.id.asc())
                )
                step_rows = list((await session.execute(steps_stmt)).scalars().all())
                return child, [
                    {
                        "node_id": s.node_id,
                        "node_type": s.node_type,
                        "status": s.status,
                        "attempt": s.attempt,
                        "duration_ms": s.duration_ms,
                        "replayed": s.replayed,
                    }
                    for s in step_rows
                ]

        try:
            child, step_dicts = asyncio.run(_fork_in_process())
        except ChronoGraphError as exc:
            console.print(f"[bold red]Time-Travel Fork failed:[/bold red] {exc}")
            raise typer.Exit(code=1) from exc

        _render_steps_table(
            title=f"Time-Travel Fork of {run_id} @ {from_node}",
            run_id=child.run_id,
            status_label=child.status,
            replayed_steps=child.replayed_steps,
            executed_steps=child.executed_steps,
            total_duration_ms=child.total_duration_ms,
            steps=step_dicts,
        )
        return

    resp = _post_api(
        f"{api_url.rstrip('/')}/api/v1/runs/{run_id}/fork",
        {"from_node_id": from_node, "state_patch": patch},
        timeout=60.0,
    )
    detail = resp.json()
    _render_steps_table(
        title=f"Time-Travel Fork of {run_id} @ {from_node}",
        run_id=detail["run_id"],
        status_label=detail["status"],
        replayed_steps=detail["replayed_steps"],
        executed_steps=detail["executed_steps"],
        total_duration_ms=detail["total_duration_ms"],
        steps=detail["steps"],
    )


def _get_api(url: str, params: dict[str, Any], timeout: float) -> httpx.Response:
    """GET from the ChronoGraph API, turning transport and HTTP errors into clean CLI exits."""
    try:
        resp = httpx.get(url, params=params, timeout=timeout)
        resp.raise_for_status()
    except httpx.HTTPStatusError as exc:
        try:
            detail = exc.response.json().get("detail", exc.response.text)
        except ValueError:
            detail = exc.response.text
        console.print(
            f"[bold red]API request failed ({exc.response.status_code}):[/bold red] {detail}"
        )
        raise typer.Exit(code=1) from exc
    except httpx.RequestError as exc:
        console.print(
            f"[bold red]Could not reach the ChronoGraph API at {url}:[/bold red] {exc}. "
            "Start it with 'chronograph serve' or use --in-process."
        )
        raise typer.Exit(code=1) from exc
    return resp


@app.command()
def runs(
    workflow: str | None = typer.Option(
        None, "--workflow", "-w", help="Only show runs of this workflow slug."
    ),
    status: RunStatus | None = typer.Option(
        None, "--status", "-s", help="Only show runs with this status."
    ),
    limit: int = typer.Option(
        20, "--limit", "-l", min=1, max=500, help="Maximum number of runs to show."
    ),
    in_process: bool = typer.Option(
        False,
        "--in-process",
        help="Read directly from the local database without a running HTTP server.",
    ),
    api_url: str = typer.Option("http://127.0.0.1:8000", "--api-url", help="ChronoGraph API URL."),
) -> None:
    """List durable workflow runs, newest first, with status, duration, and fork lineage."""
    if in_process:

        async def _list_in_process() -> list[dict[str, Any]]:
            await init_db()
            factory = get_session_factory()
            try:
                async with factory() as session:
                    await seed_demo_data(session)
                    stmt = select(WorkflowRun).order_by(WorkflowRun.id.desc()).limit(limit)
                    if workflow:
                        stmt = stmt.where(WorkflowRun.workflow_slug == workflow)
                    if status is not None:
                        stmt = stmt.where(WorkflowRun.status == status.value)
                    rows = (await session.execute(stmt)).scalars().all()
                    return [
                        {
                            "run_id": row.run_id,
                            "workflow_slug": row.workflow_slug,
                            "status": row.status,
                            "parent_run_id": row.parent_run_id,
                            "forked_from_node": row.forked_from_node,
                            "total_duration_ms": row.total_duration_ms,
                            "executed_steps": row.executed_steps,
                            "replayed_steps": row.replayed_steps,
                            "created_at": row.created_at.isoformat() if row.created_at else "",
                        }
                        for row in rows
                    ]
            finally:
                await dispose_engine()

        data = asyncio.run(_list_in_process())
    else:
        params: dict[str, Any] = {"limit": limit}
        if workflow:
            params["workflow_slug"] = workflow
        if status is not None:
            params["status"] = status.value
        resp = _get_api(f"{api_url.rstrip('/')}/api/v1/runs", params, timeout=15.0)
        data = resp.json()

    if not data:
        console.print("No workflow runs found for the selected filters.")
        return

    console.print(f"[bold]Workflow Runs ({len(data)})[/bold]")
    for item in data:
        created = str(item.get("created_at") or "")[:19].replace("T", " ")
        console.print(
            f"{item['run_id']}  {created}  {item['workflow_slug']}  "
            f"{str(item['status']).upper()}  {item.get('total_duration_ms', 0)}ms  "
            f"steps={item.get('executed_steps', 0)}  replayed={item.get('replayed_steps', 0)}",
            highlight=False,
        )
        if item.get("parent_run_id"):
            console.print(
                f"    forked from {item['parent_run_id']} at {item.get('forked_from_node')}",
                highlight=False,
            )


def _short(text: object, width: int = 90) -> str:
    value = " ".join(str(text or "").split())
    return value if len(value) <= width else value[: width - 3] + "..."


@app.command()
def workflows(
    in_process: bool = typer.Option(
        False,
        "--in-process",
        help="Read directly from the local database without a running HTTP server.",
    ),
    api_url: str = typer.Option("http://127.0.0.1:8000", "--api-url", help="ChronoGraph API URL."),
) -> None:
    """List registered workflows with version, node, edge, and parallel-layer counts."""
    if in_process:

        async def _list_in_process() -> list[dict[str, Any]]:
            from chronograph.api.deps import serialize_workflow_summary

            await init_db()
            factory = get_session_factory()
            try:
                async with factory() as session:
                    await seed_demo_data(session)
                    stmt = select(WorkflowDefinition).order_by(WorkflowDefinition.slug.asc())
                    rows = (await session.execute(stmt)).scalars().all()
                    return [
                        serialize_workflow_summary(row).model_dump(mode="json") for row in rows
                    ]
            finally:
                await dispose_engine()

        data = asyncio.run(_list_in_process())
    else:
        resp = _get_api(f"{api_url.rstrip('/')}/api/v1/workflows", {}, timeout=15.0)
        data = resp.json()

    if not data:
        console.print("No workflows registered.")
        return

    console.print(f"[bold]Workflows ({len(data)})[/bold]")
    for item in data:
        state = "active" if item.get("is_active", True) else "inactive"
        console.print(
            f"{item['slug']}  v{item.get('version', 1)}  {state}  "
            f"nodes={item.get('node_count', 0)}  edges={item.get('edge_count', 0)}  "
            f"layers={item.get('layer_count', 0)}",
            highlight=False,
        )
        console.print(f"    {_short(item.get('name'))}", highlight=False)
        if item.get("description"):
            console.print(f"    {_short(item.get('description'))}", highlight=False)


@app.command()
def approvals(
    approval_status: str | None = typer.Option(
        None,
        "--status",
        "-s",
        help="Only show approvals with this status: pending, approved, rejected, or cancelled.",
    ),
    in_process: bool = typer.Option(
        False,
        "--in-process",
        help="Read directly from the local database without a running HTTP server.",
    ),
    api_url: str = typer.Option("http://127.0.0.1:8000", "--api-url", help="ChronoGraph API URL."),
) -> None:
    """List human-in-the-loop approval requests, newest first, with run, node, and reviewer."""
    allowed = ("pending", "approved", "rejected", "cancelled")
    if approval_status is not None:
        approval_status = approval_status.strip().lower()
        if approval_status not in allowed:
            console.print(
                f"[bold red]Unknown approval status:[/bold red] {approval_status}. "
                f"Use one of: {', '.join(allowed)}."
            )
            raise typer.Exit(code=2)

    if in_process:

        async def _list_in_process() -> list[dict[str, Any]]:
            from chronograph.api.deps import serialize_approval
            from chronograph.db.models import ApprovalRequest

            await init_db()
            factory = get_session_factory()
            try:
                async with factory() as session:
                    await seed_demo_data(session)
                    stmt = select(ApprovalRequest).order_by(ApprovalRequest.id.desc())
                    if approval_status is not None:
                        stmt = stmt.where(ApprovalRequest.status == approval_status)
                    rows = (await session.execute(stmt)).scalars().all()
                    return [serialize_approval(row).model_dump(mode="json") for row in rows]
            finally:
                await dispose_engine()

        data = asyncio.run(_list_in_process())
    else:
        params: dict[str, Any] = {}
        if approval_status is not None:
            params["status"] = approval_status
        resp = _get_api(f"{api_url.rstrip('/')}/api/v1/approvals", params, timeout=15.0)
        data = resp.json()

    if not data:
        console.print("No approval requests found for the selected filter.")
        return

    console.print(f"[bold]Approval Requests ({len(data)})[/bold]")
    for item in data:
        created = str(item.get("created_at") or "")[:19].replace("T", " ")
        console.print(
            f"#{item['id']}  {created}  {item['workflow_slug']}  node={item['node_id']}  "
            f"{str(item['status']).upper()}  run={item['run_id']}",
            highlight=False,
        )
        console.print(f"    {_short(item.get('prompt'))}", highlight=False)
        if item.get("reviewer") or item.get("comment"):
            console.print(
                f"    reviewer={item.get('reviewer') or '-'}  "
                f"comment={_short(item.get('comment'), 60)}",
                highlight=False,
            )


def _decide_approval(
    *,
    run_id: str,
    node_id: str,
    reviewer: str,
    comment: str,
    patch: dict[str, Any],
    approved: bool,
    in_process: bool,
    api_url: str,
) -> None:
    # Match the API's request constraints even when no HTTP server is running.
    try:
        decision = ApprovalDecisionRequest(
            node_id=node_id, reviewer=reviewer, comment=comment, state_patch=patch,
        )
        json.dumps(patch, allow_nan=False)
    except (ValidationError, ValueError) as exc:
        typer.echo(f"Invalid approval decision: {exc}", err=True)
        raise typer.Exit(code=2) from exc

    if in_process:

        async def _apply_in_process() -> dict[str, Any]:
            from chronograph.api.deps import build_run_detail

            try:
                await init_db()
                factory = get_session_factory()
                async with factory() as session:
                    orchestrator = DurableOrchestrator()
                    if approved:
                        row = await orchestrator.approve_run(
                            session, run_id, node_id=decision.node_id,
                            reviewer=decision.reviewer, comment=decision.comment,
                            state_patch=decision.state_patch,
                        )
                    else:
                        row = await orchestrator.reject_run(
                            session, run_id, node_id=decision.node_id,
                            reviewer=decision.reviewer, comment=decision.comment,
                        )
                    return (await build_run_detail(session, row)).model_dump(mode="json")
            finally:
                await dispose_engine()

        try:
            data = asyncio.run(_apply_in_process())
        except ChronoGraphError as exc:
            typer.echo(f"Approval decision failed: {exc}", err=True)
            raise typer.Exit(code=1) from exc
    else:
        action = "approve" if approved else "reject"
        url = f"{api_url.rstrip('/')}/api/v1/runs/{quote(run_id, safe='')}/{action}"
        response = _post_api(url, decision.model_dump(mode="json"), timeout=60.0)
        data = response.json()

    console.print(
        f"Decision recorded: {'approved' if approved else 'rejected'} "
        f"node={node_id} reviewer={reviewer}",
        markup=False,
    )
    _render_steps_table(
        title="Run after Approval Decision",
        run_id=data["run_id"],
        status_label=data["status"],
        replayed_steps=data["replayed_steps"],
        executed_steps=data["executed_steps"],
        total_duration_ms=data["total_duration_ms"],
        steps=data["steps"],
    )
    if data.get("error_message"):
        console.print(f"Run error: {data['error_message']}", markup=False)
    if data["status"] == RunStatus.FAILED:
        raise typer.Exit(code=1)


@app.command()
def approve(
    run_id: str = typer.Argument(..., help="Run ID shown in the approvals queue."),
    node_id: str = typer.Option(..., "--node", help="Exact pending approval gate node ID."),
    reviewer: str = typer.Option(..., "--reviewer", help="Reviewer name for the durable audit."),
    comment: str = typer.Option("", "--comment", help="Optional decision comment."),
    patch_json: str = typer.Option("{}", "--patch-json", help="JSON state patch before resuming."),
    in_process: bool = typer.Option(False, "--in-process", help="Use the local database."),
    api_url: str = typer.Option("http://127.0.0.1:8000", "--api-url", help="ChronoGraph API URL."),
) -> None:
    """Approve an explicitly selected pending gate and resume its workflow."""
    patch = _parse_json_arg(patch_json, "--patch-json")
    _decide_approval(
        run_id=run_id, node_id=node_id, reviewer=reviewer, comment=comment,
        patch=patch, approved=True, in_process=in_process, api_url=api_url,
    )


@app.command()
def reject(
    run_id: str = typer.Argument(..., help="Run ID shown in the approvals queue."),
    node_id: str = typer.Option(..., "--node", help="Exact pending approval gate node ID."),
    reviewer: str = typer.Option(..., "--reviewer", help="Reviewer name for the durable audit."),
    comment: str = typer.Option("", "--comment", help="Optional explanation of the rejection."),
    in_process: bool = typer.Option(False, "--in-process", help="Use the local database."),
    api_url: str = typer.Option("http://127.0.0.1:8000", "--api-url", help="ChronoGraph API URL."),
) -> None:
    """Reject an explicitly selected pending gate and cancel its workflow."""
    _decide_approval(
        run_id=run_id, node_id=node_id, reviewer=reviewer, comment=comment,
        patch={}, approved=False, in_process=in_process, api_url=api_url,
    )


@app.command()
def dlq(
    resolved: bool | None = typer.Option(
        None,
        "--resolved/--unresolved",
        help="Show only resolved items, or only items still waiting for recovery.",
    ),
    in_process: bool = typer.Option(
        False,
        "--in-process",
        help="Read directly from the local database without a running HTTP server.",
    ),
    api_url: str = typer.Option("http://127.0.0.1:8000", "--api-url", help="ChronoGraph API URL."),
) -> None:
    """List Dead-Letter Queue items from exhausted step retries, newest first."""
    if in_process:

        async def _list_in_process() -> list[dict[str, Any]]:
            from chronograph.api.deps import serialize_dlq_item
            from chronograph.db.models import DeadLetterItem

            await init_db()
            factory = get_session_factory()
            try:
                async with factory() as session:
                    await seed_demo_data(session)
                    stmt = select(DeadLetterItem).order_by(DeadLetterItem.id.desc())
                    if resolved is not None:
                        stmt = stmt.where(DeadLetterItem.resolved == resolved)
                    rows = (await session.execute(stmt)).scalars().all()
                    return [serialize_dlq_item(row).model_dump(mode="json") for row in rows]
            finally:
                await dispose_engine()

        data = asyncio.run(_list_in_process())
    else:
        params: dict[str, Any] = {}
        if resolved is not None:
            params["resolved"] = "true" if resolved else "false"
        resp = _get_api(f"{api_url.rstrip('/')}/api/v1/dlq", params, timeout=15.0)
        data = resp.json()

    if not data:
        console.print("No dead-letter queue items found for the selected filter.")
        return

    console.print(f"[bold]Dead-Letter Queue ({len(data)})[/bold]")
    for item in data:
        created = str(item.get("created_at") or "")[:19].replace("T", " ")
        state = "resolved" if item.get("resolved") else "unresolved"
        console.print(
            f"#{item['id']}  {created}  {item['workflow_slug']}  node={item['node_id']}  "
            f"attempts={item.get('attempts', 0)}  {state}  run={item['run_id']}",
            highlight=False,
        )
        console.print(f"    {_short(item.get('error_message'))}", highlight=False)


@app.command("inspect-run")
def inspect_run(
    run_id: str = typer.Argument(..., help="Run ID from the runs command."),
    as_json: bool = typer.Option(
        False, "--json", help="Print the full debugger snapshot as JSON for export or scripting."
    ),
    in_process: bool = typer.Option(
        False, "--in-process", help="Inspect the local database without a running HTTP server."
    ),
    api_url: str = typer.Option("http://127.0.0.1:8000", "--api-url", help="ChronoGraph API URL."),
) -> None:
    """Inspect a durable run, including checkpoints, errors, approvals and event history."""
    if in_process:

        async def _read_in_process() -> dict[str, Any] | None:
            from chronograph.api.deps import build_run_detail

            try:
                await init_db()
                factory = get_session_factory()
                async with factory() as session:
                    stmt = select(WorkflowRun).where(WorkflowRun.run_id == run_id)
                    row = (await session.execute(stmt)).scalar_one_or_none()
                    if row is None:
                        return None
                    return (await build_run_detail(session, row)).model_dump(mode="json")
            finally:
                await dispose_engine()

        data = asyncio.run(_read_in_process())
        if data is None:
            typer.echo(f"Run {run_id!r} not found in the local database.", err=True)
            raise typer.Exit(code=1)
    else:
        url = f"{api_url.rstrip('/')}/api/v1/runs/{quote(run_id, safe='')}"
        resp = _get_api(url, {}, timeout=15.0)
        data = resp.json()

    if as_json:
        # Keep successful stdout machine-readable, without Rich formatting or truncation.
        typer.echo(json.dumps(data, indent=2, ensure_ascii=False))
        return

    console.print(f"Workflow: {data['workflow_slug']}", markup=False)
    if data.get("parent_run_id"):
        console.print(
            f"Forked from {data['parent_run_id']} at {data.get('forked_from_node')}",
            markup=False,
        )
    _render_steps_table(
        title="Durable Run Checkpoints",
        run_id=data["run_id"],
        status_label=data["status"],
        replayed_steps=data["replayed_steps"],
        executed_steps=data["executed_steps"],
        total_duration_ms=data["total_duration_ms"],
        steps=data["steps"],
    )
    if data.get("error_message"):
        console.print(f"Run error: {data['error_message']}", markup=False)
    for step in data["steps"]:
        if step.get("error_message"):
            console.print(
                f"Step error ({step['node_id']}, attempt {step['attempt']}): "
                f"{step['error_message']}",
                markup=False,
            )

    console.print(f"Approvals ({len(data['approvals'])})")
    for approval in data["approvals"]:
        console.print(
            f"#{approval['id']}  {approval['node_id']}  {approval['status']}  "
            f"reviewer={approval.get('reviewer') or '-'}",
            markup=False,
        )

    console.print(f"Execution Events ({len(data['events'])})")
    for event in data["events"]:
        console.print(
            f"#{event['seq']}  {event['event_type']}  {event.get('node_id') or '-'}",
            markup=False,
        )


@app.command()
def demo() -> None:
    """Run an end-to-end in-process showcase: Fan-Out DAG -> HITL Approval -> Time-Travel Fork."""

    async def _run_demo() -> None:
        memory_url = "sqlite+aiosqlite:///:memory:"
        await dispose_engine()
        await init_db(memory_url)
        factory = get_session_factory(memory_url)
        orchestrator = DurableOrchestrator()

        try:
            async with factory() as session:
                await seed_workflows(session)
                console.print(
                    Panel.fit(
                        "[bold cyan]ChronoGraph Durable DAG & Time-Travel Demo[/bold cyan]\n"
                        "1. Execute parallel PR Security Review DAG (hits Human Security Gate)\n"
                        "2. Approve Human Gate -> resume & publish Security Advisory\n"
                        "3. Time-Travel Fork from 'risk_router' -> replay 5 steps @ 0ms!",
                        border_style="cyan",
                    )
                )

                # Phase 1: Execute high-risk PR -> pauses at security_lead_gate
                parent = await orchestrator.start_and_run(
                    session,
                    "pr-security-review",
                    {
                        "pr_number": 512,
                        "repository": "core/auth-gateway",
                        "author": "alex",
                        "files_changed": [
                            "src/auth/jwt_middleware.py",
                            "src/db/sql_queries.py",
                        ],
                        "dependencies_changed": ["pyjwt==2.9.0", "cryptography==43.0.1"],
                        "diff_summary": "Updated JWT validation and raw SQL session lookup.",
                        "has_tests": True,
                    },
                )
                console.print(
                    f"[yellow]Phase 1 Paused:[/yellow] Run [bold]{parent.run_id}[/bold] "
                    f"status=[bold yellow]{parent.status}[/bold yellow] at 'security_lead_gate'."
                )

                # Phase 2: Human approval resumes downstream
                resumed = await orchestrator.approve_run(
                    session,
                    parent.run_id,
                    reviewer="sec-lead@chronograph.dev",
                    comment="Verified parameterized query safeguards.",
                )
                p_steps = list(
                    (
                        await session.execute(
                            select(StepExecution)
                            .where(StepExecution.run_id == resumed.run_id)
                            .order_by(StepExecution.id.asc())
                        )
                    )
                    .scalars()
                    .all()
                )
                _render_steps_table(
                    title="Phase 2: Approved Parent Run Checkpoints",
                    run_id=resumed.run_id,
                    status_label=resumed.status,
                    replayed_steps=resumed.replayed_steps,
                    executed_steps=resumed.executed_steps,
                    total_duration_ms=resumed.total_duration_ms,
                    steps=[
                        {
                            "node_id": s.node_id,
                            "node_type": s.node_type,
                            "status": s.status,
                            "attempt": s.attempt,
                            "duration_ms": s.duration_ms,
                            "replayed": s.replayed,
                        }
                        for s in p_steps
                    ],
                )

                # Phase 3: Time-Travel Fork from risk_router with composite_risk=22
                forked = await orchestrator.fork_run(
                    session,
                    source_run_id=resumed.run_id,
                    from_node_id="risk_router",
                    state_patch={"composite_risk": 22},
                )
                f_steps = list(
                    (
                        await session.execute(
                            select(StepExecution)
                            .where(StepExecution.run_id == forked.run_id)
                            .order_by(StepExecution.id.asc())
                        )
                    )
                    .scalars()
                    .all()
                )
                fork_title = (
                    f"Phase 3: Time-Travel Fork ({forked.parent_run_id} @ risk_router, risk=22)"
                )
                _render_steps_table(
                    title=fork_title,
                    run_id=forked.run_id,
                    status_label=forked.status,
                    replayed_steps=forked.replayed_steps,
                    executed_steps=forked.executed_steps,
                    total_duration_ms=forked.total_duration_ms,
                    steps=[
                        {
                            "node_id": s.node_id,
                            "node_type": s.node_type,
                            "status": s.status,
                            "attempt": s.attempt,
                            "duration_ms": s.duration_ms,
                            "replayed": s.replayed,
                        }
                        for s in f_steps
                    ],
                )
        finally:
            await dispose_engine()

    asyncio.run(_run_demo())


if __name__ == "__main__":
    app()
