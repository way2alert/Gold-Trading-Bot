"""
Sub-Phase 7.5: Replay & Mock Market Data Adapter.
Project: XAUUSD AI TRADER v2.1
Mode: STRICT PAPER / SIMULATION ONLY

Provides deterministic quote streaming, historical replay, and controlled
failure injection (disconnect, stale, abnormal spread) for paper runtime tests.
"""
import asyncio
from typing import Callable, Coroutine, Any, Optional
from datetime import datetime, timezone
from backend.core.types import FeedStatus, PriceQuote, Candle, CandleTimeframe
from backend.core.logger import logger
from backend.market_data.base import IMarketDataProvider


class ReplayMarketDataAdapter(IMarketDataProvider):
    """
    Deterministic Market Data Adapter for Paper Simulation and Integration Testing.
    
    Supports:
    - Preloaded quote playback.
    - Controlled disconnection / reconnection simulation.
    - Injected latency / stale timestamp simulation.
    - Zero live broker connections or credentials.
    """
    def __init__(
        self,
        symbol: str = "XAUUSD",
        initial_status: FeedStatus = FeedStatus.ONLINE
    ):
        self.symbol = symbol
        self._feed_status = initial_status
        self._quote_callbacks: list[Callable[[PriceQuote], Coroutine[Any, Any, None]]] = []
        self._is_connected = False
        self._historical_m1_candles: list[Candle] = []

    async def connect(self) -> None:
        self._is_connected = True
        self._feed_status = FeedStatus.ONLINE
        logger.info(f"ReplayMarketDataAdapter connected for {self.symbol}.")

    async def disconnect(self) -> None:
        self._is_connected = False
        self._feed_status = FeedStatus.DISCONNECTED
        logger.info(f"ReplayMarketDataAdapter disconnected for {self.symbol}.")

    def get_feed_status(self) -> FeedStatus:
        return self._feed_status

    def set_feed_status(self, status: FeedStatus) -> None:
        """Injects artificial feed status for fail-closed testing."""
        self._feed_status = status

    def subscribe_quotes(
        self,
        callback: Callable[[PriceQuote], Coroutine[Any, Any, None]]
    ) -> None:
        self._quote_callbacks.append(callback)

    def preload_historical_m1(self, candles: list[Candle]) -> None:
        self._historical_m1_candles = list(candles)

    async def fetch_historical_m1(
        self,
        symbol: str = "XAUUSD",
        start_utc: Optional[datetime] = None,
        end_utc: Optional[datetime] = None
    ) -> list[Candle]:
        filtered = self._historical_m1_candles
        if start_utc:
            filtered = [c for c in filtered if c.timestamp_utc >= start_utc]
        if end_utc:
            filtered = [c for c in filtered if c.timestamp_utc <= end_utc]
        return filtered

    async def emit_quote(self, quote: PriceQuote) -> None:
        """Dispatches a single quote to all registered callbacks."""
        if not self._is_connected or self._feed_status == FeedStatus.DISCONNECTED:
            logger.warning("ReplayMarketDataAdapter: Attempted to emit quote while disconnected. Quote dropped.")
            return

        tasks = [cb(quote) for cb in self._quote_callbacks]
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
