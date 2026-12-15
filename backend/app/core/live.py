"""Thread-safe in-process pub/sub broker for Server-Sent Events (SSE)."""

from __future__ import annotations

import asyncio
import contextlib
import threading
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Literal


@dataclass(frozen=True, slots=True)
class LiveMessage:
    """Live telemetry or event notification pushed to permitted SSE subscribers."""

    event_type: Literal["telemetry", "event"]
    device_id: str
    payload: dict[str, Any]


@dataclass(eq=False, slots=True)
class LiveSubscription:
    """Active SSE client subscription with device-level authorization scope."""

    queue: asyncio.Queue[LiveMessage]
    loop: asyncio.AbstractEventLoop
    all_devices: bool
    permitted_devices: frozenset[str]
    device_filter: str | None = None

    def allows(self, device_id: str) -> bool:
        """Return True if this subscriber is authorized and filtered for device_id."""
        if self.device_filter is not None and device_id != self.device_filter:
            return False
        if self.all_devices:
            return True
        return device_id in self.permitted_devices


def _enqueue_drop_oldest(queue: asyncio.Queue[LiveMessage], message: LiveMessage) -> None:
    if queue.full():
        with contextlib.suppress(asyncio.QueueEmpty):
            queue.get_nowait()
    with contextlib.suppress(asyncio.QueueFull):
        queue.put_nowait(message)


class LiveEventBroker:
    """Thread-safe fan-out broker bridging ingestion threads and async SSE streams."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subscribers: set[LiveSubscription] = set()

    def subscribe(
        self,
        *,
        loop: asyncio.AbstractEventLoop,
        all_devices: bool,
        permitted_devices: Iterable[str],
        device_filter: str | None = None,
        max_queue_size: int = 256,
    ) -> LiveSubscription:
        """Register a new SSE subscriber queue."""
        sub = LiveSubscription(
            queue=asyncio.Queue(maxsize=max_queue_size),
            loop=loop,
            all_devices=all_devices,
            permitted_devices=frozenset(permitted_devices),
            device_filter=device_filter,
        )
        with self._lock:
            self._subscribers.add(sub)
        return sub

    def unsubscribe(self, sub: LiveSubscription) -> None:
        """Remove an SSE subscriber."""
        with self._lock:
            self._subscribers.discard(sub)

    def subscriber_count(self) -> int:
        """Return active subscriber count."""
        with self._lock:
            return len(self._subscribers)

    def broadcast(self, message: LiveMessage) -> int:
        """Broadcast message to all matching subscribers; returns delivery attempt count."""
        with self._lock:
            subs = list(self._subscribers)

        delivered = 0
        for sub in subs:
            if not sub.allows(message.device_id):
                continue
            if sub.loop.is_closed():
                continue
            try:
                sub.loop.call_soon_threadsafe(_enqueue_drop_oldest, sub.queue, message)
                delivered += 1
            except RuntimeError:
                continue
        return delivered

