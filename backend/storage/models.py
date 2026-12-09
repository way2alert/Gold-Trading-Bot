from enum import Enum
from typing import Optional
from datetime import datetime, timezone
from pydantic import BaseModel, Field


class PositionStatus(str, Enum):
    OPEN = "OPEN"
    CLOSED = "CLOSED"


class ExitReason(str, Enum):
    STOP_LOSS = "STOP_LOSS"
    TAKE_PROFIT = "TAKE_PROFIT"
    MANUAL_CLOSE = "MANUAL_CLOSE"
    EMERGENCY_STOP = "EMERGENCY_STOP"


class PaperPositionRecord(BaseModel):
    """Database entity representing a simulated paper position."""
    position_id: str
    symbol: str = "XAUUSD"
    direction: str  # BUY or SELL
    lots: float
    entry_price: float
    sl_price: float
    tp_price: float
    spread_at_open_points: float
    slippage_at_open_points: float
    commission: float
    swap: float = 0.0
    status: PositionStatus = PositionStatus.OPEN
    opened_at_utc: datetime
    closed_at_utc: Optional[datetime] = None
    exit_price: Optional[float] = None
    exit_reason: Optional[ExitReason] = None
    realized_pnl: Optional[float] = None
    idempotency_key: str
    is_simulation_only: bool = True
    breakeven_trigger_distance: Optional[float] = None
    trail_distance: Optional[float] = None
    peak_favorable_price: Optional[float] = None


class CircuitBreakerRecord(BaseModel):
    """Database entity representing persistent circuit breaker states."""
    key: str
    is_tripped: bool
    trip_reason: Optional[str] = None
    tripped_at_utc: Optional[datetime] = None
    requires_manual_reset: bool = False


class DailyMetricsRecord(BaseModel):
    """Database entity representing daily equity tracking and circuit metrics."""
    date_utc: str  # Format: YYYY-MM-DD
    starting_equity: float
    trades_count: int = 0
    consecutive_losses: int = 0
    realized_pnl: float = 0.0
    peak_drawdown_pct: float = 0.0
    is_halted: bool = False
    halt_reason: Optional[str] = None
