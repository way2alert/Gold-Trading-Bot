from abc import ABC, abstractmethod
from typing import Callable, Coroutine, Any, Optional
from datetime import datetime
from backend.core.types import FeedStatus, PriceQuote, Candle


class IMarketDataProvider(ABC):
    """
    Abstract interface for all market data ingestion adapters.
    Ensures strict separation between external market data providers
    and any future broker-specific executable quotes.
    """
    @abstractmethod
    async def connect(self) -> None:
        """Establish connection or session with the market data provider."""
        pass

    @abstractmethod
    async def disconnect(self) -> None:
        """Gracefully terminate connection and clean up resources."""
        pass

    @abstractmethod
    def get_feed_status(self) -> FeedStatus:
        """Return the current provider feed status."""
        pass

    @abstractmethod
    async def fetch_historical_m1(
        self,
        symbol: str,
        start_utc: datetime,
        end_utc: datetime
    ) -> list[Candle]:
        """
        Fetch historical M1 candles within UTC range.
        Must return strictly completed, sorted candles.
        """
        pass

    @abstractmethod
    def subscribe_quotes(
        self,
        callback: Callable[[PriceQuote], Coroutine[Any, Any, None]]
    ) -> None:
        """Register asynchronous callback for streaming price quotes."""
        pass
