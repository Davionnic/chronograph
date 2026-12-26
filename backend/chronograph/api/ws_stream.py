"""WebSocket endpoint streaming snapshot + live execution events for a single run."""

from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from sqlalchemy import select

from chronograph.db.models import ExecutionEvent, StepExecution
from chronograph.db.session import get_session_factory
from chronograph.engine.event_bus import get_event_bus

router = APIRouter(tags=["websocket"])


@router.websocket("/ws/runs/{run_id}")
async def run_events_websocket(websocket: WebSocket, run_id: str) -> None:
    """Stream existing checkpoint snapshot followed by live execution events for run_id."""
    await websocket.accept()
    bus = get_event_bus()
    queue = bus.subscribe_run_queue(run_id)
    try:
        factory = get_session_factory()
        async with factory() as session:
            events_stmt = (
                select(ExecutionEvent)
                .where(ExecutionEvent.run_id == run_id)
                .order_by(ExecutionEvent.seq.asc())
            )
            events = list((await session.execute(events_stmt)).scalars().all())
            steps_stmt = (
                select(StepExecution)
                .where(StepExecution.run_id == run_id)
                .order_by(StepExecution.id.asc())
            )
            steps = list((await session.execute(steps_stmt)).scalars().all())

        last_seq = max((e.seq for e in events), default=0)

        await websocket.send_json(
            {
                "type": "snapshot",
                "run_id": run_id,
                "steps": [
                    {
                        "node_id": s.node_id,
                        "status": s.status,
                        "duration_ms": s.duration_ms,
                        "replayed": s.replayed,
                    }
                    for s in steps
                ],
                "events": [
                    {
                        "id": e.id,
                        "run_id": e.run_id,
                        "seq": e.seq,
                        "event_type": e.event_type,
                        "node_id": e.node_id,
                        "payload": json.loads(e.payload_json),
                        "created_at": e.created_at.isoformat(),
                    }
                    for e in events
                ],
            }
        )

        while True:
            try:
                event = await asyncio.wait_for(queue.get(), timeout=20.0)
                raw_seq = event.get("seq") if isinstance(event, dict) else None
                is_valid_seq = isinstance(raw_seq, int) and not isinstance(raw_seq, bool)
                if is_valid_seq and raw_seq <= last_seq:
                    continue
                if is_valid_seq:
                    last_seq = raw_seq
                await websocket.send_json({"type": "event", "event": event})
            except TimeoutError:
                await websocket.send_json({"type": "ping", "run_id": run_id})
    except WebSocketDisconnect:
        return
    finally:
        bus.unsubscribe_run_queue(run_id, queue)
