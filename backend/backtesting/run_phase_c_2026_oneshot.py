"""
Phase C Single-Shot Untouched 2026 OOS Verification (Zero Tuning on 2026).
Project: XAUUSD AI TRADER v2.1
Mode: FROZEN STRATEGY ONE-SHOT OOS CHECK (2024-2025 Warmup -> 2026 OOS Evaluation)

Only evaluates the pre-registered 2017-2025 winner `C2_E4_TRAIL_25X` head-to-head
against frozen baseline `C0_E4_PLUS_D1_EMA200_BASE` under strict Convention B,
$5/lot commission, 5pt entry/exit slippage, 10pt gap slippage (1.0x/1.5x/2.0x),
and Phase 4 risk controls.
"""
from __future__ import annotations

import gc
import json
import math
import sys
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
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
from backend.backtesting.historical_aggregator import HistoricalCandleAggregator
from backend.backtesting.research_candidate_d import DATASET_PATHS_BY_YEAR, _compute_tf_snaps
from backend.backtesting.research_phase_c import (
    PhaseCH1Point,
    PhaseCSpec,
    _fast_load_csv_pairs,
    _fast_load_year_pairs,
    build_phase_c_register,
    evaluate_phase_c_signal,
)
from backend.backtesting.schemas import BacktestConfiguration, BacktestMode, BacktestTrade
from backend.backtesting.statistical_tests import norm_cdf
from backend.config.instrument_specs import XAUUSD_SPEC_UNVERIFIED
from backend.core.logger import logger
from backend.core.types import Candle, CandleTimeframe
from backend.risk.sizing import SimulationSizingModel
from backend.strategy.schemas import SignalDirection

DEFAULT_ONESHOT_OUTPUT_DIR = PROJECT_ROOT / "data" / "historical" / "backtest_results" / "phase_c_2026_oneshot"

ANNUAL_2026_BID = PROJECT_ROOT / "data/historical/dukascopy_2026/normalized_csv/annual_2026/xauusd_m1_bid_20260101_20261231.csv"
ANNUAL_2026_ASK = PROJECT_ROOT / "data/historical/dukascopy_2026/normalized_csv/annual_2026/xauusd_m1_ask_20260101_20261231.csv"


def run_frozen_c2_vs_c0_2026_oneshot(
    output_dir: Path = DEFAULT_ONESHOT_OUTPUT_DIR,
) -> dict[str, Any]:
    if not ANNUAL_2026_BID.is_file() or not ANNUAL_2026_ASK.is_file():
        raise FileNotFoundError(f"Canonical 2026 OOS CSVs missing: {ANNUAL_2026_BID}, {ANNUAL_2026_ASK}")

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    all_specs = build_phase_c_register()
    frozen_specs: list[PhaseCSpec] = [
        next(s for s in all_specs if s.variant_id == "C0_E4_PLUS_D1_EMA200_BASE"),
        next(s for s in all_specs if s.variant_id == "C2_E4_TRAIL_25X"),
    ]

    logger.info("[Phase C OOS] Pass 1: Continuous 2024-2025 warmup + 2026 HTF aggregation...")
    agg = HistoricalCandleAggregator(symbol="XAUUSD")
    h1_bars: list[Candle] = []
    h4_bars: list[Candle] = []
    d1_bars: list[SimpleNamespace] = []
    events_2026: dict[int, tuple[int, int, int]] = {}

    d1_date: Optional[str] = None
    d1_high = d1_low = d1_close = 0.0
    d1_count = 0

    streams: list[tuple[int, list[MatchedBidAskCandle]]] = [
        (2024, _fast_load_year_pairs(2024)),
        (2025, _fast_load_year_pairs(2025)),
        (2026, _fast_load_csv_pairs(ANNUAL_2026_BID, ANNUAL_2026_ASK)),
    ]

    pairs_2026: list[MatchedBidAskCandle] = []
    for yr, pairs in streams:
        print(f"[Phase C OOS] Aggregating {yr} ({len(pairs)} bars)...", flush=True)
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

            if yr == 2026 and closed_h1_idx >= 200 and len(h4_bars) >= 50 and len(d1_bars) >= 200:
                events_2026[idx] = (closed_h1_idx, len(h4_bars) - 1, len(d1_bars) - 1)
        if yr == 2026:
            pairs_2026 = pairs
    del streams
    gc.collect()

    h1_snaps = _compute_tf_snaps(h1_bars)
    h4_snaps = _compute_tf_snaps(h4_bars)
    d1_snaps = _compute_tf_snaps(d1_bars)

    points_2026: dict[int, PhaseCH1Point] = {}
    for idx, (h1_i, h4_i, d1_i) in events_2026.items():
        win = h1_bars[max(0, h1_i - 20):h1_i]
        points_2026[idx] = PhaseCH1Point(
            year=2026,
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

    print(f"[Phase C OOS] Pass 2: Running frozen C0 & C2 on 2026 ({len(pairs_2026)} M1 pairs)...", flush=True)
    state_by_key: dict[tuple[str, float], dict[str, Any]] = {}
    for spec in frozen_specs:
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
                "all_pnls": [],
                "legs": [],
            }

    def _on_exit(st: dict[str, Any], res: BacktestTrade) -> None:
        st["legs"].append(res)
        st["eq"] = round(st["eq"] + res.net_pnl, 2)
        st["daily_pnl"] = round(st["daily_pnl"] + res.net_pnl, 2)
        st["all_pnls"].append(res.net_pnl)
        if res.net_pnl < 0:
            st["consec_losses"] += 1
            if st["consec_losses"] >= st["bt_cfg"].max_consecutive_losses:
                st["consec_paused"] = True
        else:
            st["consec_losses"] = 0

    for idx, pair in enumerate(pairs_2026):
        ts = pair.timestamp_utc.astimezone(timezone.utc)
        d_str = ts.strftime("%Y-%m-%d")
        pt = points_2026.get(idx)

        for st in state_by_key.values():
            spec = st["spec"]
            bt_cfg = st["bt_cfg"]
            sim = st["sim"]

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
                        _on_exit(st, closed)
                    st["daily_loss_tripped"] = True
                else:
                    closed = sim.evaluate_candle(pair)
                    if closed:
                        _on_exit(st, closed)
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

    last_pair = pairs_2026[-1]
    out_variants: list[dict[str, Any]] = []
    for spec in frozen_specs:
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
        open_unreal = round(st1["sim"].calculate_unrealized_pnl(last_pair), 2) if st1["sim"].has_active_trade else 0.0
        out_variants.append({
            "spec": asdict(spec),
            "oos_year": 2026,
            "date_range_utc": [
                pairs_2026[0].timestamp_utc.isoformat(),
                last_pair.timestamp_utc.isoformat(),
            ],
            "trades_closed": n,
            "open_position_at_end": st1["sim"].has_active_trade,
            "open_unrealized_pnl_1x": open_unreal,
            "net_pnl_1x": round(sum(pnls), 2),
            "npf_1x": npf,
            "win_rate_pct_1x": round((len(w) / n) * 100.0, 2) if n else 0.0,
            "expectancy_1x": round(sum(pnls) / n, 2) if n else 0.0,
            "max_dd_pct_1x": st1["max_dd_pct"],
            "per_trade_sharpe_1x": round(sr, 4),
            "raw_one_sided_p_value_1x": raw_p,
            "net_pnl_1_5x": round(sum(st15["all_pnls"]), 2),
            "net_pnl_2_0x": round(sum(st20["all_pnls"]), 2),
        })

    payload = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "protocol": "FROZEN_SPEC_SINGLE_SHOT_2026_OOS",
        "warmup_years": [2024, 2025],
        "eval_year": 2026,
        "date_range_utc": out_variants[0]["date_range_utc"],
        "variants": out_variants,
    }
    json_path = output_dir / "phase_c_2026_oneshot.json"
    md_path = output_dir / "phase_c_2026_oneshot.md"
    json_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    md_rows = []
    for v in out_variants:
        md_rows.append(
            f"| `{v['spec']['variant_id']}` | {v['trades_closed']} | ${v['net_pnl_1x']:.2f} | {v['npf_1x']:.2f} | "
            f"{v['win_rate_pct_1x']:.1f}% | {v['max_dd_pct_1x']:.2f}% | ${v['net_pnl_1_5x']:.2f} | ${v['net_pnl_2_0x']:.2f} | {v['open_position_at_end']} |"
        )
    md_text = f"""# Phase C Frozen Single-Shot 2026 Untouched OOS Audit

- **Generated (UTC):** {payload['generated_at_utc']}
- **Window (UTC):** `{payload['date_range_utc'][0]}` to `{payload['date_range_utc'][1]}`
- **Warmup:** 2024–2025 continuous M1 -> H1/H4/D1

| Variant | Closed Trades | 1.0x Net PnL | NPF | Win Rate | Max DD % | 1.5x Net PnL | 2.0x Net PnL | Open at End |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
{chr(10).join(md_rows)}
"""
    md_path.write_text(md_text, encoding="utf-8")
    print(f"[Phase C OOS] Completed! Saved to {md_path}", flush=True)
    return payload


if __name__ == "__main__":
    run_frozen_c2_vs_c0_2026_oneshot()
