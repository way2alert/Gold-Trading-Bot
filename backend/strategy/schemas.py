from enum import Enum
from typing import Optional, Any
from datetime import datetime, timezone
from pydantic import BaseModel, Field
from backend.core.types import FeedStatus
from backend.macro.schemas import NewsFilterDecision


class SignalDirection(str, Enum):
    """Trading signal direction."""
    BUY = "BUY"
    SELL = "SELL"
    NO_TRADE = "NO_TRADE"


class MarketRegime(str, Enum):
    """Market structure regime classified by rules or AI."""
    TRENDING_BULLISH = "TRENDING_BULLISH"
    TRENDING_BEARISH = "TRENDING_BEARISH"
    RANGING_CHOPPY = "RANGING_CHOPPY"
    HIGH_VOLATILITY_ANOMALY = "HIGH_VOLATILITY_ANOMALY"


class RuleOutcome(BaseModel):
    """Result of an individual deterministic rule evaluation."""
    rule_name: str
    passed: bool
    detail: str


class AIVerdictStatus(str, Enum):
    """Status of the Gemini qualitative audit."""
    CONFIRMED = "CONFIRMED"
    REJECTED = "REJECTED"
    SKIPPED = "SKIPPED"
    FAILED_CLOSED = "FAILED_CLOSED"


class AIVerdict(BaseModel):
    """
    Standardized qualitative audit verdict from Google Gemini.
    
    SAFETY CONSTRAINTS:
    1. Gemini confidence is NOT a calibrated probability and is NEVER used to size positions.
    2. Gemini acts strictly as a contextual filter. It can only veto or confirm;
       it NEVER originates trades or overrides deterministic rules.
    """
    status: AIVerdictStatus
    is_confirmed: bool
    market_regime: Optional[MarketRegime] = None
    structural_alignment_ok: bool = False
    rejection_reasons: list[str] = Field(default_factory=list)
    qualitative_notes: str = ""
    execution_latency_ms: float = 0.0
    model_name: str = "gemini-2.5-flash"


class SignalDecision(BaseModel):
    """
    Comprehensive audit log for every signal evaluation cycle.
    Persists full provenance: timestamps, data health, news status,
    indicator snapshots, rule outcomes, AI audit, and idempotency key.
    """
    decision_id: str = Field(..., description="Unique decision UUID")
    timestamp_utc: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    trace_id: Optional[str] = None
    symbol: str = "XAUUSD"
    final_direction: SignalDirection
    candidate_direction: SignalDirection
    
    # Timeframe candle timestamps
    m5_candle_timestamp_utc: Optional[datetime] = None
    m15_candle_timestamp_utc: Optional[datetime] = None
    h1_candle_timestamp_utc: Optional[datetime] = None

    # Telemetry and provenance
    feed_status: FeedStatus
    news_filter_decision: Optional[NewsFilterDecision] = None
    indicators_snapshot: dict[str, Any] = Field(default_factory=dict)
    deterministic_rules: list[RuleOutcome] = Field(default_factory=list)
    ai_verdict: Optional[AIVerdict] = None

    # Proposed order parameters
    suggested_entry_price: Optional[float] = None
    suggested_sl_price: Optional[float] = None
    suggested_tp_price: Optional[float] = None
    atr_14_m5: Optional[float] = None
    breakeven_trigger_distance: Optional[float] = None
    trail_distance: Optional[float] = None

    rejection_reasons: list[str] = Field(default_factory=list)
    idempotency_key: str = Field(..., description="Unique hash preventing duplicate signals on the same M5 bar")

    @property
    def is_actionable_signal(self) -> bool:
        """True only if both deterministic engine and AI audit approved a BUY or SELL."""
        return self.final_direction in (SignalDirection.BUY, SignalDirection.SELL)
