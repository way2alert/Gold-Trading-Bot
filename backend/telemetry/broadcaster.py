"""
Asynchronous Telemetry Broadcaster for XAUUSD AI TRADER v2.1.
Phase 6 Architecture: Non-blocking, multi-subscriber pub/sub broadcaster.

INVARIANTS:
1. Observational-only: Broadcaster operates in read-only mode and has NO access to order mutation.
2. Slow-client protection: Subscribers that fail to drain their queue are disconnected safely
   to prevent backpressure on the core trading loop.
3. Thread & Coroutine Safe: Concurrency managed via asyncio.Lock.
"""
import asyncio
from typing import Optional
from uuid import uuid4

from backend.core.logger import logger
from backend.telemetry.events import BaseTelemetryEvent


class TelemetryBroadcaster:
    """
    Pub/Sub event broadcaster for real-time telemetry streaming to WebSocket clients.
    """

    def __init__(self, default_queue_size: int = 100):
        self._default_queue_size = default_queue_size
        self._subscribers: dict[str, asyncio.Queue] = {}
        self._lock = asyncio.Lock()
        self._total_broadcasts: int = 0
        self._overflow_drops: int = 0

    @property
    def subscriber_count(self) -> int:
        """Returns the current number of active subscribers."""
        return len(self._subscribers)

    @property
    def total_broadcasts(self) -> int:
        """Returns the total number of events broadcast."""
        return self._total_broadcasts

    @property
    def overflow_drops(self) -> int:
        """Returns count of slow subscribers disconnected due to queue overflow."""
        return self._overflow_drops

    async def subscribe(
        self,
        client_id: Optional[str] = None,
        max_queue_size: Optional[int] = None
    ) -> tuple[str, asyncio.Queue]:
        """
        Registers a new telemetry subscriber with a bounded queue.
        Returns (client_id, queue).
        """
        cid = client_id or str(uuid4())
        qsize = max_queue_size or self._default_queue_size
        queue = asyncio.Queue(maxsize=qsize)

        async with self._lock:
            self._subscribers[cid] = queue
            logger.info(
                f"[TelemetryBroadcaster] Telemetry client subscribed: {cid} (Queue capacity: {qsize}, Total clients: {len(self._subscribers)})"
            )

        return cid, queue

    async def unsubscribe(self, client_id: str) -> bool:
        """
        Safely unregisters a subscriber by client_id.
        Returns True if found and removed, False otherwise.
        """
        async with self._lock:
            queue = self._subscribers.pop(client_id, None)
            if queue is not None:
                logger.info(
                    f"[TelemetryBroadcaster] Telemetry client unsubscribed: {client_id} (Remaining: {len(self._subscribers)})"
                )
                return True
        return False

    async def broadcast(self, event: BaseTelemetryEvent) -> int:
        """
        Broadcasts an immutable telemetry event to all active subscribers.
        Slow clients with full queues are safely evicted to prevent memory leaks or blocking.
        Returns count of subscribers successfully delivered to.
        """
        if not isinstance(event, BaseTelemetryEvent):
            raise TypeError(f"Expected BaseTelemetryEvent instance, got {type(event).__name__}")

        self._total_broadcasts += 1
        slow_clients: list[str] = []
        delivered_count = 0

        async with self._lock:
            for cid, queue in list(self._subscribers.items()):
                try:
                    queue.put_nowait(event)
                    delivered_count += 1
                except asyncio.QueueFull:
                    # Slow client overflow detected - mark for immediate safe removal
                    slow_clients.append(cid)
                    self._overflow_drops += 1
                    logger.warning(
                        f"[TelemetryBroadcaster] Slow telemetry subscriber {cid} exceeded queue capacity ({queue.maxsize}). Evicting client."
                    )

            # Evict slow clients
            for cid in slow_clients:
                self._subscribers.pop(cid, None)

        return delivered_count

    async def clear_all(self) -> None:
        """Removes all active subscribers."""
        async with self._lock:
            self._subscribers.clear()


# Global singleton instance for in-process telemetry
telemetry_broadcaster = TelemetryBroadcaster()
