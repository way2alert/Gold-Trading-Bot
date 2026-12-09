from typing import Optional
from datetime import datetime
from pydantic import BaseModel, Field
from backend.storage.models import PaperPositionRecord, ExitReason
from backend.strategy.schemas import SignalDecision


class OrderIntent(BaseModel):
    """Authorized order intent forwarded from Signal Engine & Risk Manager."""
    signal_decision: SignalDecision
    direction: str  # "BUY" or "SELL"
    approved_lots: float
    entry_price: float
    sl_price: float
    tp_price: float
    idempotency_key: str
    breakeven_trigger_distance: Optional[float] = None
    trail_distance: Optional[float] = None


class OrderExecutionResult(BaseModel):
    """Result of paper order placement."""
    success: bool
    position: Optional[PaperPositionRecord] = None
    message: str
    fill_price: Optional[float] = None
    spread_applied_points: Optional[float] = None
    slippage_applied_points: Optional[float] = None
    commission: Optional[float] = None
    is_simulation_only: bool = True


class PositionCloseResult(BaseModel):
    """Outcome of a paper position exit (SL, TP, or Manual)."""
    position_id: str
    direction: str
    lots: float
    entry_price: float
    exit_price: float
    exit_reason: ExitReason
    gross_pnl: float
    commission: float
    swap: float
    slippage_cost: float = 0.0
    realized_pnl: float
    closed_at_utc: datetime
    is_simulation_only: bool = True
