"""
Sub-Phase 7.5: Strategic Architecture Migration Runner & Evaluation.
Project: XAUUSD AI TRADER v2.1
Mode: STRICTLY PAPER / HISTORICAL SIMULATION ONLY

Executes:
1. Candidate 0: Baseline Phase 3 Strategy (M5 Signal, M15/H1 Confirm, M5 ATR)
2. Candidate B: Higher-Timeframe M15 Signal + H1 Macro Confirmation (M15 ATR)
3. Candidate C: Higher-Timeframe H1 Signal + M15 Confirmation (H1 ATR)
4. Candidate D1: M15 Signal + London Session (07:00-16:00 UTC)
5. Candidate D2: M15 Signal + New York Session (12:00-21:00 UTC)
6. Candidate D3: M15 Signal + London/NY Overlap (12:00-16:00 UTC)
7. Candidate D4: M15 Signal + Tight Spread Gate (<= 40.0 points)

Across:
- In-Sample Training: Jan 01, 2024 - Aug 31, 2024
- Walk-Forward Validation: Sep 01, 2024 - Dec 31, 2024
- Pure Untouched Out-of-Sample: Jan 01, 2025 - Dec 31, 2025
- Cost Sensitivity Stress Testing (+50%, +100% slippage/costs)
"""
import sys
import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import json
import hashlib
from datetime import datetime, timezone
import numpy as np
import pandas as pd

from backend.core.logger import logger
from backend.core.types import CandleTimeframe
from backend.strategy.schemas import SignalDirection
from backend.strategy.htf_schemas import (
    HTFStrategyConfig,
    HTFStrategyVariant,
    HTFSessionFilterMode
)
from backend.strategy.htf_candidate import HTFRulesEngine
from backend.backtesting.schemas import (
    BacktestConfiguration,
    BacktestMode,
    BacktestReport,
    TimestampConvention
)
from backend.backtesting.data_loader import HistoricalDataLoader
from backend.backtesting.engine import HistoricalBacktestEngine
from backend.backtesting.htf_engine import HTFBacktestEngine
from backend.risk.sizing import SimulationSizingModel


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
    candidate_name: str,
    period_name: str,
    timeframe_desc: str,
    session_desc: str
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
    max_dd_usd = round(report.metrics.max_drawdown_usd, 2)

    return {
        "candidate_name": candidate_name,
        "period": period_name,
        "timeframe": timeframe_desc,
        "session": session_desc,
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


def run_experiment_pipeline():
    logger.info("=== Starting Sub-Phase 7.5 Migration Pipeline ===")
    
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
    # Note: Warmup runs from Jan 01 2024 so indicators are fully primed.
    # In-Sample eval window: Jan 15 2024 (post-warmup) to Aug 31 2024
    dt_eval_is = datetime(2024, 1, 15, 0, 0, tzinfo=timezone.utc)
    dt_end_is = datetime(2024, 8, 31, 23, 59, tzinfo=timezone.utc)
    
    # Walk-forward validation: Sep 01 2024 to Dec 31 2024
    dt_eval_wf = datetime(2024, 9, 1, 0, 0, tzinfo=timezone.utc)
    
    pairs_is = [p for p in pairs_2024 if p.timestamp_utc <= dt_end_is]
    
    # Define Candidate Configurations
    candidates = [
        {
            "id": "CANDIDATE_0_BASELINE",
            "name": "Phase 3 Baseline (M5 Signal, M15/H1 Confirm, M5 ATR)",
            "engine_class": "BASELINE",
            "htf_cfg": None,
            "tf_desc": "M5 Trigger / H1 Confirm",
            "session_desc": "All Sessions (24h)"
        },
        {
            "id": "CANDIDATE_B_M15_H1",
            "name": "Candidate B: M15 Signal + H1 Macro (M15 ATR)",
            "engine_class": "HTF",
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
            "engine_class": "HTF",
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
            "engine_class": "HTF",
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
            "engine_class": "HTF",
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
            "engine_class": "HTF",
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
            "engine_class": "HTF",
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

    all_summaries = []

    # =========================================================================
    # PHASE A: IN-SAMPLE TRAINING EVALUATION (Jan-Aug 2024)
    # =========================================================================
    logger.info("\n--- Phase A: In-Sample Training (Jan 01 - Aug 31, 2024) ---")
    base_cfg = get_base_backtest_config()
    
    for c in candidates:
        logger.info(f"Running In-Sample: {c['name']}...")
        if c["engine_class"] == "BASELINE":
            eng = HistoricalBacktestEngine(config=base_cfg)
        else:
            eng = HTFBacktestEngine(config=base_cfg, htf_config=c["htf_cfg"])
            
        rep = eng.run(pairs_is, quality_report=quality_2024, eval_start_utc=dt_eval_is)
        s = extract_report_summary(rep, c["name"], "IN_SAMPLE_TRAIN (2024-01 to 2024-08)", c["tf_desc"], c["session_desc"])
        s["candidate_id"] = c["id"]
        all_summaries.append(s)
        logger.info(f"  -> Trades: {s['trade_count']}, Net PnL: ${s['net_pnl_usd']:.2f}, NPF: {s['net_profit_factor']:.2f}, WR: {s['win_rate_pct']}%, DD: {s['max_drawdown_pct']}%")

    # =========================================================================
    # PHASE B: WALK-FORWARD VALIDATION EVALUATION (Sep-Dec 2024)
    # =========================================================================
    logger.info("\n--- Phase B: Walk-Forward Validation (Sep 01 - Dec 31, 2024) ---")
    # Warmup uses all 2024 candles, evaluation starts at Sep 01 2024
    for c in candidates:
        logger.info(f"Running Walk-Forward: {c['name']}...")
        if c["engine_class"] == "BASELINE":
            eng = HistoricalBacktestEngine(config=base_cfg)
        else:
            eng = HTFBacktestEngine(config=base_cfg, htf_config=c["htf_cfg"])
            
        rep = eng.run(pairs_2024, quality_report=quality_2024, eval_start_utc=dt_eval_wf)
        s = extract_report_summary(rep, c["name"], "WALK_FORWARD_VAL (2024-09 to 2024-12)", c["tf_desc"], c["session_desc"])
        s["candidate_id"] = c["id"]
        all_summaries.append(s)
        logger.info(f"  -> Trades: {s['trade_count']}, Net PnL: ${s['net_pnl_usd']:.2f}, NPF: {s['net_profit_factor']:.2f}, WR: {s['win_rate_pct']}%, DD: {s['max_drawdown_pct']}%")

    # =========================================================================
    # PHASE C: UNTOUCHED PURE OUT-OF-SAMPLE EVALUATION (Full Year 2025)
    # =========================================================================
    logger.info("\n--- Phase C: Pure Untouched Out-of-Sample (Full Year 2025) ---")
    dt_eval_2025 = datetime(2025, 1, 15, 0, 0, tzinfo=timezone.utc)
    
    for c in candidates:
        logger.info(f"Running Pure OOS 2025: {c['name']}...")
        if c["engine_class"] == "BASELINE":
            eng = HistoricalBacktestEngine(config=base_cfg)
        else:
            eng = HTFBacktestEngine(config=base_cfg, htf_config=c["htf_cfg"])
            
        rep = eng.run(pairs_2025, quality_report=quality_2025, eval_start_utc=dt_eval_2025)
        s = extract_report_summary(rep, c["name"], "PURE_OUT_OF_SAMPLE (Full Year 2025)", c["tf_desc"], c["session_desc"])
        s["candidate_id"] = c["id"]
        all_summaries.append(s)
        logger.info(f"  -> Trades: {s['trade_count']}, Net PnL: ${s['net_pnl_usd']:.2f}, NPF: {s['net_profit_factor']:.2f}, WR: {s['win_rate_pct']}%, DD: {s['max_drawdown_pct']}%")

    # =========================================================================
    # PHASE D: COST SENSITIVITY STRESS TEST (Full Year 2024)
    # Testing Base vs +50% Slippage vs +100% Slippage on Top Candidate & Baseline
    # =========================================================================
    logger.info("\n--- Phase D: Transaction Cost Sensitivity Stress Testing ---")
    stress_configs = [
        ("BASE_COSTS", 5.0, 5.0, 10.0, 5.00),
        ("STRESS_PLUS_50PCT_SLIPPAGE", 7.5, 7.5, 15.0, 5.00),
        ("STRESS_PLUS_100PCT_SLIPPAGE_AND_COMM", 10.0, 10.0, 20.0, 7.00)
    ]
    
    # Stress test Baseline and Candidate B
    stress_candidates = [candidates[0], candidates[1]]
    for cost_label, e_slip, x_slip, g_slip, comm in stress_configs:
        c_cfg = get_base_backtest_config(
            entry_slippage=e_slip,
            exit_slippage=x_slip,
            gap_slippage=g_slip,
            commission_per_lot=comm
        )
        for c in stress_candidates:
            logger.info(f"Running Cost Stress ({cost_label}): {c['name']}...")
            if c["engine_class"] == "BASELINE":
                eng = HistoricalBacktestEngine(config=c_cfg)
            else:
                eng = HTFBacktestEngine(config=c_cfg, htf_config=c["htf_cfg"])
            rep = eng.run(pairs_2024, quality_report=quality_2024, eval_start_utc=dt_eval_is)
            s = extract_report_summary(rep, c["name"], f"COST_STRESS_{cost_label} (2024)", c["tf_desc"], c["session_desc"])
            s["candidate_id"] = c["id"]
            s["cost_stress_scenario"] = cost_label
            all_summaries.append(s)

    # Convert summaries to DataFrame and save
    df_results = pd.DataFrame(all_summaries)
    csv_path = OUTPUT_DIR / "subphase_7_5_candidate_comparison.csv"
    df_results.to_csv(csv_path, index=False)
    logger.info(f"Saved complete comparison results to {csv_path} ({len(df_results)} rows).")

    json_path = OUTPUT_DIR / "subphase_7_5_candidate_comparison.json"
    with open(json_path, "w") as f:
        json.dump(all_summaries, f, indent=2)
    logger.info(f"Saved JSON summary to {json_path}.")

    logger.info("=== Sub-Phase 7.5 Migration Pipeline Completed Successfully! ===")
    return df_results


if __name__ == "__main__":
    run_experiment_pipeline()
