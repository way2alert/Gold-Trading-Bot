"""
Phase 5 Historical Backtesting & Performance Analytics Schemas.
Project: XAUUSD AI TRADER v2.1

Defines all data models, configurations, trade records, quality reports,
reproducibility manifests, and performance metrics for historical simulation.
"""
from typing import Optional, Any
from datetime import datetime
from enum import Enum
from pydantic import BaseModel, Field

from backend.core.types import CandleTimeframe


class IntrabarResolutionPolicy(str, Enum):
    """
    Pessimistic Intrabar Resolution Policy.
    PESSIMISTIC: Assumes Stop Loss was hit first whenever SL and TP are both within candle range.
    Gaps through SL are executed at open price with adverse slippage.
    """
    PESSIMISTIC = "PESSIMISTIC"


class BacktestMode(str, Enum):
    """
    Backtesting Operational Mode:
    HISTORICAL_STRATEGY (Default): Strategy rules over completed historical data with full H1 EMA 200 warm-up.
      - Mandates 200 completed H1 bars.
      - Insufficient data produces exactly 0 strategy trades and marks report NOT VALID FOR STRATEGY EVALUATION.
    SYNTHETIC_ACCOUNTING: Verification of execution friction, accounting math, and equity reconciliation.
      - Must prominently display: SYNTHETIC ACCOUNTING TEST — NOT STRATEGY BACKTEST.
    """
    HISTORICAL_STRATEGY = "HISTORICAL_STRATEGY"
    SYNTHETIC_ACCOUNTING = "SYNTHETIC_ACCOUNTING"


class TimestampConvention(str, Enum):
    """
    Interpretation of timestamps in historical market data.
    START_OF_BAR (Default): Timestamp marks the opening moment of the bar.
      - An M1 candle stamped 10:04 opens at 10:04:00 and completes at 10:05:00 UTC.
      - An M5 candle covering 10:00–10:05 consists of M1 bars 10:00, 10:01, 10:02, 10:03, 10:04,
        and is available strictly at 10:05:00 UTC.
    END_OF_BAR: Timestamp marks the closing moment of the bar.
      - An M1 candle stamped 10:05 completes at 10:05:00 UTC.
      - An M5 candle stamped 10:05 completes at 10:05:00 UTC.
    """
    START_OF_BAR = "START_OF_BAR"
    END_OF_BAR = "END_OF_BAR"


class HistoricalDataQualityReport(BaseModel):
    """
    Quality and coverage assessment of ingested historical market data.
    Ensures dataset integrity, canonical hashing, and lookahead-free guarantees before backtesting.
    """
    symbol: str = "XAUUSD"
    dataset_identifier: str
    sha256_hash: str = Field(..., description="Canonical SHA-256 hash of dataset content for bit-for-bit reproducibility")
    timestamp_convention: TimestampConvention = TimestampConvention.START_OF_BAR
    total_raw_rows: int
    valid_candles_count: int
    invalid_candles_count: int = 0
    duplicate_timestamps_count: int = 0
    gap_count: int = 0
    total_gap_duration_minutes: float = 0.0
    start_timestamp_utc: Optional[datetime] = None
    end_timestamp_utc: Optional[datetime] = None
    coverage_ratio_pct: float = Field(default=100.0, description="Percentage of expected bars present without gaps")
    
    # Warmup and Data Sufficiency Guarantees
    required_warmup_h1_bars: int = 200
    available_h1_bars: int = 0
    is_warmup_sufficient: bool = False
    is_valid_for_strategy_evaluation: bool = False
    data_sufficiency_warning: Optional[str] = None
    
    rejection_reasons: list[str] = Field(default_factory=list)
    is_valid_for_backtest: bool = True
    provenance_note: str = (
        "PROVENANCE NOTICE: Historical spot market data from external CSV or Yahoo Finance "
        "is indicative and NOT equivalent to TradeWill broker executable quotes."
    )


class BacktestConfiguration(BaseModel):
    """
    Simulation parameters and risk invariants for historical backtesting.
    All friction costs are explicitly labeled as simulation assumptions.
    """
    symbol: str = "XAUUSD"
    mode: BacktestMode = Field(default=BacktestMode.HISTORICAL_STRATEGY, description="Operational test mode")
    initial_equity: float = Field(default=10000.0, description="Initial simulated account balance in USD")
    risk_per_trade_pct: float = Field(default=0.5, description="Risk budget per trade (0.5% account equity)")
    max_daily_loss_pct: float = Field(default=1.5, description="Maximum daily loss threshold (1.5% day-start equity)")
    max_daily_trades: int = Field(default=3, description="Maximum accepted entries per UTC day")
    max_consecutive_losses: int = Field(default=2, description="Pause threshold on consecutive losing trades")

    # Timestamp Semantics & Warm-up
    timestamp_convention: TimestampConvention = TimestampConvention.START_OF_BAR
    require_h1_warmup: bool = True
    min_h1_warmup_bars: int = 200

    # Simulation Assumptions (Prominently Labeled)
    execution_model: str = Field(default="BID_ASK_MATCHED", description="Execution model: BID_ASK_MATCHED or SINGLE_STREAM_FIXED")
    max_allowed_spread_points: float = Field(default=80.0, description="Spread filter threshold in points ($0.80)")
    spread_points: float = Field(default=30.0, description="[SIMULATION ASSUMPTIONS - UNVERIFIED] Indicative spread in points ($0.30)")
    slippage_points: float = Field(default=5.0, description="[SIMULATION ASSUMPTIONS - UNVERIFIED] Adverse slippage on execution in points ($0.05)")
    entry_slippage_points: float = Field(default=5.0, description="[SIMULATION ASSUMPTIONS - UNVERIFIED] Adverse entry slippage in points ($0.05)")
    exit_slippage_points: float = Field(default=5.0, description="[SIMULATION ASSUMPTIONS - UNVERIFIED] Adverse exit slippage in points ($0.05)")
    gap_slippage_points: float = Field(default=10.0, description="[SIMULATION ASSUMPTIONS - UNVERIFIED] Adverse gap-through-stop slippage in points ($0.10)")
    commission_per_lot: float = Field(default=5.00, description="[SIMULATION ASSUMPTIONS - UNVERIFIED] Round-turn commission per standard lot ($)")
    swap_long_per_lot_day: float = Field(default=-12.50, description="[SIMULATION ASSUMPTIONS - UNVERIFIED] Daily rollover cost for long ($)")
    swap_short_per_lot_day: float = Field(default=4.20, description="[SIMULATION ASSUMPTIONS - UNVERIFIED] Daily rollover cost for short ($)")
    eval_start_utc: Optional[datetime] = Field(default=None, description="Optional UTC timestamp when trading evaluation and performance tracking activates")

    # Strategy Parameters
    atr_sl_multiplier: float = 1.5
    atr_tp_multiplier: float = 3.0
    rsi_bullish_min: float = 45.0
    rsi_bullish_max: float = 68.0
    rsi_bearish_min: float = 32.0
    rsi_bearish_max: float = 55.0
    adx_threshold: float = 22.0

    # Optional AI Validation
    use_gemini_filter: bool = False
    is_ai_assisted: bool = False
    intrabar_policy: IntrabarResolutionPolicy = IntrabarResolutionPolicy.PESSIMISTIC


class BacktestTrade(BaseModel):
    """
    Detailed record of an individual simulated trade in historical backtesting.
    Enforces exact accounting reconciliation:
    Gross PnL - Spread Cost - Slippage Cost - Commission + Swap == Net PnL.
    """
    trade_id: str
    symbol: str
    direction: str  # "BUY" or "SELL"
    entry_time_utc: datetime
    exit_time_utc: datetime
    
    # Pricing: Raw Benchmark vs Filled Executable
    raw_entry_price: float = Field(..., description="Unadjusted mid/close benchmark price at entry")
    raw_exit_price: float = Field(..., description="Unadjusted benchmark exit price (SL, TP, or market)")
    entry_price: float = Field(..., description="Actual filled entry price including spread and entry slippage")
    exit_price: float = Field(..., description="Actual filled exit price including exit slippage and gap slippage")
    sl_price: float
    tp_price: float
    lots: float

    # Rigorous PnL & Friction Breakdown
    gross_pnl: float = Field(..., description="Pure market P&L before all costs, based on raw benchmark prices")
    spread_cost: float = Field(..., description="Monetary spread friction cost ($)")
    slippage_cost: float = Field(..., description="Monetary adverse slippage friction cost ($)")
    commission: float = Field(..., description="Monetary round-turn broker commission ($)")
    swap: float = Field(default=0.0, description="Overnight financing swap ($)")
    total_friction: float = Field(..., description="Sum of spread + slippage + commission - swap")
    net_pnl: float = Field(..., description="Net P&L: Gross P&L minus Total Friction")
    is_reconciled: bool = Field(default=True, description="True if Gross - Friction == Net exactly")
    prior_account_equity: Optional[float] = Field(default=None, description="Account cash equity immediately prior to opening trade")
    trade_return_pct: Optional[float] = Field(default=None, description="Realized percentage return relative to prior account equity (net_pnl / prior_equity * 100)")

    slippage_points: float
    spread_points: float
    exit_reason: str
    holding_duration_minutes: float
    pessimistic_sl_tp_collision: bool = Field(default=False, description="True if both SL and TP hit in same candle and SL was chosen")
    gap_through_sl: bool = Field(default=False, description="True if exit was worse than SL due to gap opening")
    execution_model: str = Field(default="BID_ASK_MATCHED", description="Execution model used: BID_ASK_MATCHED or SINGLE_STREAM_FIXED")
    signal_decision_time_utc: Optional[datetime] = Field(default=None, description="Timestamp when strategy signal was generated upon M5 candle completion")
    order_eligibility_time_utc: Optional[datetime] = Field(default=None, description="Timestamp when order became eligible for market submission")
    decision_spread_points: Optional[float] = Field(default=None, description="Spread in points evaluated at signal decision time")
    execution_spread_points: Optional[float] = Field(default=None, description="Spread in points validated at actual execution time")
    is_simulation_only: bool = True


class EquityPoint(BaseModel):
    """Point-in-time equity observation for equity curve and drawdown tracking."""
    timestamp_utc: datetime
    equity: float
    drawdown_pct: float
    open_unrealized_pnl: float = 0.0


class PeriodPerformance(BaseModel):
    """Aggregate performance for a calendar period (day, week, or month)."""
    period_key: str  # e.g. "2025-01-15", "2025-W03", "2025-01"
    trades_count: int
    winning_trades: int
    losing_trades: int
    gross_pnl: float
    net_pnl: float
    friction: float
    commission: float
    return_pct: float


class PerformanceMetrics(BaseModel):
    """
    Comprehensive performance analytics calculated from backtest trade history.
    Adheres strictly to the requirement: Win rate is NOT a proof of profitability.
    All friction and P&L metrics reconcile exactly.
    """
    initial_equity: float
    final_equity: float
    total_gross_pnl: float = Field(..., description="Sum of raw gross PnL across all trades")
    total_net_pnl: float = Field(..., description="Sum of net PnL across all trades: Initial + Net == Final")
    gross_profit: float = Field(..., description="Sum of positive gross trades")
    gross_loss: float = Field(..., description="Sum of absolute negative gross trades")
    net_profit: float = Field(..., description="Sum of positive net trades")
    net_loss: float = Field(..., description="Sum of absolute negative net trades")
    
    total_trades: int
    winning_trades: int
    losing_trades: int
    win_rate: float = Field(..., description="Percentage of winning trades (0.0 to 100.0) based on net PnL")
    profit_factor_gross: float = Field(..., description="Gross Profit / Gross Loss")
    profit_factor_net: float = Field(..., description="Net Profit / Net Loss")
    profit_factor: float = Field(..., description="Standard Net Profit Factor")
    
    max_drawdown_absolute: float
    max_drawdown_pct: float
    average_win: float
    average_loss: float
    risk_reward_ratio: float
    expectancy_per_trade: float = Field(..., description="Mathematical expectancy based on net PnL: (WinRate * AvgWin) - (LossRate * AvgLoss)")
    max_consecutive_wins: int
    max_consecutive_losses: int
    long_trades_count: int
    long_win_rate: float
    long_net_pnl: float
    short_trades_count: int
    short_win_rate: float
    short_net_pnl: float
    avg_holding_duration_minutes: float
    trading_frequency_per_day: float

    # Exact Friction Accounting Breakdown
    total_spread_cost: float
    total_slippage_cost: float
    total_commission_paid: float
    total_swap_cost: float
    total_friction_cost: float
    accounting_reconciliation_error: float = Field(default=0.0, description="Should be 0.00: validates Final == Initial + Net and Gross - Friction == Net")
    is_fully_reconciled: bool = Field(default=True, description="True if accounting reconciles to the exact cent")

    disclaimer: str = (
        "STATISTICAL DISCLAIMER: High win rate alone does NOT guarantee strategy profitability. "
        "Mathematical expectancy, risk/reward ratio, and drawdown control govern capital preservation."
    )


class BacktestReport(BaseModel):
    """
    Complete backtest run artifact providing full reproducibility and audit trail.
    """
    strategy_version: str = "v2.1"
    mode: BacktestMode = BacktestMode.HISTORICAL_STRATEGY
    execution_timestamp_utc: datetime
    dataset_identifier: str
    dataset_sha256: str
    config_snapshot: BacktestConfiguration
    data_quality: HistoricalDataQualityReport
    metrics: PerformanceMetrics
    trades: list[BacktestTrade]
    equity_curve: list[EquityPoint]
    rejections: list[dict[str, Any]] = Field(default_factory=list)
    daily_breakdown: list[PeriodPerformance] = Field(default_factory=list)
    weekly_breakdown: list[PeriodPerformance] = Field(default_factory=list)
    monthly_breakdown: list[PeriodPerformance] = Field(default_factory=list)
    simulation_notice: str = (
        "SIMULATION ONLY: Results are derived from historical backtesting using unverified simulation assumptions "
        "(spread, slippage, commission, swap). Past simulated performance does not guarantee future live execution."
    )


class WalkForwardWindowResult(BaseModel):
    """Results for one walk-forward train/test slice."""
    window_id: int
    train_start_utc: datetime
    train_end_utc: datetime
    test_start_utc: datetime
    test_end_utc: datetime
    in_sample_metrics: PerformanceMetrics
    out_of_sample_metrics: PerformanceMetrics


class WalkForwardReport(BaseModel):
    """Aggregate walk-forward optimization/validation analysis."""
    total_windows: int
    windows: list[WalkForwardWindowResult]
    aggregate_oos_net_pnl: float
    aggregate_oos_trades: int
    aggregate_oos_win_rate: float
    aggregate_oos_profit_factor: float
    aggregate_oos_max_drawdown_pct: float
    stability_score: float = Field(..., description="Ratio of OOS Profit Factor to IS Profit Factor")


class ParameterSensitivityResult(BaseModel):
    """Single parameter evaluation result in sensitivity analysis."""
    parameter_name: str
    parameter_value: float
    net_pnl: float
    win_rate: float
    max_drawdown_pct: float
    profit_factor: float
    total_trades: int
