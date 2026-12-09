"""
Sub-Phase 7.5: Quote-to-M1 Candle Aggregator.
Project: XAUUSD AI TRADER v2.1
Mode: STRICT PAPER / SIMULATION ONLY

Converts streaming PriceQuotes into completed UTC-aligned M1 candles,
then routes completed M1 bars into the multi-timeframe CandleAggregator.
"""
from typing import Optional
from datetime import datetime, timezone
from backend.core.types import PriceQuote, Candle, CandleTimeframe
from backend.core.logger import logger
from backend.market_data.aggregator import CandleAggregator


class QuoteToCandleAggregator:
    """
    Real-time tick/quote accumulator that builds completed M1 candles
    aligned to strict UTC 60-second modulo boundaries.
    """
    def __init__(
        self,
        candle_aggregator: CandleAggregator,
        symbol: str = "XAUUSD"
    ):
        self.candle_aggregator = candle_aggregator
        self.symbol = symbol

        self._current_boundary: Optional[datetime] = None
        self._open: Optional[float] = None
        self._high: float = float("-inf")
        self._low: float = float("inf")
        self._close: Optional[float] = None
        self._volume: float = 0.0
        self._tick_count: int = 0

    async def process_quote(self, quote: PriceQuote) -> list[Candle]:
        """
        Ingests a verified PriceQuote, updates the active M1 bar accumulator,
        and returns any completed candles produced by boundary transitions.
        """
        ts = quote.timestamp_utc.astimezone(timezone.utc)
        minute_boundary = ts.replace(second=0, microsecond=0)
        completed: list[Candle] = []

        # If we crossed into a new UTC minute, close the previous M1 bar
        if self._current_boundary is not None and minute_boundary > self._current_boundary:
            closed_m1 = self._build_closed_m1()
            if closed_m1 is not None:
                htf_candles = await self.candle_aggregator.process_m1_candle(closed_m1)
                completed.extend(htf_candles)
            self._reset_accumulator(minute_boundary)

        # Initialize accumulator for this minute boundary if empty
        if self._current_boundary is None:
            self._reset_accumulator(minute_boundary)

        # Accumulate tick (using Bid as standard pricing convention)
        price = quote.bid
        if self._open is None:
            self._open = price
        self._high = max(self._high, price)
        self._low = min(self._low, price)
        self._close = price
        self._volume += 1.0
        self._tick_count += 1

        return completed

    def _build_closed_m1(self) -> Optional[Candle]:
        if self._current_boundary is None or self._open is None or self._close is None:
            return None
        return Candle(
            symbol=self.symbol,
            timeframe=CandleTimeframe.M1,
            timestamp_utc=self._current_boundary,
            open=round(self._open, 2),
            high=round(self._high, 2),
            low=round(self._low, 2),
            close=round(self._close, 2),
            volume=self._volume,
            is_closed=True,
            tick_count=self._tick_count
        )

    def _reset_accumulator(self, boundary: datetime) -> None:
        self._current_boundary = boundary
        self._open = None
        self._high = float("-inf")
        self._low = float("inf")
        self._close = None
        self._volume = 0.0
        self._tick_count = 0

    async def flush(self) -> list[Candle]:
        """Flushes the active partial M1 candle on shutdown."""
        completed: list[Candle] = []
        closed_m1 = self._build_closed_m1()
        if closed_m1 is not None:
            htf_candles = await self.candle_aggregator.process_m1_candle(closed_m1)
            completed.extend(htf_candles)
        self._current_boundary = None
        return completed
