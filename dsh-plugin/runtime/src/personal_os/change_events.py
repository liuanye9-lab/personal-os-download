from __future__ import annotations

import asyncio
import json
import queue
import threading
from collections.abc import AsyncIterator


class ChangeEvents:
    """Small in-process version bus for the single-user local application."""

    def __init__(self) -> None:
        self._version = 0
        self._lock = threading.Lock()
        self._subscribers: set[queue.Queue[int]] = set()

    @property
    def version(self) -> int:
        with self._lock:
            return self._version

    def publish(self) -> int:
        with self._lock:
            self._version += 1
            version = self._version
            for subscriber in self._subscribers:
                if subscriber.full():
                    try:
                        subscriber.get_nowait()
                    except queue.Empty:
                        continue
                subscriber.put_nowait(version)
            return version

    def subscribe(self) -> tuple[queue.Queue[int], int]:
        subscriber: queue.Queue[int] = queue.Queue(maxsize=32)
        with self._lock:
            self._subscribers.add(subscriber)
            return subscriber, self._version

    def unsubscribe(self, subscriber: queue.Queue[int]) -> None:
        with self._lock:
            self._subscribers.discard(subscriber)

    @staticmethod
    def _message(version: int) -> str:
        return f"id: {version}\nevent: change\ndata: {json.dumps({'version': version})}\n\n"

    async def stream(self) -> AsyncIterator[str]:
        subscriber, version = self.subscribe()
        try:
            yield self._message(version)
            while True:
                try:
                    version = await asyncio.to_thread(subscriber.get, True, 15)
                    yield self._message(version)
                except queue.Empty:
                    yield ": heartbeat\n\n"
        finally:
            self.unsubscribe(subscriber)


changes = ChangeEvents()
