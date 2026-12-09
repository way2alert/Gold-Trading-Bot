"""
Candidate E: Low-Turnover H1/H4 Swing Strategy Research (Friction-Resilient).
Project: XAUUSD AI TRADER v2.1
Mode: STRICTLY OFFLINE RESEARCH / ZERO 2026 ACCESS

Hypothesis:
  Candidate C (24/7 H1 momentum) and Candidate D (M15 stops) suffered severe friction drag
  ($480-$1,675/yr) under Convention B spread + slippage + commission. Evaluating entries
  strictly at H1 closes after H1 pullback into H4/D1 trend with wider H1/H4 ATR stops
  cuts turnover (~40-90 trades/yr) and friction-to-risk ratio by 2-3x while preserving
  all Phase 4 risk limits and overnight swap accounting.
"""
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

DEFAULT_CANDIDATE_E_OUTPUT_DIR = PROJECT_ROOT / "data" / "historical" / "backtest_results" / "candidate_e_research"


@dataclass(frozen=True)
class CandidateESpec:
    """Pre-registered low-turnover H1/H4 swing hypothesis."""

    variant_id: str
    description: str
    require_d1_align: bool = False
    require_h4_align: bool = True
    h1_adx_min: float = 20.0
    sl_atr_mult: float = 2.0
    tp_atr_mult: float = 4.0
    trail_atr_mult: float = 2.0
    exit_mode: str = "ATR_TRAIL_1R"  # FIXED | BREAKEVEN_1R | ATR_TRAIL_1R
    session_start_utc: int = 7
    session_end_utc: int = 20
    allow_short: bool = True
    pullback_mode: str = "H1_EMA20"  # H1_EMA20 | H1_DONCHIAN_RECLAIM
    initial_equity: float = 10000.0


def build_candidate_e_register() -> list[CandidateESpec]:
    """Four parsimonious low-turnover swing architectures (zero parameter grid mining)."""
    return [
        CandidateESpec(
            variant_id="E1_H4_H1_PULLBACK_2ATR_TRAIL",
            description="H4 EMA20>EMA50 + H1 pullback to EMA20 + bullish/bearish H1 close (07-20 UTC), 2.0x H1 ATR SL + trail.",
            require_d1_align=False,
            require_h4_align=True,
            h1_adx_min=20.0,
            sl_atr_mult=2.0,
            tp_atr_mult=4.0,
            trail_atr_mult=2.0,
            exit_mode="ATR_TRAIL_1R",
        ),
        CandidateESpec(
            variant_id="E2_D1_H4_H1_PULLBACK_FIXED",
            description="D1 EMA20 + H4 EMA50 + H1 EMA20 pullback (07-20 UTC), 2.0x SL / 3.5x TP fixed.",
            require_d1_align=True,
            require_h4_align=True,
            h1_adx_min=18.0,
            sl_atr_mult=2.0,
            tp_atr_mult=3.5,
            exit_mode="FIXED",
        ),
        CandidateESpec(
            variant_id="E3_D1_H4_H1_PULLBACK_TRAIL",
            description="D1 EMA20 + H4 EMA50 + H1 EMA20 pullback (07-20 UTC), 2.2x H1 ATR SL + BE@1R + 2.0x ATR trail.",
            require_d1_align=True,
            require_h4_align=True,
            h1_adx_min=18.0,
            sl_atr_mult=2.2,
            tp_atr_mult=5.0,
            trail_atr_mult=2.0,
            exit_mode="ATR_TRAIL_1R",
        ),
        CandidateESpec(
            variant_id="E4_H4_DONCHIAN_RECLAIM_TRAIL",
            description="H4 trend + H1 20-bar breakout-pullback reclaim (07-19 UTC), 2.0x H1 ATR SL + trail.",
            require_d1_align=False,
            require_h4_align=True,
            h1_adx_min=20.0,
            sl_atr_mult=2.0,
            tp_atr_mult=4.5,
            trail_atr_mult=2.0,
            exit_mode="ATR_TRAIL_1R",
            session_end_utc=19,
            pullback_mode="H1_DONCHIAN_RECLAIM",
        ),
    ]


@dataclass(slots=True)
class H1SwingContext:
    """Zero-lookahead snapshot frozen at an H1 bar close."""

    h1_bar: Candle
    prev_h1_bar: Optional[Candle]
    h1_recent_high_20: float
    h1_recent_low_20: float
    snap_h1: TFBarSnap
    prev_snap_h1: Optional[TFBarSnap]
    snap_h4: Optional[TFBarSnap]
    snap_d1: Optional[TFBarSnap]


@dataclass
class H1SwingTape:
    year: int
    pairs: list[MatchedBidAskCandle]
    timestamps_utc: list[datetime]
    date_strs: list[str]
    h1_contexts_by_idx: dict[int, H1SwingContext]


def build_h1_swing_tape(pairs: list[MatchedBidAskCandle], year: int) -> H1SwingTape:
    """Builds zero-lookahead H1/H4/D1 swing tape using vectorized indicator arrays."""
    agg = HistoricalCandleAggregator(symbol="XAUUSD")
    timestamps: list[datetime] = []
    date_strs: list[str] = []

    from types import SimpleNamespace
    h1_bars: list[Candle] = []
    h4_bars: list[Candle] = []
    d1_bars: list[Any] = []
    h1_events: list[tuple[int, int, int, int]] = []

    d1_date: Optional[str] = None
    d1_high = d1_low = d1_close = 0.0
    d1_count = 0

    for idx, pair in enumerate(pairs):
        ts = pair.timestamp_utc.astimezone(timezone.utc)
        timestamps.append(ts)
        d_str = ts.strftime("%Y-%m-%d")
        date_strs.append(d_str)

        # Zero-lookahead UTC D1 bar: flush prior day strictly on new UTC date (>=600 M1 bars)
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

        if closed_h1_idx >= 200:
            h1_events.append((idx, closed_h1_idx, len(h4_bars) - 1, len(d1_bars) - 1))

    h1_snaps = _compute_tf_snaps(h1_bars)
    h4_snaps = _compute_tf_snaps(h4_bars)
    d1_snaps = _compute_tf_snaps(d1_bars)

    contexts: dict[int, H1SwingContext] = {}
    for idx, h1_i, h4_i, d1_i in h1_events:
        win_start = max(0, h1_i - 20)
        prior_window = h1_bars[win_start:h1_i]
        rec_hi = max(b.high for b in prior_window) if prior_window else h1_bars[h1_i].high
        rec_lo = min(b.low for b in prior_window) if prior_window else h1_bars[h1_i].low
        contexts[idx] = H1SwingContext(
            h1_bar=h1_bars[h1_i],
            prev_h1_bar=h1_bars[h1_i - 1] if h1_i > 0 else None,
            h1_recent_high_20=rec_hi,
            h1_recent_low_20=rec_lo,
            snap_h1=h1_snaps[h1_i],
            prev_snap_h1=h1_snaps[h1_i - 1] if h1_i > 0 else None,
            snap_h4=h4_snaps[h4_i] if h4_i >= 0 else None,
            snap_d1=d1_snaps[d1_i] if d1_i >= 0 else None,
        )

    return H1SwingTape(
        year=year,
        pairs=pairs,
        timestamps_utc=timestamps,
        date_strs=date_strs,
        h1_contexts_by_idx=contexts,
    )


def evaluate_candidate_e_signal(
    spec: CandidateESpec,
    ts_utc: datetime,
    pair: MatchedBidAskCandle,
    ctx: H1SwingContext,
) -> tuple[SignalDirection, Optional[float], Optional[float], Optional[float]]:
    """Evaluates low-turnover H1/H4 swing signal at an H1 bar close."""
    if not (spec.session_start_utc <= ts_utc.hour < spec.session_end_utc):
        return SignalDirection.NO_TRADE, None, None, None

    h1 = ctx.snap_h1
    ph1 = ctx.prev_snap_h1
    b_now = ctx.h1_bar
    b_prev = ctx.prev_h1_bar
    if ph1 is None or b_prev is None or h1.ema_20 is None or h1.ema_50 is None or h1.atr_14 is None or h1.adx_14 is None or h1.rsi_14 is None or ph1.rsi_14 is None:
        return SignalDirection.NO_TRADE, None, None, None

    atr_h1 = float(h1.atr_14)
    if atr_h1 <= 0 or float(h1.adx_14) < spec.h1_adx_min:
        return SignalDirection.NO_TRADE, None, None, None

    def _macro_ok(direction: SignalDirection) -> bool:
        if spec.require_h4_align:
            h4 = ctx.snap_h4
            if h4 is None or h4.ema_20 is None or h4.ema_50 is None:
                return False
            if direction == SignalDirection.BUY and not (h4.close > h4.ema_50 and h4.ema_20 > h4.ema_50):
                return False
            if direction == SignalDirection.SELL and not (h4.close < h4.ema_50 and h4.ema_20 < h4.ema_50):
                return False
        if spec.require_d1_align:
            d1 = ctx.snap_d1
            if d1 is None or d1.ema_20 is None:
                return False
            if direction == SignalDirection.BUY and d1.close <= d1.ema_20:
                return False
            if direction == SignalDirection.SELL and d1.close >= d1.ema_20:
                return False
        return True

    chosen = SignalDirection.NO_TRADE
    if spec.pullback_mode == "H1_EMA20":
        # BUY: macro trend UP, H1 EMA20 > EMA50, prior H1 dipped to/below EMA20 or RSI <= 48, current H1 closes > EMA20 bullish
        if _macro_ok(SignalDirection.BUY) and h1.ema_20 > h1.ema_50:
            dipped = b_prev.low <= (h1.ema_20 + 0.25 * atr_h1) or ph1.rsi_14 <= 48.0
            turned = b_now.close > h1.ema_20 and b_now.close > b_now.open and h1.rsi_14 > ph1.rsi_14 and 46.0 <= h1.rsi_14 <= 68.0
            if dipped and turned:
                chosen = SignalDirection.BUY

        if chosen == SignalDirection.NO_TRADE and spec.allow_short and _macro_ok(SignalDirection.SELL) and h1.ema_20 < h1.ema_50:
            rallied = b_prev.high >= (h1.ema_20 - 0.25 * atr_h1) or ph1.rsi_14 >= 52.0
            turned = b_now.close < h1.ema_20 and b_now.close < b_now.open and h1.rsi_14 < ph1.rsi_14 and 32.0 <= h1.rsi_14 <= 54.0
            if rallied and turned:
                chosen = SignalDirection.SELL

    elif spec.pullback_mode == "H1_DONCHIAN_RECLAIM":
        if _macro_ok(SignalDirection.BUY) and h1.ema_20 > h1.ema_50 and b_now.close > ctx.h1_recent_high_20 and b_prev.close <= ctx.h1_recent_high_20:
            chosen = SignalDirection.BUY
        elif spec.allow_short and _macro_ok(SignalDirection.SELL) and h1.ema_20 < h1.ema_50 and b_now.close < ctx.h1_recent_low_20 and b_prev.close >= ctx.h1_recent_low_20:
            chosen = SignalDirection.SELL

    if chosen == SignalDirection.NO_TRADE:
        return SignalDirection.NO_TRADE, None, None, None

    sl_dist = round(spec.sl_atr_mult * atr_h1, 2)
    tp_mult = 20.0 if spec.exit_mode == "ATR_TRAIL_1R" else spec.tp_atr_mult
    tp_dist = round(tp_mult * atr_h1, 2)
    if chosen == SignalDirection.BUY:
        return chosen, round(pair.bid.close - sl_dist, 2), round(pair.bid.close + tp_dist, 2), atr_h1
    return chosen, round(pair.ask.close + sl_dist, 2), round(pair.bid.close - tp_dist, 2), atr_h1


def run_candidate_e_on_tape(
    tape: H1SwingTape,
    spec: CandidateESpec,
    cost_multiplier: float = 1.0,
) -> dict[str, Any]:
    """Executes Candidate E on H1SwingTape under strict Convention B and Phase 4 risk controls."""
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
    pending_atr = 0.0
    active_sl_dist = 0.0
    active_trail_dist = 0.0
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
        d_str = tape.date_strs[idx]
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
                    active_sl_dist = round(spec.sl_atr_mult * pending_atr, 2)
                    active_trail_dist = round(spec.trail_atr_mult * pending_atr, 2)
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
                elif spec.exit_mode == "ATR_TRAIL_1R" and sim.has_active_trade:
                    t = sim._active_trade
                    if t.direction == "BUY":
                        active_peak_fav = max(active_peak_fav, float(pair.bid.high))
                        if active_peak_fav >= t.benchmark_entry_price + active_sl_dist:
                            t.sl_price = max(t.sl_price, round(t.entry_price, 2), round(active_peak_fav - active_trail_dist, 2))
                    else:
                        active_peak_fav = min(active_peak_fav, float(pair.ask.low))
                        if active_peak_fav <= t.benchmark_entry_price - active_sl_dist:
                            t.sl_price = min(t.sl_price, round(t.entry_price, 2), round(active_peak_fav + active_trail_dist, 2))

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

        if idx in tape.h1_contexts_by_idx and not sim.has_active_trade and pending_intent is None:
            if not daily_loss_tripped and not consec_paused and daily_trades < bt_cfg.max_daily_trades:
                is_sp_ok, _ = SpreadFilter.evaluate(pair.spread_close_points, bt_cfg.max_allowed_spread_points)
                if is_sp_ok:
                    ctx = tape.h1_contexts_by_idx[idx]
                    direction, sl_price, tp_price, atr_val = evaluate_candidate_e_signal(spec, ts, pair, ctx)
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
                            pending_atr = atr_val
                            pending_intent = PendingOrderIntent(
                                direction=direction.value,
                                sl_price=sl_price,
                                tp_price=tp_price,
                                lots=sizing_res.quantized_lots,
                                signal_decision_time_utc=ts,
                                order_eligibility_time_utc=ts,
                                decision_spread_points=pair.spread_close_points,
                            )

    if sim.has_active_trade and tape.pairs:
        closed = sim.close_trade_at_market(tape.pairs[-1], exit_reason="END_OF_BACKTEST")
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

    buy_pnls = [p for p, d in zip(pnls, dirs) if d == "BUY"]
    sell_pnls = [p for p, d in zip(pnls, dirs) if d == "SELL"]
    return {
        "variant_id": spec.variant_id,
        "trades": n,
        "net_pnl": net_pnl,
        "gross_pnl": round(sum(t.gross_pnl for t in legs), 2),
        "total_friction": round(sum(t.total_friction for t in legs), 2),
        "total_swap": round(sum(t.swap for t in legs), 2),
        "npf": npf,
        "expectancy": round(net_pnl / n, 2) if n else 0.0,
        "win_rate_pct": round((len(wins) / n) * 100.0, 2) if n else 0.0,
        "max_dd_pct": max_dd_pct,
        "buy_trades": len(buy_pnls),
        "buy_net_pnl": round(sum(buy_pnls), 2),
        "sell_trades": len(sell_pnls),
        "sell_net_pnl": round(sum(sell_pnls), 2),
        "per_trade_sharpe": round(sr, 4),
        "raw_one_sided_p_value": raw_p,
        "trade_pnls": pnls,
    }


def run_candidate_e_research(
    years: tuple[int, ...] = (2024, 2025),
    output_dir: Path = DEFAULT_CANDIDATE_E_OUTPUT_DIR,
) -> dict[str, Any]:
    for yr in years:
        assert_year_allowed_for_research(yr)

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    variants = build_candidate_e_register()

    by_variant_year: dict[str, dict[str, Any]] = {v.variant_id: {} for v in variants}
    combined_pnls: dict[str, list[float]] = {v.variant_id: [] for v in variants}
    stress_by_variant: dict[str, dict[str, dict[str, Any]]] = {v.variant_id: {"1.5x": {}, "2.0x": {}} for v in variants}

    for yr in years:
        bid_p, ask_p = DATASET_PATHS_BY_YEAR[yr]
        logger.info(f"[Candidate E Research] Loading year {yr} (low-RAM single-year streaming)...")
        pairs, _ = HistoricalDataLoader.load_bid_ask_pairs(
            bid_source=bid_p,
            ask_source=ask_p,
            symbol="XAUUSD",
            timeframe=CandleTimeframe.M1,
            timestamp_convention=TimestampConvention.START_OF_BAR,
            required_h1_warmup=200,
            dataset_identifier=f"XAUUSD_{yr}_CANDIDATE_E",
            max_candles=1_000_000,
        )
        tape = build_h1_swing_tape(pairs, year=yr)
        for spec in variants:
            res = run_candidate_e_on_tape(tape, spec, cost_multiplier=1.0)
            by_variant_year[spec.variant_id][str(yr)] = {k: v for k, v in res.items() if k != "trade_pnls"}
            combined_pnls[spec.variant_id].extend(res["trade_pnls"])
            for mult_label, mult_val in (("1.5x", 1.5), ("2.0x", 2.0)):
                sres = run_candidate_e_on_tape(tape, spec, cost_multiplier=mult_val)
                stress_by_variant[spec.variant_id][mult_label][str(yr)] = {
                    "net_pnl": sres["net_pnl"],
                    "npf": sres["npf"],
                    "trades": sres["trades"],
                }
        del tape, pairs
        gc.collect()

    combined_list: list[dict[str, Any]] = []
    for spec in variants:
        pnls = combined_pnls[spec.variant_id]
        n = len(pnls)
        w = [x for x in pnls if x > 0]
        l = [x for x in pnls if x < 0]
        npf = round(sum(w) / abs(sum(l)), 4) if l else (999.0 if w else 0.0)
        sr = float(np.mean(pnls) / np.std(pnls, ddof=1)) if n >= 3 and np.std(pnls, ddof=1) > 1e-12 else 0.0
        raw_p = round(max(1e-12, 1.0 - norm_cdf(sr * math.sqrt(n))), 6) if n >= 3 else 1.0
        combined_list.append(
            {
                "variant_id": spec.variant_id,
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

    mtc = apply_multiple_testing_correction(combined_list, alpha=0.05)
    mtc_by_id = {m["variant_id"]: m for m in mtc}

    boot_by_id: dict[str, Any] = {}
    for spec in variants:
        pnls = combined_pnls[spec.variant_id]
        boot_by_id[spec.variant_id] = (
            stationary_block_bootstrap(pnls, num_resamples=2000, seed=42)
            if len(pnls) >= 10
            else {"is_valid": False}
        )

    payload = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "years_evaluated": list(years),
        "sealed_2026_untouched": True,
        "variants": [
            {
                "spec": asdict(v),
                "by_year": by_variant_year[v.variant_id],
                "friction_stress": stress_by_variant[v.variant_id],
                "bootstrap_95ci": boot_by_id[v.variant_id],
                "combined": {k: val for k, val in next(c for c in combined_list if c["variant_id"] == v.variant_id).items() if k != "trade_pnls"},
                "multiple_testing": mtc_by_id[v.variant_id],
            }
            for v in variants
        ],
    }
    json_path = output_dir / "candidate_e_research_report.json"
    md_path = output_dir / "candidate_e_research_report.md"
    json_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    yrs = payload["years_evaluated"]
    rows = []
    for item in payload["variants"]:
        vid = item["spec"]["variant_id"]
        yr_cells = " | ".join(
            f"{item['by_year'][str(y)]['trades']} (${item['by_year'][str(y)]['net_pnl']:.0f}, gross ${item['by_year'][str(y)]['gross_pnl']:.0f}, fric ${item['by_year'][str(y)]['total_friction']:.0f}, NPF {item['by_year'][str(y)]['npf']:.2f})"
            for y in yrs
        )
        c = item["combined"]
        m = item["multiple_testing"]
        rows.append(
            f"| `{vid}` | {yr_cells} | {c['trades']} (${c['net_pnl']:.0f}, NPF {c['npf']:.2f}, WR {c['win_rate_pct']:.1f}%) | "
            f"{m['deflated_sharpe_ratio']:.3f} (`{m['dsr_significant_5pct']}`) | {m['bh_fdr_q_value']:.4f} (`{m['bh_significant_5pct']}`) |"
        )
    yr_cols = " | ".join(str(y) for y in yrs)
    sep_cols = " | ".join(":---" for _ in yrs)
    md_text = f"""# Candidate E Low-Turnover H1/H4 Swing Research (Zero 2026 Leakage)

- **Generated (UTC):** {payload["generated_at_utc"]}
- **Years Evaluated:** `{yrs}`
- **2026 Untouched OOS Sealed:** `{payload["sealed_2026_untouched"]}`

| Variant | {yr_cols} | Combined | DSR (>=0.95) | BH-FDR q (<=0.05) |
| :--- | {sep_cols} | :--- | :--- | :--- |
{chr(10).join(rows)}
"""
    md_path.write_text(md_text, encoding="utf-8")
    payload["report_paths"] = {"json": str(json_path), "markdown": str(md_path)}
    return payload


if __name__ == "__main__":
    run_candidate_e_research()
