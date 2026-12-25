"""Human-in-the-Loop approval queue and Dead-Letter Queue inspection & retry endpoints."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from chronograph.api.deps import (
    build_run_detail,
    get_orchestrator,
    serialize_approval,
    serialize_dlq_item,
)
from chronograph.db.models import ApprovalRequest, DeadLetterItem
from chronograph.db.session import get_db_session
from chronograph.domain.errors import DAGValidationError
from chronograph.engine.orchestrator import DurableOrchestrator
from chronograph.schemas.run import (
    ApprovalRequestRead,
    DeadLetterItemRead,
    DLQRetryRequest,
    RunDetailRead,
)

router = APIRouter(prefix="/api/v1", tags=["approvals-and-dlq"])


ApprovalStatus = Literal["pending", "approved", "rejected", "cancelled"]


@router.get("/approvals", response_model=list[ApprovalRequestRead])
async def list_approvals(
    approval_status: ApprovalStatus | None = Query(default=None, alias="status"),
    session: AsyncSession = Depends(get_db_session),
) -> list[ApprovalRequestRead]:
    """List Human-in-the-Loop approval requests ordered newest-first."""
    stmt = select(ApprovalRequest).order_by(ApprovalRequest.id.desc())
    if approval_status is not None:
        stmt = stmt.where(ApprovalRequest.status == approval_status)
    rows = list((await session.execute(stmt)).scalars().all())
    return [serialize_approval(row) for row in rows]


@router.get("/dlq", response_model=list[DeadLetterItemRead])
async def list_dlq(
    resolved: bool | None = Query(default=None),
    session: AsyncSession = Depends(get_db_session),
) -> list[DeadLetterItemRead]:
    """List Dead-Letter Queue items from exhausted step retries."""
    stmt = select(DeadLetterItem).order_by(DeadLetterItem.id.desc())
    if resolved is not None:
        stmt = stmt.where(DeadLetterItem.resolved == resolved)
    rows = list((await session.execute(stmt)).scalars().all())
    return [serialize_dlq_item(row) for row in rows]


@router.post("/dlq/{item_id}/retry", response_model=RunDetailRead)
async def retry_dlq_item(
    item_id: int,
    payload: DLQRetryRequest | None = None,
    session: AsyncSession = Depends(get_db_session),
    orchestrator: DurableOrchestrator = Depends(get_orchestrator),
) -> RunDetailRead:
    """Replay and recover a Dead-Letter Queue failure via Time-Travel Fork."""
    patch = payload.state_patch if payload is not None else {}
    try:
        recovered = await orchestrator.retry_dlq_item(
            session,
            item_id=item_id,
            state_patch=patch,
        )
    except DAGValidationError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return await build_run_detail(session, recovered)
