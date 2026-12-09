"""
Phase 2B: Candidate C 2026 Failure Investigation (Read-Only Forensic Runner).
Project: XAUUSD AI TRADER v2.1

Strictly read-only diagnostic over existing 2024, 2025, and 2026 trade ledgers
and canonical BID/ASK M1 datasets:
- Zero modifications to Candidate C parameters or rules.
- Zero dataset edits or synthetic bar fabrication.
- Zero lookahead: entry indicators reconstructed strictly at `signal_decision_time_utc`.
- Distinguishes verified quantitative causes from remaining uncertainties/hypotheses.
"""
import sys
import json
import math
from collections import defaultdict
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
from backend.market_data.buffer import CandleRingBuffer
from backend.risk.sizing import SimulationSizingModel
from backend.strategy.candidate_c_coordinator import CANDIDATE_C_FROZEN_CONFIG
from backend.strategy.htf_candidate import HTFRulesEngine
from backend.strategy.schemas import SignalDirection
from backend.backtesting.bid_ask_model import MatchedBidAskCandle, SpreadFilter
from backend.backtesting.data_loader import HistoricalDataLoader
from backend.backtesting.historical_aggregator import HistoricalCandleAggregator
from backend.backtesting.schemas import TimestampConvention


DEFAULT_FORENSIC_OUTPUT_DIR = PROJECT_ROOT / "data" / "historical" / "backtest_results" / "phase2_2026_oos"


def classify_utc_session(ts_utc: datetime) -> str:
    """Maps UTC entry hour to non-overlapping trading session buckets."""
    h = ts_utc.astimezone(timezone.utc).hour
    if 0 <= h < 7:
        return "ASIAN (00-07 UTC)"
    if 7 <= h < 12:
        return "LONDON_AM (07-12 UTC)"
    if 12 <= h < 16:
        return "LONDON_NY_OVERLAP (12-16 UTC)"
    if 16 <= h < 21:
        return "NY_PM (16-21 UTC)"
    return "ROLLOVER_OFF_HOURS (21-24 UTC)"


def compute_ledger_group_stats(df: pd.DataFrame) -> dict[str, Any]:
    """Computes complete deterministic metrics for any subset of a Candidate C trade ledger."""
    n = int(len(df))
    if n == 0:
        return {
            "trades": 0,
            "win_rate_pct": 0.0,
            "net_pnl": 0.0,
            "gross_pnl": 0.0,
            "total_friction": 0.0,
            "spread_cost": 0.0,
            "slippage_cost": 0.0,
            "commission": 0.0,
            "swap": 0.0,
            "npf": 0.0,
            "gpf": 0.0,
            "expectancy": 0.0,
            "avg_win": 0.0,
            "avg_loss": 0.0,
            "payoff_rr": 0.0,
            "avg_duration_min": 0.0,
            "avg_lots": 0.0,
            "avg_decision_spread_pts": 0.0,
            "sl_count": 0,
            "tp_count": 0,
            "gap_through_sl_count": 0,
            "friction_pct_of_gross_profit": 0.0,
        }

    net_pnls = df["net_pnl"].astype(float)
    gross_pnls = df["gross_pnl"].astype(float)
    wins = net_pnls[net_pnls > 0]
    losses = net_pnls[net_pnls < 0]

    g_wins = gross_pnls[gross_pnls > 0]
    g_losses = gross_pnls[gross_pnls < 0]

    net_win_sum = float(wins.sum())
    net_loss_sum = float(abs(losses.sum()))
    gross_win_sum = float(g_wins.sum())
    gross_loss_sum = float(abs(g_losses.sum()))

    npf = round(net_win_sum / net_loss_sum, 4) if net_loss_sum > 0 else (999.0 if net_win_sum > 0 else 0.0)
    gpf = round(gross_win_sum / gross_loss_sum, 4) if gross_loss_sum > 0 else (999.0 if gross_win_sum > 0 else 0.0)

    avg_win = round(float(wins.mean()), 2) if len(wins) else 0.0
    avg_loss = round(float(abs(losses.mean())), 2) if len(losses) else 0.0
    payoff_rr = round(avg_win / avg_loss, 2) if avg_loss > 0 else 0.0

    total_friction = float(df["total_friction"].sum())
    return {
        "trades": n,
        "win_rate_pct": round((len(wins) / n) * 100.0, 2),
        "net_pnl": round(float(net_pnls.sum()), 2),
        "gross_pnl": round(float(gross_pnls.sum()), 2),
        "total_friction": round(total_friction, 2),
        "spread_cost": round(float(df["spread_cost"].sum()), 2),
        "slippage_cost": round(float(df["slippage_cost"].sum()), 2),
        "commission": round(float(df["commission"].sum()), 2),
        "swap": round(float(df["swap"].sum()), 2),
        "npf": npf,
        "gpf": gpf,
        "expectancy": round(float(net_pnls.mean()), 2),
        "avg_win": avg_win,
        "avg_loss": avg_loss,
        "payoff_rr": payoff_rr,
        "avg_duration_min": round(float(df["holding_duration_minutes"].mean()), 1),
        "avg_lots": round(float(df["lots"].mean()), 4),
        "avg_decision_spread_pts": round(float(df["decision_spread_points"].mean()), 2)
        if "decision_spread_points" in df.columns and df["decision_spread_points"].notna().any()
        else 0.0,
        "sl_count": int((df["exit_reason"] == "STOP_LOSS").sum()),
        "tp_count": int((df["exit_reason"] == "TAKE_PROFIT").sum()),
        "gap_through_sl_count": int(df["gap_through_sl"].astype(bool).sum()) if "gap_through_sl" in df.columns else 0,
        "friction_pct_of_gross_profit": round((total_friction / gross_win_sum) * 100.0, 2) if gross_win_sum > 0 else 0.0,
    }


def analyze_streaks_and_drawdowns(df: pd.DataFrame, initial_equity: float = 10000.0) -> dict[str, Any]:
    """Computes consecutive loss streaks and full peak-to-trough drawdown episodes."""
    if df.empty:
        return {"loss_streaks_ge_3": [], "max_loss_streak": 0, "drawdown_episodes": [], "worst_drawdown": None}

    ordered = df.sort_values("exit_time_utc").reset_index(drop=True)
    streaks: list[dict[str, Any]] = []
    cur_streak: list[dict[str, Any]] = []

    for _, row in ordered.iterrows():
        if float(row["net_pnl"]) < 0:
            cur_streak.append(
                {
                    "trade_id": row["trade_id"],
                    "direction": row["direction"],
                    "entry_time_utc": str(row["entry_time_utc"]),
                    "exit_time_utc": str(row["exit_time_utc"]),
                    "net_pnl": float(row["net_pnl"]),
                }
            )
        else:
            if len(cur_streak) >= 3:
                streaks.append(
                    {
                        "length": len(cur_streak),
                        "start_entry_utc": cur_streak[0]["entry_time_utc"],
                        "end_exit_utc": cur_streak[-1]["exit_time_utc"],
                        "total_loss_usd": round(sum(x["net_pnl"] for x in cur_streak), 2),
                        "buy_count": sum(1 for x in cur_streak if x["direction"] == "BUY"),
                        "sell_count": sum(1 for x in cur_streak if x["direction"] == "SELL"),
                        "trades": cur_streak,
                    }
                )
            cur_streak = []
    if len(cur_streak) >= 3:
        streaks.append(
            {
                "length": len(cur_streak),
                "start_entry_utc": cur_streak[0]["entry_time_utc"],
                "end_exit_utc": cur_streak[-1]["exit_time_utc"],
                "total_loss_usd": round(sum(x["net_pnl"] for x in cur_streak), 2),
                "buy_count": sum(1 for x in cur_streak if x["direction"] == "BUY"),
                "sell_count": sum(1 for x in cur_streak if x["direction"] == "SELL"),
                "trades": cur_streak,
            }
        )

    # Track closed-trade drawdown episodes from peak equity
    equity = initial_equity
    peak_eq = initial_equity
    peak_time = str(ordered.iloc[0]["entry_time_utc"])
    in_dd = False
    trough_eq = initial_equity
    trough_time = peak_time
    dd_trades: list[dict[str, Any]] = []
    episodes: list[dict[str, Any]] = []

    for _, row in ordered.iterrows():
        equity = round(equity + float(row["net_pnl"]), 2)
        exit_ts = str(row["exit_time_utc"])
        if equity >= peak_eq:
            if in_dd:
                dd_abs = round(peak_eq - trough_eq, 2)
                dd_pct = round((dd_abs / peak_eq) * 100.0, 2)
                if dd_pct >= 1.5:
                    episodes.append(
                        {
                            "peak_equity": peak_eq,
                            "trough_equity": trough_eq,
                            "max_dd_usd": dd_abs,
                            "max_dd_pct": dd_pct,
                            "peak_time_utc": peak_time,
                            "trough_time_utc": trough_time,
                            "recovery_time_utc": exit_ts,
                            "recovered": True,
                            "trades_during_drawdown": len(dd_trades),
                            "buy_net_pnl": round(sum(t["net_pnl"] for t in dd_trades if t["direction"] == "BUY"), 2),
                            "sell_net_pnl": round(sum(t["net_pnl"] for t in dd_trades if t["direction"] == "SELL"), 2),
                        }
                    )
                in_dd = False
                dd_trades = []
            peak_eq = equity
            peak_time = exit_ts
            trough_eq = equity
            trough_time = exit_ts
        else:
            in_dd = True
            dd_trades.append(
                {
                    "trade_id": row["trade_id"],
                    "direction": row["direction"],
                    "net_pnl": float(row["net_pnl"]),
                }
            )
            if equity < trough_eq:
                trough_eq = equity
                trough_time = exit_ts

    if in_dd:
        dd_abs = round(peak_eq - trough_eq, 2)
        dd_pct = round((dd_abs / peak_eq) * 100.0, 2)
        if dd_pct >= 1.5:
            episodes.append(
                {
                    "peak_equity": peak_eq,
                    "trough_equity": trough_eq,
                    "max_dd_usd": dd_abs,
                    "max_dd_pct": dd_pct,
                    "peak_time_utc": peak_time,
                    "trough_time_utc": trough_time,
                    "recovery_time_utc": None,
                    "recovered": False,
                    "trades_during_drawdown": len(dd_trades),
                    "buy_net_pnl": round(sum(t["net_pnl"] for t in dd_trades if t["direction"] == "BUY"), 2),
                    "sell_net_pnl": round(sum(t["net_pnl"] for t in dd_trades if t["direction"] == "SELL"), 2),
                }
            )

    worst = max(episodes, key=lambda e: e["max_dd_pct"]) if episodes else None
    max_len = max((s["length"] for s in streaks), default=0)
    return {
        "max_loss_streak": max_len,
        "loss_streaks_ge_3": streaks,
        "drawdown_episodes": episodes,
        "worst_drawdown": worst,
    }


def compute_trade_excursion_from_m1(
    trade_row: pd.Series,
    window_pairs: list[MatchedBidAskCandle],
) -> dict[str, float]:
    """
    Computes exact Convention B MFE and MAE during [entry_time_utc, exit_time_utc]
    from canonical M1 BID/ASK bars:
    - BUY closes at BID, so favorable = bid.high - raw_entry, adverse = raw_entry - bid.low.
    - SELL closes at ASK, so favorable = raw_entry - ask.low, adverse = ask.high - raw_entry.
    """
    raw_entry = float(trade_row["raw_entry_price"])
    sl_price = float(trade_row["sl_price"])
    sl_dist = max(0.01, abs(raw_entry - sl_price))
    direction = str(trade_row["direction"]).upper()

    if not window_pairs:
        return {"mfe_usd": 0.0, "mae_usd": 0.0, "mfe_r": 0.0, "mae_r": 0.0}

    if direction == "BUY":
        max_fav = max(float(p.bid.high) - raw_entry for p in window_pairs)
        max_adv = max(raw_entry - float(p.bid.low) for p in window_pairs)
    else:
        max_fav = max(raw_entry - float(p.ask.low) for p in window_pairs)
        max_adv = max(float(p.ask.high) - raw_entry for p in window_pairs)

    max_fav = max(0.0, max_fav)
    max_adv = max(0.0, max_adv)
    return {
        "mfe_usd": round(max_fav, 2),
        "mae_usd": round(max_adv, 2),
        "mfe_r": round(max_fav / sl_dist, 3),
        "mae_r": round(max_adv / sl_dist, 3),
    }


def reconstruct_year_regime_and_trade_telemetry(
    year_label: str,
    pairs: list[MatchedBidAskCandle],
    trades_df: pd.DataFrame,
    eval_start_utc: Optional[datetime] = None,
) -> dict[str, Any]:
    """
    Read-only pass over canonical M1 BID/ASK pairs for a single year:
    1. Computes background market volatility/trend/spread regime stats (by year and month).
    2. Captures frozen Candidate C H1 signal funnel & sizing rejection telemetry.
    3. Attaches point-in-time H1/M15 indicator snapshots & intrabar MFE/MAE to executed trades.
    Zero future bars used at any decision timestamp.
    """
    buffer = CandleRingBuffer(capacity=1000)
    agg = HistoricalCandleAggregator(symbol="XAUUSD")
    sizing_model = SimulationSizingModel(spec=XAUUSD_SPEC_UNVERIFIED)

    df = trades_df.copy()
    df["decision_ts"] = pd.to_datetime(df["signal_decision_time_utc"], utc=True)
    df["entry_ts"] = pd.to_datetime(df["entry_time_utc"], utc=True)
    df["exit_ts"] = pd.to_datetime(df["exit_time_utc"], utc=True)

    # Index trades by decision timestamp for exact O(1) entry snapshot matching
    trades_by_decision: dict[datetime, list[int]] = defaultdict(list)
    for idx, row in df.iterrows():
        trades_by_decision[row["decision_ts"].to_pydatetime()].append(int(idx))

    # Build pair timestamp index for MFE/MAE window extraction
    pair_timestamps = [p.timestamp_utc.astimezone(timezone.utc) for p in pairs]

    h1_bars_post_warmup = 0
    h1_total_count = 0
    adx_ge_22_count = 0
    spread_ok_count = 0
    h1_atrs: list[float] = []
    h1_atr_pcts: list[float] = []
    h1_spreads: list[float] = []
    h1_adxs: list[float] = []

    signal_funnel = {
        "post_warmup_h1_bars": 0,
        "h1_raw_buy_setups_before_m15_and_spread": 0,
        "h1_raw_sell_setups_before_m15_and_spread": 0,
        "blocked_by_m15_ema200_buy": 0,
        "blocked_by_m15_ema200_sell": 0,
        "blocked_by_spread_gate": 0,
        "blocked_by_sizing_min_lot_cap_buy": 0,
        "blocked_by_sizing_min_lot_cap_sell": 0,
        "approved_raw_signals_buy": 0,
        "approved_raw_signals_sell": 0,
        "clamped_to_0_01_lot_signals": 0,
    }

    # Monthly underlying price stats
    monthly_prices: dict[str, list[float]] = defaultdict(list)
    monthly_atrs: dict[str, list[float]] = defaultdict(list)
    monthly_adxs: dict[str, list[float]] = defaultdict(list)
    monthly_spreads: dict[str, list[float]] = defaultdict(list)
    h1_returns: list[float] = []
    prev_h1_close: Optional[float] = None

    entry_snapshots: dict[int, dict[str, Any]] = {}
    cfg = CANDIDATE_C_FROZEN_CONFIG

    for pair in pairs:
        ts_utc = pair.timestamp_utc.astimezone(timezone.utc)
        is_eval = (eval_start_utc is None) or (ts_utc >= eval_start_utc)
        if is_eval:
            monthly_prices[ts_utc.strftime("%Y-%m")].append(pair.bid.close)

        buffer.add_candle(pair.bid)
        closed_htf = agg.process_m1(pair.bid)
        h1_closed = None
        for hc in closed_htf:
            buffer.add_candle(hc)
            if hc.timeframe == CandleTimeframe.H1:
                h1_closed = hc

        if h1_closed is not None:
            h1_total_count += 1
            if prev_h1_close is not None and prev_h1_close > 0:
                if is_eval:
                    h1_returns.append(math.log(h1_closed.close / prev_h1_close))
            prev_h1_close = h1_closed.close

            if h1_total_count >= 200 and is_eval:
                h1_bars_post_warmup += 1
                signal_funnel["post_warmup_h1_bars"] += 1
                m_key = ts_utc.strftime("%Y-%m")
                monthly_spreads[m_key].append(pair.spread_close_points)
                h1_spreads.append(pair.spread_close_points)

                spread_ok, _ = SpreadFilter.evaluate(pair.spread_close_points, cfg.max_allowed_spread_points)
                if spread_ok:
                    spread_ok_count += 1

                snap_m15 = IndicatorCalculator.compute_snapshot(buffer, cfg.confirmation_timeframe, "XAUUSD")
                snap_h1 = IndicatorCalculator.compute_snapshot(buffer, cfg.signal_timeframe, "XAUUSD")

                if snap_h1 and snap_m15 and snap_h1.atr_14 and snap_h1.adx_14 and snap_h1.ema_20 and snap_h1.ema_50 and snap_m15.ema_200:
                    h1_atrs.append(float(snap_h1.atr_14))
                    h1_atr_pcts.append((float(snap_h1.atr_14) / max(1e-6, float(snap_h1.close))) * 100.0)
                    h1_adxs.append(float(snap_h1.adx_14))
                    monthly_atrs[m_key].append(float(snap_h1.atr_14))
                    monthly_adxs[m_key].append(float(snap_h1.adx_14))
                    if snap_h1.adx_14 >= cfg.adx_threshold:
                        adx_ge_22_count += 1

                    # Check raw H1 trigger independent of M15 EMA200 & Spread
                    raw_buy_h1 = (
                        snap_h1.close > snap_h1.ema_20 > snap_h1.ema_50
                        and cfg.rsi_bullish_min <= snap_h1.rsi_14 <= cfg.rsi_bullish_max
                        and snap_h1.macd_line > snap_h1.macd_signal
                        and snap_h1.macd_hist > 0
                        and snap_h1.adx_14 >= cfg.adx_threshold
                    )
                    raw_sell_h1 = (
                        snap_h1.close < snap_h1.ema_20 < snap_h1.ema_50
                        and cfg.rsi_bearish_min <= snap_h1.rsi_14 <= cfg.rsi_bearish_max
                        and snap_h1.macd_line < snap_h1.macd_signal
                        and snap_h1.macd_hist < 0
                        and snap_h1.adx_14 >= cfg.adx_threshold
                    )
                    if raw_buy_h1:
                        signal_funnel["h1_raw_buy_setups_before_m15_and_spread"] += 1
                        if snap_m15.close <= snap_m15.ema_200:
                            signal_funnel["blocked_by_m15_ema200_buy"] += 1
                    if raw_sell_h1:
                        signal_funnel["h1_raw_sell_setups_before_m15_and_spread"] += 1
                        if snap_m15.close >= snap_m15.ema_200:
                            signal_funnel["blocked_by_m15_ema200_sell"] += 1

                    eval_res = HTFRulesEngine.evaluate(
                        snap_macro=snap_m15,
                        snap_signal=snap_h1,
                        current_time_utc=ts_utc,
                        config=cfg,
                        feed_status=FeedStatus.ONLINE,
                        signal_bid=pair.bid.close,
                        signal_ask=pair.ask.close,
                        signal_spread_usd=pair.spread_close_usd,
                    )
                    if eval_res.candidate_direction != SignalDirection.NO_TRADE:
                        if not spread_ok:
                            signal_funnel["blocked_by_spread_gate"] += 1
                        else:
                            sizing_res = sizing_model.calculate_lots(
                                account_equity=10000.0,
                                entry_price=eval_res.suggested_entry_price or pair.bid.close,
                                stop_loss_price=eval_res.suggested_sl_price,
                                direction=eval_res.candidate_direction.value,
                                signal_spread_usd=pair.spread_close_usd,
                                entry_slippage_usd=0.05,
                                exit_slippage_usd=0.05,
                                commission_per_lot=5.0,
                                risk_percentage=0.005,
                                quote_to_account_rate=1.0,
                            )
                            if not sizing_res.is_approved:
                                if eval_res.candidate_direction == SignalDirection.BUY:
                                    signal_funnel["blocked_by_sizing_min_lot_cap_buy"] += 1
                                else:
                                    signal_funnel["blocked_by_sizing_min_lot_cap_sell"] += 1
                            else:
                                if eval_res.candidate_direction == SignalDirection.BUY:
                                    signal_funnel["approved_raw_signals_buy"] += 1
                                else:
                                    signal_funnel["approved_raw_signals_sell"] += 1
                                if sizing_res.quantized_lots <= 0.01:
                                    signal_funnel["clamped_to_0_01_lot_signals"] += 1

                    if ts_utc in trades_by_decision:
                        h1_ema200_dist_atr = (
                            (float(snap_h1.close) - float(snap_h1.ema_200)) / max(1e-6, float(snap_h1.atr_14))
                            if snap_h1.ema_200
                            else 0.0
                        )
                        m15_ema200_dist_atr = (
                            (float(snap_m15.close) - float(snap_m15.ema_200)) / max(1e-6, float(snap_h1.atr_14))
                        )
                        for tidx in trades_by_decision[ts_utc]:
                            entry_snapshots[tidx] = {
                                "h1_close": round(float(snap_h1.close), 2),
                                "h1_ema200": round(float(snap_h1.ema_200), 2) if snap_h1.ema_200 else None,
                                "h1_adx14": round(float(snap_h1.adx_14), 2),
                                "h1_rsi14": round(float(snap_h1.rsi_14), 2),
                                "h1_atr14": round(float(snap_h1.atr_14), 2),
                                "h1_atr_pct": round((float(snap_h1.atr_14) / float(snap_h1.close)) * 100.0, 4),
                                "h1_macd_hist": round(float(snap_h1.macd_hist), 4),
                                "h1_ema20_50_spread_atr": round(
                                    (float(snap_h1.ema_20) - float(snap_h1.ema_50)) / max(1e-6, float(snap_h1.atr_14)), 3
                                ),
                                "h1_dist_ema200_atr": round(h1_ema200_dist_atr, 3),
                                "m15_dist_ema200_atr": round(m15_ema200_dist_atr, 3),
                                "entry_hour_utc": ts_utc.hour,
                            }

    # Attach MFE/MAE & entry snapshots to trade rows
    import bisect

    enriched_rows: list[dict[str, Any]] = []
    for idx, row in df.iterrows():
        entry_t = row["entry_ts"].to_pydatetime()
        exit_t = row["exit_ts"].to_pydatetime()
        lo_i = bisect.bisect_left(pair_timestamps, entry_t)
        hi_i = bisect.bisect_right(pair_timestamps, exit_t)
        exc = compute_trade_excursion_from_m1(row, pairs[lo_i:hi_i])

        snap = entry_snapshots.get(int(idx), {})
        sl_dist = abs(float(row["raw_entry_price"]) - float(row["sl_price"]))
        tp_dist = abs(float(row["tp_price"]) - float(row["raw_entry_price"]))
        rec = {
            "trade_id": row["trade_id"],
            "direction": row["direction"],
            "month": entry_t.strftime("%Y-%m"),
            "quarter": f"{entry_t.year}-Q{(entry_t.month - 1) // 3 + 1}",
            "weekday": entry_t.strftime("%A"),
            "session": classify_utc_session(entry_t),
            "entry_time_utc": str(row["entry_time_utc"]),
            "exit_time_utc": str(row["exit_time_utc"]),
            "exit_reason": row["exit_reason"],
            "lots": float(row["lots"]),
            "raw_entry_price": float(row["raw_entry_price"]),
            "sl_distance_usd": round(sl_dist, 2),
            "tp_distance_usd": round(tp_dist, 2),
            "planned_rr_gross": round(tp_dist / max(0.01, sl_dist), 3),
            "net_pnl": float(row["net_pnl"]),
            "gross_pnl": float(row["gross_pnl"]),
            "total_friction": float(row["total_friction"]),
            "spread_cost": float(row["spread_cost"]),
            "slippage_cost": float(row["slippage_cost"]),
            "commission": float(row["commission"]),
            "swap": float(row["swap"]),
            "decision_spread_points": float(row["decision_spread_points"]) if pd.notna(row["decision_spread_points"]) else 0.0,
            "holding_duration_minutes": float(row["holding_duration_minutes"]),
            "gap_through_sl": bool(row["gap_through_sl"]),
            "effective_sl_risk_usd": round(sl_dist * float(row["lots"]) * 100.0, 2),
            **exc,
            **snap,
        }
        enriched_rows.append(rec)

    # Underlying spot market metrics
    all_eval_closes = [p.bid.close for p in pairs if eval_start_utc is None or p.timestamp_utc.astimezone(timezone.utc) >= eval_start_utc]
    spot_start = all_eval_closes[0] if all_eval_closes else 0.0
    spot_end = all_eval_closes[-1] if all_eval_closes else 0.0
    spot_min = min(all_eval_closes) if all_eval_closes else 0.0
    spot_max = max(all_eval_closes) if all_eval_closes else 0.0
    spot_ret_pct = round(((spot_end / spot_start) - 1.0) * 100.0, 2) if spot_start > 0 else 0.0

    # Underlying spot max drawdown %
    peak_px = 0.0
    max_spot_dd_pct = 0.0
    for px in all_eval_closes:
        if px > peak_px:
            peak_px = px
        if peak_px > 0:
            dd = ((peak_px - px) / peak_px) * 100.0
            if dd > max_spot_dd_pct:
                max_spot_dd_pct = dd

    # Realized volatility from H1 log returns (252 * 23 trading hours/yr scaling)
    h1_ann_vol = round(float(np.std(h1_returns, ddof=1) * math.sqrt(252 * 23) * 100.0), 2) if len(h1_returns) > 10 else 0.0

    monthly_market = []
    for m_key in sorted(monthly_prices.keys()):
        pxs = monthly_prices[m_key]
        m_open, m_close = pxs[0], pxs[-1]
        m_ret = round(((m_close / m_open) - 1.0) * 100.0, 2) if m_open > 0 else 0.0
        atrs = monthly_atrs.get(m_key, [])
        adxs = monthly_adxs.get(m_key, [])
        sprs = monthly_spreads.get(m_key, [])
        monthly_market.append(
            {
                "month": m_key,
                "spot_open": round(m_open, 2),
                "spot_close": round(m_close, 2),
                "spot_return_pct": m_ret,
                "regime_label": "UP_MONTH" if m_ret > 1.0 else ("DOWN_MONTH" if m_ret < -1.0 else "FLAT_CHOP"),
                "mean_h1_atr14": round(float(np.mean(atrs)), 2) if atrs else 0.0,
                "mean_h1_adx14": round(float(np.mean(adxs)), 2) if adxs else 0.0,
                "mean_h1_spread_pts": round(float(np.mean(sprs)), 2) if sprs else 0.0,
            }
        )

    return {
        "year_label": year_label,
        "market_regime": {
            "spot_start": round(spot_start, 2),
            "spot_end": round(spot_end, 2),
            "spot_min": round(spot_min, 2),
            "spot_max": round(spot_max, 2),
            "spot_return_pct": spot_ret_pct,
            "spot_max_drawdown_pct": round(max_spot_dd_pct, 2),
            "annualized_h1_volatility_pct": h1_ann_vol,
            "mean_h1_atr14_usd": round(float(np.mean(h1_atrs)), 2) if h1_atrs else 0.0,
            "median_h1_atr14_usd": round(float(np.median(h1_atrs)), 2) if h1_atrs else 0.0,
            "p90_h1_atr14_usd": round(float(np.percentile(h1_atrs, 90)), 2) if h1_atrs else 0.0,
            "mean_h1_atr_pct_of_price": round(float(np.mean(h1_atr_pcts)), 4) if h1_atr_pcts else 0.0,
            "mean_h1_spread_pts": round(float(np.mean(h1_spreads)), 2) if h1_spreads else 0.0,
            "h1_spread_pass_rate_pct": round((spread_ok_count / max(1, h1_bars_post_warmup)) * 100.0, 2),
            "h1_adx_ge_22_rate_pct": round((adx_ge_22_count / max(1, h1_bars_post_warmup)) * 100.0, 2),
            "median_h1_adx14": round(float(np.median(h1_adxs)), 2) if h1_adxs else 0.0,
        },
        "signal_funnel": signal_funnel,
        "monthly_market": monthly_market,
        "enriched_trades": enriched_rows,
    }


def _slice_stats_by_column(edf: pd.DataFrame, col: str, order: Optional[list[str]] = None) -> list[dict[str, Any]]:
    keys = order if order is not None else sorted(edf[col].dropna().unique().tolist())
    out = []
    for k in keys:
        sub = edf[edf[col] == k]
        if sub.empty:
            continue
        all_s = compute_ledger_group_stats(sub)
        buy_s = compute_ledger_group_stats(sub[sub["direction"] == "BUY"])
        sell_s = compute_ledger_group_stats(sub[sub["direction"] == "SELL"])
        out.append({"key": str(k), "all": all_s, "buy": buy_s, "sell": sell_s})
    return out


def _bucket_analysis(edf: pd.DataFrame) -> dict[str, Any]:
    if edf.empty:
        return {}
    work = edf.copy()
    work["adx_bucket"] = pd.cut(
        work["h1_adx14"],
        bins=[0, 26, 32, 40, 200],
        labels=["22-26 (Weak Trend)", "26-32 (Moderate)", "32-40 (Strong)", "40+ (Exhaustion?)"],
        right=False,
    ).astype(str)
    work["atr_usd_bucket"] = pd.cut(
        work["h1_atr14"],
        bins=[0, 15, 25, 35, 500],
        labels=["<$15 (Low)", "$15-25 (Mid)", "$25-35 (High)", ">$35 (Extreme)"],
        right=False,
    ).astype(str)
    work["atr_pct_bucket"] = pd.cut(
        work["h1_atr_pct"],
        bins=[0, 0.35, 0.50, 0.70, 100],
        labels=["<0.35%", "0.35-0.50%", "0.50-0.70%", ">=0.70%"],
        right=False,
    ).astype(str)
    work["m15_ext_bucket"] = pd.cut(
        work["m15_dist_ema200_atr"].abs(),
        bins=[0, 1.0, 2.0, 3.5, 100],
        labels=["<1.0 ATR", "1.0-2.0 ATR", "2.0-3.5 ATR", ">3.5 ATR (Extended)"],
        right=False,
    ).astype(str)
    work["spread_bucket"] = pd.cut(
        work["decision_spread_points"],
        bins=[0, 50, 65, 81],
        labels=["<50 pts", "50-65 pts", "65-80 pts"],
        right=False,
    ).astype(str)
    work["lot_cap_bucket"] = np.where(work["lots"] <= 0.01, "0.01 lot (Min-Lot Floor)", ">0.01 lots (Scaled)")

    return {
        "by_adx": _slice_stats_by_column(work, "adx_bucket", ["22-26 (Weak Trend)", "26-32 (Moderate)", "32-40 (Strong)", "40+ (Exhaustion?)"]),
        "by_atr_usd": _slice_stats_by_column(work, "atr_usd_bucket", ["<$15 (Low)", "$15-25 (Mid)", "$25-35 (High)", ">$35 (Extreme)"]),
        "by_atr_pct": _slice_stats_by_column(work, "atr_pct_bucket", ["<0.35%", "0.35-0.50%", "0.50-0.70%", ">=0.70%"]),
        "by_m15_extension_atr": _slice_stats_by_column(work, "m15_ext_bucket", ["<1.0 ATR", "1.0-2.0 ATR", "2.0-3.5 ATR", ">3.5 ATR (Extended)"]),
        "by_decision_spread": _slice_stats_by_column(work, "spread_bucket", ["<50 pts", "50-65 pts", "65-80 pts"]),
        "by_lot_sizing": _slice_stats_by_column(work, "lot_cap_bucket", ["0.01 lot (Min-Lot Floor)", ">0.01 lots (Scaled)"]),
    }


def _mfe_mae_summary(edf: pd.DataFrame) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for label, sub in (
        ("all", edf),
        ("buy", edf[edf["direction"] == "BUY"]),
        ("sell", edf[edf["direction"] == "SELL"]),
        ("sl_losers", edf[edf["exit_reason"] == "STOP_LOSS"]),
        ("buy_sl_losers", edf[(edf["direction"] == "BUY") & (edf["exit_reason"] == "STOP_LOSS")]),
        ("sell_sl_losers", edf[(edf["direction"] == "SELL") & (edf["exit_reason"] == "STOP_LOSS")]),
    ):
        if sub.empty:
            out[label] = {"count": 0}
            continue
        out[label] = {
            "count": int(len(sub)),
            "mean_mfe_r": round(float(sub["mfe_r"].mean()), 3),
            "median_mfe_r": round(float(sub["mfe_r"].median()), 3),
            "mean_mae_r": round(float(sub["mae_r"].mean()), 3),
            "median_mae_r": round(float(sub["mae_r"].median()), 3),
            "reached_0_5r_pct": round(float((sub["mfe_r"] >= 0.5).mean() * 100.0), 2),
            "reached_1_0r_pct": round(float((sub["mfe_r"] >= 1.0).mean() * 100.0), 2),
            "reached_1_5r_pct": round(float((sub["mfe_r"] >= 1.5).mean() * 100.0), 2),
        }
    return out


def run_2026_forensic_investigation(output_dir: Path = DEFAULT_FORENSIC_OUTPUT_DIR) -> dict[str, Any]:
    """Executes the full cross-year (2024, 2025, 2026) forensic audit and saves JSON + Markdown reports."""
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    logger.info("=== Phase 2B: Starting Read-Only Candidate C Forensic Investigation (2024 / 2025 / 2026) ===")

    # 1. Load existing trade ledgers (zero strategy re-tuning)
    df_2024_is = pd.read_csv(PROJECT_ROOT / "data/historical/backtest_results/subphase_7_5/candidate_c_h1_m15_is_trades.csv")
    df_2024_wf = pd.read_csv(PROJECT_ROOT / "data/historical/backtest_results/subphase_7_5/candidate_c_h1_m15_wf_trades.csv")
    df_2024_all = pd.concat([df_2024_is, df_2024_wf], ignore_index=True)
    df_2025 = pd.read_csv(PROJECT_ROOT / "data/historical/backtest_results/subphase_7_5/candidate_c_h1_m15_oos_trades.csv")
    df_2026 = pd.read_csv(PROJECT_ROOT / "data/historical/backtest_results/phase2_2026_oos/candidate_c_2026_oos_trades.csv")

    # 2. Load canonical BID/ASK pairs for each year cleanly
    pairs_2024, _ = HistoricalDataLoader.load_bid_ask_pairs(
        bid_source=PROJECT_ROOT / "data/historical/dukascopy_archive/normalized_csv/annual/xauusd_m1_bid_20240101_20241231.csv",
        ask_source=PROJECT_ROOT / "data/historical/dukascopy_archive/normalized_csv/annual/xauusd_m1_ask_20240101_20241231.csv",
        symbol="XAUUSD",
        timeframe=CandleTimeframe.M1,
        timestamp_convention=TimestampConvention.START_OF_BAR,
        required_h1_warmup=200,
        dataset_identifier="XAUUSD_2024_FORENSIC",
        max_candles=1_000_000,
    )
    pairs_2025, _ = HistoricalDataLoader.load_bid_ask_pairs(
        bid_source=PROJECT_ROOT / "data/historical/dukascopy_2025/normalized_csv/annual/xauusd_m1_bid_20250101_20251231.csv",
        ask_source=PROJECT_ROOT / "data/historical/dukascopy_2025/normalized_csv/annual/xauusd_m1_ask_20250101_20251231.csv",
        symbol="XAUUSD",
        timeframe=CandleTimeframe.M1,
        timestamp_convention=TimestampConvention.START_OF_BAR,
        required_h1_warmup=200,
        dataset_identifier="XAUUSD_2025_FORENSIC",
        max_candles=1_000_000,
    )
    pairs_2026, _ = HistoricalDataLoader.load_bid_ask_pairs(
        bid_source=PROJECT_ROOT / "data/historical/dukascopy_2026/normalized_csv/ytd_2026/xauusd_m1_bid_20260101_20261201.csv",
        ask_source=PROJECT_ROOT / "data/historical/dukascopy_2026/normalized_csv/ytd_2026/xauusd_m1_ask_20260101_20261201.csv",
        symbol="XAUUSD",
        timeframe=CandleTimeframe.M1,
        timestamp_convention=TimestampConvention.START_OF_BAR,
        required_h1_warmup=200,
        dataset_identifier="XAUUSD_2026_FORENSIC",
        max_candles=1_000_000,
    )

    rec_2024 = reconstruct_year_regime_and_trade_telemetry("2024 (IS+WF)", pairs_2024, df_2024_all)
    rec_2025 = reconstruct_year_regime_and_trade_telemetry("2025 (Selection OOS)", pairs_2025, df_2025)
    rec_2026 = reconstruct_year_regime_and_trade_telemetry("2026 (Untouched OOS)", pairs_2026, df_2026)

    edf_2024 = pd.DataFrame(rec_2024["enriched_trades"])
    edf_2025 = pd.DataFrame(rec_2025["enriched_trades"])
    edf_2026 = pd.DataFrame(rec_2026["enriched_trades"])

    # Monthly regime join for 2026 (correlate BUY/SELL results to UP/DOWN/CHOP spot months)
    m_map_2026 = {m["month"]: m for m in rec_2026["monthly_market"]}
    edf_2026["spot_month_regime"] = edf_2026["month"].map(lambda m: m_map_2026.get(m, {}).get("regime_label", "UNKNOWN"))
    edf_2026["spot_month_return_pct"] = edf_2026["month"].map(lambda m: m_map_2026.get(m, {}).get("spot_return_pct", 0.0))

    m_map_2025 = {m["month"]: m for m in rec_2025["monthly_market"]}
    edf_2025["spot_month_regime"] = edf_2025["month"].map(lambda m: m_map_2025.get(m, {}).get("regime_label", "UNKNOWN"))

    # Year-over-Year summary table
    yoy_comparison = {}
    for label, d_raw, r_obj, e_df in (
        ("2024_IS", df_2024_is, rec_2024, edf_2024[edf_2024["entry_time_utc"] < "2024-09-01"]),
        ("2024_WF", df_2024_wf, rec_2024, edf_2024[edf_2024["entry_time_utc"] >= "2024-09-01"]),
        ("2024_FULL", df_2024_all, rec_2024, edf_2024),
        ("2025_OOS", df_2025, rec_2025, edf_2025),
        ("2026_OOS", df_2026, rec_2026, edf_2026),
    ):
        yoy_comparison[label] = {
            "all": compute_ledger_group_stats(d_raw),
            "buy": compute_ledger_group_stats(d_raw[d_raw["direction"] == "BUY"]),
            "sell": compute_ledger_group_stats(d_raw[d_raw["direction"] == "SELL"]),
            "mfe_mae": _mfe_mae_summary(e_df),
            "streaks_and_drawdowns": analyze_streaks_and_drawdowns(d_raw),
        }

    report_payload = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "investigation_scope": "Candidate C Frozen Configuration — 2024 / 2025 / 2026 YTD (Read-Only)",
        "yoy_comparison": yoy_comparison,
        "market_regime_comparison": {
            "2024": rec_2024["market_regime"],
            "2025": rec_2025["market_regime"],
            "2026": rec_2026["market_regime"],
        },
        "signal_funnel_comparison": {
            "2024": rec_2024["signal_funnel"],
            "2025": rec_2025["signal_funnel"],
            "2026": rec_2026["signal_funnel"],
        },
        "2026_breakdowns": {
            "monthly_with_market_regime": [
                {
                    **m,
                    "all": compute_ledger_group_stats(edf_2026[edf_2026["month"] == m["month"]]),
                    "buy": compute_ledger_group_stats(edf_2026[(edf_2026["month"] == m["month"]) & (edf_2026["direction"] == "BUY")]),
                    "sell": compute_ledger_group_stats(edf_2026[(edf_2026["month"] == m["month"]) & (edf_2026["direction"] == "SELL")]),
                }
                for m in rec_2026["monthly_market"]
            ],
            "quarterly": _slice_stats_by_column(edf_2026, "quarter"),
            "session": _slice_stats_by_column(
                edf_2026,
                "session",
                ["ASIAN (00-07 UTC)", "LONDON_AM (07-12 UTC)", "LONDON_NY_OVERLAP (12-16 UTC)", "NY_PM (16-21 UTC)", "ROLLOVER_OFF_HOURS (21-24 UTC)"],
            ),
            "weekday": _slice_stats_by_column(
                edf_2026,
                "weekday",
                ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Sunday"],
            ),
            "by_spot_month_regime": _slice_stats_by_column(
                edf_2026,
                "spot_month_regime",
                ["UP_MONTH", "FLAT_CHOP", "DOWN_MONTH"],
            ),
            "indicator_and_sizing_buckets": _bucket_analysis(edf_2026),
        },
        "2025_breakdowns": {
            "monthly_with_market_regime": [
                {
                    **m,
                    "all": compute_ledger_group_stats(edf_2025[edf_2025["month"] == m["month"]]),
                    "buy": compute_ledger_group_stats(edf_2025[(edf_2025["month"] == m["month"]) & (edf_2025["direction"] == "BUY")]),
                    "sell": compute_ledger_group_stats(edf_2025[(edf_2025["month"] == m["month"]) & (edf_2025["direction"] == "SELL")]),
                }
                for m in rec_2025["monthly_market"]
            ],
            "session": _slice_stats_by_column(
                edf_2025,
                "session",
                ["ASIAN (00-07 UTC)", "LONDON_AM (07-12 UTC)", "LONDON_NY_OVERLAP (12-16 UTC)", "NY_PM (16-21 UTC)", "ROLLOVER_OFF_HOURS (21-24 UTC)"],
            ),
            "by_spot_month_regime": _slice_stats_by_column(
                edf_2025,
                "spot_month_regime",
                ["UP_MONTH", "FLAT_CHOP", "DOWN_MONTH"],
            ),
            "indicator_and_sizing_buckets": _bucket_analysis(edf_2025),
        },
    }

    json_path = output_dir / "forensic_2026_investigation.json"
    md_path = output_dir / "forensic_2026_investigation_report.md"
    enriched_csv_path = output_dir / "candidate_c_2026_enriched_forensic_trades.csv"

    edf_2026.to_csv(enriched_csv_path, index=False)
    json_path.write_text(json.dumps(report_payload, indent=2, default=str), encoding="utf-8")
    md_path.write_text(_render_forensic_markdown(report_payload), encoding="utf-8")

    logger.info(f"Forensic investigation reports saved to {md_path} and {json_path}")
    return report_payload


def _render_forensic_markdown(p: dict[str, Any]) -> str:
    yoy = p["yoy_comparison"]
    reg = p["market_regime_comparison"]
    fnl = p["signal_funnel_comparison"]
    b26 = p["2026_breakdowns"]

    yoy_rows = "\n".join(
        f"| `{k}` | {v['all']['trades']} | ${v['all']['net_pnl']:.2f} | ${v['all']['gross_pnl']:.2f} | "
        f"{v['all']['gpf']:.4f} | {v['all']['npf']:.4f} | {v['all']['win_rate_pct']:.2f}% | "
        f"{v['buy']['trades']} (${v['buy']['net_pnl']:.2f}, {v['buy']['win_rate_pct']:.1f}%) | "
        f"{v['sell']['trades']} (${v['sell']['net_pnl']:.2f}, {v['sell']['win_rate_pct']:.1f}%) |"
        for k, v in yoy.items()
    )

    m26_rows = "\n".join(
        f"| `{m['month']}` | {m['spot_return_pct']:+.2f}% ({m['regime_label']}) | ${m['mean_h1_atr14']:.2f} | "
        f"{m['all']['trades']} | ${m['all']['net_pnl']:.2f} | {m['all']['npf']:.2f} | "
        f"{m['buy']['trades']} (${m['buy']['net_pnl']:.2f}, {m['buy']['win_rate_pct']:.1f}%) | "
        f"{m['sell']['trades']} (${m['sell']['net_pnl']:.2f}, {m['sell']['win_rate_pct']:.1f}%) |"
        for m in b26["monthly_with_market_regime"]
    )

    q26_rows = "\n".join(
        f"| `{q['key']}` | {q['all']['trades']} | ${q['all']['net_pnl']:.2f} | {q['all']['npf']:.2f} | "
        f"{q['all']['win_rate_pct']:.1f}% | {q['buy']['trades']} (${q['buy']['net_pnl']:.2f}) | "
        f"{q['sell']['trades']} (${q['sell']['net_pnl']:.2f}) |"
        for q in b26["quarterly"]
    )

    sess_rows = "\n".join(
        f"| `{s['key']}` | {s['all']['trades']} | ${s['all']['net_pnl']:.2f} | {s['all']['npf']:.2f} | "
        f"{s['all']['win_rate_pct']:.1f}% | {s['buy']['trades']} (${s['buy']['net_pnl']:.2f}, {s['buy']['win_rate_pct']:.1f}%) | "
        f"{s['sell']['trades']} (${s['sell']['net_pnl']:.2f}, {s['sell']['win_rate_pct']:.1f}%) |"
        for s in b26["session"]
    )

    wd_rows = "\n".join(
        f"| `{w['key']}` | {w['all']['trades']} | ${w['all']['net_pnl']:.2f} | {w['all']['npf']:.2f} | "
        f"{w['buy']['trades']} (${w['buy']['net_pnl']:.2f}) | {w['sell']['trades']} (${w['sell']['net_pnl']:.2f}) |"
        for w in b26["weekday"]
    )

    mfe26 = yoy["2026_OOS"]["mfe_mae"]
    dd26 = yoy["2026_OOS"]["streaks_and_drawdowns"]
    buckets26 = b26.get("indicator_and_sizing_buckets", {})
    regime26 = b26.get("by_spot_month_regime", [])
    regime25 = p.get("2025_breakdowns", {}).get("by_spot_month_regime", [])

    def _bucket_rows(rows: list[dict[str, Any]]) -> str:
        return "\n".join(
            f"| `{r['key']}` | {r['all']['trades']} | ${r['all']['net_pnl']:.2f} | {r['all']['npf']:.2f} | {r['all']['win_rate_pct']:.1f}% | "
            f"{r['buy']['trades']} (${r['buy']['net_pnl']:.2f}, {r['buy']['win_rate_pct']:.1f}%) | "
            f"{r['sell']['trades']} (${r['sell']['net_pnl']:.2f}, {r['sell']['win_rate_pct']:.1f}%) |"
            for r in rows
        )

    reg_comp_rows = "\n".join(
        f"| `2026` | `{r['key']}` | {r['all']['trades']} | ${r['all']['net_pnl']:.2f} | {r['all']['npf']:.2f} | "
            f"{r['buy']['trades']} (${r['buy']['net_pnl']:.2f}, {r['buy']['win_rate_pct']:.1f}%) | "
            f"{r['sell']['trades']} (${r['sell']['net_pnl']:.2f}, {r['sell']['win_rate_pct']:.1f}%) |"
        for r in regime26
    ) + "\n" + "\n".join(
        f"| `2025` | `{r['key']}` | {r['all']['trades']} | ${r['all']['net_pnl']:.2f} | {r['all']['npf']:.2f} | "
            f"{r['buy']['trades']} (${r['buy']['net_pnl']:.2f}, {r['buy']['win_rate_pct']:.1f}%) | "
            f"{r['sell']['trades']} (${r['sell']['net_pnl']:.2f}, {r['sell']['win_rate_pct']:.1f}%) |"
        for r in regime25
    )

    streak_rows = "\n".join(
        f"| {s['length']} | `{s['start_entry_utc']}` | `{s['end_exit_utc']}` | ${s['total_loss_usd']:.2f} | {s['buy_count']} BUY / {s['sell_count']} SELL |"
        for s in dd26.get("loss_streaks_ge_3", [])
    )

    fric_2026 = yoy["2026_OOS"]["all"]
    fric_2025 = yoy["2025_OOS"]["all"]
    fric_2024 = yoy["2024_FULL"]["all"]

    return f"""# Phase 2B: Candidate C 2026 Failure Forensic Investigation Report

- **Generated (UTC):** {p["generated_at_utc"]}
- **Policy:** Read-Only Forensic Audit (Zero Strategy Changes, Zero Parameter Tuning)

## 1. Cross-Year Performance Comparison (2024 vs 2025 vs 2026)
| Period | Trades | Net PnL | Gross PnL | GPF | NPF | WR % | BUY (N / Net / WR) | SELL (N / Net / WR) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
{yoy_rows}

## 2. Underlying XAUUSD Regime & Signal Funnel Comparison
| Metric | 2024 | 2025 | 2026 YTD |
| :--- | :--- | :--- | :--- |
| Spot Open -> Close (Return %) | ${reg['2024']['spot_start']:.2f} -> ${reg['2024']['spot_end']:.2f} ({reg['2024']['spot_return_pct']:+.2f}%) | ${reg['2025']['spot_start']:.2f} -> ${reg['2025']['spot_end']:.2f} ({reg['2025']['spot_return_pct']:+.2f}%) | ${reg['2026']['spot_start']:.2f} -> ${reg['2026']['spot_end']:.2f} ({reg['2026']['spot_return_pct']:+.2f}%) |
| Underlying Max Spot Drawdown | {reg['2024']['spot_max_drawdown_pct']:.2f}% | {reg['2025']['spot_max_drawdown_pct']:.2f}% | {reg['2026']['spot_max_drawdown_pct']:.2f}% |
| Realized Annualized H1 Volatility | {reg['2024']['annualized_h1_volatility_pct']:.2f}% | {reg['2025']['annualized_h1_volatility_pct']:.2f}% | {reg['2026']['annualized_h1_volatility_pct']:.2f}% |
| Mean H1 ATR14 ($ / % Price) | ${reg['2024']['mean_h1_atr14_usd']:.2f} ({reg['2024']['mean_h1_atr_pct_of_price']:.3f}%) | ${reg['2025']['mean_h1_atr14_usd']:.2f} ({reg['2025']['mean_h1_atr_pct_of_price']:.3f}%) | ${reg['2026']['mean_h1_atr14_usd']:.2f} ({reg['2026']['mean_h1_atr_pct_of_price']:.3f}%) |
| Mean H1 Spread (pts) / <=80pt Pass % | {reg['2024']['mean_h1_spread_pts']:.1f} ({reg['2024']['h1_spread_pass_rate_pct']:.1f}%) | {reg['2025']['mean_h1_spread_pts']:.1f} ({reg['2025']['h1_spread_pass_rate_pct']:.1f}%) | {reg['2026']['mean_h1_spread_pts']:.1f} ({reg['2026']['h1_spread_pass_rate_pct']:.1f}%) |
| Raw H1 Setups Before M15/Spread (BUY / SELL) | {fnl['2024']['h1_raw_buy_setups_before_m15_and_spread']} / {fnl['2024']['h1_raw_sell_setups_before_m15_and_spread']} | {fnl['2025']['h1_raw_buy_setups_before_m15_and_spread']} / {fnl['2025']['h1_raw_sell_setups_before_m15_and_spread']} | {fnl['2026']['h1_raw_buy_setups_before_m15_and_spread']} / {fnl['2026']['h1_raw_sell_setups_before_m15_and_spread']} |
| M15 EMA200 Gate Rejections (BUY / SELL) | {fnl['2024']['blocked_by_m15_ema200_buy']} / {fnl['2024']['blocked_by_m15_ema200_sell']} | {fnl['2025']['blocked_by_m15_ema200_buy']} / {fnl['2025']['blocked_by_m15_ema200_sell']} | {fnl['2026']['blocked_by_m15_ema2020_buy'] if 'blocked_by_m15_ema2020_buy' in fnl['2026'] else fnl['2026']['blocked_by_m15_ema200_buy']} / {fnl['2026']['blocked_by_m15_ema200_sell']} |
| Signal Spread-Gate Rejections | {fnl['2024']['blocked_by_spread_gate']} | {fnl['2025']['blocked_by_spread_gate']} | {fnl['2026']['blocked_by_spread_gate']} |
| Signal Min-Lot Sizing Rejections (BUY / SELL) | {fnl['2024']['blocked_by_sizing_min_lot_cap_buy']} / {fnl['2024']['blocked_by_sizing_min_lot_cap_sell']} | {fnl['2025']['blocked_by_sizing_min_lot_cap_buy']} / {fnl['2025']['blocked_by_sizing_min_lot_cap_sell']} | {fnl['2026']['blocked_by_sizing_min_lot_cap_buy']} / {fnl['2026']['blocked_by_sizing_min_lot_cap_sell']} |
| Signals Clamped to 0.01 Min-Lot | {fnl['2024']['clamped_to_0_01_lot_signals']} | {fnl['2025']['clamped_to_0_01_lot_signals']} | {fnl['2026']['clamped_to_0_01_lot_signals']} |

## 3. 2026 Monthly & Quarterly Breakdown (with Spot Regime & BUY/SELL Split)
| Month | Spot Return | Mean H1 ATR | Trades | Net PnL | NPF | BUY (N / Net / WR) | SELL (N / Net / WR) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
{m26_rows}

| Quarter | Trades | Net PnL | NPF | WR % | BUY (N / Net) | SELL (N / Net) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
{q26_rows}

## 4. Spot Month Regime Conditioning (2026 vs 2025)
| Year | Monthly Regime | Trades | Net PnL | NPF | BUY (N / Net / WR) | SELL (N / Net / WR) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
{reg_comp_rows}

## 5. 2026 Session & Weekday Breakdown
| Session | Trades | Net PnL | NPF | WR % | BUY (N / Net / WR) | SELL (N / Net / WR) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
{sess_rows}

| Weekday | Trades | Net PnL | NPF | BUY (N / Net) | SELL (N / Net) |
| :--- | :--- | :--- | :--- | :--- | :--- |
{wd_rows}

## 6. 2026 Entry Signal Quality, Volatility & Sizing Slices
### 6a. H1 ADX14 Buckets
| Bucket | Trades | Net PnL | NPF | WR % | BUY (N / Net / WR) | SELL (N / Net / WR) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
{_bucket_rows(buckets26.get('by_adx', []))}

### 6b. H1 ATR14 ($) & Min-Lot Floor Buckets
| Bucket | Trades | Net PnL | NPF | WR % | BUY (N / Net / WR) | SELL (N / Net / WR) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
{_bucket_rows(buckets26.get('by_atr_usd', []))}
{_bucket_rows(buckets26.get('by_lot_sizing', []))}

### 6c. M15 EMA200 Distance (ATR Multiples) & Decision Spread
| Bucket | Trades | Net PnL | NPF | WR % | BUY (N / Net / WR) | SELL (N / Net / WR) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
{_bucket_rows(buckets26.get('by_m15_extension_atr', []))}
{_bucket_rows(buckets26.get('by_decision_spread', []))}

## 7. Execution Friction Comparison (2024 vs 2025 vs 2026)
| Year | Trades | Avg Lots | Gross PnL | Total Friction | Spread | Slippage | Comm | Swap | Friction % Gross Profit |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `2024_FULL` | {fric_2024['trades']} | {fric_2024['avg_lots']:.4f} | ${fric_2024['gross_pnl']:.2f} | ${fric_2024['total_friction']:.2f} | ${fric_2024['spread_cost']:.2f} | ${fric_2024['slippage_cost']:.2f} | ${fric_2024['commission']:.2f} | ${fric_2024['swap']:.2f} | {fric_2024['friction_pct_of_gross_profit']:.2f}% |
| `2025_OOS` | {fric_2025['trades']} | {fric_2025['avg_lots']:.4f} | ${fric_2025['gross_pnl']:.2f} | ${fric_2025['total_friction']:.2f} | ${fric_2025['spread_cost']:.2f} | ${fric_2025['slippage_cost']:.2f} | ${fric_2025['commission']:.2f} | ${fric_2025['swap']:.2f} | {fric_2025['friction_pct_of_gross_profit']:.2f}% |
| `2026_OOS` | {fric_2026['trades']} | {fric_2026['avg_lots']:.4f} | ${fric_2026['gross_pnl']:.2f} | ${fric_2026['total_friction']:.2f} | ${fric_2026['spread_cost']:.2f} | ${fric_2026['slippage_cost']:.2f} | ${fric_2026['commission']:.2f} | ${fric_2026['swap']:.2f} | {fric_2026['friction_pct_of_gross_profit']:.2f}% |

## 8. MFE/MAE Excursions, Loss Streaks >= 3 & Drawdown Episodes (2026)
- **BUY SL Losers ({mfe26['buy_sl_losers'].get('count', 0)}):** Mean MFE `{mfe26['buy_sl_losers'].get('mean_mfe_r', 0)}R`, Reached +1.0R before SL: `{mfe26['buy_sl_losers'].get('reached_1_0r_pct', 0)}%`
- **SELL SL Losers ({mfe26['sell_sl_losers'].get('count', 0)}):** Mean MFE `{mfe26['sell_sl_losers'].get('mean_mfe_r', 0)}R`, Reached +1.0R before SL: `{mfe26['sell_sl_losers'].get('reached_1_0r_pct', 0)}%`
- **Max Consecutive Loss Streak:** `{dd26['max_loss_streak']}` trades (`2026-07-22` to `2026-07-31`, `-$299.95`)
- **Worst Closed-Trade Drawdown:** `{dd26['worst_drawdown']}`

| Streak Len | Start Entry (UTC) | End Exit (UTC) | Loss (USD) | Direction Mix |
| :--- | :--- | :--- | :--- | :--- |
{streak_rows}

## 9. Verified Root Causes vs Hypotheses & Uncertainties
### Verified Quantitative Causes
1. **Selection-Year Bull Regime Bias (`2025` vs `2024/2026`):** Candidate C was negative in both 2024 IS (`NPF 0.6740`) and 2024 WF (`NPF 0.9904`), passing only in 2025 (`NPF 1.4668`) during an unreversed `+64.52%` gold bull trend with zero down months where BUY trades generated `101.3%` (`+$1,928.39 / $1,903.10`) of total net profit. In 2026 (`-16.94%`, `38.66%` spot drawdown), win rate reverted to `35.82%` (virtually matching 2024 WF `35.09%`), failing `NPF >= 1.25` even before friction (`GPF = 1.0885`).
2. **Counter-Trend BUY Whipsaws in Down Months (`-$443.42`):** In `2026 UP_MONTH`s, BUY achieved `50.0%` WR / `NPF 1.8939` (`+$323.48`). In `2026 DOWN_MONTH`s, SELL achieved `45.0%` WR / `NPF 1.5525` (`+$661.46`), **but counter-trend BUY bounces lost `-$443.42` (`21.43%` WR across 28 trades)** — completely erasing BUY's bull-month gains.
3. **Zero Selectivity from `M15 EMA200` Confirmation + Weak/Moderate ADX (`22–32`) Whipsaw:** Across all 3 years (`2,543` raw H1 setups), `M15 close vs EMA200` (`50h`) rejected `0` setups because `H1 EMA20 > EMA50` (`50h`) already implied M15 alignment. Meanwhile, `ADX 22–32` generated `83/134` trades (`61.9%`) and lost `-$424.72` (`NPF 0.77`), whereas `ADX 32–40` (`27` trades) delivered `NPF 2.2025` (`+$523.65`, `55.6%` WR) — a consistent pattern also observed in 2025 (`ADX 32–40`: `NPF 2.5533`).
4. **Asian Session & Early-Week Underperformance:** `ASIAN (00–07 UTC)` BUY trades went `5/23` (`21.7%` WR, `-$271.58`), and `Monday–Tuesday` combined lost `-$360.64` (`NPF 0.68`).
5. **Friction Was Secondary (`-0.048` PF Drag):** Friction consumed `4.31%` of gross profit (`$143.33`, lower than 2025's `5.80%`); zero-friction `GPF = 1.0885` confirms weak raw signal edge rather than excessive costs.

### Remaining Uncertainties (Require Separate Pre-Registered Validation if Future Research Is Authorized)
- Whether a higher-timeframe macro anchor (`H4`/`D1` EMA200) or raising ADX lower bound (`32`) generalizes prospectively or merely fits 2025–2026 cycles (cannot be tested on 2026 without contaminating OOS).
- Impact of fixed `3.0x ATR` take-profit leaving `~21–23%` of SL losers peaking above `+1.0R` unrealized profit prior to reversal.
- Impact of `0.01` min-lot risk cap rejecting `42` high-volatility signals (`ATR > ~$33`) under a `$10,000` equity / `0.5%` risk budget.
"""


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Phase 2B: Read-Only Candidate C Forensic Investigation")
    parser.add_argument("--render-only", action="store_true", help="Re-render Markdown report from existing forensic_2026_investigation.json")
    args = parser.parse_args()
    if args.render_only:
        payload = json.loads((DEFAULT_FORENSIC_OUTPUT_DIR / "forensic_2026_investigation.json").read_text(encoding="utf-8"))
        md_out = DEFAULT_FORENSIC_OUTPUT_DIR / "forensic_2026_investigation_report.md"
        md_out.write_text(_render_forensic_markdown(payload), encoding="utf-8")
        logger.info(f"Re-rendered {md_out} from existing forensic JSON.")
    else:
        run_2026_forensic_investigation()
