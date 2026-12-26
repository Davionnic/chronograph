"""Tests for WebSocket event streaming subscribe-before-snapshot deduplication."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest import mock

from chronograph.api import ws_stream


class _FakeWebSocket:
    def __init__(self, bus, run_id: str) -> None:
        self.sent: list[dict] = []
        self._bus = bus
        self._run_id = run_id

    async def accept(self) -> None:
        pass

    async def send_json(self, payload: dict) -> None:
        self.sent.append(payload)
        if payload.get("type") == "snapshot":
            self._bus.publish_run_event(self._run_id, {"seq": 1, "event_type": "dup"})
            self._bus.publish_run_event(self._run_id, {"seq": 2, "event_type": "live"})
        elif payload.get("type") == "event":
            from fastapi import WebSocketDisconnect

            raise WebSocketDisconnect()


class _FakeBus:
    def __init__(self) -> None:
        self.queue: asyncio.Queue = asyncio.Queue()

    def subscribe_run_queue(self, _run_id: str) -> asyncio.Queue:
        return self.queue

    def publish_run_event(self, _run_id: str, event: dict) -> None:
        self.queue.put_nowait(event)

    def unsubscribe_run_queue(self, _run_id: str, _queue: asyncio.Queue) -> None:
        pass


def test_ws_stream_subscribes_before_snapshot_and_deduplicates_seq() -> None:
    bus = _FakeBus()
    ws = _FakeWebSocket(bus, "run-1")
    snap_event = SimpleNamespace(
        id=1,
        run_id="run-1",
        seq=1,
        event_type="run_started",
        node_id=None,
        payload_json="{}",
        created_at=datetime.now(UTC),
    )

    class _FakeResult:
        def __init__(self, items):
            self._items = items

        def scalars(self):
            return SimpleNamespace(all=lambda: self._items)

    class _FakeSession:
        def __init__(self) -> None:
            self.calls = 0

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def execute(self, _stmt):
            self.calls += 1
            return _FakeResult([snap_event] if self.calls == 1 else [])

    with (
        mock.patch.object(ws_stream, "get_event_bus", return_value=bus),
        mock.patch.object(ws_stream, "get_session_factory", return_value=_FakeSession),
    ):
        asyncio.run(ws_stream.run_events_websocket(ws, "run-1"))  # type: ignore[arg-type]

    assert [msg["type"] for msg in ws.sent] == ["snapshot", "event"]
    assert ws.sent[1]["event"] == {"seq": 2, "event_type": "live"}
