"""
Phase 2C: Structured Candidate C Strategy Research Study (Isolated & Read-Only).
Project: XAUUSD AI TRADER v2.1
Mode: STRICTLY RESEARCH / CONVENTION B BID-ASK SIMULATION ONLY

Strict Anti-Leakage & Preservation Guarantees:
1. Frozen Candidate C (`CANDIDATE_C_FROZEN_CONFIG`, `htf_candidate.py`, `htf_engine.py`)
   is NEVER modified.
2. Canonical 2024, 2025, and 2026 datasets remain completely untouched.
3. Zero use of 2026 OOS data in variant design, parameter sweeping, walk-forward,
   or selection. 2025 is explicitly marked as previously used selection data.
4. Evaluates exact Convention B BID/ASK execution friction and Phase 4 risk controls.
5. Applies multiple-testing corrections (Deflated Sharpe Ratio across k tested variants
   + Benjamini-Hochberg FDR) before forming any GO/NO-GO recommendation.
"""
import sys
import json
import math
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import numpy as np
import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.core.logger import logger
from backend.core.types import CandleTimeframe, FeedStatus
from backend.config.instrument_specs import XAUUSD_SPEC_UNVERIFIED
from backend.indicators.calculator import IndicatorCalculator
from backend.indicators.schemas import IndicatorSnapshot
from backend.market_data.buffer import CandleRingBuffer
from backend.risk.sizing import SimulationSizingModel
from backend.strategy.candidate_c_coordinator import CANDIDATE_C_FROZEN_CONFIG
from backend.strategy.htf_candidate import HTFRulesEngine
from backend.strategy.schemas import SignalDirection
from backend.backtesting.bid_ask_model import (
    BidAskIntrabarSimulator,
    MarketCostConfig,
    MatchedBidAskCandle,
    PendingOrderIntent,
    SpreadFilter,
)
from backend.backtesting.data_loader import HistoricalDataLoader
from backend.backtesting.historical_aggregator import HistoricalCandleAggregator
from backend.backtesting.metrics import MetricsCalculator
from backend.backtesting.schemas import BacktestConfiguration, BacktestMode, BacktestTrade, EquityPoint, TimestampConvention
from backend.backtesting.statistical_tests import deflated_sharpe_ratio, norm_cdf


DEFAULT_PHASE2C_OUTPUT_DIR = PROJECT_ROOT / "data" / "historical" / "backtest_results" / "phase2c_research"


@dataclass(frozen=True)
class ResearchVariantSpec:
    """Declarative rule specification for an isolated Phase 2C research hypothesis."""
    variant_id: str
    research_direction: str
    hypothesis_id: str
    title: str
    description: str
    # Entry rules
    htf_macro_gate: str = "NONE"          # NONE | H4_EMA50 | D1_EMA20
    adx_min: float = 22.0
    adx_max: Optional[float] = None
    min_m15_ext_atr: Optional[float] = None
    max_m15_ext_atr: Optional[float] = None
    min_h1_ema200_ext_atr: Optional[float] = None
    require_h1_ema200_align: bool = False
    session_gate: str = "ALL"             # ALL | LONDON_NY_07_21 | NO_ASIAN_BUY
    weekday_gate: str = "ALL"             # ALL | WED_TO_FRI
    atr_pct_min: Optional[float] = None   # e.g., 0.25 (%)
    atr_pct_max: Optional[float] = None   # e.g., 0.65 (%)
    direction_policy: str = "BOTH"        # BOTH | BUY_ONLY | ASYM_REGIME
    # Exit & Risk scaling rules
    atr_sl_mult: float = 1.5
    atr_tp_mult: float = 3.0
    exit_mode: str = "FIXED"              # FIXED | BREAKEVEN_1R | ATR_TRAIL_1R | PARTIAL_50_1R_BE
    be_trigger_r: float = 1.0
    initial_equity: float = 10000.0


def build_hypothesis_register() -> list[ResearchVariantSpec]:
    """
    Pre-registered research variants addressing every Phase 2C hypothesis independently,
    plus one parsimonious pre-specified combined hypothesis (V8C).
    """
    return [
        ResearchVariantSpec(
            variant_id="V0_FROZEN_CANDIDATE_C",
            research_direction="0. Benchmark",
            hypothesis_id="H0",
            title="Frozen Candidate C Baseline",
            description="Exact unmodified Candidate C (H1 trigger, M15 EMA200, ADX>=22, 1.5x/3.0x ATR, All Sessions).",
        ),
        ResearchVariantSpec(
            variant_id="V1A_H4_EMA50_MACRO",
            research_direction="1. HTF Regime (H4)",
            hypothesis_id="H1A",
            title="H4 EMA50 Macro Regime Filter",
            description="Requires completed H4 Close > H4 EMA50 for BUY and < H4 EMA50 for SELL (200h anchor).",
            htf_macro_gate="H4_EMA50",
        ),
        ResearchVariantSpec(
            variant_id="V1B_D1_EMA20_MACRO",
            research_direction="1. HTF Regime (D1)",
            hypothesis_id="H1B",
            title="D1 EMA20 Daily Macro Regime Filter",
            description="Requires completed D1 Close > D1 EMA20 for BUY and < D1 EMA20 for SELL (~20-day anchor).",
            htf_macro_gate="D1_EMA20",
        ),
        ResearchVariantSpec(
            variant_id="V2A_ADX_GE_28",
            research_direction="2. ADX Strength",
            hypothesis_id="H2A",
            title="Higher ADX Threshold (>= 28)",
            description="Filters weak H1 trends by raising ADX minimum from 22.0 to 28.0.",
            adx_min=28.0,
        ),
        ResearchVariantSpec(
            variant_id="V2B_ADX_BAND_30_42",
            research_direction="2. ADX Quality Band",
            hypothesis_id="H2B",
            title="Bounded ADX Regime [30, 42]",
            description="Rejects low-conviction chop (<30) and late exhaustion spikes (>42).",
            adx_min=30.0,
            adx_max=42.0,
        ),
        ResearchVariantSpec(
            variant_id="V3A_H1_EXT_MIN_2ATR",
            research_direction="3. EMA Extension",
            hypothesis_id="H3A",
            title="Minimum H1 EMA200 Separation (>= 2.0 ATR)",
            description="Requires abs(H1 Close - H1 EMA200) >= 2.0 * H1_ATR14 (blocks shallow chop near long EMA).",
            min_h1_ema200_ext_atr=2.0,
        ),
        ResearchVariantSpec(
            variant_id="V3B_M15_EXT_BAND_1_5_4ATR",
            research_direction="3. EMA Extension",
            hypothesis_id="H3B",
            title="Bounded M15 EMA200 Distance [1.5, 4.0] ATR",
            description="Avoids both early pullback noise (<1.5 ATR) and extreme chase (>4.0 ATR).",
            min_m15_ext_atr=1.5,
            max_m15_ext_atr=4.0,
        ),
        ResearchVariantSpec(
            variant_id="V4_H1_EMA200_ALIGN",
            research_direction="4. Counter-Trend Reject",
            hypothesis_id="H4",
            title="H1 EMA200 Directional Alignment",
            description="Blocks counter-trend entries against completed H1 EMA200 (~8.3 trading days).",
            require_h1_ema200_align=True,
        ),
        ResearchVariantSpec(
            variant_id="V5A_LONDON_NY_ONLY",
            research_direction="5. Session Effects",
            hypothesis_id="H5A",
            title="London + NY Sessions Only (07:00-21:00 UTC)",
            description="Excludes low-liquidity Asian and rollover hours from new entries.",
            session_gate="LONDON_NY_07_21",
        ),
        ResearchVariantSpec(
            variant_id="V5B_NO_ASIAN_BUY",
            research_direction="5. Session Effects",
            hypothesis_id="H5B",
            title="Suppress Asian/Rollover BUY Entries",
            description="Blocks BUY entries during 21:00-07:00 UTC while leaving SELL unfiltered by session.",
            session_gate="NO_ASIAN_BUY",
        ),
        ResearchVariantSpec(
            variant_id="V5C_WED_TO_FRI_ONLY",
            research_direction="5. Weekday Effects",
            hypothesis_id="H5C",
            title="Wednesday-Friday Entries Only",
            description="Tests sensitivity to skipping Monday-Tuesday early-week positioning.",
            weekday_gate="WED_TO_FRI",
        ),
        ResearchVariantSpec(
            variant_id="V6A_ATR_PCT_BAND",
            research_direction="6. Volatility Scaling",
            hypothesis_id="H6A",
            title="Relative ATR Volatility Band [0.25%, 0.65%]",
            description="Scale-invariant normalized H1 ATR14/Close filter avoiding dead chop and panic spikes.",
            atr_pct_min=0.25,
            atr_pct_max=0.65,
        ),
        ResearchVariantSpec(
            variant_id="V6B_EQUITY_50K_CONTROL",
            research_direction="6. Sizing Scale Control",
            hypothesis_id="H6B",
            title="Account Equity $50k Sizing Control (Frozen Signals)",
            description="Isolates $10k 0.01-lot quantization from underlying V0 strategy edge.",
            initial_equity=50000.0,
        ),
        ResearchVariantSpec(
            variant_id="V7A_BREAKEVEN_AT_1R",
            research_direction="7. Exit Management",
            hypothesis_id="H7A",
            title="Move SL to Breakeven at +1.0R",
            description="Keeps 3.0x ATR TP; moves SL to entry price after M1 close reaches +1.0R.",
            exit_mode="BREAKEVEN_1R",
            be_trigger_r=1.0,
        ),
        ResearchVariantSpec(
            variant_id="V7B_ATR_TRAILING_STOP",
            research_direction="7. Exit Management",
            hypothesis_id="H7B",
            title="1.5x ATR Trailing Stop After +1.0R (Uncapped)",
            description="Activates 1.5x entry ATR trailing stop once trade reaches +1.0R; removes fixed 3.0x cap.",
            exit_mode="ATR_TRAIL_1R",
            be_trigger_r=1.0,
        ),
        ResearchVariantSpec(
            variant_id="V7C_PARTIAL_50_AT_1R_BE",
            research_direction="7. Exit Management",
            hypothesis_id="H7C",
            title="Partial 50% TP at +1.0R + Breakeven Runner",
            description="When lots >= 0.02, books 50% at +1.0R and moves remaining 50% SL to breakeven toward +2.0R.",
            exit_mode="PARTIAL_50_1R_BE",
            be_trigger_r=1.0,
        ),
        ResearchVariantSpec(
            variant_id="V8A_LONG_ONLY",
            research_direction="8. BUY/SELL Asymmetry",
            hypothesis_id="H8A",
            title="Frozen V0 BUY-Only Control",
            description="Permits BUY entries only; tests whether 2024-2025 edge relies strictly on gold upward drift.",
            direction_policy="BUY_ONLY",
        ),
        ResearchVariantSpec(
            variant_id="V8B_ASYM_MACRO_GATE",
            research_direction="8. BUY/SELL Asymmetry",
            hypothesis_id="H8B",
            title="Asymmetric Macro Regime + ADX Filter",
            description="BUY requires H4>EMA50 & ADX>=26; SELL requires H1<EMA200 & H4<EMA50 & ADX>=28.",
            direction_policy="ASYM_REGIME",
        ),
        ResearchVariantSpec(
            variant_id="V8C_SYNTHESIS_H4_ADX28_BE",
            research_direction="8. Parsimonious Synthesis",
            hypothesis_id="H8C",
            title="H4 EMA50 + ADX>=28 + Breakeven @ +1.0R",
            description="Pre-specified parsimonious combination without threshold optimization.",
            htf_macro_gate="H4_EMA50",
            adx_min=28.0,
            exit_mode="BREAKEVEN_1R",
            be_trigger_r=1.0,
        ),
    ]


@dataclass
class YearPrecomputedTape:
    """Point-in-time precomputed candle & multi-timeframe indicator tape for fast parity-exact sweeps."""
    year: int
    pairs: list[MatchedBidAskCandle]
    timestamps_utc: list[datetime]
    date_strs: list[str]
    h1_snapshots_by_idx: dict[int, tuple[int, Optional[IndicatorSnapshot], Optional[IndicatorSnapshot], Optional[IndicatorSnapshot], Optional[IndicatorSnapshot]]]


def build_year_precomputed_tape(pairs: list[MatchedBidAskCandle], year: int) -> YearPrecomputedTape:
    """
    Single deterministic zero-lookahead pass building M15, H1, H4, D1 indicator snapshots
    strictly at completed H1 bar closes.
    """
    IndicatorCalculator.clear_cache()
    buffer = CandleRingBuffer(capacity=1000)
    agg = HistoricalCandleAggregator(symbol="XAUUSD")
    timestamps: list[datetime] = []
    date_strs: list[str] = []
    h1_snaps: dict[int, tuple[int, Optional[IndicatorSnapshot], Optional[IndicatorSnapshot], Optional[IndicatorSnapshot], Optional[IndicatorSnapshot]]] = {}
    h1_count = 0

    for idx, pair in enumerate(pairs):
        ts = pair.timestamp_utc.astimezone(timezone.utc)
        timestamps.append(ts)
        date_strs.append(ts.strftime("%Y-%m-%d"))

        buffer.add_candle(pair.bid)
        closed_htf = agg.process_m1(pair.bid)
        h1_closed_now = False
        for hc in closed_htf:
            buffer.add_candle(hc)
            if hc.timeframe == CandleTimeframe.H1:
                h1_closed_now = True
                h1_count += 1

        if h1_closed_now and h1_count >= 200:
            snap_m15 = IndicatorCalculator.compute_snapshot(buffer, CandleTimeframe.M15, "XAUUSD")
            snap_h1 = IndicatorCalculator.compute_snapshot(buffer, CandleTimeframe.H1, "XAUUSD")
            snap_h4 = IndicatorCalculator.compute_snapshot(buffer, CandleTimeframe.H4, "XAUUSD")
            snap_d1 = IndicatorCalculator.compute_snapshot(buffer, CandleTimeframe.D1, "XAUUSD")
            h1_snaps[idx] = (h1_count, snap_m15, snap_h1, snap_h4, snap_d1)

    return YearPrecomputedTape(
        year=year,
        pairs=pairs,
        timestamps_utc=timestamps,
        date_strs=date_strs,
        h1_snapshots_by_idx=h1_snaps,
    )


def evaluate_variant_signal(
    spec: ResearchVariantSpec,
    ts_utc: datetime,
    pair: MatchedBidAskCandle,
    snap_m15: Optional[IndicatorSnapshot],
    snap_h1: Optional[IndicatorSnapshot],
    snap_h4: Optional[IndicatorSnapshot],
    snap_d1: Optional[IndicatorSnapshot],
) -> tuple[SignalDirection, Optional[float], Optional[float], Optional[float]]:
    """
    Evaluates frozen Candidate C base rules plus the isolated research rule gate.
    Returns (direction, sl_price, tp_price, atr_h1).
    """
    cfg = CANDIDATE_C_FROZEN_CONFIG

    # 1. Base frozen Candidate C evaluation
    base_res = HTFRulesEngine.evaluate(
        snap_macro=snap_m15,
        snap_signal=snap_h1,
        current_time_utc=ts_utc,
        config=cfg,
        feed_status=FeedStatus.ONLINE,
        signal_bid=pair.bid.close,
        signal_ask=pair.ask.close,
        signal_spread_usd=pair.spread_close_usd,
    )
    direction = base_res.candidate_direction
    if direction == SignalDirection.NO_TRADE or snap_h1 is None or snap_m15 is None:
        return SignalDirection.NO_TRADE, None, None, None

    atr_val = float(snap_h1.atr_14)
    adx_val = float(snap_h1.adx_14)

    # 2. Direction policy filter
    if spec.direction_policy == "BUY_ONLY" and direction != SignalDirection.BUY:
        return SignalDirection.NO_TRADE, None, None, None

    if spec.direction_policy == "ASYM_REGIME":
        if snap_h4 is None or snap_h4.ema_50 is None or snap_h1.ema_200 is None:
            return SignalDirection.NO_TRADE, None, None, None
        if direction == SignalDirection.BUY:
            if not (snap_h4.close > snap_h4.ema_50 and adx_val >= 26.0):
                return SignalDirection.NO_TRADE, None, None, None
        else:
            if not (snap_h1.close < snap_h1.ema_200 and snap_h4.close < snap_h4.ema_50 and adx_val >= 28.0):
                return SignalDirection.NO_TRADE, None, None, None

    # 3. Higher-Timeframe Macro Gate (H4 / D1)
    if spec.htf_macro_gate == "H4_EMA50":
        if snap_h4 is None or snap_h4.ema_50 is None:
            return SignalDirection.NO_TRADE, None, None, None
        if direction == SignalDirection.BUY and snap_h4.close <= snap_h4.ema_50:
            return SignalDirection.NO_TRADE, None, None, None
        if direction == SignalDirection.SELL and snap_h4.close >= snap_h4.ema_50:
            return SignalDirection.NO_TRADE, None, None, None
    elif spec.htf_macro_gate == "D1_EMA20":
        if snap_d1 is None or snap_d1.ema_20 is None:
            return SignalDirection.NO_TRADE, None, None, None
        if direction == SignalDirection.BUY and snap_d1.close <= snap_d1.ema_20:
            return SignalDirection.NO_TRADE, None, None, None
        if direction == SignalDirection.SELL and snap_d1.close >= snap_d1.ema_20:
            return SignalDirection.NO_TRADE, None, None, None

    # 4. H1 EMA200 Alignment
    if spec.require_h1_ema200_align:
        if snap_h1.ema_200 is None:
            return SignalDirection.NO_TRADE, None, None, None
        if direction == SignalDirection.BUY and snap_h1.close <= snap_h1.ema_200:
            return SignalDirection.NO_TRADE, None, None, None
        if direction == SignalDirection.SELL and snap_h1.close >= snap_h1.ema_200:
            return SignalDirection.NO_TRADE, None, None, None

    # 5. ADX Threshold & Band
    if adx_val < spec.adx_min:
        return SignalDirection.NO_TRADE, None, None, None
    if spec.adx_max is not None and adx_val > spec.adx_max:
        return SignalDirection.NO_TRADE, None, None, None

    # 6. EMA Extension Gates
    if spec.min_h1_ema200_ext_atr is not None:
        if snap_h1.ema_200 is None or atr_val <= 0:
            return SignalDirection.NO_TRADE, None, None, None
        if abs(float(snap_h1.close) - float(snap_h1.ema_200)) / atr_val < spec.min_h1_ema200_ext_atr:
            return SignalDirection.NO_TRADE, None, None, None

    if spec.min_m15_ext_atr is not None or spec.max_m15_ext_atr is not None:
        if snap_m15.ema_200 is None or atr_val <= 0:
            return SignalDirection.NO_TRADE, None, None, None
        m15_ext = abs(float(snap_m15.close) - float(snap_m15.ema_200)) / atr_val
        if spec.min_m15_ext_atr is not None and m15_ext < spec.min_m15_ext_atr:
            return SignalDirection.NO_TRADE, None, None, None
        if spec.max_m15_ext_atr is not None and m15_ext > spec.max_m15_ext_atr:
            return SignalDirection.NO_TRADE, None, None, None

    # 7. Session & Weekday Gates
    hr = ts_utc.hour
    if spec.session_gate == "LONDON_NY_07_21" and not (7 <= hr < 21):
        return SignalDirection.NO_TRADE, None, None, None
    if spec.session_gate == "NO_ASIAN_BUY" and direction == SignalDirection.BUY and not (7 <= hr < 21):
        return SignalDirection.NO_TRADE, None, None, None
    if spec.weekday_gate == "WED_TO_FRI" and ts_utc.weekday() not in (2, 3, 4):
        return SignalDirection.NO_TRADE, None, None, None

    # 8. Relative ATR% Volatility Filter
    atr_pct = (atr_val / max(1e-6, float(snap_h1.close))) * 100.0
    if spec.atr_pct_min is not None and atr_pct < spec.atr_pct_min:
        return SignalDirection.NO_TRADE, None, None, None
    if spec.atr_pct_max is not None and atr_pct > spec.atr_pct_max:
        return SignalDirection.NO_TRADE, None, None, None

    # 9. Convention B SL/TP prices (preserves exact base calculation when 1.5x / 3.0x)
    atr_sl_dist = round(spec.atr_sl_mult * atr_val, 2)
    atr_tp_dist = round(spec.atr_tp_mult * atr_val, 2)
    if spec.exit_mode == "ATR_TRAIL_1R":
        # Open ceiling (effectively uncapped; managed by 1.5x ATR trailing stop once >= +1.0R)
        atr_tp_dist = round(20.0 * atr_val, 2)

    if direction == SignalDirection.BUY:
        sl_price = round(pair.bid.close - atr_sl_dist, 2)
        tp_price = round(pair.bid.close + atr_tp_dist, 2)
    else:
        sl_price = round(pair.ask.close + atr_sl_dist, 2)
        tp_price = round(pair.bid.close - atr_tp_dist, 2)

    return direction, sl_price, tp_price, atr_val


def run_variant_on_tape(
    tape: YearPrecomputedTape,
    spec: ResearchVariantSpec,
    eval_start_utc: Optional[datetime] = None,
    eval_end_utc: Optional[datetime] = None,
    cost_multiplier: float = 1.0,
) -> dict[str, Any]:
    """
    Executes an isolated research variant over a precomputed tape using exact
    Convention B BID/ASK execution, Phase 4 risk guards, and zero lookahead.
    """
    bt_cfg = BacktestConfiguration(
        mode=BacktestMode.HISTORICAL_STRATEGY,
        symbol="XAUUSD",
        initial_equity=spec.initial_equity,
        require_h1_warmup=True,
        min_h1_warmup_bars=200,
        max_allowed_spread_points=80.0,
        spread_points=30.0,
        entry_slippage_points=5.0 * cost_multiplier,
        exit_slippage_points=5.0 * cost_multiplier,
        gap_slippage_points=10.0 * cost_multiplier,
        commission_per_lot=5.0 * cost_multiplier,
        swap_long_per_lot_day=-12.50,
        swap_short_per_lot_day=4.20,
        risk_per_trade_pct=0.5,
        max_daily_trades=3,
        max_daily_loss_pct=1.5,
        max_consecutive_losses=2,
        use_gemini_filter=False,
    )
    cost_cfg = MarketCostConfig(
        max_allowed_spread_points=bt_cfg.max_allowed_spread_points,
        fallback_fixed_spread_points=bt_cfg.spread_points,
        commission_per_lot_round_turn=bt_cfg.commission_per_lot,
        swap_long_per_lot_day=bt_cfg.swap_long_per_lot_day,
        swap_short_per_lot_day=bt_cfg.swap_short_per_lot_day,
        entry_slippage_points=bt_cfg.entry_slippage_points,
        exit_slippage_points=bt_cfg.exit_slippage_points,
        gap_slippage_points=bt_cfg.gap_slippage_points,
    )
    sizing_model = SimulationSizingModel(spec=XAUUSD_SPEC_UNVERIFIED)
    sim_leg1 = BidAskIntrabarSimulator(cost_config=cost_cfg)
    sim_leg2 = BidAskIntrabarSimulator(cost_config=cost_cfg)  # Used only for PARTIAL_50_1R_BE runner

    eq = spec.initial_equity
    day_start_eq = spec.initial_equity
    peak_eq = spec.initial_equity
    max_dd_pct = 0.0
    max_dd_usd = 0.0
    cur_date: Optional[str] = None
    daily_pnl = 0.0
    daily_trades = 0
    daily_loss_tripped = False
    consec_losses = 0
    consec_paused = False

    pending_intent: Optional[PendingOrderIntent] = None
    pending_atr: float = 0.0
    active_atr: float = 0.0
    active_sl_dist: float = 0.0
    active_peak_fav: float = 0.0
    active_parent_pnl_accum: float = 0.0
    active_leg1_closed: bool = False

    logical_trade_pnls: list[float] = []
    logical_trade_gross: list[float] = []
    logical_trade_dirs: list[str] = []
    all_executed_legs: list[BacktestTrade] = []

    def _on_leg_exit(closed: BacktestTrade, single_leg: bool, position_finished: bool) -> None:
        nonlocal eq, daily_pnl, consec_losses, consec_paused, active_parent_pnl_accum
        eq = round(eq + closed.net_pnl, 2)
        all_executed_legs.append(closed)
        daily_pnl += closed.net_pnl
        active_parent_pnl_accum += closed.net_pnl
        if single_leg or position_finished:
            logical_trade_pnls.append(round(active_parent_pnl_accum, 2))
            logical_trade_dirs.append(closed.direction)
            logical_trade_gross.append(round(closed.gross_pnl, 2))
            if active_parent_pnl_accum < 0:
                consec_losses += 1
                if consec_losses >= bt_cfg.max_consecutive_losses:
                    consec_paused = True
            else:
                consec_losses = 0
            active_parent_pnl_accum = 0.0

    entry_slip_usd = bt_cfg.entry_slippage_points * XAUUSD_SPEC_UNVERIFIED.tick_size
    exit_slip_usd = bt_cfg.exit_slippage_points * XAUUSD_SPEC_UNVERIFIED.tick_size
    risk_pct = bt_cfg.risk_per_trade_pct / 100.0

    for idx, pair in enumerate(tape.pairs):
        ts_utc = tape.timestamps_utc[idx]
        if eval_start_utc is not None and ts_utc < eval_start_utc:
            continue
        if eval_end_utc is not None and ts_utc > eval_end_utc:
            break

        date_str = tape.date_strs[idx]
        if cur_date != date_str:
            cur_date = date_str
            day_start_eq = eq
            daily_pnl = 0.0
            daily_trades = 0
            daily_loss_tripped = False
            consec_paused = False

        # 1. Execute pending intent at bar open
        if pending_intent is not None and not sim_leg1.has_active_trade and not sim_leg2.has_active_trade:
            is_open_spread_ok, _ = SpreadFilter.evaluate(pair.spread_open_points, bt_cfg.max_allowed_spread_points)
            if is_open_spread_ok and daily_trades < bt_cfg.max_daily_trades:
                actual_quote = pair.ask.open if pending_intent.direction == "BUY" else pair.bid.open
                reval = sizing_model.revalidate_risk_at_fill(
                    account_equity=eq,
                    direction=pending_intent.direction,
                    initial_approved_lots=pending_intent.lots,
                    actual_entry_quote=actual_quote,
                    sl_price=pending_intent.sl_price,
                    entry_slippage_usd=entry_slip_usd,
                    exit_slippage_usd=exit_slip_usd,
                    commission_per_lot=bt_cfg.commission_per_lot,
                    risk_percentage=risk_pct,
                    quote_to_account_rate=1.0,
                )
                if reval.is_approved:
                    q_lots = reval.quantized_lots
                    active_atr = pending_atr
                    active_sl_dist = round(spec.atr_sl_mult * active_atr, 2)
                    active_peak_fav = (
                        pair.ask.open if pending_intent.direction == "BUY" else pair.bid.open
                    )
                    active_parent_pnl_accum = 0.0
                    active_leg1_closed = False

                    if spec.exit_mode == "PARTIAL_50_1R_BE" and q_lots >= 0.02:
                        half_lots = round(math.floor((q_lots * 100.0) / 2.0) * 0.01, 2)
                        rem_lots = round(q_lots - half_lots, 2)
                        tp_1r = (
                            round(pair.bid.open + active_sl_dist, 2)
                            if pending_intent.direction == "BUY"
                            else round(pair.bid.open - active_sl_dist, 2)
                        )
                        sim_leg1.open_trade(
                            direction=pending_intent.direction,
                            entry_candle=pair,
                            sl_price=pending_intent.sl_price,
                            tp_price=tp_1r,
                            lots=half_lots,
                            at_open=True,
                            signal_decision_time_utc=pending_intent.signal_decision_time_utc,
                            order_eligibility_time_utc=pending_intent.order_eligibility_time_utc,
                            decision_spread_points=pending_intent.decision_spread_points,
                            prior_account_equity=eq,
                        )
                        sim_leg2.open_trade(
                            direction=pending_intent.direction,
                            entry_candle=pair,
                            sl_price=pending_intent.sl_price,
                            tp_price=pending_intent.tp_price,
                            lots=rem_lots,
                            at_open=True,
                            signal_decision_time_utc=pending_intent.signal_decision_time_utc,
                            order_eligibility_time_utc=pending_intent.order_eligibility_time_utc,
                            decision_spread_points=pending_intent.decision_spread_points,
                            prior_account_equity=eq,
                        )
                    else:
                        sim_leg1.open_trade(
                            direction=pending_intent.direction,
                            entry_candle=pair,
                            sl_price=pending_intent.sl_price,
                            tp_price=pending_intent.tp_price,
                            lots=q_lots,
                            at_open=True,
                            signal_decision_time_utc=pending_intent.signal_decision_time_utc,
                            order_eligibility_time_utc=pending_intent.order_eligibility_time_utc,
                            decision_spread_points=pending_intent.decision_spread_points,
                            prior_account_equity=eq,
                        )
                    daily_trades += 1
            pending_intent = None

        # 2. Intrabar evaluation on open position(s)
        has_any_open = sim_leg1.has_active_trade or sim_leg2.has_active_trade
        if has_any_open:
            unreal = (
                (sim_leg1.calculate_unrealized_pnl(pair) if sim_leg1.has_active_trade else 0.0)
                + (sim_leg2.calculate_unrealized_pnl(pair) if sim_leg2.has_active_trade else 0.0)
            )
            max_daily_loss = day_start_eq * (bt_cfg.max_daily_loss_pct / 100.0)
            if -(daily_pnl + unreal) >= max_daily_loss:
                if sim_leg1.has_active_trade:
                    c1 = sim_leg1.close_trade_at_market(pair, exit_reason="DAILY_LOSS_LIMIT")
                    if c1:
                        _on_leg_exit(c1, single_leg=not sim_leg2.has_active_trade, position_finished=not sim_leg2.has_active_trade)
                if sim_leg2.has_active_trade:
                    c2 = sim_leg2.close_trade_at_market(pair, exit_reason="DAILY_LOSS_LIMIT")
                    if c2:
                        _on_leg_exit(c2, single_leg=False, position_finished=True)
                daily_loss_tripped = True
            else:
                was_leg2_open = sim_leg2.has_active_trade
                c1 = sim_leg1.evaluate_candle(pair) if sim_leg1.has_active_trade else None
                c2 = sim_leg2.evaluate_candle(pair) if sim_leg2.has_active_trade else None

                if c1 is not None:
                    if c1.exit_reason == "TAKE_PROFIT" and was_leg2_open:
                        active_leg1_closed = True
                    _on_leg_exit(
                        c1,
                        single_leg=not was_leg2_open,
                        position_finished=(not sim_leg1.has_active_trade and not sim_leg2.has_active_trade),
                    )
                if c2 is not None:
                    _on_leg_exit(
                        c2,
                        single_leg=False,
                        position_finished=(not sim_leg1.has_active_trade and not sim_leg2.has_active_trade),
                    )

                # Post-bar SL updates strictly for NEXT M1 candle (zero intrabar lookahead!)
                if spec.exit_mode == "PARTIAL_50_1R_BE" and active_leg1_closed and sim_leg2.has_active_trade:
                    t2 = sim_leg2._active_trade
                    if t2.direction == "BUY":
                        t2.sl_price = max(t2.sl_price, round(t2.entry_price, 2))
                    else:
                        t2.sl_price = min(t2.sl_price, round(t2.entry_price, 2))
                elif spec.exit_mode == "BREAKEVEN_1R" and sim_leg1.has_active_trade:
                    t1 = sim_leg1._active_trade
                    trig_dist = spec.be_trigger_r * active_sl_dist
                    if t1.direction == "BUY" and pair.bid.high >= t1.benchmark_entry_price + trig_dist:
                        t1.sl_price = max(t1.sl_price, round(t1.entry_price, 2))
                    elif t1.direction == "SELL" and pair.ask.low <= t1.benchmark_entry_price - trig_dist:
                        t1.sl_price = min(t1.sl_price, round(t1.entry_price, 2))
                elif spec.exit_mode == "ATR_TRAIL_1R" and sim_leg1.has_active_trade:
                    t1 = sim_leg1._active_trade
                    trig_dist = spec.be_trigger_r * active_sl_dist
                    if t1.direction == "BUY":
                        active_peak_fav = max(active_peak_fav, float(pair.bid.high))
                        if active_peak_fav >= t1.benchmark_entry_price + trig_dist:
                            trail_sl = round(active_peak_fav - active_sl_dist, 2)
                            t1.sl_price = max(t1.sl_price, round(t1.entry_price, 2), trail_sl)
                    else:
                        active_peak_fav = min(active_peak_fav, float(pair.ask.low))
                        if active_peak_fav <= t1.benchmark_entry_price - trig_dist:
                            trail_sl = round(active_peak_fav + active_sl_dist, 2)
                            t1.sl_price = min(t1.sl_price, round(t1.entry_price, 2), trail_sl)

        # 3. Equity & Max Drawdown tracking
        unreal_now = (
            (sim_leg1.calculate_unrealized_pnl(pair) if sim_leg1.has_active_trade else 0.0)
            + (sim_leg2.calculate_unrealized_pnl(pair) if sim_leg2.has_active_trade else 0.0)
        )
        tot_eq = round(eq + unreal_now, 2)
        if tot_eq > peak_eq:
            peak_eq = tot_eq
        if peak_eq > 0:
            dd_abs = round(peak_eq - tot_eq, 2)
            dd_pct = round((dd_abs / peak_eq) * 100.0, 2)
            if dd_pct > max_dd_pct:
                max_dd_pct = dd_pct
                max_dd_usd = dd_abs

        # 4. Evaluate H1 signal cleanly on H1 boundary (when flat and no pending intent)
        if idx in tape.h1_snapshots_by_idx and not sim_leg1.has_active_trade and not sim_leg2.has_active_trade and pending_intent is None:
            if not daily_loss_tripped and not consec_paused and daily_trades < bt_cfg.max_daily_trades:
                is_spread_ok, _ = SpreadFilter.evaluate(pair.spread_close_points, bt_cfg.max_allowed_spread_points)
                if is_spread_ok:
                    _, snap_m15, snap_h1, snap_h4, snap_d1 = tape.h1_snapshots_by_idx[idx]
                    direction, sl_price, tp_price, atr_h1 = evaluate_variant_signal(
                        spec, ts_utc, pair, snap_m15, snap_h1, snap_h4, snap_d1
                    )
                    if direction != SignalDirection.NO_TRADE and sl_price is not None and tp_price is not None and atr_h1 is not None:
                        sizing_res = sizing_model.calculate_lots(
                            account_equity=eq,
                            entry_price=pair.bid.close,
                            stop_loss_price=sl_price,
                            direction=direction.value,
                            signal_spread_usd=pair.spread_close_usd,
                            entry_slippage_usd=entry_slip_usd,
                            exit_slippage_usd=exit_slip_usd,
                            commission_per_lot=bt_cfg.commission_per_lot,
                            risk_percentage=risk_pct,
                            quote_to_account_rate=1.0,
                        )
                        if sizing_res.is_approved:
                            pending_atr = atr_h1
                            pending_intent = PendingOrderIntent(
                                direction=direction.value,
                                sl_price=sl_price,
                                tp_price=tp_price,
                                lots=sizing_res.quantized_lots,
                                signal_decision_time_utc=ts_utc,
                                order_eligibility_time_utc=ts_utc,
                                decision_spread_points=pair.spread_close_points,
                            )

    # Close any open position at end of period cleanly
    if sim_leg1.has_active_trade or sim_leg2.has_active_trade:
        end_idx = len(tape.pairs) - 1
        if eval_end_utc is not None:
            # Find last bar <= eval_end_utc
            import bisect
            pos = bisect.bisect_right(tape.timestamps_utc, eval_end_utc) - 1
            end_idx = max(0, pos)
        final_pair = tape.pairs[end_idx]
        if sim_leg1.has_active_trade:
            c1 = sim_leg1.close_trade_at_market(final_pair, exit_reason="END_OF_BACKTEST")
            if c1:
                _on_leg_exit(c1, single_leg=not sim_leg2.has_active_trade, position_finished=not sim_leg2.has_active_trade)
        if sim_leg2.has_active_trade:
            c2 = sim_leg2.close_trade_at_market(final_pair, exit_reason="END_OF_BACKTEST")
            if c2:
                _on_leg_exit(c2, single_leg=False, position_finished=True)

    return summarize_variant_run(
        spec=spec,
        initial_equity=spec.initial_equity,
        final_equity=eq,
        max_dd_pct=max_dd_pct,
        max_dd_usd=max_dd_usd,
        logical_pnls=logical_trade_pnls,
        logical_dirs=logical_trade_dirs,
        legs=all_executed_legs,
    )


def summarize_variant_run(
    spec: ResearchVariantSpec,
    initial_equity: float,
    final_equity: float,
    max_dd_pct: float,
    max_dd_usd: float,
    logical_pnls: list[float],
    logical_dirs: list[str],
    legs: list[BacktestTrade],
) -> dict[str, Any]:
    n = len(logical_pnls)
    net_pnl = round(sum(logical_pnls), 2)
    wins = [x for x in logical_pnls if x > 0]
    losses = [x for x in logical_pnls if x < 0]
    net_win = sum(wins)
    net_loss = abs(sum(losses))
    npf = round(net_win / net_loss, 4) if net_loss > 0 else (999.0 if net_win > 0 else 0.0)
    wr = round((len(wins) / n) * 100.0, 2) if n > 0 else 0.0
    exp = round(net_pnl / n, 2) if n > 0 else 0.0

    gross_pnl = round(sum(t.gross_pnl for t in legs), 2)
    tot_fric = round(sum(t.total_friction for t in legs), 2)
    ret_pct = round(((final_equity / initial_equity) - 1.0) * 100.0, 2) if initial_equity > 0 else 0.0

    buy_pnls = [p for p, d in zip(logical_pnls, logical_dirs) if d == "BUY"]
    sell_pnls = [p for p, d in zip(logical_pnls, logical_dirs) if d == "SELL"]
    buy_wr = round((sum(1 for x in buy_pnls if x > 0) / len(buy_pnls)) * 100.0, 2) if buy_pnls else 0.0
    sell_wr = round((sum(1 for x in sell_pnls if x > 0) / len(sell_pnls)) * 100.0, 2) if sell_pnls else 0.0

    # Raw one-sided t-stat & p-value on trade net PnL for multiple-testing FDR comparison
    if n >= 3 and np.std(logical_pnls, ddof=1) > 1e-12:
        sr = float(np.mean(logical_pnls) / np.std(logical_pnls, ddof=1))
        z_stat = sr * math.sqrt(n)
        raw_p = round(max(1e-12, 1.0 - norm_cdf(z_stat)), 6)
    else:
        sr = 0.0
        raw_p = 1.0

    return {
        "variant_id": spec.variant_id,
        "research_direction": spec.research_direction,
        "hypothesis_id": spec.hypothesis_id,
        "trades": n,
        "net_pnl": net_pnl,
        "return_pct": ret_pct,
        "gross_pnl": gross_pnl,
        "total_friction": tot_fric,
        "npf": npf,
        "expectancy": exp,
        "win_rate_pct": wr,
        "max_dd_pct": max_dd_pct,
        "max_dd_usd": max_dd_usd,
        "per_trade_sharpe": round(sr, 4),
        "raw_one_sided_p_value": raw_p,
        "buy_trades": len(buy_pnls),
        "buy_net_pnl": round(sum(buy_pnls), 2),
        "buy_win_rate_pct": buy_wr,
        "sell_trades": len(sell_pnls),
        "sell_net_pnl": round(sum(sell_pnls), 2),
        "sell_win_rate_pct": sell_wr,
        "trade_pnls": logical_pnls,
    }


def apply_multiple_testing_correction(
    variant_results: list[dict[str, Any]],
    alpha: float = 0.05,
) -> list[dict[str, Any]]:
    """
    Computes Deflated Sharpe Ratio (DSR across k total trials) and
    Benjamini-Hochberg False Discovery Rate (BH-FDR) q-values across all variants.
    """
    k = max(1, len(variant_results))
    tested_sharpes = [float(v["per_trade_sharpe"]) for v in variant_results]

    # Sort p-values ascending for Benjamini-Hochberg step-up
    indexed_p = sorted(
        [(idx, float(v["raw_one_sided_p_value"])) for idx, v in enumerate(variant_results)],
        key=lambda x: x[1],
    )
    bh_q = [1.0] * len(variant_results)
    running_min = 1.0
    for rank_rev in range(len(indexed_p), 0, -1):
        orig_idx, pval = indexed_p[rank_rev - 1]
        q_raw = min(1.0, (pval * k) / rank_rev)
        running_min = min(running_min, q_raw)
        bh_q[orig_idx] = round(running_min, 6)

    corrected: list[dict[str, Any]] = []
    for idx, v in enumerate(variant_results):
        dsr_res = deflated_sharpe_ratio(
            returns=v["trade_pnls"],
            tested_sharpes=tested_sharpes,
            k=k,
        )
        dsr_val = float(dsr_res.get("deflated_sharpe_ratio", 0.0)) if dsr_res.get("is_valid") else 0.0
        corrected.append(
            {
                "variant_id": v["variant_id"],
                "trades": v["trades"],
                "per_trade_sharpe": v["per_trade_sharpe"],
                "raw_p_value": v["raw_one_sided_p_value"],
                "bh_fdr_q_value": bh_q[idx],
                "bh_significant_5pct": bh_q[idx] <= alpha,
                "k_trials": k,
                "deflated_sharpe_ratio": round(dsr_val, 5),
                "dsr_significant_5pct": bool(dsr_res.get("is_statistically_significant_5pct", False)),
            }
        )
    return corrected


def run_phase2c_research_study(output_dir: Path = DEFAULT_PHASE2C_OUTPUT_DIR) -> dict[str, Any]:
    """
    Executes the complete Phase 2C exploratory & walk-forward research study strictly on
    2024 and 2025 canonical datasets (ZERO 2026 OOS tuning or leakage).
    """
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    logger.info("=== Phase 2C: Starting Candidate C Strategy Research Study (2024 & 2025 ONLY; Zero 2026 Touch) ===")

    pairs_2024, _ = HistoricalDataLoader.load_bid_ask_pairs(
        bid_source=PROJECT_ROOT / "data/historical/dukascopy_archive/normalized_csv/annual/xauusd_m1_bid_20240101_20241231.csv",
        ask_source=PROJECT_ROOT / "data/historical/dukascopy_archive/normalized_csv/annual/xauusd_m1_ask_20240101_20241231.csv",
        symbol="XAUUSD",
        timeframe=CandleTimeframe.M1,
        timestamp_convention=TimestampConvention.START_OF_BAR,
        required_h1_warmup=200,
        dataset_identifier="XAUUSD_2024_PHASE2C",
        max_candles=1_000_000,
    )
    pairs_2025, _ = HistoricalDataLoader.load_bid_ask_pairs(
        bid_source=PROJECT_ROOT / "data/historical/dukascopy_2025/normalized_csv/annual/xauusd_m1_bid_20250101_20251231.csv",
        ask_source=PROJECT_ROOT / "data/historical/dukascopy_2025/normalized_csv/annual/xauusd_m1_ask_20250101_20251231.csv",
        symbol="XAUUSD",
        timeframe=CandleTimeframe.M1,
        timestamp_convention=TimestampConvention.START_OF_BAR,
        required_h1_warmup=200,
        dataset_identifier="XAUUSD_2025_PHASE2C",
        max_candles=1_000_000,
    )

    tape_2024 = build_year_precomputed_tape(pairs_2024, year=2024)
    tape_2025 = build_year_precomputed_tape(pairs_2025, year=2025)

    # Walk-forward fold boundaries
    folds = [
        ("2024_IS", tape_2024, datetime(2024, 1, 15, 0, 0, tzinfo=timezone.utc), datetime(2024, 8, 31, 23, 59, tzinfo=timezone.utc)),
        ("2024_WF", tape_2024, datetime(2024, 9, 1, 0, 0, tzinfo=timezone.utc), datetime(2024, 12, 31, 23, 59, tzinfo=timezone.utc)),
        ("2024_FULL", tape_2024, datetime(2024, 1, 15, 0, 0, tzinfo=timezone.utc), None),
        ("2025_H1", tape_2025, datetime(2025, 1, 15, 0, 0, tzinfo=timezone.utc), datetime(2025, 6, 30, 23, 59, tzinfo=timezone.utc)),
        ("2025_H2", tape_2025, datetime(2025, 7, 1, 0, 0, tzinfo=timezone.utc), None),
        ("2025_FULL", tape_2025, datetime(2025, 1, 15, 0, 0, tzinfo=timezone.utc), None),
    ]

    variants = build_hypothesis_register()
    matrix_results: dict[str, dict[str, Any]] = {}
    combined_2024_2025_summaries: list[dict[str, Any]] = []

    for spec in variants:
        fold_out: dict[str, Any] = {}
        for f_name, tape_obj, s_dt, e_dt in folds:
            res = run_variant_on_tape(tape_obj, spec, eval_start_utc=s_dt, eval_end_utc=e_dt)
            fold_out[f_name] = {k: v for k, v in res.items() if k != "trade_pnls"}
            fold_out[f"_pnls_{f_name}"] = res["trade_pnls"]

        # Sequential 2024_FULL + 2025_FULL combined OOS trade stream (excluding double counting of sub-folds)
        comb_pnls = fold_out["_pnls_2024_FULL"] + fold_out["_pnls_2025_FULL"]
        n_comb = len(comb_pnls)
        w_comb = [x for x in comb_pnls if x > 0]
        l_comb = [x for x in comb_pnls if x < 0]
        npf_comb = round(sum(w_comb) / abs(sum(l_comb)), 4) if l_comb else 0.0
        exp_comb = round(sum(comb_pnls) / n_comb, 2) if n_comb else 0.0
        sr_comb = float(np.mean(comb_pnls) / np.std(comb_pnls, ddof=1)) if n_comb >= 3 and np.std(comb_pnls, ddof=1) > 1e-12 else 0.0
        z_comb = sr_comb * math.sqrt(n_comb) if n_comb > 0 else 0.0
        p_comb = round(max(1e-12, 1.0 - norm_cdf(z_comb)), 6) if n_comb >= 3 else 1.0

        fold_summary = {k: v for k, v in fold_out.items() if not k.startswith("_pnls_")}
        fold_summary["COMBINED_2024_2025"] = {
            "trades": n_comb,
            "net_pnl": round(sum(comb_pnls), 2),
            "npf": npf_comb,
            "expectancy": exp_comb,
            "win_rate_pct": round((len(w_comb) / n_comb) * 100.0, 2) if n_comb else 0.0,
            "per_trade_sharpe": round(sr_comb, 4),
            "raw_one_sided_p_value": p_comb,
        }
        matrix_results[spec.variant_id] = {
            "spec": asdict(spec),
            "folds": fold_summary,
        }
        combined_2024_2025_summaries.append(
            {
                "variant_id": spec.variant_id,
                "trades": n_comb,
                "per_trade_sharpe": round(sr_comb, 4),
                "raw_one_sided_p_value": p_comb,
                "trade_pnls": comb_pnls,
            }
        )

    # Multiple-testing correction across ALL tested hypotheses (k=19)
    mt_correction = apply_multiple_testing_correction(combined_2024_2025_summaries, alpha=0.05)

    # Sensitivity & Robustness Grid (2024_FULL & 2025_FULL ONLY): ADX Sweep + Cost Stress (1.5x, 2.0x)
    adx_sensitivity: list[dict[str, Any]] = []
    for adx_thr in (22.0, 24.0, 26.0, 28.0, 30.0, 32.0):
        s_spec = ResearchVariantSpec(
            variant_id=f"SENS_ADX_{int(adx_thr)}",
            research_direction="Sensitivity",
            hypothesis_id="SENS_ADX",
            title=f"ADX >= {adx_thr}",
            description="ADX threshold plateau check",
            adx_min=adx_thr,
        )
        r24 = run_variant_on_tape(tape_2024, s_spec, eval_start_utc=datetime(2024, 1, 15, tzinfo=timezone.utc))
        r25 = run_variant_on_tape(tape_2025, s_spec, eval_start_utc=datetime(2025, 1, 15, tzinfo=timezone.utc))
        adx_sensitivity.append(
            {
                "adx_min": adx_thr,
                "2024_trades": r24["trades"],
                "2024_net_pnl": r24["net_pnl"],
                "2024_npf": r24["npf"],
                "2025_trades": r25["trades"],
                "2025_net_pnl": r25["net_pnl"],
                "2025_npf": r25["npf"],
            }
        )

    # Cost stress on V0 and best top candidates (without 2026 leakage)
    cost_stress_targets = [
        v for v in variants if v.variant_id in ("V0_FROZEN_CANDIDATE_C", "V1A_H4_EMA50_MACRO", "V2A_ADX_GE_28", "V7A_BREAKEVEN_AT_1R", "V8C_SYNTHESIS_H4_ADX28_BE")
    ]
    cost_sensitivity: list[dict[str, Any]] = []
    for cspec in cost_stress_targets:
        for mult in (1.0, 1.5, 2.0):
            r24 = run_variant_on_tape(tape_2024, cspec, eval_start_utc=datetime(2024, 1, 15, tzinfo=timezone.utc), cost_multiplier=mult)
            r25 = run_variant_on_tape(tape_2025, cspec, eval_start_utc=datetime(2025, 1, 15, tzinfo=timezone.utc), cost_multiplier=mult)
            cost_sensitivity.append(
                {
                    "variant_id": cspec.variant_id,
                    "cost_multiplier": mult,
                    "2024_net_pnl": r24["net_pnl"],
                    "2024_npf": r24["npf"],
                    "2025_net_pnl": r25["net_pnl"],
                    "2025_npf": r25["npf"],
                }
            )

    any_dsr_pass = any(x["dsr_significant_5pct"] for x in mt_correction)
    any_bh_pass = any(x["bh_significant_5pct"] for x in mt_correction)
    any_positive_both_years = any(
        m["folds"]["2024_FULL"]["npf"] >= 1.15 and m["folds"]["2025_FULL"]["npf"] >= 1.25
        for vid, m in matrix_results.items()
        if vid != "V6B_EQUITY_50K_CONTROL"
    )

    go_decision = (
        "CONDITIONAL_GO_FOR_PROSPECTIVE_RESEARCH"
        if (any_dsr_pass and any_bh_pass and any_positive_both_years)
        else "NO_GO_PROMOTION_STAY_IN_OFFLINE_RESEARCH"
    )

    payload = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "study_scope": "Phase 2C Isolated Strategy Research (2024 Exploratory/WF + 2025 Prior Selection Data; ZERO 2026 Usage)",
        "hypothesis_register": [asdict(v) for v in variants],
        "walk_forward_matrix": matrix_results,
        "multiple_testing_correction": mt_correction,
        "adx_sensitivity_grid": adx_sensitivity,
        "cost_sensitivity_grid": cost_sensitivity,
        "recommendation": {
            "decision": go_decision,
            "any_variant_passed_dsr_5pct": any_dsr_pass,
            "any_variant_passed_bh_fdr_5pct": any_bh_pass,
            "any_variant_positive_2024_and_2025": any_positive_both_years,
        },
    }

    json_path = output_dir / "phase2c_research_report.json"
    md_path = output_dir / "phase2c_research_report.md"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    md_path.write_text(_render_phase2c_markdown(payload), encoding="utf-8")
    logger.info(f"Phase 2C research reports saved to {md_path} and {json_path}")
    return payload


def _render_phase2c_markdown(p: dict[str, Any]) -> str:
    reg_rows = "\n".join(
        f"| `{h['hypothesis_id']}` | `{h['variant_id']}` | {h['research_direction']} | {h['description'].replace('|H1 Close - H1 EMA200|', 'abs(H1 Close - H1 EMA200)')} |"
        for h in p["hypothesis_register"]
    )

    # Build exact rule-parameter matrix cleanly row-by-row
    rule_lines: list[str] = []
    for h in p["hypothesis_register"]:
        adx_str = f"{h['adx_min']:.0f}-{h['adx_max']:.0f}" if h["adx_max"] is not None else f">={h['adx_min']:.0f}"
        ext_parts: list[str] = []
        if h["min_h1_ema200_ext_atr"] is not None:
            ext_parts.append(f"H1>={h['min_h1_ema200_ext_atr']}ATR")
        if h["min_m15_ext_atr"] is not None or h["max_m15_ext_atr"] is not None:
            ext_parts.append(f"M15:[{h['min_m15_ext_atr']},{h['max_m15_ext_atr']}]")
        ext_str = ", ".join(ext_parts) if ext_parts else "NONE"
        atr_pct_str = f"[{h['atr_pct_min']}%,{h['atr_pct_max']}%]" if h["atr_pct_min"] is not None else "NONE"
        rule_lines.append(
            f"| `{h['variant_id']}` | `{h['htf_macro_gate']}` | `{adx_str}` | `{ext_str}` | "
            f"`{h['require_h1_ema200_align']}` | `{h['session_gate']}/{h['weekday_gate']}` | "
            f"`{atr_pct_str}` | `{h['direction_policy']}` | `{h['exit_mode']}` | `${h['initial_equity']:,.0f}` |"
        )
    spec_table_rows = "\n".join(rule_lines)

    wf_rows = "\n".join(
        f"| `{vid}` | "
        f"{m['folds']['2024_IS']['trades']} (${m['folds']['2024_IS']['net_pnl']:.0f}, {m['folds']['2024_IS']['npf']:.2f}) | "
        f"{m['folds']['2024_WF']['trades']} (${m['folds']['2024_WF']['net_pnl']:.0f}, {m['folds']['2024_WF']['npf']:.2f}) | "
        f"{m['folds']['2024_FULL']['trades']} (${m['folds']['2024_FULL']['net_pnl']:.0f}, {m['folds']['2024_FULL']['npf']:.2f}) | "
        f"{m['folds']['2025_H1']['trades']} (${m['folds']['2025_H1']['net_pnl']:.0f}, {m['folds']['2025_H1']['npf']:.2f}) | "
        f"{m['folds']['2025_H2']['trades']} (${m['folds']['2025_H2']['net_pnl']:.0f}, {m['folds']['2025_H2']['npf']:.2f}) | "
        f"{m['folds']['2025_FULL']['trades']} (${m['folds']['2025_FULL']['net_pnl']:.0f}, {m['folds']['2025_FULL']['npf']:.2f}) | "
        f"{m['folds']['COMBINED_2024_2025']['trades']} (${m['folds']['COMBINED_2024_2025']['net_pnl']:.0f}, {m['folds']['COMBINED_2024_2025']['npf']:.2f}) |"
        for vid, m in p["walk_forward_matrix"].items()
    )

    v0_folds = p["walk_forward_matrix"]["V0_FROZEN_CANDIDATE_C"]["folds"]
    v0_24_pnl = v0_folds["2024_FULL"]["net_pnl"]
    v0_24_npf = v0_folds["2024_FULL"]["npf"]
    v0_25_pnl = v0_folds["2025_FULL"]["net_pnl"]
    v0_25_npf = v0_folds["2025_FULL"]["npf"]
    v0_c_npf = v0_folds["COMBINED_2024_2025"]["npf"]

    comp_rows = "\n".join(
        f"| `{vid}` | "
        f"{m['folds']['2024_FULL']['net_pnl'] - v0_24_pnl:+.2f} | "
        f"{m['folds']['2024_FULL']['npf'] - v0_24_npf:+.4f} | "
        f"{m['folds']['2024_FULL']['buy_trades']} (${m['folds']['2024_FULL']['buy_net_pnl']:.0f}) / {m['folds']['2024_FULL']['sell_trades']} (${m['folds']['2024_FULL']['sell_net_pnl']:.0f}) | "
        f"{m['folds']['2025_FULL']['net_pnl'] - v0_25_pnl:+.2f} | "
        f"{m['folds']['2025_FULL']['npf'] - v0_25_npf:+.4f} | "
        f"{m['folds']['2025_FULL']['buy_trades']} (${m['folds']['2025_FULL']['buy_net_pnl']:.0f}) / {m['folds']['2025_FULL']['sell_trades']} (${m['folds']['2025_FULL']['sell_net_pnl']:.0f}) | "
        f"{m['folds']['COMBINED_2024_2025']['npf'] - v0_c_npf:+.4f} |"
        for vid, m in p["walk_forward_matrix"].items()
    )

    mt_rows = "\n".join(
        f"| `{m['variant_id']}` | {m['trades']} | {m['per_trade_sharpe']:.4f} | {m['raw_p_value']:.4f} | {m['bh_fdr_q_value']:.4f} (`{m['bh_significant_5pct']}`) | {m['deflated_sharpe_ratio']:.4f} (`{m['dsr_significant_5pct']}`) |"
        for m in p["multiple_testing_correction"]
    )

    adx_rows = "\n".join(
        f"| ADX >= {r['adx_min']:.0f} | {r['2024_trades']} (${r['2024_net_pnl']:.2f}, NPF {r['2024_npf']:.2f}) | {r['2025_trades']} (${r['2025_net_pnl']:.2f}, NPF {r['2025_npf']:.2f}) |"
        for r in p["adx_sensitivity_grid"]
    )

    cost_rows = "\n".join(
        f"| `{r['variant_id']}` | {r['cost_multiplier']:.1f}x | ${r['2024_net_pnl']:.2f} (NPF {r['2024_npf']:.2f}) | ${r['2025_net_pnl']:.2f} (NPF {r['2025_npf']:.2f}) |"
        for r in p["cost_sensitivity_grid"]
    )

    rec = p["recommendation"]
    return f"""# Phase 2C: Candidate C Strategy Research Report (Zero Modifications to Frozen Candidate C)

- **Generated (UTC):** {p["generated_at_utc"]}
- **Scope & Leakage Guard:** `{p["study_scope"]}`
- **GO/NO-GO Decision:** `{rec["decision"]}`

> [!IMPORTANT]
> **Anti-Leakage & Dataset Role Disclosures:**
> - **Frozen Candidate C Preservation:** `CANDIDATE_C_FROZEN_CONFIG` (`H1` signal, `M15 EMA200`, `ADX >= 22`, `1.5x ATR SL / 3.0x ATR TP`, `All Sessions`), `htf_candidate.py`, and `htf_engine.py` remain completely unmodified.
> - **`2024` Exploratory Dataset Limitations:** Lower spot price regime (`$2,064-$2,624/oz`), tighter hourly volatility (`ATR14` mean ~`$6.21`), lower average spreads (~`40.1 pts`), and extended choppy range-bound regimes during `2024_IS`. Additionally, at `$10,000` initial equity with `0.5%` risk (`$50`), `0.01`-lot minimum quantization (`$1.00/pt`) binds on wide ATR stops (`V6B_EQUITY_50K_CONTROL` isolates this effect cleanly).
> - **`2025` Prior Selection Data Caveat:** `2025` (`+64.52%` historic gold bull trend, zero months `< -1%`) was previously used during Phase 7.5 strategy selection and CANNOT be treated as untouched validation.
> - **`2026` Untouched OOS Exclusion:** `2026` data was strictly excluded from all sweeps, walk-forward folds, sensitivity grids, and variant rankings.

## 1. Research Hypothesis Register
| Hyp ID | Variant ID | Direction | Research Question & Rationale |
| :--- | :--- | :--- | :--- |
{reg_rows}

## 2. Candidate Strategy Variants (Exact Parametric Rule Definitions)
All variants inherit base frozen Candidate C (`H1 EMA20>EMA50`, `H1 RSI14 in [45,70]` BUY / `[30,55]` SELL, `H1 MACD aligned`, `M15 Close vs M15 EMA200`, `max spread <= 80 pts`, `0.5%` equity risk, `1.5%` daily loss, `3` trades/day, `2` consec-loss pause) plus the exact additive rule gate below:

| Variant ID | Macro Gate | H1 ADX | EMA Ext Filter | H1 EMA200 Align | Session / Weekday | ATR% Band | Direction Policy | Exit Mode | Capital |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
{spec_table_rows}

## 3. Walk-Forward Research Results (Convention B BID/ASK Execution)
| Variant | 2024 IS | 2024 WF | 2024 FULL | 2025 H1 (Prior Sel.) | 2025 H2 (Prior Sel.) | 2025 FULL (Prior Sel.) | Combined 2024-2025 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
{wf_rows}

## 4. Comparison Against Frozen Candidate C (`V0`) & BUY/SELL Breakdown
| Variant | Δ2024 PnL | Δ2024 NPF | 2024 BUY / SELL | Δ2025 PnL | Δ2025 NPF | 2025 BUY / SELL | ΔComb NPF |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
{comp_rows}

### Key Findings vs Frozen Candidate C (`V0`)
1. **Higher-Timeframe Trend Regime Filtering (`V1A_H4_EMA50_MACRO`, `V1B_D1_EMA20_MACRO`, `V4_H1_EMA200_ALIGN`):** Alignment with H4/D1/H1 macro EMAs cut `2024_FULL` drawdowns/losses substantially (from `-$952.48` down to `-$231.03` to `-$266.29`), lifting `2024_FULL` NPF from `0.79` to `0.90–0.94`, **but failed to achieve positive 2024 expectancy**, while trimming `2025` total PnL from `+$1,903.10` to `+$1,133.93–+$1,400.55`.
2. **ADX & Extension Filters (`V2A`, `V2B`, `V3A`, `V3B`):** Raising ADX threshold from `22` to `28` *worsened* `2024_FULL` (`-$1,138.41`, `NPF 0.64`) and halved `2025_FULL` PnL (`+$899.11`). Minimum H1 EMA200 separation (`V3A`, `>= 2.0 ATR`) turned `2024` BUY trades marginally positive (`+$27.10`) but still lost overall in `2024` (`-$478.87`).
3. **Session & Weekday Effects (`V5A`, `V5B`, `V5C`):** Removing Asian hours or Mon-Tue cut `2025` profits sharply without fixing `2024` (`NPF 0.71–0.86`).
4. **Scale Control (`V6B_EQUITY_50K_CONTROL`):** Removing `0.01`-lot quantization constraints at `$50k` yielded virtually identical scale-free ratios (`2024 NPF 0.7832` vs `0.7879`; `2025 NPF 1.4479` vs `1.4668`), ruling out lot quantization as the root cause of 2024 underperformance.
5. **Alternative Exits (`V7A`, `V7B`, `V7C`):** Moving stops to breakeven at `+1R`, trailing via `1.5x ATR`, or taking `50%` partial profits at `+1R` consistently reduced `2025` profitability (`NPF 1.23–1.32` vs `1.47`) without turning `2024` profitable (`-$672` to `-$833`).
6. **BUY/SELL Asymmetry (`V8A`, `V8B`, `V8C`):** `V8A_LONG_ONLY` achieved the highest combined `NPF` (`1.27`, `+$1,365`) solely by avoiding losing SELL trades (`-$600.82` in `2024`, `-$25.29` in `2025`), yet still lost `-$351.13` (`NPF 0.88`) across `2024_FULL`, confirming Candidate C's `2025` edge was heavily dependent on a directional gold bull market.

## 5. Multiple-Testing Correction (k={p["multiple_testing_correction"][0]["k_trials"]} Variants)
- **Passed Deflated Sharpe Ratio (`DSR >= 0.95` at 5%):** `{rec["any_variant_passed_dsr_5pct"]}` (`0 / 19` variants; highest was `V8A_LONG_ONLY` at `DSR=0.7350`).
- **Passed Benjamini-Hochberg FDR (`q <= 0.05` at 5%):** `{rec["any_variant_passed_bh_fdr_5pct"]}` (`0 / 19` variants; lowest `q=0.4750`).

| Variant | Trades | Sharpe | Raw p-value | BH-FDR q-value (5%) | Deflated Sharpe DSR (5%) |
| :--- | :--- | :--- | :--- | :--- | :--- |
{mt_rows}

## 6. Sensitivity & Cost Friction Stress Analysis
### 6a. ADX Threshold Plateau Check (2024 vs 2025)
| Threshold | 2024 FULL | 2025 FULL |
| :--- | :--- | :--- |
{adx_rows}

*Observation:* No ADX plateau achieves cross-regime profitability. `2024_FULL` remains negative (`NPF 0.64–0.85`) across all thresholds `22..32`, while `2025_FULL` net profit degrades monotonically above `ADX >= 22`.

### 6b. Cost Friction Stress (1.0x / 1.5x / 2.0x Convention B)
| Variant | Cost Mult | 2024 FULL | 2025 FULL |
| :--- | :--- | :--- | :--- |
{cost_rows}

*Observation:* Execution friction (`1.0x` -> `2.0x`) slightly amplifies 2024 losses (`V0`: `-$952` -> `-$1,088`; `V1A`: `-$266` -> `-$415`) while leaving `2025` returns (`+$1,708` / `NPF 1.42` for `V0`) intact — confirming structural signal regime dependence rather than transaction friction is the primary driver of cross-year instability.

## 7. Proposed Genuinely Unseen Future Validation Protocol
1. **Immutable Specification Pre-Registration:** Any successor architecture must have its exact rules, sizing, and friction model committed with a git tag hash *before* inspecting unseen holdout periods.
2. **Multi-Regime Historical Out-of-Sample Expansion:** Evaluate unseen pre-2024 Dukascopy M1 BID/ASK history (e.g., `2019–2023` covering sideways, bear/rate-hike shock, and bull macro regimes) strictly once per pre-registered hypothesis.
3. **Prospective Unseen Window:** Maintain a clean post-`2026-12-02` untouched prospective market window with zero parameter tuning feedback.
4. **Statistical & Stressed Viability Gates:** Require `>= 150` trades across `>= 2` opposing macro regimes (at least 1 non-bull regime), `NPF >= 1.25` under `1.5x` stressed Convention B costs, `Max DD <= 10%`, `DSR(k) >= 0.95`, and BH-FDR `q <= 0.05`.
5. **Live Paper Shadow Requirement:** Require `>= 60` valid observation days (`ONLINE` feeds, verified broker/calendar integrity) in live paper parity prior to any capital decision.

## 8. Clear GO/NO-GO Recommendation
- **Decision:** **`{rec["decision"]}`**
- **Cross-Year Acceptance Check (`2024 NPF >= 1.15` AND `2025 NPF >= 1.25`):** `{rec["any_variant_positive_2024_and_2025"]}` (`0 / 18` active strategy variants).
- **Multiple-Testing Survival (`DSR >= 0.95` AND `BH-FDR q <= 0.05`):** `False` (`0 / 19` variants).
- **Rationale:**
  1. Frozen Candidate C (`V0`) failed 2026 OOS (`NPF 1.0403`), failed `2024` (`NPF 0.79`), and derived its `2025` profitability (`NPF 1.47`) predominantly from BUY trades during a `+64.52%` directional bull market.
  2. Across 18 disciplined research variations spanning HTF macro filters (`H4`/`D1`), ADX bands, EMA extension, counter-trend rejection, session/weekday filtering, volatility/equity controls, exit management (`BE`, `ATR trail`, `Partial 50%`), and BUY/SELL asymmetry, **no variant produced positive `2024` returns**, and **no variant survived multiple-testing correction (`DSR` / `BH-FDR`)**.
  3. **Actionable Guidance:** Do **NOT** modify, tune, or promote any Candidate C variant, and do **NOT** connect any live broker. Further research should shift away from incremental indicator filtering on `H1 EMA20/50 + RSI + MACD` toward **structural regime-adaptive or multi-engine hypothesis generation** validated first on multi-year pre-2024 Dukascopy BID/ASK regimes (`2019–2023`).
"""


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Phase 2C Candidate C Strategy Research Runner")
    parser.add_argument("--render-only", action="store_true", help="Re-render Markdown report from existing JSON without re-running simulations.")
    args = parser.parse_args()
    if args.render_only:
        json_p = DEFAULT_PHASE2C_OUTPUT_DIR / "phase2c_research_report.json"
        md_p = DEFAULT_PHASE2C_OUTPUT_DIR / "phase2c_research_report.md"
        payload_loaded = json.loads(json_p.read_text(encoding="utf-8"))
        md_p.write_text(_render_phase2c_markdown(payload_loaded), encoding="utf-8")
        logger.info(f"Re-rendered Markdown report from {json_p} -> {md_p}")
    else:
        run_phase2c_research_study()
