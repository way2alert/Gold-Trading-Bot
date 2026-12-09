"""
Sub-Phase 7.5: Strategic Architecture Migration Matrix Runner & Gatekeeper.
Project: XAUUSD AI TRADER v2.1
Mode: STRICTLY PAPER / HISTORICAL SIMULATION ONLY

Evaluates:
- Candidate 0: Phase 3 Baseline (M5 Trigger, M15/H1 Confirm, M5 ATR) [From Verified Step 4 Ledgers]
- Candidate B: Higher-Timeframe M15 Signal + H1 Macro Confirmation (M15 ATR)
- Candidate C: Higher-Timeframe H1 Signal + M15 Intermediate (H1 ATR)
- Candidate D1: M15 Signal + London Session Filter (07:00-16:00 UTC)
- Candidate D2: M15 Signal + New York Session Filter (12:00-21:00 UTC)
- Candidate D3: M15 Signal + London/NY Overlap Filter (12:00-16:00 UTC)
- Candidate D4: M15 Signal + Tight Spread Gate (<= 40 points)

Across:
1. In-Sample Training (2024-01-15 to 2024-08-31)
2. Walk-Forward Validation (2024-09-01 to 2024-12-31)
3. Pure Untouched Out-of-Sample (2025-01-15 to 2025-12-31)
4. Cost Sensitivity Stress Testing (Base, +50%, +100% friction)
"""
import sys
import os
from pathlib import Path
from datetime import datetime, timezone
import json
import numpy as np
import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.core.logger import logger
from backend.core.types import CandleTimeframe
from backend.strategy.htf_schemas import (
    HTFStrategyConfig,
    HTFStrategyVariant,
    HTFSessionFilterMode
)
from backend.backtesting.schemas import (
    BacktestConfiguration,
    BacktestMode,
    BacktestReport,
    TimestampConvention
)
from backend.backtesting.data_loader import HistoricalDataLoader
from backend.backtesting.htf_engine import HTFBacktestEngine

OUTPUT_DIR = PROJECT_ROOT / "data" / "historical" / "backtest_results" / "subphase_7_5"
os.makedirs(OUTPUT_DIR, exist_ok=True)


def get_base_backtest_config(
    entry_slippage: float = 5.0,
    exit_slippage: float = 5.0,
    gap_slippage: float = 10.0,
    commission_per_lot: float = 5.00,
    max_spread: float = 80.0
) -> BacktestConfiguration:
    return BacktestConfiguration(
        mode=BacktestMode.HISTORICAL_STRATEGY,
        symbol="XAUUSD",
        initial_equity=10000.0,
        require_h1_warmup=True,
        min_h1_warmup_bars=200,
        max_allowed_spread_points=max_spread,
        spread_points=30.0,
        entry_slippage_points=entry_slippage,
        exit_slippage_points=exit_slippage,
        gap_slippage_points=gap_slippage,
        commission_per_lot=commission_per_lot,
        swap_long_per_lot_day=-12.50,
        swap_short_per_lot_day=4.20,
        risk_per_trade_pct=0.5,
        max_daily_trades=3,
        max_daily_loss_pct=1.5,
        max_consecutive_losses=2,
        use_gemini_filter=False
    )


def extract_report_summary(
    report: BacktestReport,
    candidate_id: str,
    candidate_name: str,
    period_name: str,
    timeframe_desc: str,
    session_desc: str,
    cost_multiplier: float = 1.0
) -> dict:
    """Extracts standardized metrics dictionary from BacktestReport."""
    trades = report.trades
    n = len(trades)
    
    if n > 0:
        gross_pnl = round(sum(t.gross_pnl for t in trades), 2)
        spread_cost = round(sum(t.spread_cost for t in trades), 2)
        slippage_cost = round(sum(t.slippage_cost for t in trades), 2)
        commission = round(sum(t.commission for t in trades), 2)
        swap = round(sum(t.swap for t in trades), 2)
        tot_friction = round(sum(t.total_friction for t in trades), 2)
        net_pnl = round(sum(t.net_pnl for t in trades), 2)
        
        wins = [t for t in trades if t.net_pnl > 0]
        losses = [t for t in trades if t.net_pnl < 0]
        win_rate = round(len(wins) / n * 100.0, 2)
        
        gross_wins = sum(t.gross_pnl for t in trades if t.gross_pnl > 0)
        gross_loss = abs(sum(t.gross_pnl for t in trades if t.gross_pnl < 0))
        gpf = round(gross_wins / gross_loss, 4) if gross_loss > 0 else 0.0
        
        net_wins = sum(t.net_pnl for t in wins)
        net_loss = abs(sum(t.net_pnl for t in losses))
        npf = round(net_wins / net_loss, 4) if net_loss > 0 else 0.0
        
        expectancy = round(net_pnl / n, 2)
        avg_duration = round(float(np.mean([t.holding_duration_minutes for t in trades])), 1)
        
        buy_trades = [t for t in trades if t.direction == "BUY"]
        sell_trades = [t for t in trades if t.direction == "SELL"]
        
        buy_net = round(sum(t.net_pnl for t in buy_trades), 2)
        sell_net = round(sum(t.net_pnl for t in sell_trades), 2)
        buy_wr = round(len([t for t in buy_trades if t.net_pnl > 0]) / len(buy_trades) * 100.0, 2) if buy_trades else 0.0
        sell_wr = round(len([t for t in sell_trades if t.net_pnl > 0]) / len(sell_trades) * 100.0, 2) if sell_trades else 0.0
    else:
        gross_pnl = spread_cost = slippage_cost = commission = swap = tot_friction = net_pnl = 0.0
        win_rate = gpf = npf = expectancy = avg_duration = 0.0
        buy_net = sell_net = buy_wr = sell_wr = 0.0
        buy_trades = sell_trades = []

    final_equity = round(report.metrics.final_equity, 2)
    initial_equity = round(report.metrics.initial_equity, 2)
    ret_pct = round((final_equity / initial_equity - 1.0) * 100.0, 2)
    max_dd_pct = round(report.metrics.max_drawdown_pct, 2)
    max_dd_usd = round(report.metrics.max_drawdown_absolute, 2)

    return {
        "candidate_id": candidate_id,
        "candidate_name": candidate_name,
        "period": period_name,
        "timeframe": timeframe_desc,
        "session": session_desc,
        "cost_multiplier": cost_multiplier,
        "initial_equity": initial_equity,
        "final_equity": final_equity,
        "net_pnl_usd": net_pnl,
        "return_pct": ret_pct,
        "gross_pnl_usd": gross_pnl,
        "total_friction_usd": tot_friction,
        "spread_cost_usd": spread_cost,
        "slippage_cost_usd": slippage_cost,
        "commission_usd": commission,
        "swap_usd": swap,
        "trade_count": n,
        "win_rate_pct": win_rate,
        "gross_profit_factor": gpf,
        "net_profit_factor": npf,
        "expectancy_usd_per_trade": expectancy,
        "max_drawdown_pct": max_dd_pct,
        "max_drawdown_usd": max_dd_usd,
        "avg_holding_duration_minutes": avg_duration,
        "buy_trade_count": len(buy_trades),
        "buy_net_pnl_usd": buy_net,
        "buy_win_rate_pct": buy_wr,
        "sell_trade_count": len(sell_trades),
        "sell_net_pnl_usd": sell_net,
        "sell_win_rate_pct": sell_wr
    }


def load_baseline_candidate_0_metrics() -> list[dict]:
    """Extracts exact Candidate 0 metrics from verified Step 4 CSV trade ledgers."""
    df24 = pd.read_csv(PROJECT_ROOT / "data/historical/backtest_results/step7_4_friction_adjusted/2024_friction_adjusted_trades.csv")
    df25 = pd.read_csv(PROJECT_ROOT / "data/historical/backtest_results/step7_4_friction_adjusted/2025_friction_adjusted_trades.csv")
    df24['entry_time_utc'] = pd.to_datetime(df24['entry_time_utc'])
    df25['entry_time_utc'] = pd.to_datetime(df25['entry_time_utc'])

    is_mask = (df24['entry_time_utc'] >= '2024-01-15 00:00:00+00:00') & (df24['entry_time_utc'] <= '2024-08-31 23:59:59+00:00')
    wf_mask = (df24['entry_time_utc'] >= '2024-09-01 00:00:00+00:00') & (df24['entry_time_utc'] <= '2024-12-31 23:59:59+00:00')

    def make_dict(df, period_name, init_eq=10000.0, cost_mult=1.0):
        n = len(df)
        gross = float(df['gross_pnl'].sum())
        spread = float(df['spread_cost'].sum()) * cost_mult
        slip = float(df['slippage_cost'].sum()) * cost_mult
        comm = float(df['commission'].sum()) * cost_mult
        swap = float(df['swap'].sum())
        tot_fric = spread + slip + comm - swap
        net = gross - tot_fric
        
        wins = df[df['net_pnl'] > 0]
        losses = df[df['net_pnl'] < 0]
        wr = (len(wins) / n * 100.0) if n else 0.0
        
        gw = df[df['gross_pnl'] > 0]['gross_pnl'].sum()
        gl = abs(df[df['gross_pnl'] < 0]['gross_pnl'].sum())
        gpf = float(gw / gl) if gl > 0 else 0.0
        
        nw = wins['net_pnl'].sum()
        nl = abs(losses['net_pnl'].sum())
        npf = float(nw / nl) if nl > 0 else 0.0
        
        exp = float(net / n) if n else 0.0
        avg_dur = float(df['holding_duration_minutes'].mean()) if n else 0.0
        
        cum_net = df['net_pnl'].cumsum()
        eq_series = init_eq + cum_net
        peaks = eq_series.cummax()
        dds = (peaks - eq_series) / peaks * 100.0
        max_dd = float(dds.max()) if len(dds) else 0.0
        max_dd_usd = float((peaks - eq_series).max()) if len(peaks) else 0.0
        
        fin_eq = init_eq + net
        ret = (fin_eq / init_eq - 1.0) * 100.0

        b_df = df[df['direction'] == 'BUY']
        s_df = df[df['direction'] == 'SELL']

        return {
            "candidate_id": "CANDIDATE_0_BASELINE",
            "candidate_name": "Phase 3 Baseline (M5 Signal, M15/H1 Confirm, M5 ATR)",
            "period": period_name,
            "timeframe": "M5 Trigger / H1 Confirm",
            "session": "All Sessions (24h)",
            "cost_multiplier": cost_mult,
            "initial_equity": round(init_eq, 2),
            "final_equity": round(fin_eq, 2),
            "net_pnl_usd": round(net, 2),
            "return_pct": round(ret, 2),
            "gross_pnl_usd": round(gross, 2),
            "total_friction_usd": round(tot_fric, 2),
            "spread_cost_usd": round(spread, 2),
            "slippage_cost_usd": round(slip, 2),
            "commission_usd": round(comm, 2),
            "swap_usd": round(swap, 2),
            "trade_count": n,
            "win_rate_pct": round(wr, 2),
            "gross_profit_factor": round(gpf, 4),
            "net_profit_factor": round(npf, 4),
            "expectancy_usd_per_trade": round(exp, 2),
            "max_drawdown_pct": round(max_dd, 2),
            "max_drawdown_usd": round(max_dd_usd, 2),
            "avg_holding_duration_minutes": round(avg_dur, 1),
            "buy_trade_count": len(b_df),
            "buy_net_pnl_usd": round(float(b_df['net_pnl'].sum()), 2) if len(b_df) else 0.0,
            "buy_win_rate_pct": round(len(b_df[b_df['net_pnl'] > 0]) / len(b_df) * 100.0, 2) if len(b_df) else 0.0,
            "sell_trade_count": len(s_df),
            "sell_net_pnl_usd": round(float(s_df['net_pnl'].sum()), 2) if len(s_df) else 0.0,
            "sell_win_rate_pct": round(len(s_df[s_df['net_pnl'] > 0]) / len(s_df) * 100.0, 2) if len(s_df) else 0.0
        }

    return [
        make_dict(df24[is_mask], "IN_SAMPLE_TRAIN (2024-01 to 2024-08)"),
        make_dict(df24[wf_mask], "WALK_FORWARD_VAL (2024-09 to 2024-12)"),
        make_dict(df25, "PURE_OUT_OF_SAMPLE (Full Year 2025)"),
        make_dict(df25, "COST_SENSITIVITY_PLUS_50_PCT", cost_mult=1.5),
        make_dict(df25, "COST_SENSITIVITY_PLUS_100_PCT", cost_mult=2.0),
    ]


def main():
    logger.info("=== Starting Sub-Phase 7.5 Migration Matrix Runner ===")

    # 1. Load Canonical Data
    logger.info("Loading 2024 canonical synchronized M1 Bid/Ask pairs...")
    pairs_2024, summary_2024 = HistoricalDataLoader.load_bid_ask_pairs(
        bid_source=PROJECT_ROOT / "data/historical/dukascopy_archive/normalized_csv/annual/xauusd_m1_bid_20240101_20241231.csv",
        ask_source=PROJECT_ROOT / "data/historical/dukascopy_archive/normalized_csv/annual/xauusd_m1_ask_20240101_20241231.csv",
        symbol="XAUUSD",
        timeframe=CandleTimeframe.M1,
        timestamp_convention=TimestampConvention.START_OF_BAR,
        required_h1_warmup=200,
        dataset_identifier="XAUUSD_2024_CANONICAL"
    )
    quality_2024 = summary_2024["bid_quality"]

    logger.info("Loading 2025 canonical synchronized M1 Bid/Ask pairs...")
    pairs_2025, summary_2025 = HistoricalDataLoader.load_bid_ask_pairs(
        bid_source=PROJECT_ROOT / "data/historical/dukascopy_2025/normalized_csv/annual/xauusd_m1_bid_20250101_20251231.csv",
        ask_source=PROJECT_ROOT / "data/historical/dukascopy_2025/normalized_csv/annual/xauusd_m1_ask_20250101_20251231.csv",
        symbol="XAUUSD",
        timeframe=CandleTimeframe.M1,
        timestamp_convention=TimestampConvention.START_OF_BAR,
        required_h1_warmup=200,
        dataset_identifier="XAUUSD_2025_CANONICAL"
    )
    quality_2025 = summary_2025["bid_quality"]

    # Slices for Data Separation
    dt_eval_is = datetime(2024, 1, 15, 0, 0, tzinfo=timezone.utc)
    dt_end_is = datetime(2024, 8, 31, 23, 59, tzinfo=timezone.utc)
    pairs_is = [p for p in pairs_2024 if p.timestamp_utc <= dt_end_is]

    dt_eval_wf = datetime(2024, 9, 1, 0, 0, tzinfo=timezone.utc)
    dt_eval_oos = datetime(2025, 1, 15, 0, 0, tzinfo=timezone.utc)

    # Candidate definitions
    htf_candidates = [
        {
            "id": "CANDIDATE_B_M15_H1",
            "name": "Candidate B: M15 Signal + H1 Macro (M15 ATR)",
            "htf_cfg": HTFStrategyConfig(
                variant=HTFStrategyVariant.CANDIDATE_B_M15_H1,
                signal_timeframe=CandleTimeframe.M15,
                confirmation_timeframe=CandleTimeframe.H1,
                session_mode=HTFSessionFilterMode.ALL_SESSIONS
            ),
            "tf_desc": "M15 Trigger / H1 Confirm",
            "session_desc": "All Sessions (24h)"
        },
        {
            "id": "CANDIDATE_C_H1_M15",
            "name": "Candidate C: H1 Signal + M15 Intermediate (H1 ATR)",
            "htf_cfg": HTFStrategyConfig(
                variant=HTFStrategyVariant.CANDIDATE_C_H1_M15,
                signal_timeframe=CandleTimeframe.H1,
                confirmation_timeframe=CandleTimeframe.M15,
                session_mode=HTFSessionFilterMode.ALL_SESSIONS
            ),
            "tf_desc": "H1 Trigger / M15 Confirm",
            "session_desc": "All Sessions (24h)"
        },
        {
            "id": "CANDIDATE_D1_M15_LONDON",
            "name": "Candidate D1: M15 Signal + London Session",
            "htf_cfg": HTFStrategyConfig(
                variant=HTFStrategyVariant.CANDIDATE_D1_M15_LONDON,
                signal_timeframe=CandleTimeframe.M15,
                confirmation_timeframe=CandleTimeframe.H1,
                session_mode=HTFSessionFilterMode.LONDON
            ),
            "tf_desc": "M15 Trigger / H1 Confirm",
            "session_desc": "London Session (07:00-16:00 UTC)"
        },
        {
            "id": "CANDIDATE_D2_M15_NY",
            "name": "Candidate D2: M15 Signal + New York Session",
            "htf_cfg": HTFStrategyConfig(
                variant=HTFStrategyVariant.CANDIDATE_D2_M15_NY,
                signal_timeframe=CandleTimeframe.M15,
                confirmation_timeframe=CandleTimeframe.H1,
                session_mode=HTFSessionFilterMode.NEW_YORK
            ),
            "tf_desc": "M15 Trigger / H1 Confirm",
            "session_desc": "New York Session (12:00-21:00 UTC)"
        },
        {
            "id": "CANDIDATE_D3_M15_OVERLAP",
            "name": "Candidate D3: M15 Signal + London/NY Overlap",
            "htf_cfg": HTFStrategyConfig(
                variant=HTFStrategyVariant.CANDIDATE_D3_M15_OVERLAP,
                signal_timeframe=CandleTimeframe.M15,
                confirmation_timeframe=CandleTimeframe.H1,
                session_mode=HTFSessionFilterMode.LONDON_NY_OVERLAP
            ),
            "tf_desc": "M15 Trigger / H1 Confirm",
            "session_desc": "London/NY Overlap (12:00-16:00 UTC)"
        },
        {
            "id": "CANDIDATE_D4_M15_TIGHT_SPREAD",
            "name": "Candidate D4: M15 Signal + Tight Spread Gate (<=40 pts)",
            "htf_cfg": HTFStrategyConfig(
                variant=HTFStrategyVariant.CANDIDATE_D4_M15_TIGHT_SPREAD,
                signal_timeframe=CandleTimeframe.M15,
                confirmation_timeframe=CandleTimeframe.H1,
                session_mode=HTFSessionFilterMode.ALL_SESSIONS,
                max_allowed_spread_points=40.0
            ),
            "tf_desc": "M15 Trigger / H1 Confirm",
            "session_desc": "All Sessions (<=40 pts Spread Gate)"
        }
    ]

    all_summaries: list[dict] = []

    # 2. Add Candidate 0 (Baseline)
    base_summaries = load_baseline_candidate_0_metrics()
    all_summaries.extend(base_summaries)
    logger.info("Loaded Candidate 0 (Baseline) verified metrics from Step 4.")

    base_cfg = get_base_backtest_config()

    # 3. Phase A: In-Sample Training (Jan 15 - Aug 31, 2024)
    logger.info("\n--- Phase A: In-Sample Training Evaluation ---")
    for c in htf_candidates:
        logger.info(f"Running In-Sample: {c['name']}...")
        eng = HTFBacktestEngine(config=base_cfg, htf_config=c["htf_cfg"])
        rep = eng.run(pairs_is, quality_report=quality_2024, eval_start_utc=dt_eval_is)
        s = extract_report_summary(rep, c["id"], c["name"], "IN_SAMPLE_TRAIN (2024-01 to 2024-08)", c["tf_desc"], c["session_desc"])
        all_summaries.append(s)
        logger.info(f"  -> Trades: {s['trade_count']}, Net PnL: ${s['net_pnl_usd']:.2f}, NPF: {s['net_profit_factor']:.2f}, WR: {s['win_rate_pct']}%, DD: {s['max_drawdown_pct']}%")

        # Save individual candidate trades if any
        if rep.trades:
            tdf = pd.DataFrame([t.model_dump() for t in rep.trades])
            tdf.to_csv(OUTPUT_DIR / f"{c['id'].lower()}_is_trades.csv", index=False)

    # 4. Phase B: Walk-Forward Validation (Sep 01 - Dec 31, 2024)
    logger.info("\n--- Phase B: Walk-Forward Validation Evaluation ---")
    for c in htf_candidates:
        logger.info(f"Running Walk-Forward: {c['name']}...")
        eng = HTFBacktestEngine(config=base_cfg, htf_config=c["htf_cfg"])
        rep = eng.run(pairs_2024, quality_report=quality_2024, eval_start_utc=dt_eval_wf)
        s = extract_report_summary(rep, c["id"], c["name"], "WALK_FORWARD_VAL (2024-09 to 2024-12)", c["tf_desc"], c["session_desc"])
        all_summaries.append(s)
        logger.info(f"  -> Trades: {s['trade_count']}, Net PnL: ${s['net_pnl_usd']:.2f}, NPF: {s['net_profit_factor']:.2f}, WR: {s['win_rate_pct']}%, DD: {s['max_drawdown_pct']}%")
        if rep.trades:
            tdf = pd.DataFrame([t.model_dump() for t in rep.trades])
            tdf.to_csv(OUTPUT_DIR / f"{c['id'].lower()}_wf_trades.csv", index=False)

    # 5. Phase C: Pure Untouched Out-of-Sample (Full Year 2025)
    logger.info("\n--- Phase C: Pure Untouched Out-of-Sample Evaluation ---")
    for c in htf_candidates:
        logger.info(f"Running Pure OOS 2025: {c['name']}...")
        eng = HTFBacktestEngine(config=base_cfg, htf_config=c["htf_cfg"])
        rep = eng.run(pairs_2025, quality_report=quality_2025, eval_start_utc=dt_eval_oos)
        s = extract_report_summary(rep, c["id"], c["name"], "PURE_OUT_OF_SAMPLE (Full Year 2025)", c["tf_desc"], c["session_desc"])
        all_summaries.append(s)
        logger.info(f"  -> Trades: {s['trade_count']}, Net PnL: ${s['net_pnl_usd']:.2f}, NPF: {s['net_profit_factor']:.2f}, WR: {s['win_rate_pct']}%, DD: {s['max_drawdown_pct']}%")
        if rep.trades:
            tdf = pd.DataFrame([t.model_dump() for t in rep.trades])
            tdf.to_csv(OUTPUT_DIR / f"{c['id'].lower()}_oos_trades.csv", index=False)

    # 6. Phase D: Cost Sensitivity Stress Testing on Top Candidate (Candidate B)
    logger.info("\n--- Phase D: Cost Sensitivity Stress Testing ---")
    stress_configs = [
        ("COST_SENSITIVITY_PLUS_50_PCT", 1.5, 7.5, 7.5, 15.0, 7.50),
        ("COST_SENSITIVITY_PLUS_100_PCT", 2.0, 10.0, 10.0, 20.0, 10.00)
    ]
    cand_b = htf_candidates[0]
    for tag, mult, e_slip, x_slip, g_slip, comm in stress_configs:
        logger.info(f"Running Stress {tag} ({mult*100:.0f}% costs) on {cand_b['name']}...")
        stress_cfg = get_base_backtest_config(
            entry_slippage=e_slip,
            exit_slippage=x_slip,
            gap_slippage=g_slip,
            commission_per_lot=comm
        )
        eng = HTFBacktestEngine(config=stress_cfg, htf_config=cand_b["htf_cfg"])
        rep = eng.run(pairs_2025, quality_report=quality_2025, eval_start_utc=dt_eval_oos)
        s = extract_report_summary(rep, cand_b["id"], cand_b["name"], tag, cand_b["tf_desc"], cand_b["session_desc"], cost_multiplier=mult)
        all_summaries.append(s)
        logger.info(f"  -> Trades: {s['trade_count']}, Net PnL: ${s['net_pnl_usd']:.2f}, NPF: {s['net_profit_factor']:.2f}, WR: {s['win_rate_pct']}%, DD: {s['max_drawdown_pct']}%")

    # 7. Save Consolidated Matrix CSV & JSON
    summary_df = pd.DataFrame(all_summaries)
    csv_path = OUTPUT_DIR / "subphase_7_5_candidate_comparison.csv"
    json_path = OUTPUT_DIR / "subphase_7_5_candidate_comparison.json"
    
    summary_df.to_csv(csv_path, index=False)
    with open(json_path, "w") as f:
        json.dump(all_summaries, f, indent=2)

    logger.info(f"Consolidated Candidate Matrix saved to {csv_path} and {json_path}")

    # 8. Evaluate Objective Acceptance Gate
    logger.info("\n=== OBJECTIVE STRATEGY ACCEPTANCE GATE EVALUATION ===")
    gate_results = []
    
    # Candidate evaluation on Pure OOS 2025
    oos_results = [s for s in all_summaries if s["period"] == "PURE_OUT_OF_SAMPLE (Full Year 2025)"]
    for s in oos_results:
        cid = s["candidate_id"]
        cname = s["candidate_name"]
        npf = s["net_profit_factor"]
        exp = s["expectancy_usd_per_trade"]
        wr = s["win_rate_pct"]
        dd = s["max_drawdown_pct"]
        net_pnl = s["net_pnl_usd"]
        trades = s["trade_count"]

        # Formal Criteria
        t1_npf = npf >= 1.30
        t2_exp = exp >= 5.00
        t3_wr = wr >= 40.0
        t4_dd = dd <= 15.0
        t5_oos_pos = net_pnl > 0.0

        if trades < 30:
            classification = "INSUFFICIENT EVIDENCE (Low Trade Sample)"
        elif t1_npf and t2_exp and t3_wr and t4_dd and t5_oos_pos:
            classification = "APPROVED FOR EXTENDED PAPER VALIDATION"
        else:
            classification = "NOT APPROVED"

        gate_results.append({
            "candidate_id": cid,
            "candidate_name": cname,
            "trades": trades,
            "net_pnl_usd": net_pnl,
            "net_profit_factor": npf,
            "npf_pass": t1_npf,
            "expectancy_usd": exp,
            "expectancy_pass": t2_exp,
            "win_rate_pct": wr,
            "win_rate_pass": t3_wr,
            "max_drawdown_pct": dd,
            "drawdown_pass": t4_dd,
            "oos_positive_pass": t5_oos_pos,
            "gate_classification": classification
        })
        logger.info(f"{cid} Gate Classification: {classification} (NPF: {npf:.2f}, Exp: ${exp:.2f}, WR: {wr:.1f}%, DD: {dd:.1f}%, OOS PnL: ${net_pnl:.2f})")

    gate_path = OUTPUT_DIR / "objective_acceptance_gate_results.json"
    with open(gate_path, "w") as f:
        json.dump(gate_results, f, indent=2)

    logger.info("=== Sub-Phase 7.5 Matrix Runner Complete ===")


if __name__ == "__main__":
    main()
