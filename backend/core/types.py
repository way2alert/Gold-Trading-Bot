from decimal import Decimal, InvalidOperation
from enum import Enum
from typing import Optional, Union
from datetime import datetime, timezone
from pydantic import BaseModel, Field


def compute_spread_points_decimal(
    bid: Union[float, int, str, Decimal],
    ask: Union[float, int, str, Decimal],
) -> Decimal:
    """
    Computes XAUUSD spread in points (1.0 point = $0.01) using exact Decimal arithmetic
    to eliminate floating-point boundary drift at thresholds such as 80.00 points.
    """
    try:
        bid_dec = bid if isinstance(bid, Decimal) else Decimal(str(bid))
        ask_dec = ask if isinstance(ask, Decimal) else Decimal(str(ask))
    except (InvalidOperation, ValueError, TypeError):
        return Decimal("0")
    diff = ask_dec - bid_dec
    if diff <= Decimal("0"):
        return Decimal("0")
    return diff * Decimal("100")


class FeedStatus(str, Enum):
    """
    Market Data Feed Health Status.
    Any status other than ONLINE blocks signal generation and execution.
    """
    ONLINE = "ONLINE"
    STALE = "STALE"
    DEGRADED = "DEGRADED"
    DISCONNECTED = "DISCONNECTED"


class CandleTimeframe(str, Enum):
    """Supported multi-timeframe resolutions."""
    M1 = "M1"
    M5 = "M5"
    M15 = "M15"
    H1 = "H1"
    H4 = "H4"
    D1 = "D1"

    @property
    def minutes(self) -> int:
        if self == CandleTimeframe.M1:
            return 1
        elif self == CandleTimeframe.M5:
            return 5
        elif self == CandleTimeframe.M15:
            return 15
        elif self == CandleTimeframe.H1:
            return 60
        elif self == CandleTimeframe.H4:
            return 240
        elif self == CandleTimeframe.D1:
            return 1440
        raise ValueError(f"Unknown timeframe: {self}")


class PriceQuote(BaseModel):
    """
    Normalized incoming price quote with strict provenance and freshness telemetry.
    Note: External spot quotes are NEVER assumed to equal broker executable bid/ask.
    """
    symbol: str = Field(default="XAUUSD", description="Instrument symbol")
    bid: float = Field(..., description="Indicative bid price")
    ask: float = Field(..., description="Indicative ask price")
    timestamp_utc: datetime = Field(..., description="Local ingestion time in UTC")
    provider_timestamp_utc: datetime = Field(..., description="Time declared by data provider in UTC")
    source: str = Field(..., description="Provider source identifier (e.g. twelvedata, yahoo)")
    feed_status: FeedStatus = Field(default=FeedStatus.ONLINE, description="Feed health status at ingestion")
    is_stale: bool = Field(default=False, description="Flagged if timestamp lag exceeds threshold")

    @property
    def spread(self) -> float:
        """Returns the indicative spread in currency units."""
        bid_dec = Decimal(str(self.bid))
        ask_dec = Decimal(str(self.ask))
        diff = ask_dec - bid_dec
        return float(diff) if diff > Decimal("0") else 0.0

    @property
    def spread_points_decimal(self) -> Decimal:
        """Returns exact indicative spread in points as Decimal (1.0 point = $0.01)."""
        return compute_spread_points_decimal(self.bid, self.ask)

    @property
    def spread_points(self) -> float:
        """Returns the indicative spread in points (for gold, 1.0 point = $0.01) without 2-decimal truncation."""
        return float(self.spread_points_decimal)

    @property
    def mid(self) -> float:
        """Returns the mid-price."""
        return (self.bid + self.ask) / 2.0


class Candle(BaseModel):
    """
    Completed OHLCV bar strictly aligned to UTC boundary.
    Only completed bars are eligible for technical indicator calculations.
    """
    symbol: str = Field(default="XAUUSD")
    timeframe: CandleTimeframe
    timestamp_utc: datetime = Field(..., description="Start of the candle period in UTC")
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0
    is_closed: bool = True
    tick_count: int = 0

    @property
    def is_bullish(self) -> bool:
        return self.close >= self.open

    @property
    def is_bearish(self) -> bool:
        return self.close < self.open

    @property
    def range(self) -> float:
        return self.high - self.low


class UnrealizedPnLState(str, Enum):
    """
    Telemetry state for unrealized PnL to prevent misleading metrics
    during feed outages.
    """
    ACTIVE = "ACTIVE"
    LAST_KNOWN_STALE = "LAST_KNOWN_STALE"
    UNAVAILABLE = "UNAVAILABLE"


class UnrealizedPnLSnapshot(BaseModel):
    """Structured unrealized P&L telemetry with provenance."""
    state: UnrealizedPnLState
    unrealized_pnl: Optional[float] = None
    last_valid_price: Optional[float] = None
    last_valid_timestamp_utc: Optional[datetime] = None
    message: Optional[str] = None
