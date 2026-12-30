"""Workflow definition CRUD and YAML/JSON DAG validation endpoints."""

from __future__ import annotations

import json
import re

import yaml
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from chronograph.api.deps import serialize_workflow_detail, serialize_workflow_summary
from chronograph.db.models import WorkflowDefinition
from chronograph.db.session import get_db_session
from chronograph.domain.errors import DAGCycleError, DAGValidationError
from chronograph.engine.dag_compiler import (
    compile_dag,
    compiled_dag_to_layout,
    spec_to_graph_dict,
)
from chronograph.schemas.workflow import (
    WorkflowCreateRequest,
    WorkflowDetailRead,
    WorkflowSummaryRead,
    WorkflowValidateRequest,
    WorkflowValidateResponse,
)

router = APIRouter(prefix="/api/v1/workflows", tags=["workflows"])


def _slugify(raw: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "-", raw.strip().lower()).strip("-")
    return cleaned or "custom-workflow"


@router.get("", response_model=list[WorkflowSummaryRead])
async def list_workflows(
    session: AsyncSession = Depends(get_db_session),
) -> list[WorkflowSummaryRead]:
    """Return all registered DAG workflows ordered by slug."""
    stmt = select(WorkflowDefinition).order_by(WorkflowDefinition.slug.asc())
    rows = list((await session.execute(stmt)).scalars().all())
    return [serialize_workflow_summary(row) for row in rows]


@router.post("/validate", response_model=WorkflowValidateResponse)
async def validate_workflow(payload: WorkflowValidateRequest) -> WorkflowValidateResponse:
    """Validate a YAML or JSON workflow DAG, detecting cycles and returning SVG layout preview."""
    has_yaml = payload.yaml_source is not None and bool(payload.yaml_source.strip())
    has_graph = payload.graph is not None
    if not has_yaml and not has_graph:
        return WorkflowValidateResponse(
            valid=False,
            errors=["Provide either 'yaml_source' or 'graph' to validate."],
        )
    if has_yaml and has_graph:
        return WorkflowValidateResponse(
            valid=False,
            errors=["Provide only one of 'yaml_source' or 'graph', not both."],
        )
    try:
        source = payload.yaml_source if has_yaml else payload.graph
        assert source is not None
        compiled = compile_dag(source)
        return WorkflowValidateResponse(
            valid=True,
            errors=[],
            node_count=len(compiled.spec.nodes),
            edge_count=len(compiled.spec.edges),
            layers=compiled.layers,
            layout=compiled_dag_to_layout(compiled),
        )
    except DAGCycleError as exc:
        return WorkflowValidateResponse(
            valid=False,
            errors=[str(exc)],
        )
    except DAGValidationError as exc:
        return WorkflowValidateResponse(
            valid=False,
            errors=[str(exc)],
        )


@router.post("", response_model=WorkflowDetailRead, status_code=status.HTTP_201_CREATED)
async def create_or_update_workflow(
    payload: WorkflowCreateRequest,
    session: AsyncSession = Depends(get_db_session),
) -> WorkflowDetailRead:
    """Compile and persist a new or updated DAG workflow definition."""
    has_yaml = payload.yaml_source is not None and bool(payload.yaml_source.strip())
    has_graph = payload.graph is not None
    if not has_yaml and not has_graph:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Provide either 'yaml_source' or 'graph'.",
        )
    if has_yaml and has_graph:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Provide only one of 'yaml_source' or 'graph', not both.",
        )
    try:
        source = payload.yaml_source if has_yaml else payload.graph
        assert source is not None
        compiled = compile_dag(source)
    except (DAGCycleError, DAGValidationError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc

    if payload.slug is not None:
        cleaned_slug = re.sub(r"[^a-zA-Z0-9]+", "-", payload.slug.strip().lower()).strip("-")
        if not cleaned_slug:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Workflow 'slug' must contain at least one alphanumeric character.",
            )
    raw_slug = (
        payload.slug or compiled.spec.slug or payload.name or compiled.spec.name or "workflow"
    )
    slug = _slugify(raw_slug)
    name = payload.name or compiled.spec.name or slug.replace("-", " ").title()
    description = (
        payload.description
        if payload.description is not None
        else compiled.spec.description
    )
    graph_dict = spec_to_graph_dict(compiled.spec)
    yaml_source = (
        payload.yaml_source
        if has_yaml and payload.yaml_source is not None
        else yaml.safe_dump(
            {
                "slug": slug,
                "name": name,
                "description": description,
                **graph_dict,
            },
            sort_keys=False,
        )
    )

    stmt = select(WorkflowDefinition).where(WorkflowDefinition.slug == slug)
    existing = (await session.execute(stmt)).scalar_one_or_none()
    if existing is not None:
        existing.name = name
        existing.description = description
        existing.version += 1
        existing.graph_json = json.dumps(graph_dict)
        existing.yaml_source = yaml_source
        existing.is_active = True
        wf = existing
    else:
        wf = WorkflowDefinition(
            slug=slug,
            name=name,
            description=description,
            version=1,
            graph_json=json.dumps(graph_dict),
            yaml_source=yaml_source,
            is_active=True,
        )
        session.add(wf)

    await session.commit()
    await session.refresh(wf)
    return serialize_workflow_detail(wf)


@router.get("/{slug}", response_model=WorkflowDetailRead)
async def get_workflow(
    slug: str,
    session: AsyncSession = Depends(get_db_session),
) -> WorkflowDetailRead:
    """Return full workflow blueprint, compiled graph, and deterministic SVG layout."""
    stmt = select(WorkflowDefinition).where(WorkflowDefinition.slug == slug)
    wf = (await session.execute(stmt)).scalar_one_or_none()
    if wf is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Workflow '{slug}' not found.",
        )
    return serialize_workflow_detail(wf)
