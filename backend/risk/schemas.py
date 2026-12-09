from enum import Enum
from typing import Optional
from pydantic import BaseModel, Field


class SizingRejectionReason(str, Enum):
    """Specific reason why a position sizing request was rejected."""
    UNVERIFIED_BROKER_SPEC = "UNVERIFIED_BROKER_SPEC"
    MIN_LOT_EXCEEDS_RISK_BUDGET = "MIN_LOT_EXCEEDS_RISK_BUDGET"
    INVALID_ACCOUNT_EQUITY = "INVALID_ACCOUNT_EQUITY"
    INVALID_STOP_DISTANCE = "INVALID_STOP_DISTANCE"
    INVALID_SPECIFICATION_VALUES = "INVALID_SPECIFICATION_VALUES"
    MAX_LOT_EXCEEDED = "MAX_LOT_EXCEEDED"


class PositionSizingResult(BaseModel):
    """
    Detailed outcome of the position sizing calculation with mathematical provenance.
    """
    is_approved: bool = Field(..., description="True if position sizing satisfied all risk limits")
    quantized_lots: Optional[float] = Field(default=None, description="Executable lots floored to lot step")
    raw_lots: Optional[float] = Field(default=None, description="Exact unrounded theoretical lot size")
    risk_capital_currency: float = Field(default=0.0, description="Allocated risk budget in account currency")
    effective_risk_percentage: float = Field(
        default=0.0,
        description="Effective percentage of equity risked (strictly <= configured risk %)"
    )
    sl_distance_price: float = Field(default=0.0, description="Absolute stop loss distance in price")
    sl_distance_ticks: float = Field(default=0.0, description="Stop loss distance in ticks")
    tick_value_account_currency: float = Field(default=0.0, description="Tick value converted to account currency")
    is_simulation_only: bool = Field(
        default=True,
        description="Permanent banner: SIMULATION ONLY - NOT VERIFIED AGAINST BROKER"
    )
    rejection_reason: Optional[SizingRejectionReason] = None
    message: str = Field(..., description="Explanation of calculation or rejection")
