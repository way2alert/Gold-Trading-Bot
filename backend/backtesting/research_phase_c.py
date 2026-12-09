"""
Phase C: Multi-Year Strategy Hardening & Uncorrelated Portfolio Research (2016-2025).
Project: XAUUSD AI TRADER v2.1
Mode: STRICTLY OFFLINE RESEARCH / ZERO 2026 ACCESS

Guarantees:
1. 2026 dataset is strictly sealed (assert_year_allowed_for_research enforced).
2. Evaluates E4_PLUS_D1_EMA200 baseline, regime-quality refinements, and complementary
   uncorrelated sleeves under exact Convention B Bid/Ask + $5/lot commission +
   5pt slippage + 10pt gap slippage + overnight swaps + Phase 4 risk controls.
3. Computes DSR (for full trial count k), Benjamini-Hochberg FDR, and Stationary Block Bootstrap.
"""
from __future__ import annotations

import gc
import json
import math
import sys
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional

import numpy as np
import pandas as pd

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
from backend.backtesting.research_candidate_d import (
    DATASET_PATHS_BY_YEAR,
    TFBarSnap,
    _compute_tf_snaps,
    assert_year_allowed_for_research,
)
from backend.backtesting.research_phase2c import apply_multiple_testing_correction
from backend.backtesting.schemas import BacktestConfiguration, BacktestMode, BacktestTrade, TimestampConvention
from backend.backtesting.statistical_tests import norm_cdf, stationary_block_bootstrap
from backend.config.instrument_specs import XAUUSD_SPEC_UNVERIFIED
from backend.core.logger import logger
from backend.core.types import Candle, CandleTimeframe
from backend.risk.sizing import SimulationSizingModel
from backend.strategy.schemas import SignalDirection

DEFAULT_PHASE_C_OUTPUT_DIR = PROJECT_ROOT / "data" / "historical" / "backtest_results" / "phase_c_research"


@dataclass(frozen=True)
class PhaseCSpec:
    """Pre-registered Phase C strategy / portfolio hypothesis."""
    variant_id: str
    description: str
    mode: str  # E4_BASE | E4_D1_SLOPE | E4_TRAIL_25 | E4_PLUS_EMA20_PULLBACK | E4_PLUS_H1_MR | E4_VOL_EXPANSION
    session_start_utc: int = 7
    session_end_utc: int = 19
    h1_adx_min: float = 20.0
    sl_atr_mult: float = 2.0
    trail_atr_mult: float = 2.0
    mr_ext_atr: float = 1.8
    mr_sl_mult: float = 1.5
    mr_tp_mult: float = 1.5
    initial_equity: float = 10000.0


def build_phase_c_register() -> list[PhaseCSpec]:
    return [
        PhaseCSpec(
            variant_id="C0_E4_PLUS_D1_EMA200_BASE",
            description="Frozen E4_PLUS_D1_EMA200 baseline (H4 EMA20/50 + D1 EMA200 + H1 Donchian20, 2.0x SL, 1R BE + 2.0x trail).",
            mode="E4_BASE",
        ),
        PhaseCSpec(
            variant_id="C1_E4_D1_SLOPE_FILTER",
            description="E4_PLUS_D1_EMA200 + D1 EMA200 directional slope over 10 days (avoids flat-D1 2021 chop).",
            mode="E4_D1_SLOPE",
        ),
        PhaseCSpec(
            variant_id="C2_E4_TRAIL_25X",
            description="E4_PLUS_D1_EMA200 with wider 2.5x ATR trail after 1R BE to ride multi-day XAUUSD trends.",
            mode="E4_TRAIL_25",
            trail_atr_mult=2.5,
        ),
        PhaseCSpec(
            variant_id="C3_E4_VOL_EXPANSION",
            description="E4_PLUS_D1_EMA200 requiring H4 ADX >= 18 and non-climax breakout bar (range <= 2.5x ATR).",
            mode="E4_VOL_EXPANSION",
        ),
        PhaseCSpec(
            variant_id="C4_PORTFOLIO_E4_PLUS_H1_PULLBACK",
            description="Dual-sleeve trend portfolio: E4 Donchian breakout + H1 EMA20 pullback inside D1+H4 trend.",
            mode="E4_PLUS_EMA20_PULLBACK",
        ),
        PhaseCSpec(
            variant_id="C5_PORTFOLIO_E4_PLUS_LOWADX_MR",
            description="All-weather router: E4 Donchian breakout (H1 ADX>=20) + H1 Mean-Reversion fade (H1 ADX<20 & H4 ADX<22).",
            mode="E4_PLUS_H1_MR",
        ),
    ]


@dataclass(slots=True)
class PhaseCH1Point:
    year: int
    h1_bar: Candle
    prev_h1_bar: Candle
    rec_high_20: float
    rec_low_20: float
    snap_h1: TFBarSnap
    prev_snap_h1: TFBarSnap
    snap_h4: Optional[TFBarSnap]
    snap_d1: Optional[TFBarSnap]
    d1_ema200_prev10: Optional[float]


def evaluate_phase_c_signal(
    spec: PhaseCSpec,
    ts_utc: datetime,
    pair: MatchedBidAskCandle,
    pt: PhaseCH1Point,
) -> tuple[SignalDirection, Optional[float], Optional[float], Optional[float], str]:
    """Returns (direction, sl_price, tp_price, atr_h1, exit_mode_for_trade)."""
    if not (spec.session_start_utc <= ts_utc.hour < spec.session_end_utc):
        return SignalDirection.NO_TRADE, None, None, None, "ATR_TRAIL_1R"

    h1 = pt.snap_h1
    ph1 = pt.prev_snap_h1
    b_now = pt.h1_bar
    b_prev = pt.prev_h1_bar
    h4 = pt.snap_h4
    d1 = pt.snap_d1

    if (
        h1.ema_20 is None or h1.ema_50 is None or h1.atr_14 is None
        or h1.adx_14 is None or h1.rsi_14 is None or ph1.rsi_14 is None
    ):
        return SignalDirection.NO_TRADE, None, None, None, "ATR_TRAIL_1R"

    atr_h1 = float(h1.atr_14)
    if atr_h1 <= 0.0:
        return SignalDirection.NO_TRADE, None, None, None, "ATR_TRAIL_1R"

    def _macro_up() -> bool:
        if h4 is None or h4.ema_20 is None or h4.ema_50 is None:
            return False
        if d1 is None or d1.ema_200 is None:
            return False
        return (h4.close > h4.ema_50 and h4.ema_20 > h4.ema_50 and d1.close > d1.ema_200)

    def _macro_dn() -> bool:
        if h4 is None or h4.ema_20 is None or h4.ema_50 is None:
            return False
        if d1 is None or d1.ema_200 is None:
            return False
        return (h4.close < h4.ema_50 and h4.ema_20 < h4.ema_50 and d1.close < d1.ema_200)

    # 1. Check E4 Donchian Reclaim primary sleeve
    e4_adx_ok = float(h1.adx_14) >= spec.h1_adx_min
    extra_ok_buy = True
    extra_ok_dn = True
    if spec.mode == "E4_D1_SLOPE":
        if d1 is None or d1.ema_200 is None or pt.d1_ema200_prev10 is None:
            extra_ok_buy = extra_ok_dn = False
        else:
            extra_ok_buy = d1.ema_200 > pt.d1_ema200_prev10
            extra_ok_dn = d1.ema_200 < pt.d1_ema200_prev10
    elif spec.mode == "E4_VOL_EXPANSION":
        bar_rng = b_now.high - b_now.low
        h4_adx_ok = (h4 is not None and h4.adx_14 is not None and h4.adx_14 >= 18.0)
        extra_ok_buy = extra_ok_dn = (h4_adx_ok and bar_rng <= 2.5 * atr_h1)

    chosen = SignalDirection.NO_TRADE
    exit_mode = "ATR_TRAIL_1R"
    sl_mult = spec.sl_atr_mult
    tp_mult = 20.0

    if e4_adx_ok:
        if extra_ok_buy and _macro_up() and h1.ema_20 > h1.ema_50 and b_now.close > pt.rec_high_20 and b_prev.close <= pt.rec_high_20:
            chosen = SignalDirection.BUY
        elif extra_ok_dn and _macro_dn() and h1.ema_20 < h1.ema_50 and b_now.close < pt.rec_low_20 and b_prev.close >= pt.rec_low_20:
            chosen = SignalDirection.SELL

    # 2. Complementary Sleeve 2: H1 EMA20 Pullback inside D1 + H4 Trend
    if chosen == SignalDirection.NO_TRADE and spec.mode == "E4_PLUS_EMA20_PULLBACK" and e4_adx_ok:
        if _macro_up() and h1.ema_20 > h1.ema_50:
            dipped = b_prev.low <= (h1.ema_20 + 0.25 * atr_h1) or ph1.rsi_14 <= 48.0
            turned = b_now.close > h1.ema_20 and b_now.close > b_now.open and h1.rsi_14 > ph1.rsi_14 and 46.0 <= h1.rsi_14 <= 66.0
            if dipped and turned:
                chosen = SignalDirection.BUY
        elif _macro_dn() and h1.ema_20 < h1.ema_50:
            rallied = b_prev.high >= (h1.ema_20 - 0.25 * atr_h1) or ph1.rsi_14 >= 52.0
            turned = b_now.close < h1.ema_20 and b_now.close < b_now.open and h1.rsi_14 < ph1.rsi_14 and 34.0 <= h1.rsi_14 <= 54.0
            if rallied and turned:
                chosen = SignalDirection.SELL

    # 3. Complementary Sleeve 3: Low-ADX Mean Reversion (strictly disjoint ADX < 20 & H4 ADX < 22)
    if chosen == SignalDirection.NO_TRADE and spec.mode == "E4_PLUS_H1_MR":
        h4_adx = float(h4.adx_14) if (h4 and h4.adx_14 is not None) else 99.0
        if float(h1.adx_14) < 20.0 and h4_adx < 22.0 and ts_utc.hour < 17:
            dist = b_now.close - h1.ema_20
            if dist <= -spec.mr_ext_atr * atr_h1 and b_now.close > b_now.open and h1.rsi_14 <= 35.0:
                chosen = SignalDirection.BUY
                exit_mode = "FIXED"
                sl_mult = spec.mr_sl_mult
                tp_mult = spec.mr_tp_mult
            elif dist >= spec.mr_ext_atr * atr_h1 and b_now.close < b_now.open and h1.rsi_14 >= 65.0:
                chosen = SignalDirection.SELL
                exit_mode = "FIXED"
                sl_mult = spec.mr_sl_mult
                tp_mult = spec.mr_tp_mult

    if chosen == SignalDirection.NO_TRADE:
        return SignalDirection.NO_TRADE, None, None, None, exit_mode

    sl_dist = round(sl_mult * atr_h1, 2)
    tp_dist = round(tp_mult * atr_h1, 2)
    if chosen == SignalDirection.BUY:
        return chosen, round(pair.bid.close - sl_dist, 2), round(pair.bid.close + tp_dist, 2), atr_h1, exit_mode
    return chosen, round(pair.ask.close + sl_dist, 2), round(pair.bid.close - tp_dist, 2), atr_h1, exit_mode


def _fast_load_csv_pairs(bid_p: Path, ask_p: Path) -> list[MatchedBidAskCandle]:
    """Fast canonical BID/ASK loader for pre-validated CSVs using model_construct."""
    df_b = pd.read_csv(bid_p)
    df_a = pd.read_csv(ask_p)
    ts_col_b = "timestamp_utc" if "timestamp_utc" in df_b.columns else "timestamp"
    ts_col_a = "timestamp_utc" if "timestamp_utc" in df_a.columns else "timestamp"
    df_b["_ts"] = pd.to_datetime(df_b[ts_col_b], utc=True)
    df_a["_ts"] = pd.to_datetime(df_a[ts_col_a], utc=True)
    m = pd.merge(
        df_b[["_ts", "open", "high", "low", "close", "volume"]],
        df_a[["_ts", "open", "high", "low", "close", "volume"]],
        on="_ts",
        suffixes=("_b", "_a"),
    ).sort_values("_ts")

    pairs: list[MatchedBidAskCandle] = []
    ts_list = m["_ts"].dt.to_pydatetime()
    ob = m["open_b"].to_numpy()
    hb = m["high_b"].to_numpy()
    lb = m["low_b"].to_numpy()
    cb = m["close_b"].to_numpy()
    vb = m["volume_b"].to_numpy()
    oa = m["open_a"].to_numpy()
    ha = m["high_a"].to_numpy()
    la = m["low_a"].to_numpy()
    ca = m["close_a"].to_numpy()
    va = m["volume_a"].to_numpy()

    for i in range(len(m)):
        ts = ts_list[i]
        b_c = Candle.model_construct(
            symbol="XAUUSD",
            timeframe=CandleTimeframe.M1,
            timestamp_utc=ts,
            open=float(ob[i]),
            high=float(hb[i]),
            low=float(lb[i]),
            close=float(cb[i]),
            volume=float(vb[i]),
            is_closed=True,
            tick_count=1,
        )
        a_c = Candle.model_construct(
            symbol="XAUUSD",
            timeframe=CandleTimeframe.M1,
            timestamp_utc=ts,
            open=float(oa[i]),
            high=float(ha[i]),
            low=float(la[i]),
            close=float(ca[i]),
            volume=float(va[i]),
            is_closed=True,
            tick_count=1,
        )
        sp_o = max(0.0, round(float(oa[i]) - float(ob[i]), 4))
        sp_c = max(0.0, round(float(ca[i]) - float(cb[i]), 4))
        pairs.append(
            MatchedBidAskCandle.model_construct(
                timestamp_utc=ts,
                bid=b_c,
                ask=a_c,
                spread_open_usd=sp_o,
                spread_close_usd=sp_c,
                spread_open_points=round(sp_o * 100.0, 2),
                spread_close_points=round(sp_c * 100.0, 2),
            )
        )
    return pairs


def _fast_load_year_pairs(year: int) -> list[MatchedBidAskCandle]:
    """Loads a pre-validated research year CSV pair (2016-2025)."""
    bid_p, ask_p = DATASET_PATHS_BY_YEAR[year]
    return _fast_load_csv_pairs(bid_p, ask_p)


def run_phase_c_research(
    years: tuple[int, ...] = tuple(range(2016, 2026)),
    eval_start_year: int = 2017,
    output_dir: Path = DEFAULT_PHASE_C_OUTPUT_DIR,
) -> dict[str, Any]:
    for yr in years:
        assert_year_allowed_for_research(yr)

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    specs = build_phase_c_register()

    # Pass 1: Stream M1 2016..2025 once to aggregate continuous H1, H4, D1 bars & map timestamps
    logger.info("[Phase C] Pass 1: Aggregating continuous H1/H4/D1 bars across 2016-2025...")
    agg = HistoricalCandleAggregator(symbol="XAUUSD")
    h1_bars: list[Candle] = []
    h4_bars: list[Candle] = []
    d1_bars: list[SimpleNamespace] = []
    # Map (year, pair_idx) -> (h1_idx, h4_idx, d1_idx)
    events_by_year: dict[int, dict[int, tuple[int, int, int]]] = {yr: {} for yr in years}

    d1_date: Optional[str] = None
    d1_high = d1_low = d1_close = 0.0
    d1_count = 0

    for yr in years:
        print(f"[Phase C] Pass 1 loading {yr}...", flush=True)
        pairs = _fast_load_year_pairs(yr)
        yr_map = events_by_year[yr]
        for idx, pair in enumerate(pairs):
            ts = pair.timestamp_utc.astimezone(timezone.utc)
            d_str = ts.strftime("%Y-%m-%d")
            b = pair.bid
            if d1_date is None:
                d1_date, d1_high, d1_low, d1_close, d1_count = d_str, b.high, b.low, b.close, 1
            elif d_str != d1_date:
                if d1_count >= 600:
                    d1_bars.append(SimpleNamespace(high=d1_high, low=d1_low, close=d1_close))
                d1_date, d1_high, d1_low, d1_close, d1_count = d_str, b.high, b.low, b.close, 1
            else:
                if b.high > d1_high:
                    d1_high = b.high
                if b.low < d1_low:
                    d1_low = b.low
                d1_close = b.close
                d1_count += 1

            closed_h1_idx = -1
            for hc in agg.process_m1(pair.bid):
                if hc.timeframe == CandleTimeframe.H1:
                    h1_bars.append(hc)
                    closed_h1_idx = len(h1_bars) - 1
                elif hc.timeframe == CandleTimeframe.H4:
                    h4_bars.append(hc)

            if closed_h1_idx >= 200 and len(h4_bars) >= 50 and len(d1_bars) >= 200:
                yr_map[idx] = (closed_h1_idx, len(h4_bars) - 1, len(d1_bars) - 1)
        del pairs
        gc.collect()

    logger.info(f"[Phase C] Vectorized indicator snap computation: H1={len(h1_bars)}, H4={len(h4_bars)}, D1={len(d1_bars)}")
    h1_snaps = _compute_tf_snaps(h1_bars)
    h4_snaps = _compute_tf_snaps(h4_bars)
    d1_snaps = _compute_tf_snaps(d1_bars)

    # Prebuild PhaseCH1Point per year
    points_by_year: dict[int, dict[int, PhaseCH1Point]] = {}
    for yr in years:
        pts: dict[int, PhaseCH1Point] = {}
        for idx, (h1_i, h4_i, d1_i) in events_by_year[yr].items():
            win = h1_bars[max(0, h1_i - 20):h1_i]
            pts[idx] = PhaseCH1Point(
                year=yr,
                h1_bar=h1_bars[h1_i],
                prev_h1_bar=h1_bars[h1_i - 1],
                rec_high_20=max(x.high for x in win),
                rec_low_20=min(x.low for x in win),
                snap_h1=h1_snaps[h1_i],
                prev_snap_h1=h1_snaps[h1_i - 1],
                snap_h4=h4_snaps[h4_i],
                snap_d1=d1_snaps[d1_i],
                d1_ema200_prev10=d1_snaps[d1_i - 10].ema_200 if d1_i >= 10 else None,
            )
        points_by_year[yr] = pts

    # Pass 2: Simulate each variant continuously across eval_start_year..2025 (and 1.5x/2.0x friction)
    eval_years = [y for y in years if y >= eval_start_year]
    state_by_key: dict[tuple[str, float], dict[str, Any]] = {}
    for spec in specs:
        for mult in (1.0, 1.5, 2.0):
            bt_cfg = BacktestConfiguration(
                mode=BacktestMode.HISTORICAL_STRATEGY,
                initial_equity=spec.initial_equity,
                risk_per_trade_pct=0.5,
                max_daily_loss_pct=1.5,
                max_daily_trades=3,
                max_consecutive_losses=2,
                max_allowed_spread_points=80.0,
                commission_per_lot=round(5.0 * mult, 4),
                entry_slippage_points=round(5.0 * mult, 4),
                exit_slippage_points=round(5.0 * mult, 4),
                gap_slippage_points=round(10.0 * mult, 4),
            )
            cost_cfg = MarketCostConfig(
                commission_per_lot_round_turn=bt_cfg.commission_per_lot,
                entry_slippage_points=bt_cfg.entry_slippage_points,
                exit_slippage_points=bt_cfg.exit_slippage_points,
                gap_slippage_points=bt_cfg.gap_slippage_points,
            )
            state_by_key[(spec.variant_id, mult)] = {
                "spec": spec,
                "mult": mult,
                "bt_cfg": bt_cfg,
                "sim": BidAskIntrabarSimulator(cost_config=cost_cfg),
                "sizing": SimulationSizingModel(spec=XAUUSD_SPEC_UNVERIFIED),
                "eq": spec.initial_equity,
                "peak_eq": spec.initial_equity,
                "max_dd_pct": 0.0,
                "current_day": None,
                "day_start_eq": spec.initial_equity,
                "daily_trades": 0,
                "daily_pnl": 0.0,
                "consec_losses": 0,
                "daily_loss_tripped": False,
                "consec_paused": False,
                "pending_intent": None,
                "pending_meta": None,
                "active_exit_mode": "ATR_TRAIL_1R",
                "active_sl_dist": 0.0,
                "active_trail_dist": 0.0,
                "active_peak_fav": 0.0,
                "pnls_by_year": {str(y): [] for y in eval_years},
                "all_pnls": [],
                "all_dirs": [],
                "legs": [],
            }

    def _on_exit(st: dict[str, Any], res: BacktestTrade, yr: int) -> None:
        st["legs"].append(res)
        st["eq"] = round(st["eq"] + res.net_pnl, 2)
        st["daily_pnl"] = round(st["daily_pnl"] + res.net_pnl, 2)
        st["pnls_by_year"][str(yr)].append(res.net_pnl)
        st["all_pnls"].append(res.net_pnl)
        st["all_dirs"].append(res.direction)
        if res.net_pnl < 0:
            st["consec_losses"] += 1
            if st["consec_losses"] >= st["bt_cfg"].max_consecutive_losses:
                st["consec_paused"] = True
        else:
            st["consec_losses"] = 0

    for yr in eval_years:
        print(f"[Phase C] Pass 2 simulating {yr}...", flush=True)
        pairs = _fast_load_year_pairs(yr)
        yr_pts = points_by_year[yr]
        for idx, pair in enumerate(pairs):
            ts = pair.timestamp_utc.astimezone(timezone.utc)
            d_str = ts.strftime("%Y-%m-%d")
            pt = yr_pts.get(idx)

            for st in state_by_key.values():
                spec: PhaseCSpec = st["spec"]
                bt_cfg: BacktestConfiguration = st["bt_cfg"]
                sim: BidAskIntrabarSimulator = st["sim"]

                if d_str != st["current_day"]:
                    st["current_day"] = d_str
                    st["day_start_eq"] = st["eq"]
                    st["daily_trades"] = 0
                    st["daily_pnl"] = 0.0
                    st["consec_losses"] = 0
                    st["daily_loss_tripped"] = False
                    st["consec_paused"] = False

                if st["pending_intent"] is not None and not sim.has_active_trade:
                    if not st["daily_loss_tripped"] and not st["consec_paused"] and st["daily_trades"] < bt_cfg.max_daily_trades:
                        is_sp_ok, _ = SpreadFilter.evaluate(pair.spread_open_points, bt_cfg.max_allowed_spread_points)
                        if is_sp_ok:
                            pi: PendingOrderIntent = st["pending_intent"]
                            pm = st["pending_meta"]
                            sim.open_trade(
                                direction=pi.direction,
                                entry_candle=pair,
                                sl_price=pi.sl_price,
                                tp_price=pi.tp_price,
                                lots=pi.lots,
                                at_open=True,
                                signal_decision_time_utc=pi.signal_decision_time_utc,
                                order_eligibility_time_utc=pi.order_eligibility_time_utc,
                                decision_spread_points=pi.decision_spread_points,
                                prior_account_equity=st["eq"],
                            )
                            st["active_exit_mode"] = pm["exit_mode"]
                            st["active_sl_dist"] = round(spec.sl_atr_mult * pm["atr"], 2)
                            st["active_trail_dist"] = round(spec.trail_atr_mult * pm["atr"], 2)
                            st["active_peak_fav"] = float(pair.bid.open if pi.direction == "BUY" else pair.ask.open)
                            st["daily_trades"] += 1
                    st["pending_intent"] = None
                    st["pending_meta"] = None

                if sim.has_active_trade:
                    unreal = sim.calculate_unrealized_pnl(pair)
                    if -(st["daily_pnl"] + unreal) >= st["day_start_eq"] * 0.015:
                        closed = sim.close_trade_at_market(pair, exit_reason="DAILY_LOSS_LIMIT")
                        if closed:
                            _on_exit(st, closed, yr)
                        st["daily_loss_tripped"] = True
                    else:
                        closed = sim.evaluate_candle(pair)
                        if closed:
                            _on_exit(st, closed, yr)
                        elif st["active_exit_mode"] == "ATR_TRAIL_1R" and sim.has_active_trade:
                            t = sim._active_trade
                            if t.direction == "BUY":
                                st["active_peak_fav"] = max(st["active_peak_fav"], float(pair.bid.high))
                                if st["active_peak_fav"] >= t.benchmark_entry_price + st["active_sl_dist"]:
                                    t.sl_price = max(t.sl_price, round(t.entry_price, 2), round(st["active_peak_fav"] - st["active_trail_dist"], 2))
                            else:
                                st["active_peak_fav"] = min(st["active_peak_fav"], float(pair.ask.low))
                                if st["active_peak_fav"] <= t.benchmark_entry_price - st["active_sl_dist"]:
                                    t.sl_price = min(t.sl_price, round(t.entry_price, 2), round(st["active_peak_fav"] + st["active_trail_dist"], 2))

                unreal_now = sim.calculate_unrealized_pnl(pair) if sim.has_active_trade else 0.0
                tot_eq = round(st["eq"] + unreal_now, 2)
                if tot_eq > st["peak_eq"]:
                    st["peak_eq"] = tot_eq
                if st["peak_eq"] > 0:
                    dd_pct = round(((st["peak_eq"] - tot_eq) / st["peak_eq"]) * 100.0, 2)
                    if dd_pct > st["max_dd_pct"]:
                        st["max_dd_pct"] = dd_pct

                if pt is not None and not sim.has_active_trade and st["pending_intent"] is None:
                    if not st["daily_loss_tripped"] and not st["consec_paused"] and st["daily_trades"] < bt_cfg.max_daily_trades:
                        is_sp_ok, _ = SpreadFilter.evaluate(pair.spread_close_points, bt_cfg.max_allowed_spread_points)
                        if is_sp_ok:
                            sig_dir, sl_px, tp_px, atr_val, ex_mode = evaluate_phase_c_signal(spec, ts, pair, pt)
                            if sig_dir != SignalDirection.NO_TRADE and sl_px is not None and tp_px is not None and atr_val is not None:
                                sres = st["sizing"].calculate_lots(
                                    account_equity=st["eq"],
                                    entry_price=pair.bid.close,
                                    stop_loss_price=sl_px,
                                    direction=sig_dir.value,
                                    signal_spread_usd=pair.spread_close_usd,
                                    entry_slippage_usd=bt_cfg.entry_slippage_points * 0.01,
                                    exit_slippage_usd=bt_cfg.exit_slippage_points * 0.01,
                                    commission_per_lot=bt_cfg.commission_per_lot,
                                    risk_percentage=0.005,
                                    quote_to_account_rate=1.0,
                                )
                                if sres.is_approved:
                                    st["pending_meta"] = {"atr": atr_val, "exit_mode": ex_mode}
                                    st["pending_intent"] = PendingOrderIntent(
                                        direction=sig_dir.value,
                                        sl_price=sl_px,
                                        tp_price=tp_px,
                                        lots=sres.quantized_lots,
                                        signal_decision_time_utc=ts,
                                        order_eligibility_time_utc=ts,
                                        decision_spread_points=pair.spread_close_points,
                                    )
        del pairs
        gc.collect()

    # Compile summary metrics + multiple testing correction across all 6 variants
    combined_list: list[dict[str, Any]] = []
    variants_out: list[dict[str, Any]] = []

    for spec in specs:
        st1 = state_by_key[(spec.variant_id, 1.0)]
        st15 = state_by_key[(spec.variant_id, 1.5)]
        st20 = state_by_key[(spec.variant_id, 2.0)]
        pnls = st1["all_pnls"]
        n = len(pnls)
        w = [x for x in pnls if x > 0]
        l = [x for x in pnls if x < 0]
        npf = round(sum(w) / abs(sum(l)), 4) if l else (999.0 if w else 0.0)
        sr = float(np.mean(pnls) / np.std(pnls, ddof=1)) if n >= 3 and np.std(pnls, ddof=1) > 1e-12 else 0.0
        raw_p = round(max(1e-12, 1.0 - norm_cdf(sr * math.sqrt(n))), 6) if n >= 3 else 1.0
        combined_list.append({
            "variant_id": spec.variant_id,
            "trades": n,
            "net_pnl": round(sum(pnls), 2),
            "npf": npf,
            "expectancy": round(sum(pnls) / n, 2) if n else 0.0,
            "win_rate_pct": round((len(w) / n) * 100.0, 2) if n else 0.0,
            "max_dd_pct": st1["max_dd_pct"],
            "per_trade_sharpe": round(sr, 4),
            "raw_one_sided_p_value": raw_p,
            "trade_pnls": pnls,
        })

    mtc = apply_multiple_testing_correction(combined_list, alpha=0.05)
    mtc_by_id = {m["variant_id"]: m for m in mtc}

    for spec in specs:
        st1 = state_by_key[(spec.variant_id, 1.0)]
        st15 = state_by_key[(spec.variant_id, 1.5)]
        st20 = state_by_key[(spec.variant_id, 2.0)]
        by_year = {}
        for y in eval_years:
            yp = st1["pnls_by_year"][str(y)]
            yw = [x for x in yp if x > 0]
            yl = [x for x in yp if x < 0]
            ynpf = round(sum(yw) / abs(sum(yl)), 3) if yl else (999.0 if yw else 0.0)
            by_year[str(y)] = {
                "trades": len(yp),
                "net_pnl": round(sum(yp), 2),
                "npf": ynpf,
                "wr_pct": round((len(yw) / len(yp)) * 100.0, 1) if yp else 0.0,
            }
        pnls = st1["all_pnls"]
        boot = stationary_block_bootstrap(pnls, num_resamples=2000, seed=42) if len(pnls) >= 10 else {"is_valid": False}
        comb = next(c for c in combined_list if c["variant_id"] == spec.variant_id)
        variants_out.append({
            "spec": asdict(spec),
            "by_year": by_year,
            "combined": {k: v for k, v in comb.items() if k != "trade_pnls"},
            "friction_1_5x_net_pnl": round(sum(st15["all_pnls"]), 2),
            "friction_2_0x_net_pnl": round(sum(st20["all_pnls"]), 2),
            "multiple_testing": mtc_by_id[spec.variant_id],
            "bootstrap_95ci": boot,
        })

    payload = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "eval_years": eval_years,
        "sealed_2026_untouched": True,
        "variants": variants_out,
    }
    json_path = output_dir / "phase_c_research_report.json"
    md_path = output_dir / "phase_c_research_report.md"
    json_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    rows = []
    for v in variants_out:
        vid = v["spec"]["variant_id"]
        c = v["combined"]
        m = v["multiple_testing"]
        yr_cells = " | ".join(f"{v['by_year'][str(y)]['trades']}/${v['by_year'][str(y)]['net_pnl']:.0f}" for y in eval_years)
        rows.append(
            f"| `{vid}` | {yr_cells} | {c['trades']} (${c['net_pnl']:.0f}, NPF {c['npf']:.2f}, WR {c['win_rate_pct']:.1f}%, DD {c['max_dd_pct']:.1f}%) | "
            f"${v['friction_2_0x_net_pnl']:.0f} | {m['deflated_sharpe_ratio']:.3f} (`{m['dsr_significant_5pct']}`) | {m['bh_fdr_q_value']:.4f} (`{m['bh_significant_5pct']}`) |"
        )
    yr_hdr = " | ".join(str(y) for y in eval_years)
    yr_sep = " | ".join(":---" for _ in eval_years)
    md_text = f"""# Phase C Strategy Hardening & Portfolio Research (2017–2025, Zero 2026 Leakage)

- **Generated (UTC):** {payload['generated_at_utc']}
- **2026 Untouched OOS Sealed:** `True`

| Variant | {yr_hdr} | Combined (1.0x) | 2.0x Fric | DSR (>=0.95) | BH-FDR q (<=0.05) |
| :--- | {yr_sep} | :--- | :--- | :--- | :--- |
{chr(10).join(rows)}
"""
    md_path.write_text(md_text, encoding="utf-8")
    logger.info(f"[Phase C] Completed! Report saved to {md_path}")
    return payload


if __name__ == "__main__":
    run_phase_c_research()
