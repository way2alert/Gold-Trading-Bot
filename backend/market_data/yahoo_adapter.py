from typing import Callable, Coroutine, Any, Optional
from datetime import datetime, timezone
import httpx
from backend.core.types import FeedStatus, PriceQuote, Candle, CandleTimeframe
from backend.core.logger import logger
from backend.market_data.base import IMarketDataProvider


class YahooBackfillAdapter(IMarketDataProvider):
    """
    HISTORICAL BACKFILL & TESTING ADAPTER ONLY.
    
    CRITICAL DISCLAIMER:
    Yahoo Finance is used exclusively for historical candle backfill and offline testing.
    It is NEVER a substitute for TradeWill executable prices or live execution quotes.
    Live order execution must never route through or rely on Yahoo Finance.
    """
    def __init__(self, symbol: str = "GC=F"):
        self.symbol = symbol  # Gold Futures contract proxy on Yahoo
        self._feed_status: FeedStatus = FeedStatus.ONLINE
        self._client: Optional[httpx.AsyncClient] = None

    async def connect(self) -> None:
        self._client = httpx.AsyncClient(timeout=15.0)
        self._feed_status = FeedStatus.ONLINE
        logger.info(
            "YahooBackfillAdapter initialized [NOTICE: HISTORICAL BACKFILL/TESTING ONLY - NOT FOR LIVE EXECUTION]"
        )

    async def disconnect(self) -> None:
        if self._client:
            await self._client.aclose()
            self._client = None
        self._feed_status = FeedStatus.DISCONNECTED

    def get_feed_status(self) -> FeedStatus:
        return self._feed_status

    def subscribe_quotes(
        self,
        callback: Callable[[PriceQuote], Coroutine[Any, Any, None]]
    ) -> None:
        # Yahoo does not support low-latency streaming ticks; testing only
        logger.warning("Streaming quotes not supported on YahooBackfillAdapter.")

    async def fetch_historical_m1(
        self,
        symbol: str = "XAUUSD",
        start_utc: Optional[datetime] = None,
        end_utc: Optional[datetime] = None
    ) -> list[Candle]:
        """
        Fetches historical data via Yahoo Finance chart API for testing and warm-up.
        """
        if not self._client:
            self._client = httpx.AsyncClient(timeout=15.0)

        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{self.symbol}"
        params = {
            "interval": "1m",
            "range": "5d"
        }
        headers = {"User-Agent": "Mozilla/5.0"}
        
        response = await self._client.get(url, params=params, headers=headers)
        if response.status_code != 200:
            raise RuntimeError(f"Yahoo Finance backfill error: HTTP {response.status_code}")

        data = response.json()
        result = data["chart"]["result"][0]
        timestamps = result["timestamp"]
        quote = result["indicators"]["quote"][0]

        candles: list[Candle] = []
        for i, ts in enumerate(timestamps):
            if quote["open"][i] is None or quote["close"][i] is None:
                continue
            candle_time = datetime.fromtimestamp(ts, tz=timezone.utc)
            if start_utc and candle_time < start_utc:
                continue
            if end_utc and candle_time > end_utc:
                continue

            candles.append(
                Candle(
                    symbol=symbol,
                    timeframe=CandleTimeframe.M1,
                    timestamp_utc=candle_time,
                    open=float(quote["open"][i]),
                    high=float(quote["high"][i]),
                    low=float(quote["low"][i]),
                    close=float(quote["close"][i]),
                    volume=float(quote.get("volume", [0.0])[i] or 0.0),
                    is_closed=True,
                    tick_count=0
                )
            )
        return candles
