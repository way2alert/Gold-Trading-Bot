"""
Typed Telemetry Event Models for XAUUSD AI TRADER v2.1.
Phase 6 Architecture: Strictly observational, read-only telemetry schemas.

INVARIANTS:
1. All telemetry events are frozen/immutable (frozen=True).
2. Telemetry events are strictly observational and cannot mutate trading state.
3. Timestamps are strictly normalized to UTC.
"""
from enum import Enum
from datetime import datetime, timezone
from typing import Optional, Any
from uuid import uuid4
from pydantic import BaseModel, Field, ConfigDict


class TelemetryEventType(str, Enum):
    """Enumeration of system telemetry event types."""
    HEARTBEAT = "HEARTBEAT"
    PRICE_TICK = "PRICE_TICK"
    CANDLE_CLOSED = "CANDLE_CLOSED"
    INDICATOR_UPDATE = "INDICATOR_UPDATE"
    SIGNAL_EVALUATED = "SIGNAL_EVALUATED"
    POSITION_UPDATE = "POSITION_UPDATE"
    TRADE_CLOSED = "TRADE_CLOSED"
    CIRCUIT_BREAKER_UPDATE = "CIRCUIT_BREAKER_UPDATE"
    NEWS_BLACKOUT_UPDATE = "NEWS_BLACKOUT_UPDATE"
    SYSTEM_ALERT = "SYSTEM_ALERT"


class BaseTelemetryEvent(BaseModel):
    """
    Base immutable telemetry event model.
    Guarantees strict observational semantics across all subscribers.
    """
    model_config = ConfigDict(frozen=True, extra="forbid")

    event_id: str = Field(default_factory=lambda: str(uuid4()), description="Unique event identifier")
    event_type: TelemetryEventType = Field(..., description="Categorized telemetry event type")
    timestamp_utc: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        description="Event generation UTC timestamp"
    )
    symbol: str = Field(default="XAUUSD", description="Instrument symbol")
    is_observational: bool = Field(default=True, description="Strictly observational flag - cannot mutate state")

    def to_json(self) -> str:
        """Serializes event to canonical JSON string."""
        return self.model_dump_json()


class HeartbeatEvent(BaseTelemetryEvent):
    """Heartbeat event verifying live telemetry channel connectivity."""
    event_type: TelemetryEventType = TelemetryEventType.HEARTBEAT
    uptime_seconds: float = Field(default=0.0, ge=0.0)
    feed_status: str = Field(default="ONLINE")
    active_subscribers: int = Field(default=0, ge=0)


class PriceTickEvent(BaseTelemetryEvent):
    """Real-time market quote telemetry event."""
    event_type: TelemetryEventType = TelemetryEventType.PRICE_TICK
    bid: float = Field(..., gt=0.0)
    ask: float = Field(..., gt=0.0)
    spread_points: float = Field(..., ge=0.0)
    feed_latency_ms: float = Field(default=0.0)
    feed_status: str = Field(default="ONLINE")
    source: Optional[str] = Field(default=None)
    provider_timestamp_utc: Optional[datetime] = Field(default=None)


class CandleClosedEvent(BaseTelemetryEvent):
    """Emitted upon point-in-time higher timeframe candle completion."""
    event_type: TelemetryEventType = TelemetryEventType.CANDLE_CLOSED
    timeframe: str = Field(..., description="Candle timeframe e.g. M1, M5, M15, H1")
    candle_timestamp_utc: datetime
    open: float = Field(..., gt=0.0)
    high: float = Field(..., gt=0.0)
    low: float = Field(..., gt=0.0)
    close: float = Field(..., gt=0.0)
    volume: float = Field(default=0.0, ge=0.0)


class IndicatorUpdateEvent(BaseTelemetryEvent):
    """Emitted when technical indicators are computed on completed candles."""
    event_type: TelemetryEventType = TelemetryEventType.INDICATOR_UPDATE
    timeframe: str
    ema_20: Optional[float] = None
    ema_50: Optional[float] = None
    ema_200: Optional[float] = None
    rsi_14: Optional[float] = None
    macd_line: Optional[float] = None
    macd_signal: Optional[float] = None
    macd_hist: Optional[float] = None
    atr_14: Optional[float] = None
    adx_14: Optional[float] = None
    is_warmed_up: bool = False


class SignalEvaluatedEvent(BaseTelemetryEvent):
    """Emitted after deterministic strategy and Gemini AI evaluation."""
    event_type: TelemetryEventType = TelemetryEventType.SIGNAL_EVALUATED
    candidate_direction: str = Field(..., description="BUY, SELL, or NO_TRADE")
    deterministic_passed: bool
    rejection_reasons: list[str] = Field(default_factory=list)
    suggested_entry: Optional[float] = None
    suggested_sl: Optional[float] = None
    suggested_tp: Optional[float] = None
    gemini_verdict: Optional[str] = None
    gemini_confidence: Optional[float] = None
    gemini_reasoning: Optional[str] = None


class PositionUpdateEvent(BaseTelemetryEvent):
    """Real-time mark-to-market active paper position update."""
    event_type: TelemetryEventType = TelemetryEventType.POSITION_UPDATE
    has_open_position: bool
    position_id: Optional[str] = None
    direction: Optional[str] = None
    lots: Optional[float] = None
    entry_price: Optional[float] = None
    current_price: Optional[float] = None
    sl_price: Optional[float] = None
    tp_price: Optional[float] = None
    unrealized_pnl_usd: float = Field(default=0.0)
    unrealized_pnl_pct: float = Field(default=0.0)
    holding_duration_seconds: float = Field(default=0.0, ge=0.0)


class TradeClosedEvent(BaseTelemetryEvent):
    """Emitted when a paper position is closed by SL, TP, or Liquidation."""
    event_type: TelemetryEventType = TelemetryEventType.TRADE_CLOSED
    trade_id: str
    direction: str
    entry_price: float
    exit_price: float
    lots: float
    gross_pnl: float
    total_friction: float
    net_pnl: float
    exit_reason: str
    holding_duration_minutes: float


class CircuitBreakerEvent(BaseTelemetryEvent):
    """Emitted when any safety circuit breaker changes state or trips."""
    event_type: TelemetryEventType = TelemetryEventType.CIRCUIT_BREAKER_UPDATE
    breaker_name: str
    is_tripped: bool
    reason: Optional[str] = None
    auto_resets_on_utc_midnight: bool = False


class NewsBlackoutEvent(BaseTelemetryEvent):
    """Emitted on macroeconomic news blackout transitions."""
    event_type: TelemetryEventType = TelemetryEventType.NEWS_BLACKOUT_UPDATE
    is_blackout_active: bool
    upcoming_event_title: Optional[str] = None
    minutes_until_event: Optional[float] = None
    reason: str


class SystemAlertEvent(BaseTelemetryEvent):
    """General telemetry alert / notification."""
    event_type: TelemetryEventType = TelemetryEventType.SYSTEM_ALERT
    severity: str = Field(default="INFO", description="INFO, WARNING, ERROR, CRITICAL")
    component: str
    message: str
