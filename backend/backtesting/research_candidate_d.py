"""
Candidate D: Structural Multi-Regime Strategy Research Harness (Isolated & Anti-Leakage).
Project: XAUUSD AI TRADER v2.1
Mode: STRICTLY OFFLINE RESEARCH / CONVENTION B BID-ASK SIMULATION ONLY

Guarantees:
1. Frozen Candidate C (`CANDIDATE_C_FROZEN_CONFIG`, `htf_candidate.py`, `htf_engine.py`) is untouched.
2. Canonical 2024, 2025, 2026 datasets remain read-only; 2026 data is strictly forbidden here.
3. Enforces exact Phase 4 risk limits (0.5% risk, 1.5% daily loss, 3 trades/day, 2 consec-loss pause, 1 pos, 80-pt spread).
4. Memory-efficient single-year streaming prevents RAM spikes on 8 GB hosts.
"""
import bisect
import gc
import json
import math
import sys
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.backtesting.bid_ask_model import (
    BidAskIntrabarSimulator,
    MarketCostConfig,
    MatchedBidAskCandle,
    PendingOrderIntent,
    SpreadFilter,
)
from backend.backtesting.data_loader import HistoricalDataLoader
from backend.backtesting.historical_aggregator import HistoricalCandleAggregator
from backend.backtesting.research_phase2c import apply_multiple_testing_correction
from backend.backtesting.schemas import BacktestConfiguration, BacktestMode, BacktestTrade, TimestampConvention
from backend.backtesting.statistical_tests import norm_cdf
from backend.config.instrument_specs import XAUUSD_SPEC_UNVERIFIED
from backend.core.logger import logger
from backend.core.types import Candle, CandleTimeframe
from backend.indicators.calculator import (
    calculate_adx,
    calculate_atr,
    calculate_ema,
    calculate_rsi,
)
from backend.risk.sizing import SimulationSizingModel
from backend.strategy.schemas import SignalDirection

DEFAULT_CANDIDATE_D_OUTPUT_DIR = PROJECT_ROOT / "data" / "historical" / "backtest_results" / "candidate_d_research"

DATASET_PATHS_BY_YEAR: dict[int, tuple[Path, Path]] = {
    2016: (
        PROJECT_ROOT / "data/historical/dukascopy_2016/normalized_csv/annual_2016/xauusd_m1_bid_20160101_20161231.csv",
        PROJECT_ROOT / "data/historical/dukascopy_2016/normalized_csv/annual_2016/xauusd_m1_ask_20160101_20161231.csv",
    ),
    2017: (
        PROJECT_ROOT / "data/historical/dukascopy_2017/normalized_csv/annual_2017/xauusd_m1_bid_20170101_20171231.csv",
        PROJECT_ROOT / "data/historical/dukascopy_2017/normalized_csv/annual_2017/xauusd_m1_ask_20170101_20171231.csv",
    ),
    2018: (
        PROJECT_ROOT / "data/historical/dukascopy_2018/normalized_csv/annual_2018/xauusd_m1_bid_20180101_20181231.csv",
        PROJECT_ROOT / "data/historical/dukascopy_2018/normalized_csv/annual_2018/xauusd_m1_ask_20180101_20181231.csv",
    ),
    2019: (
        PROJECT_ROOT / "data/historical/dukascopy_2019/normalized_csv/annual_2019/xauusd_m1_bid_20190101_20191231.csv",
        PROJECT_ROOT / "data/historical/dukascopy_2019/normalized_csv/annual_2019/xauusd_m1_ask_20190101_20191231.csv",
    ),
    2020: (
        PROJECT_ROOT / "data/historical/dukascopy_2020/normalized_csv/annual_2020/xauusd_m1_bid_20200101_20201231.csv",
        PROJECT_ROOT / "data/historical/dukascopy_2020/normalized_csv/annual_2020/xauusd_m1_ask_20200101_20201231.csv",
    ),
    2021: (
        PROJECT_ROOT / "data/historical/dukascopy_2021/normalized_csv/annual_2021/xauusd_m1_bid_20210101_20211231.csv",
        PROJECT_ROOT / "data/historical/dukascopy_2021/normalized_csv/annual_2021/xauusd_m1_ask_20210101_20211231.csv",
    ),
    2022: (
        PROJECT_ROOT / "data/historical/dukascopy_2022/normalized_csv/annual_2022/xauusd_m1_bid_20220101_20221231.csv",
        PROJECT_ROOT / "data/historical/dukascopy_2022/normalized_csv/annual_2022/xauusd_m1_ask_20220101_20221231.csv",
    ),
    2023: (
        PROJECT_ROOT / "data/historical/dukascopy_2023/normalized_csv/annual_2023/xauusd_m1_bid_20230101_20231231.csv",
        PROJECT_ROOT / "data/historical/dukascopy_2023/normalized_csv/annual_2023/xauusd_m1_ask_20230101_20231231.csv",
    ),
    2024: (
        PROJECT_ROOT / "data/historical/dukascopy_archive/normalized_csv/annual/xauusd_m1_bid_20240101_20241231.csv",
        PROJECT_ROOT / "data/historical/dukascopy_archive/normalized_csv/annual/xauusd_m1_ask_20240101_20241231.csv",
    ),
    2025: (
        PROJECT_ROOT / "data/historical/dukascopy_2025/normalized_csv/annual/xauusd_m1_bid_20250101_20251231.csv",
        PROJECT_ROOT / "data/historical/dukascopy_2025/normalized_csv/annual/xauusd_m1_ask_20250101_20251231.csv",
    ),
}


@dataclass(frozen=True)
class CandidateDSpec:
    """Declarative specification for a structural Candidate D research strategy."""

    variant_id: str
    family: str  # PULLBACK_HTF | ASIAN_BREAKOUT_RETEST | MEAN_REVERSION_RANGE | REGIME_DUAL_ROUTER
    description: str
    session_start_utc: int = 7
    session_end_utc: int = 20
    adx_trend_min: float = 22.0
    adx_range_max: float = 20.0
    require_h4_align: bool = True
    require_h1_ema200: bool = False
    atr_sl_mult: float = 1.5
    atr_tp_mult: float = 2.5
    sl_atr_tf: str = "H1"  # H1 | M15
    exit_mode: str = "FIXED"  # FIXED | BREAKEVEN_1R | ATR_TRAIL_1R
    min_asian_range_usd: float = 3.0
    max_asian_range_usd: float = 35.0
    mr_ext_atr: float = 1.4
    initial_equity: float = 10000.0


def build_candidate_d_register() -> list[CandidateDSpec]:
    """Pre-registered structural strategy families grounded in 2024-2025 market regime findings."""
    return [
        CandidateDSpec(
            variant_id="D1A_PULLBACK_H4_H1_M15_FIXED",
            family="PULLBACK_HTF",
            description="H4+H1 trend aligned, M15 EMA20 pullback & turn during 07-20 UTC, 1.5x/2.5x H1 ATR.",
            session_start_utc=7,
            session_end_utc=20,
            adx_trend_min=22.0,
            require_h4_align=True,
            atr_sl_mult=1.5,
            atr_tp_mult=2.5,
            sl_atr_tf="H1",
            exit_mode="FIXED",
        ),
        CandidateDSpec(
            variant_id="D1B_PULLBACK_H4_H1_M15_TRAIL",
            family="PULLBACK_HTF",
            description="H4+H1 trend aligned, M15 EMA20 pullback during 07-20 UTC, BE@1R + 1.5x ATR trail.",
            session_start_utc=7,
            session_end_utc=20,
            adx_trend_min=22.0,
            require_h4_align=True,
            atr_sl_mult=1.5,
            atr_tp_mult=3.0,
            sl_atr_tf="H1",
            exit_mode="ATR_TRAIL_1R",
        ),
        CandidateDSpec(
            variant_id="D1C_PULLBACK_OVERLAP_M15ATR",
            family="PULLBACK_HTF",
            description="H4+H1 trend + H1 EMA200, M15 pullback during 07-17 UTC, 2.0x/3.5x M15 ATR.",
            session_start_utc=7,
            session_end_utc=17,
            adx_trend_min=20.0,
            require_h4_align=True,
            require_h1_ema200=True,
            atr_sl_mult=2.0,
            atr_tp_mult=3.5,
            sl_atr_tf="M15",
            exit_mode="BREAKEVEN_1R",
        ),
        CandidateDSpec(
            variant_id="D2A_ASIAN_BREAKOUT_RETEST",
            family="ASIAN_BREAKOUT_RETEST",
            description="00-07 UTC Asian box breakout in 07-16 UTC confirmed by M15 retest hold + H1/H4 bias.",
            session_start_utc=7,
            session_end_utc=16,
            adx_trend_min=18.0,
            require_h4_align=True,
            atr_sl_mult=1.5,
            atr_tp_mult=2.5,
            sl_atr_tf="M15",
            exit_mode="BREAKEVEN_1R",
        ),
        CandidateDSpec(
            variant_id="D2B_ASIAN_BREAKOUT_RETEST_UNFILTERED_H4",
            family="ASIAN_BREAKOUT_RETEST",
            description="00-07 UTC Asian box breakout + M15 retest hold in 07-16 UTC with H1 EMA50 bias only.",
            session_start_utc=7,
            session_end_utc=16,
            adx_trend_min=16.0,
            require_h4_align=False,
            atr_sl_mult=1.5,
            atr_tp_mult=2.5,
            sl_atr_tf="M15",
            exit_mode="FIXED",
        ),
        CandidateDSpec(
            variant_id="D3A_MEAN_REV_LOW_ADX",
            family="MEAN_REVERSION_RANGE",
            description="H1 ADX < 20 ranging regime in 07-19 UTC: fade extended M15 moves back toward M15 EMA20.",
            session_start_utc=7,
            session_end_utc=19,
            adx_range_max=20.0,
            atr_sl_mult=1.3,
            atr_tp_mult=1.8,
            sl_atr_tf="M15",
            exit_mode="FIXED",
            mr_ext_atr=1.4,
        ),
        CandidateDSpec(
            variant_id="D4A_REGIME_DUAL_ROUTER",
            family="REGIME_DUAL_ROUTER",
            description="Routes H1 ADX>=23 to Pullback HTF and H1 ADX<20 to Range Mean-Reversion in 07-19 UTC.",
            session_start_utc=7,
            session_end_utc=19,
            adx_trend_min=23.0,
            adx_range_max=20.0,
            require_h4_align=True,
            atr_sl_mult=1.5,
            atr_tp_mult=2.5,
            sl_atr_tf="M15",
            exit_mode="BREAKEVEN_1R",
            mr_ext_atr=1.4,
        ),
        CandidateDSpec(
            variant_id="D4B_REGIME_DUAL_ROUTER_H1ATR",
            family="REGIME_DUAL_ROUTER",
            description="Regime router (ADX>=23 trend / ADX<20 range) using H1 ATR sizing & 1.5x/2.5x R:R.",
            session_start_utc=7,
            session_end_utc=19,
            adx_trend_min=23.0,
            adx_range_max=20.0,
            require_h4_align=True,
            atr_sl_mult=1.5,
            atr_tp_mult=2.5,
            sl_atr_tf="H1",
            exit_mode="BREAKEVEN_1R",
            mr_ext_atr=1.4,
        ),
    ]


@dataclass(slots=True)
class TFBarSnap:
    """Compact zero-overhead indicator snapshot at a completed bar."""

    close: float
    ema_20: Optional[float]
    ema_50: Optional[float]
    ema_200: Optional[float]
    rsi_14: Optional[float]
    atr_14: Optional[float]
    adx_14: Optional[float]
    is_warmed_up: bool


@dataclass(slots=True)
class M15DecisionContext:
    """Zero-lookahead indicator and session context frozen at an M15 bar close."""

    m15_candle: Candle
    prev_m15_candle: Optional[Candle]
    snap_m15: TFBarSnap
    prev_snap_m15: Optional[TFBarSnap]
    snap_h1: TFBarSnap
    snap_h4: Optional[TFBarSnap]
    asian_high: Optional[float]
    asian_low: Optional[float]


def _nan_to_none(val: float) -> Optional[float]:
    return None if math.isnan(val) else float(val)


def _compute_tf_snaps(bars: list[Candle]) -> list[TFBarSnap]:
    """Computes full-series indicators once per timeframe in vectorized NumPy."""
    if not bars:
        return []
    highs = np.array([b.high for b in bars], dtype=np.float64)
    lows = np.array([b.low for b in bars], dtype=np.float64)
    closes = np.array([b.close for b in bars], dtype=np.float64)
    ema20 = calculate_ema(closes, 20)
    ema50 = calculate_ema(closes, 50)
    ema200 = calculate_ema(closes, 200)
    rsi14 = calculate_rsi(closes, 14)
    atr14 = calculate_atr(highs, lows, closes, 14)
    adx14, _, _ = calculate_adx(highs, lows, closes, 14)

    return [
        TFBarSnap(
            close=float(closes[i]),
            ema_20=_nan_to_none(ema20[i]),
            ema_50=_nan_to_none(ema50[i]),
            ema_200=_nan_to_none(ema200[i]),
            rsi_14=_nan_to_none(rsi14[i]),
            atr_14=_nan_to_none(atr14[i]),
            adx_14=_nan_to_none(adx14[i]),
            is_warmed_up=(i + 1) >= 200,
        )
        for i in range(len(bars))
    ]


@dataclass
class MultiTFPairTape:
    """Point-in-time precomputed M15/H1/H4 tape for a single historical year."""

    year: int
    pairs: list[MatchedBidAskCandle]
    timestamps_utc: list[datetime]
    date_strs: list[str]
    m15_contexts_by_idx: dict[int, M15DecisionContext]


def assert_year_allowed_for_research(year: int) -> None:
    """Hard anti-leakage guard: 2026 untouched OOS is strictly forbidden in research."""
    if year == 2026 or year not in DATASET_PATHS_BY_YEAR:
        raise ValueError(f"Year {year} is not permitted in Candidate D research (2026 OOS is strictly sealed).")


def build_multitf_tape(pairs: list[MatchedBidAskCandle], year: int) -> MultiTFPairTape:
    """
    Two-pass O(N) zero-lookahead builder: aggregates M15/H1/H4 candles and runs
    vectorized indicators once per timeframe (minimizing RAM & CPU on 8 GB hosts).
    """
    agg = HistoricalCandleAggregator(symbol="XAUUSD")
    timestamps: list[datetime] = []
    date_strs: list[str] = []

    m15_bars: list[Candle] = []
    h1_bars: list[Candle] = []
    h4_bars: list[Candle] = []
    m15_events: list[tuple[int, int, int, int, Optional[float], Optional[float]]] = []

    current_day: Optional[str] = None
    asian_high_building: Optional[float] = None
    asian_low_building: Optional[float] = None
    asian_high_locked: Optional[float] = None
    asian_low_locked: Optional[float] = None

    for idx, pair in enumerate(pairs):
        ts = pair.timestamp_utc.astimezone(timezone.utc)
        d_str = ts.strftime("%Y-%m-%d")
        timestamps.append(ts)
        date_strs.append(d_str)

        if d_str != current_day:
            current_day = d_str
            asian_high_building = None
            asian_low_building = None
            asian_high_locked = None
            asian_low_locked = None

        if ts.hour < 7:
            asian_high_building = pair.bid.high if asian_high_building is None else max(asian_high_building, pair.bid.high)
            asian_low_building = pair.bid.low if asian_low_building is None else min(asian_low_building, pair.bid.low)
        elif asian_high_locked is None and asian_high_building is not None:
            asian_high_locked = asian_high_building
            asian_low_locked = asian_low_building

        closed_m15_idx = -1
        for hc in agg.process_m1(pair.bid):
            if hc.timeframe == CandleTimeframe.M15:
                m15_bars.append(hc)
                closed_m15_idx = len(m15_bars) - 1
            elif hc.timeframe == CandleTimeframe.H1:
                h1_bars.append(hc)
            elif hc.timeframe == CandleTimeframe.H4:
                h4_bars.append(hc)

        if closed_m15_idx >= 0 and len(h1_bars) >= 200:
            m15_events.append((idx, closed_m15_idx, len(h1_bars) - 1, len(h4_bars) - 1, asian_high_locked, asian_low_locked))

    m15_snaps = _compute_tf_snaps(m15_bars)
    h1_snaps = _compute_tf_snaps(h1_bars)
    h4_snaps = _compute_tf_snaps(h4_bars)

    m15_contexts: dict[int, M15DecisionContext] = {}
    for idx, m15_i, h1_i, h4_i, a_hi, a_lo in m15_events:
        snap_m15 = m15_snaps[m15_i]
        if not snap_m15.is_warmed_up:
            continue
        m15_contexts[idx] = M15DecisionContext(
            m15_candle=m15_bars[m15_i],
            prev_m15_candle=m15_bars[m15_i - 1] if m15_i > 0 else None,
            snap_m15=snap_m15,
            prev_snap_m15=m15_snaps[m15_i - 1] if m15_i > 0 else None,
            snap_h1=h1_snaps[h1_i],
            snap_h4=h4_snaps[h4_i] if h4_i >= 0 else None,
            asian_high=a_hi,
            asian_low=a_lo,
        )

    return MultiTFPairTape(
        year=year,
        pairs=pairs,
        timestamps_utc=timestamps,
        date_strs=date_strs,
        m15_contexts_by_idx=m15_contexts,
    )


class AsianBreakoutState:
    """Tracks daily Asian box breakout -> retest confirmation without lookahead."""

    def __init__(self) -> None:
        self.day: Optional[str] = None
        self.broke_up: bool = False
        self.broke_down: bool = False
        self.retested_up: bool = False
        self.retested_down: bool = False
        self.fired_up: bool = False
        self.fired_down: bool = False

    def reset_if_new_day(self, date_str: str) -> None:
        if date_str != self.day:
            self.day = date_str
            self.broke_up = False
            self.broke_down = False
            self.retested_up = False
            self.retested_down = False
            self.fired_up = False
            self.fired_down = False


def _is_htf_aligned(spec: CandidateDSpec, direction: SignalDirection, ctx: M15DecisionContext) -> bool:
    h1 = ctx.snap_h1
    h4 = ctx.snap_h4
    if h1.ema_20 is None or h1.ema_50 is None or h1.adx_14 is None:
        return False
    if float(h1.adx_14) < spec.adx_trend_min:
        return False
    if spec.require_h1_ema200:
        if h1.ema_200 is None:
            return False
        if direction == SignalDirection.BUY and h1.close <= h1.ema_200:
            return False
        if direction == SignalDirection.SELL and h1.close >= h1.ema_200:
            return False
    if spec.require_h4_align:
        if h4 is None or h4.ema_20 is None or h4.ema_50 is None:
            return False
        if direction == SignalDirection.BUY and not (h4.close > h4.ema_50 and h4.ema_20 > h4.ema_50):
            return False
        if direction == SignalDirection.SELL and not (h4.close < h4.ema_50 and h4.ema_20 < h4.ema_50):
            return False

    if direction == SignalDirection.BUY:
        return h1.ema_20 > h1.ema_50 and h1.close > h1.ema_50
    return h1.ema_20 < h1.ema_50 and h1.close < h1.ema_50


def _evaluate_pullback_htf(spec: CandidateDSpec, ctx: M15DecisionContext) -> SignalDirection:
    m15 = ctx.snap_m15
    pm15 = ctx.prev_snap_m15
    c_now = ctx.m15_candle
    c_prev = ctx.prev_m15_candle
    if pm15 is None or c_prev is None or m15.ema_20 is None or m15.atr_14 is None or m15.rsi_14 is None or pm15.rsi_14 is None:
        return SignalDirection.NO_TRADE

    atr_m15 = float(m15.atr_14)
    if atr_m15 <= 0:
        return SignalDirection.NO_TRADE

    if _is_htf_aligned(spec, SignalDirection.BUY, ctx):
        pulled_back = c_prev.low <= (m15.ema_20 + 0.25 * atr_m15) or pm15.rsi_14 <= 48.0
        turned_up = c_now.close > m15.ema_20 and c_now.close > c_now.open and m15.rsi_14 > pm15.rsi_14 and 45.0 <= m15.rsi_14 <= 68.0
        if pulled_back and turned_up:
            return SignalDirection.BUY

    if _is_htf_aligned(spec, SignalDirection.SELL, ctx):
        pulled_back = c_prev.high >= (m15.ema_20 - 0.25 * atr_m15) or pm15.rsi_14 >= 52.0
        turned_down = c_now.close < m15.ema_20 and c_now.close < c_now.open and m15.rsi_14 < pm15.rsi_14 and 32.0 <= m15.rsi_14 <= 55.0
        if pulled_back and turned_down:
            return SignalDirection.SELL

    return SignalDirection.NO_TRADE


def _evaluate_asian_breakout_retest(
    spec: CandidateDSpec,
    ctx: M15DecisionContext,
    state: AsianBreakoutState,
) -> SignalDirection:
    if ctx.asian_high is None or ctx.asian_low is None or ctx.snap_m15.atr_14 is None:
        return SignalDirection.NO_TRADE
    box_range = ctx.asian_high - ctx.asian_low
    if not (spec.min_asian_range_usd <= box_range <= spec.max_asian_range_usd):
        return SignalDirection.NO_TRADE

    c = ctx.m15_candle
    tol = 0.25 * float(ctx.snap_m15.atr_14)

    if not state.broke_up and c.close > ctx.asian_high:
        state.broke_up = True
        return SignalDirection.NO_TRADE
    if not state.broke_down and c.close < ctx.asian_low:
        state.broke_down = True
        return SignalDirection.NO_TRADE

    if state.broke_up and not state.fired_up:
        if c.low <= ctx.asian_high + tol:
            state.retested_up = True
        if state.retested_up and c.close > ctx.asian_high and c.close > c.open and _is_htf_aligned(spec, SignalDirection.BUY, ctx):
            state.fired_up = True
            return SignalDirection.BUY

    if state.broke_down and not state.fired_down:
        if c.high >= ctx.asian_low - tol:
            state.retested_down = True
        if state.retested_down and c.close < ctx.asian_low and c.close < c.open and _is_htf_aligned(spec, SignalDirection.SELL, ctx):
            state.fired_down = True
            return SignalDirection.SELL

    return SignalDirection.NO_TRADE


def _evaluate_mean_reversion(spec: CandidateDSpec, ctx: M15DecisionContext) -> SignalDirection:
    h1 = ctx.snap_h1
    m15 = ctx.snap_m15
    pm15 = ctx.prev_snap_m15
    c = ctx.m15_candle
    if h1.adx_14 is None or pm15 is None or m15.ema_20 is None or m15.atr_14 is None or m15.rsi_14 is None or pm15.rsi_14 is None:
        return SignalDirection.NO_TRADE
    if float(h1.adx_14) >= spec.adx_range_max:
        return SignalDirection.NO_TRADE

    atr_m15 = float(m15.atr_14)
    if atr_m15 <= 0:
        return SignalDirection.NO_TRADE

    ext = (c.close - m15.ema_20) / atr_m15
    if ext <= -spec.mr_ext_atr and pm15.rsi_14 <= 34.0 and m15.rsi_14 > pm15.rsi_14 and c.close > c.open:
        return SignalDirection.BUY
    if ext >= spec.mr_ext_atr and pm15.rsi_14 >= 66.0 and m15.rsi_14 < pm15.rsi_14 and c.close < c.open:
        return SignalDirection.SELL
    return SignalDirection.NO_TRADE


def evaluate_candidate_d_signal(
    spec: CandidateDSpec,
    ts_utc: datetime,
    pair: MatchedBidAskCandle,
    ctx: M15DecisionContext,
    asian_state: AsianBreakoutState,
) -> tuple[SignalDirection, Optional[float], Optional[float], Optional[float]]:
    """Evaluates Candidate D signal + Convention B SL/TP prices at an M15 bar close."""
    if not (spec.session_start_utc <= ts_utc.hour < spec.session_end_utc):
        return SignalDirection.NO_TRADE, None, None, None

    direction = SignalDirection.NO_TRADE
    if spec.family == "PULLBACK_HTF":
        direction = _evaluate_pullback_htf(spec, ctx)
    elif spec.family == "ASIAN_BREAKOUT_RETEST":
        direction = _evaluate_asian_breakout_retest(spec, ctx, asian_state)
    elif spec.family == "MEAN_REVERSION_RANGE":
        direction = _evaluate_mean_reversion(spec, ctx)
    elif spec.family == "REGIME_DUAL_ROUTER":
        direction = _evaluate_pullback_htf(spec, ctx)
        if direction == SignalDirection.NO_TRADE:
            direction = _evaluate_mean_reversion(spec, ctx)
    else:
        raise ValueError(f"Unsupported Candidate D family: {spec.family}")

    if direction == SignalDirection.NO_TRADE:
        return SignalDirection.NO_TRADE, None, None, None

    atr_val = float(ctx.snap_h1.atr_14 or 0.0) if spec.sl_atr_tf == "H1" else float(ctx.snap_m15.atr_14 or 0.0)
    if atr_val <= 0:
        return SignalDirection.NO_TRADE, None, None, None

    sl_dist = round(spec.atr_sl_mult * atr_val, 2)
    tp_dist = round((20.0 if spec.exit_mode == "ATR_TRAIL_1R" else spec.atr_tp_mult) * atr_val, 2)
    if direction == SignalDirection.BUY:
        return direction, round(pair.bid.close - sl_dist, 2), round(pair.bid.close + tp_dist, 2), atr_val
    return direction, round(pair.ask.close + sl_dist, 2), round(pair.bid.close - tp_dist, 2), atr_val


def run_candidate_d_on_tape(
    tape: MultiTFPairTape,
    spec: CandidateDSpec,
    eval_start_utc: Optional[datetime] = None,
    eval_end_utc: Optional[datetime] = None,
    cost_multiplier: float = 1.0,
) -> dict[str, Any]:
    """Executes Candidate D on a precomputed tape under strict Convention B and Phase 4 risk controls."""
    bt_cfg = BacktestConfiguration(
        mode=BacktestMode.HISTORICAL_STRATEGY,
        initial_equity=spec.initial_equity,
        risk_per_trade_pct=0.5,
        max_daily_loss_pct=1.5,
        max_daily_trades=3,
        max_consecutive_losses=2,
        max_allowed_spread_points=80.0,
        commission_per_lot=round(5.0 * cost_multiplier, 4),
        entry_slippage_points=round(5.0 * cost_multiplier, 4),
        exit_slippage_points=round(5.0 * cost_multiplier, 4),
        gap_slippage_points=round(10.0 * cost_multiplier, 4),
    )
    cost_cfg = MarketCostConfig(
        commission_per_lot_round_turn=bt_cfg.commission_per_lot,
        entry_slippage_points=bt_cfg.entry_slippage_points,
        exit_slippage_points=bt_cfg.exit_slippage_points,
        gap_slippage_points=bt_cfg.gap_slippage_points,
    )
    sim = BidAskIntrabarSimulator(cost_config=cost_cfg)
    sizing = SimulationSizingModel(spec=XAUUSD_SPEC_UNVERIFIED)
    asian_state = AsianBreakoutState()

    eq = spec.initial_equity
    peak_eq = eq
    max_dd_pct = 0.0
    max_dd_usd = 0.0

    current_day: Optional[str] = None
    day_start_eq = eq
    daily_trades = 0
    daily_pnl = 0.0
    consec_losses = 0
    daily_loss_tripped = False
    consec_paused = False

    pending_intent: Optional[PendingOrderIntent] = None
    pending_sl_dist = 0.0
    active_sl_dist = 0.0
    active_peak_fav = 0.0

    pnls: list[float] = []
    dirs: list[str] = []
    legs: list[BacktestTrade] = []

    def _on_exit(res: BacktestTrade) -> None:
        nonlocal eq, daily_pnl, consec_losses, consec_paused
        legs.append(res)
        eq = round(eq + res.net_pnl, 2)
        daily_pnl = round(daily_pnl + res.net_pnl, 2)
        pnls.append(res.net_pnl)
        dirs.append(res.direction)
        if res.net_pnl < 0:
            consec_losses += 1
            if consec_losses >= bt_cfg.max_consecutive_losses:
                consec_paused = True
        else:
            consec_losses = 0

    for idx, pair in enumerate(tape.pairs):
        ts = tape.timestamps_utc[idx]
        if eval_start_utc is not None and ts < eval_start_utc:
            continue
        if eval_end_utc is not None and ts > eval_end_utc:
            break

        d_str = tape.date_strs[idx]
        asian_state.reset_if_new_day(d_str)
        if d_str != current_day:
            current_day = d_str
            day_start_eq = eq
            daily_trades = 0
            daily_pnl = 0.0
            consec_losses = 0
            daily_loss_tripped = False
            consec_paused = False

        if pending_intent is not None and not sim.has_active_trade:
            if not daily_loss_tripped and not consec_paused and daily_trades < bt_cfg.max_daily_trades:
                is_sp_ok, _ = SpreadFilter.evaluate(pair.spread_open_points, bt_cfg.max_allowed_spread_points)
                if is_sp_ok:
                    sim.open_trade(
                        direction=pending_intent.direction,
                        entry_candle=pair,
                        sl_price=pending_intent.sl_price,
                        tp_price=pending_intent.tp_price,
                        lots=pending_intent.lots,
                        at_open=True,
                        signal_decision_time_utc=pending_intent.signal_decision_time_utc,
                        order_eligibility_time_utc=pending_intent.order_eligibility_time_utc,
                        decision_spread_points=pending_intent.decision_spread_points,
                        prior_account_equity=eq,
                    )
                    active_sl_dist = pending_sl_dist
                    active_peak_fav = float(pair.bid.open if pending_intent.direction == "BUY" else pair.ask.open)
                    daily_trades += 1
            pending_intent = None

        if sim.has_active_trade:
            unreal = sim.calculate_unrealized_pnl(pair)
            if -(daily_pnl + unreal) >= day_start_eq * (bt_cfg.max_daily_loss_pct / 100.0):
                closed = sim.close_trade_at_market(pair, exit_reason="DAILY_LOSS_LIMIT")
                if closed:
                    _on_exit(closed)
                daily_loss_tripped = True
            else:
                closed = sim.evaluate_candle(pair)
                if closed:
                    _on_exit(closed)
                elif spec.exit_mode == "BREAKEVEN_1R" and sim.has_active_trade:
                    t = sim._active_trade
                    if t.direction == "BUY" and pair.bid.high >= t.benchmark_entry_price + active_sl_dist:
                        t.sl_price = max(t.sl_price, round(t.entry_price, 2))
                    elif t.direction == "SELL" and pair.ask.low <= t.benchmark_entry_price - active_sl_dist:
                        t.sl_price = min(t.sl_price, round(t.entry_price, 2))
                elif spec.exit_mode == "ATR_TRAIL_1R" and sim.has_active_trade:
                    t = sim._active_trade
                    if t.direction == "BUY":
                        active_peak_fav = max(active_peak_fav, float(pair.bid.high))
                        if active_peak_fav >= t.benchmark_entry_price + active_sl_dist:
                            t.sl_price = max(t.sl_price, round(t.entry_price, 2), round(active_peak_fav - active_sl_dist, 2))
                    else:
                        active_peak_fav = min(active_peak_fav, float(pair.ask.low))
                        if active_peak_fav <= t.benchmark_entry_price - active_sl_dist:
                            t.sl_price = min(t.sl_price, round(t.entry_price, 2), round(active_peak_fav + active_sl_dist, 2))

        unreal_now = sim.calculate_unrealized_pnl(pair) if sim.has_active_trade else 0.0
        tot_eq = round(eq + unreal_now, 2)
        if tot_eq > peak_eq:
            peak_eq = tot_eq
        if peak_eq > 0:
            dd_abs = round(peak_eq - tot_eq, 2)
            dd_pct = round((dd_abs / peak_eq) * 100.0, 2)
            if dd_pct > max_dd_pct:
                max_dd_pct = dd_pct
                max_dd_usd = dd_abs

        if idx in tape.m15_contexts_by_idx and not sim.has_active_trade and pending_intent is None:
            if not daily_loss_tripped and not consec_paused and daily_trades < bt_cfg.max_daily_trades:
                is_sp_ok, _ = SpreadFilter.evaluate(pair.spread_close_points, bt_cfg.max_allowed_spread_points)
                if is_sp_ok:
                    ctx = tape.m15_contexts_by_idx[idx]
                    direction, sl_price, tp_price, atr_val = evaluate_candidate_d_signal(spec, ts, pair, ctx, asian_state)
                    if direction != SignalDirection.NO_TRADE and sl_price is not None and tp_price is not None and atr_val is not None:
                        sizing_res = sizing.calculate_lots(
                            account_equity=eq,
                            entry_price=pair.bid.close,
                            stop_loss_price=sl_price,
                            direction=direction.value,
                            signal_spread_usd=pair.spread_close_usd,
                            entry_slippage_usd=bt_cfg.entry_slippage_points * 0.01,
                            exit_slippage_usd=bt_cfg.exit_slippage_points * 0.01,
                            commission_per_lot=bt_cfg.commission_per_lot,
                            risk_percentage=0.005,
                            quote_to_account_rate=1.0,
                        )
                        if sizing_res.is_approved:
                            pending_sl_dist = round(spec.atr_sl_mult * atr_val, 2)
                            pending_intent = PendingOrderIntent(
                                direction=direction.value,
                                sl_price=sl_price,
                                tp_price=tp_price,
                                lots=sizing_res.quantized_lots,
                                signal_decision_time_utc=ts,
                                order_eligibility_time_utc=ts,
                                decision_spread_points=pair.spread_close_points,
                            )

    if sim.has_active_trade:
        end_idx = len(tape.pairs) - 1
        if eval_end_utc is not None:
            end_idx = max(0, bisect.bisect_right(tape.timestamps_utc, eval_end_utc) - 1)
        closed = sim.close_trade_at_market(tape.pairs[end_idx], exit_reason="END_OF_BACKTEST")
        if closed:
            _on_exit(closed)

    n = len(pnls)
    net_pnl = round(sum(pnls), 2)
    wins = [x for x in pnls if x > 0]
    losses = [x for x in pnls if x < 0]
    net_win = sum(wins)
    net_loss = abs(sum(losses))
    npf = round(net_win / net_loss, 4) if net_loss > 0 else (999.0 if net_win > 0 else 0.0)
    sr = float(np.mean(pnls) / np.std(pnls, ddof=1)) if n >= 3 and np.std(pnls, ddof=1) > 1e-12 else 0.0
    raw_p = round(max(1e-12, 1.0 - norm_cdf(sr * math.sqrt(n))), 6) if n >= 3 else 1.0

    return {
        "variant_id": spec.variant_id,
        "family": spec.family,
        "trades": n,
        "net_pnl": net_pnl,
        "return_pct": round(((eq / spec.initial_equity) - 1.0) * 100.0, 2),
        "gross_pnl": round(sum(t.gross_pnl for t in legs), 2),
        "total_friction": round(sum(t.total_friction for t in legs), 2),
        "npf": npf,
        "expectancy": round(net_pnl / n, 2) if n else 0.0,
        "win_rate_pct": round((len(wins) / n) * 100.0, 2) if n else 0.0,
        "max_dd_pct": max_dd_pct,
        "max_dd_usd": max_dd_usd,
        "per_trade_sharpe": round(sr, 4),
        "raw_one_sided_p_value": raw_p,
        "trade_pnls": pnls,
    }


def run_candidate_d_research(
    years: tuple[int, ...] = (2024, 2025),
    output_dir: Path = DEFAULT_CANDIDATE_D_OUTPUT_DIR,
) -> dict[str, Any]:
    """
    Streams each permitted historical year sequentially to minimize RAM usage,
    evaluates all pre-registered Candidate D structural families, and applies DSR + BH-FDR.
    """
    for yr in years:
        assert_year_allowed_for_research(yr)

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    variants = build_candidate_d_register()

    by_variant_year: dict[str, dict[str, Any]] = {v.variant_id: {} for v in variants}
    combined_pnls_by_variant: dict[str, list[float]] = {v.variant_id: [] for v in variants}

    for yr in years:
        bid_p, ask_p = DATASET_PATHS_BY_YEAR[yr]
        if not bid_p.is_file() or not ask_p.is_file():
            raise FileNotFoundError(f"Canonical dataset for {yr} missing on disk: {bid_p}")
        logger.info(f"[Candidate D Research] Loading year {yr} (single-year streaming for low RAM)...")
        pairs, _ = HistoricalDataLoader.load_bid_ask_pairs(
            bid_source=bid_p,
            ask_source=ask_p,
            symbol="XAUUSD",
            timeframe=CandleTimeframe.M1,
            timestamp_convention=TimestampConvention.START_OF_BAR,
            required_h1_warmup=200,
            dataset_identifier=f"XAUUSD_{yr}_CANDIDATE_D",
            max_candles=1_000_000,
        )
        tape = build_multitf_tape(pairs, year=yr)
        start_dt = datetime(yr, 1, 15, 0, 0, tzinfo=timezone.utc)
        for spec in variants:
            res = run_candidate_d_on_tape(tape, spec, eval_start_utc=start_dt)
            by_variant_year[spec.variant_id][str(yr)] = {k: v for k, v in res.items() if k != "trade_pnls"}
            combined_pnls_by_variant[spec.variant_id].extend(res["trade_pnls"])

        del tape, pairs
        gc.collect()

    combined_summaries: list[dict[str, Any]] = []
    for spec in variants:
        pnls = combined_pnls_by_variant[spec.variant_id]
        n = len(pnls)
        w = [x for x in pnls if x > 0]
        l = [x for x in pnls if x < 0]
        npf = round(sum(w) / abs(sum(l)), 4) if l else (999.0 if w else 0.0)
        sr = float(np.mean(pnls) / np.std(pnls, ddof=1)) if n >= 3 and np.std(pnls, ddof=1) > 1e-12 else 0.0
        raw_p = round(max(1e-12, 1.0 - norm_cdf(sr * math.sqrt(n))), 6) if n >= 3 else 1.0
        combined_summaries.append(
            {
                "variant_id": spec.variant_id,
                "family": spec.family,
                "trades": n,
                "net_pnl": round(sum(pnls), 2),
                "npf": npf,
                "expectancy": round(sum(pnls) / n, 2) if n else 0.0,
                "win_rate_pct": round((len(w) / n) * 100.0, 2) if n else 0.0,
                "per_trade_sharpe": round(sr, 4),
                "raw_one_sided_p_value": raw_p,
                "trade_pnls": pnls,
            }
        )

    mtc = apply_multiple_testing_correction(combined_summaries, alpha=0.05)
    mtc_by_id = {m["variant_id"]: m for m in mtc}

    payload = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "years_evaluated": list(years),
        "sealed_2026_untouched": True,
        "variants": [
            {
                "spec": asdict(v),
                "by_year": by_variant_year[v.variant_id],
                "combined": {k: val for k, val in next(c for c in combined_summaries if c["variant_id"] == v.variant_id).items() if k != "trade_pnls"},
                "multiple_testing": mtc_by_id[v.variant_id],
            }
            for v in variants
        ],
    }

    json_path = output_dir / "candidate_d_research_report.json"
    md_path = output_dir / "candidate_d_research_report.md"
    json_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    md_path.write_text(_format_candidate_d_markdown(payload), encoding="utf-8")
    payload["report_paths"] = {"json": str(json_path), "markdown": str(md_path)}
    return payload


def _format_candidate_d_markdown(payload: dict[str, Any]) -> str:
    yrs = payload["years_evaluated"]
    yr_cols = " | ".join(str(y) for y in yrs)
    sep_cols = " | ".join(":---" for _ in yrs)
    rows: list[str] = []
    for item in payload["variants"]:
        vid = item["spec"]["variant_id"]
        fam = item["spec"]["family"]
        yr_cells = " | ".join(
            f"{item['by_year'][str(y)]['trades']} (${item['by_year'][str(y)]['net_pnl']:.0f}, {item['by_year'][str(y)]['npf']:.2f})"
            for y in yrs
        )
        c = item["combined"]
        m = item["multiple_testing"]
        rows.append(
            f"| `{vid}` | `{fam}` | {yr_cells} | {c['trades']} (${c['net_pnl']:.0f}, NPF {c['npf']:.2f}, WR {c['win_rate_pct']:.1f}%) | "
            f"{m['deflated_sharpe_ratio']:.3f} (`{m['dsr_significant_5pct']}`) | {m['bh_fdr_q_value']:.4f} (`{m['bh_significant_5pct']}`) |"
        )
    table = "\n".join(rows)
    return f"""# Candidate D Structural Multi-Regime Strategy Research (Zero 2026 Leakage)

- **Generated (UTC):** {payload["generated_at_utc"]}
- **Years Evaluated:** `{yrs}`
- **2026 Untouched OOS Sealed:** `{payload["sealed_2026_untouched"]}`

| Variant | Family | {yr_cols} | Combined | DSR (>=0.95) | BH-FDR q (<=0.05) |
| :--- | :--- | {sep_cols} | :--- | :--- | :--- |
{table}
"""


if __name__ == "__main__":
    run_candidate_d_research()
