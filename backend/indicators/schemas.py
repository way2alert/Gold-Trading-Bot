from typing import Optional
from datetime import datetime
from pydantic import BaseModel, Field
from backend.core.types import CandleTimeframe


class IndicatorSnapshot(BaseModel):
    """
    Standardized quantitative snapshot of all technical indicators computed
    on the most recent completed candle for a given timeframe.
    """
    symbol: str = "XAUUSD"
    timeframe: CandleTimeframe
    timestamp_utc: datetime = Field(..., description="Timestamp of the completed bar")
    close: float = Field(..., description="Closing price of the bar")
    
    # Trend Indicators (EMA)
    ema_20: Optional[float] = None
    ema_50: Optional[float] = None
    ema_200: Optional[float] = None

    # Momentum Indicator (RSI)
    rsi_14: Optional[float] = None

    # Trend & Divergence (MACD)
    macd_line: Optional[float] = None
    macd_signal: Optional[float] = None
    macd_hist: Optional[float] = None

    # Volatility (ATR)
    atr_14: Optional[float] = None

    # Trend Strength & Direction (ADX / DMI)
    adx_14: Optional[float] = None
    plus_di_14: Optional[float] = None
    minus_di_14: Optional[float] = None

    # Health & Warm-Up Flags
    candle_count: int = Field(default=0, description="Total completed candles in calculation buffer")
    is_warmed_up: bool = Field(default=False, description="True if buffer meets minimum warm-up requirement (200 bars)")
