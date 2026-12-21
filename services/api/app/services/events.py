"""In-process fan-out of interview events to connected browsers."""

from __future__ import annotations

import asyncio
import uuid
from collections import defaultdict
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

Event = dict[str, Any]


class EventBus:
    def __init__(self) -> None:
        self._queues: dict[uuid.UUID, set[asyncio.Queue[Event]]] = defaultdict(set)

    @contextmanager
    def subscribe(self, session_id: uuid.UUID) -> Iterator[asyncio.Queue[Event]]:
        queue: asyncio.Queue[Event] = asyncio.Queue()
        self._queues[session_id].add(queue)
        try:
            yield queue
        finally:
            self._queues[session_id].discard(queue)
            if not self._queues[session_id]:
                del self._queues[session_id]

    def publish(self, session_id: uuid.UUID, kind: str, **data: Any) -> None:
        for queue in self._queues.get(session_id, ()):
            queue.put_nowait({"type": kind, **data})

    def listeners(self, session_id: uuid.UUID) -> int:
        return len(self._queues.get(session_id, ()))
