"""Async pub/sub event bus streaming live execution events to WebSockets and SSE."""

from __future__ import annotations

import asyncio
import contextlib
from collections import defaultdict
from collections.abc import AsyncIterator
from typing import Any


class ExecutionEventBus:
    """In-process fan-out broker for per-run WebSocket and global SSE streams."""

    def __init__(self, max_queue_size: int = 256) -> None:
        self._max_queue_size = max_queue_size
        self._run_subscribers: dict[str, set[asyncio.Queue[dict[str, Any]]]] = defaultdict(set)
        self._global_subscribers: set[asyncio.Queue[dict[str, Any]]] = set()

    async def publish(self, event: dict[str, Any]) -> None:
        """Broadcast an execution event payload to matching run and global listeners."""
        run_id = str(event.get("run_id", ""))
        targets = list(self._run_subscribers.get(run_id, ())) + list(self._global_subscribers)
        for queue in targets:
            if queue.full():
                with contextlib.suppress(asyncio.QueueEmpty):
                    queue.get_nowait()
            with contextlib.suppress(asyncio.QueueFull):
                queue.put_nowait(event)

    def subscribe_run_queue(self, run_id: str) -> asyncio.Queue[dict[str, Any]]:
        """Register and return a raw event queue for a specific run_id."""
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=self._max_queue_size)
        self._run_subscribers[run_id].add(queue)
        return queue

    def unsubscribe_run_queue(self, run_id: str, queue: asyncio.Queue[dict[str, Any]]) -> None:
        """Detach a run subscriber queue and prune empty sets."""
        self._run_subscribers[run_id].discard(queue)
        if not self._run_subscribers[run_id]:
            self._run_subscribers.pop(run_id, None)

    def subscribe_all_queue(self) -> asyncio.Queue[dict[str, Any]]:
        """Register and return a raw event queue across all active runs."""
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=self._max_queue_size)
        self._global_subscribers.add(queue)
        return queue

    def unsubscribe_all_queue(self, queue: asyncio.Queue[dict[str, Any]]) -> None:
        """Detach a global subscriber queue."""
        self._global_subscribers.discard(queue)

    async def subscribe_run(self, run_id: str) -> AsyncIterator[dict[str, Any]]:
        """Yield live events emitted for a specific run_id."""
        queue = self.subscribe_run_queue(run_id)
        try:
            while True:
                yield await queue.get()
        finally:
            self.unsubscribe_run_queue(run_id, queue)

    async def subscribe_all(self) -> AsyncIterator[dict[str, Any]]:
        """Yield live events across all active workflow runs."""
        queue = self.subscribe_all_queue()
        try:
            while True:
                yield await queue.get()
        finally:
            self.unsubscribe_all_queue(queue)


_event_bus = ExecutionEventBus()


def get_event_bus() -> ExecutionEventBus:
    """Return the singleton ExecutionEventBus."""
    return _event_bus
