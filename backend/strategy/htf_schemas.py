"""
Sub-Phase 7.5: Higher-Timeframe Strategy Candidate Schemas.
Project: XAUUSD AI TRADER v2.1
Mode: STRICTLY RESEARCH / ISOLATED SIMULATION ONLY
"""
from enum import Enum
from typing import Optional
from dataclasses import dataclass, field
from backend.core.types import CandleTimeframe, FeedStatus
from backend.strategy.schemas import SignalDirection, RuleOutcome


class HTFSessionFilterMode(str, Enum):
    """Trading session filter mode."""
    ALL_SESSIONS = "ALL_SESSIONS"
    LONDON = "LONDON"                     # 07:00 - 16:00 UTC
    NEW_YORK = "NEW_YORK"                 # 12:00 - 21:00 UTC
    LONDON_NY_OVERLAP = "LONDON_NY_OVERLAP" # 12:00 - 16:00 UTC


class HTFStrategyVariant(str, Enum):
    """Strategy candidate variant identifiers."""
    BASELINE_PHASE3 = "BASELINE_PHASE3_M5"
    CANDIDATE_B_M15_H1 = "CANDIDATE_B_M15_H1"
    CANDIDATE_C_H1_M15 = "CANDIDATE_C_H1_M15"
    CANDIDATE_D1_M15_LONDON = "CANDIDATE_D1_M15_LONDON"
    CANDIDATE_D2_M15_NY = "CANDIDATE_D2_M15_NY"
    CANDIDATE_D3_M15_OVERLAP = "CANDIDATE_D3_M15_OVERLAP"
    CANDIDATE_D4_M15_TIGHT_SPREAD = "CANDIDATE_D4_M15_TIGHT_SPREAD"


@dataclass
class HTFEvaluationResult:
    """Result of higher-timeframe candidate evaluation."""
    candidate_direction: SignalDirection
    rule_outcomes: list[RuleOutcome]
    rejection_reasons: list[str]
    suggested_entry_price: Optional[float] = None
    suggested_sl_price: Optional[float] = None
    suggested_tp_price: Optional[float] = None
    atr_signal_tf: Optional[float] = None
    signal_spread_usd: float = 0.0


@dataclass
class HTFStrategyConfig:
    """Configuration for higher-timeframe strategy candidate."""
    variant: HTFStrategyVariant = HTFStrategyVariant.CANDIDATE_B_M15_H1
    signal_timeframe: CandleTimeframe = CandleTimeframe.M15
    confirmation_timeframe: CandleTimeframe = CandleTimeframe.H1
    session_mode: HTFSessionFilterMode = HTFSessionFilterMode.ALL_SESSIONS
    
    # Technical indicator parameters
    adx_threshold: float = 22.0
    rsi_bullish_min: float = 45.0
    rsi_bullish_max: float = 68.0
    rsi_bearish_min: float = 32.0
    rsi_bearish_max: float = 55.0
    atr_sl_multiplier: float = 1.5
    atr_tp_multiplier: float = 3.0
    
    # Spread gate
    max_allowed_spread_points: float = 80.0
    
    # Warmup requirements
    min_h1_warmup_bars: int = 200
