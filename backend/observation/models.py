"""
60-Day Paper Observation Data Models & Schemas.
Project: XAUUSD AI TRADER v2.1
Mode: STRICT PAPER / SIMULATION ONLY

Defines the domain entities, status classifications, and data validation rules
for the 60-calendar-day forward paper observation framework.
"""
from enum import Enum
from typing import Optional, List, Dict, Any
from datetime import datetime, timezone
from pydantic import BaseModel, Field, field_validator


class ObservationDayStatus(str, Enum):
    """Classification of an individual calendar day during the 60-day observation."""
    VALID_OBSERVATION_DAY = "VALID_OBSERVATION_DAY"        # Met all data-quality and operational thresholds
    MARKET_CLOSED_DAY = "MARKET_CLOSED_DAY"                # Saturday, Sunday pre-22:00 UTC, or market holiday
    FEED_UNAVAILABLE_DAY = "FEED_UNAVAILABLE_DAY"          # Market scheduled open, but zero/near-zero quotes
    INCOMPLETE_OBSERVATION_DAY = "INCOMPLETE_OBSERVATION_DAY"  # Substantial missing hours or early shutdown
    SYSTEM_FAILURE_DAY = "SYSTEM_FAILURE_DAY"              # Unhandled daemon crash or fatal DB deadlock


class ObservationLifecycleStatus(str, Enum):
    """Lifecycle state of the 60-day observation process."""
    PREPARATION_ONLY = "PREPARATION_ONLY"  # Framework implemented, live run not started
    READY_TO_START = "READY_TO_START"      # Credentials and prerequisites met, awaiting Day 1
    IN_PROGRESS = "IN_PROGRESS"            # Observation currently running
    PAUSED = "PAUSED"                      # Temporarily paused for investigation
    COMPLETED = "COMPLETED"                # Successfully completed target valid days
    ABORTED = "ABORTED"                    # Aborted due to safety violation or persistent failure


PROVENANCE_LIVE_MASSIVE = "live_massive"
PROVENANCE_MT5_READ_ONLY_TICK_FEED = "MT5_READ_ONLY_TICK_FEED"
PROVENANCE_SIFTINGIO_INDICATIVE_SPOT = "SIFTINGIO_INDICATIVE_SPOT"
PROVENANCE_TWELVEDATA_STREAM = "TWELVEDATA_STREAM"

OFFICIAL_MASSIVE_ALLOWED_SOURCES = frozenset({PROVENANCE_LIVE_MASSIVE})
OFFICIAL_LIVE_ALLOWED_SOURCES = OFFICIAL_MASSIVE_ALLOWED_SOURCES
MONITORING_ONLY_SOURCES = frozenset({PROVENANCE_SIFTINGIO_INDICATIVE_SPOT})

DISALLOWED_OBSERVATION_SOURCES = frozenset({
    "replay",
    "historical",
    "simulated",
    "synthetic",
    "none",
    "",
})


class ObservationConfig(BaseModel):
    """Operational parameters for the 60-day observation."""
    target_valid_days: int = 60
    min_valid_quotes_per_day: int = 5_000
    min_m1_candles_per_day: int = 1_200
    min_h1_candles_per_day: int = 20
    max_allowed_spread_points: float = 80.0
    require_live_massive_provenance: bool = True
    allow_mt5_readonly_feed: bool = False  # Explicit opt-in for audited MT5_READ_ONLY_TICK_FEED 60d campaign
    allow_sifting_indicative_spot: bool = False  # Permanent policy: SiftingIO is monitoring only

    @field_validator("require_live_massive_provenance")
    @classmethod
    def _enforce_live_massive_only(cls, value: bool) -> bool:
        if not value:
            raise ValueError(
                "Policy invariant: Official 60-day observation counting permanently requires live_massive provenance."
            )
        return True

    @field_validator("allow_sifting_indicative_spot")
    @classmethod
    def _enforce_sifting_monitoring_only(cls, value: bool) -> bool:
        if value:
            raise ValueError(
                "Policy invariant: SIFTINGIO_INDICATIVE_SPOT is feed reliability monitoring only "
                "and MUST NEVER increment the official 60-day valid observation counter."
            )
        return False


class ObservationDailySummary(BaseModel):
    """Comprehensive daily monitoring and audit record (14 mandatory telemetry dimensions)."""
    calendar_date_utc: str                        # 1. Date (YYYY-MM-DD)
    observation_day_index: int                    # 1. Observation Day (1 to 60)
    calendar_day_number: int                      # Total calendar days elapsed since Day 1
    status: ObservationDayStatus                  # Status classification
    feed_status: str                              # 2. Feed status (ONLINE, STALE, DEGRADED, DISCONNECTED)
    valid_quotes_count: int = 0                   # 3. Number of valid quotes
    m1_candles_count: int = 0                     # 4. M1 candle count
    m15_candles_count: int = 0                    # 4. M15 candle count
    h1_candles_count: int = 0                     # 4. H1 candle count
    signals_generated: int = 0                    # 5. Signals generated
    accepted_trades: int = 0                      # 6. Accepted trades
    rejected_trades: int = 0                      # 7. Rejected trades
    rejection_reasons: List[str] = Field(default_factory=list)  # 7. Rejection reasons
    open_positions_count: int = 0                 # 8. Open positions
    closed_positions_count: int = 0               # 8. Closed positions
    realized_pnl: float = 0.0                     # 9. Realized PnL ($)
    unrealized_pnl: float = 0.0                   # 9. Unrealized PnL ($)
    daily_drawdown_usd: float = 0.0               # 10. Daily drawdown ($)
    daily_drawdown_pct: float = 0.0               # 10. Daily drawdown (%)
    avg_spread_points: float = 0.0                # 11. Spread statistics (average)
    max_spread_points: float = 0.0                # 11. Spread statistics (maximum)
    total_slippage_cost: float = 0.0              # 12. Slippage cost ($)
    total_commission: float = 0.0                 # 12. Commission cost ($)
    circuit_breaker_events_count: int = 0         # 13. Circuit breaker events
    system_errors_count: int = 0                  # 14. System errors and recovery events
    data_source: str = "live_massive"             # Provenance isolation
    is_valid_for_60d_goal: bool = False           # Whether this counts toward 60 valid days
    notes: Optional[str] = None
    created_at_utc: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class ObservationLifecycleSummary(BaseModel):
    """Aggregate progress report for the 60-day observation campaign."""
    lifecycle_status: ObservationLifecycleStatus = ObservationLifecycleStatus.PREPARATION_ONLY
    target_valid_days: int = 60
    valid_observation_days: int = 0
    calendar_days_elapsed: int = 0
    market_closed_days: int = 0
    feed_unavailable_days: int = 0
    incomplete_days: int = 0
    system_failure_days: int = 0
    remaining_valid_days: int = 60
    progress_percentage: float = 0.0
    total_accepted_trades: int = 0
    total_realized_pnl: float = 0.0
    active_circuit_breakers_count: int = 0
    is_ready_for_evaluation: bool = False
