import asyncio
from typing import Callable, Any, TypeVar, Generic, Type, Coroutine
from collections import defaultdict
from pydantic import BaseModel
from backend.core.logger import logger

T = TypeVar("T", bound=BaseModel)
EventHandler = Callable[[T], Coroutine[Any, Any, None]]


class EventBus:
    """
    Asynchronous in-memory event bus providing decoupled pub/sub
    between market data adapters, aggregators, monitors, and analyzers.
    """
    def __init__(self):
        self._handlers: dict[Type[BaseModel], list[EventHandler]] = defaultdict(list)
        self._lock = asyncio.Lock()

    def subscribe(self, event_type: Type[T], handler: EventHandler[T]) -> None:
        """Register an async handler for a specific Pydantic event type."""
        self._handlers[event_type].append(handler)

    def unsubscribe(self, event_type: Type[T], handler: EventHandler[T]) -> None:
        """Unregister an async handler."""
        if event_type in self._handlers and handler in self._handlers[event_type]:
            self._handlers[event_type].remove(handler)

    async def publish(self, event: BaseModel) -> None:
        """Publish an event concurrently to all registered subscribers."""
        event_type = type(event)
        handlers = self._handlers.get(event_type, [])
        if not handlers:
            return

        tasks = []
        for handler in handlers:
            tasks.append(self._invoke_handler(handler, event))
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _invoke_handler(self, handler: EventHandler, event: BaseModel) -> None:
        try:
            await handler(event)
        except Exception as exc:
            logger.error(f"Error handling event {type(event).__name__}: {exc}", exc_info=True)


# Global event bus singleton
event_bus = EventBus()
