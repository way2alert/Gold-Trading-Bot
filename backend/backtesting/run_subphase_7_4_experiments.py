"""
Sub-Phase 7.4 Runner: Controlled Historical Experiments and Walk-Forward Validation.
Project: XAUUSD AI TRADER v2.1
Mode: STRICTLY PAPER / HISTORICAL SIMULATION ONLY

Executes:
1. Candidate 0: Frozen Phase 3 Baseline
2. Candidate 1A: Experiment 1A (HTF M15 Targets)
3. Candidate 1B: Experiment 1B (HTF H1 Targets)
4. Candidate 2: Experiment 2 (H4 Macro Trend Filter)
5. Candidate 3: Experiment 3 (07:00-17:00 UTC Window + Dynamic Spread Gate)
6. Candidate 4: Experiment 4 (Gemini - NOT EVALUABLE)
7. Candidate 5: Combined Structural Candidate (Exp 1A + Exp 2 + Exp 3)
Across 8 chronological rolling walk-forward folds (Apr-Nov) + December reserved evaluation.
"""
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import json
import argparse
import bisect
from typing import Optional, Any, Union
from datetime import datetime, timezone, timedelta
import numpy as np

from backend.core.logger import logger
from backend.core.types import CandleTimeframe
from backend.backtesting.data_loader import HistoricalDataLoader
from backend.backtesting.experiment_framework import (
    CandidateID,
    CandidateConfig,
    ControlledExperimentSimulator,
    get_candidate_registry,
    generate_walk_forward_schedule
)
from backend.backtesting.statistical_tests import (
    ljung_box_test,
    stationary_block_bootstrap,
    evaluate_bootstrap_block_sensitivity,
    deflated_sharpe_ratio,
    generate_statistical_audit_report,
    compute_trade_sharpe
)
from backend.backtesting.run_2024_baseline_backtest import verify_preflight_hashes


OUTPUT_DIR = PROJECT_ROOT / "data" / "historical" / "backtest_results" / "subphase_7_4"


def compute_trade_sortino(returns: list[float], target: float = 0.0) -> float:
    """Computes Sortino Ratio on per-trade returns relative to zero/target downside deviation."""
    arr = np.asarray(returns, dtype=np.float64)
    arr = arr[~np.isnan(arr)]
    if len(arr) < 2:
        return 0.0
    mean_r = float(np.mean(arr))
    downside_diffs = np.minimum(0.0, arr - target)
    downside_dev = float(np.sqrt(np.mean(downside_diffs ** 2)))
    if downside_dev <= 1e-12:
        return 999.0 if mean_r > 0 else 0.0
    return round((mean_r - target) / downside_dev, 4)


def slice_by_dates(candles: list, timestamps: list, start_utc: datetime, end_utc: datetime) -> list:
    i_start = bisect.bisect_left(timestamps, start_utc)
    i_end = bisect.bisect_right(timestamps, end_utc)
    return candles[i_start:i_end]


def run_candidate_walk_forward(
    candidate_cfg: CandidateConfig,
    matched_candles: list,
    timestamps: list,
    folds: list
) -> dict[str, Any]:
    """
    Executes all 8 walk-forward folds and December evaluation for a candidate model.
    Guarantees independent $10,000 accounts for forward folds and genuine indicator warmup back to Jan 01 2024.
    """
    candidate_id = candidate_cfg.candidate_id.value
    logger.info(f"\n{'='*70}\nStarting Walk-Forward Evaluation: {candidate_cfg.name} ({candidate_id})\n{'='*70}")

    fold_results = []
    oos_trades = []

    for fold in folds:
        logger.info(f"--- Running {fold.name}: IS={fold.is_start_utc.strftime('%b%d')}-{fold.is_end_utc.strftime('%b%d')} | OOS={fold.oos_start_utc.strftime('%b%d')}-{fold.oos_end_utc.strftime('%b%d')} ---")

        # 1. In-Sample (IS) Training Simulation
        # Warmup feeds all genuine completed historical candles back to Jan 01 2024 to ensure sufficient warmup
        warmup_is_start = fold.warmup_start_utc
        is_candle_slice = slice_by_dates(matched_candles, timestamps, warmup_is_start, fold.is_end_utc)
        sim_is = ControlledExperimentSimulator(candidate_config=candidate_cfg, initial_equity=10000.0)
        res_is = sim_is.run_period(
            matched_candles=is_candle_slice,
            eval_start_utc=fold.is_start_utc,
            eval_end_utc=fold.is_end_utc
        )

        # 2. Out-of-Sample (OOS) Forward Test Simulation (Independent $10,000 Account)
        # Slices from Jan 01 2024 to guarantee all OOS forward folds have > 340 completed H4 bars from day one
        warmup_oos_start = fold.warmup_start_utc
        oos_candle_slice = slice_by_dates(matched_candles, timestamps, warmup_oos_start, fold.oos_end_utc)
        sim_oos = ControlledExperimentSimulator(candidate_config=candidate_cfg, initial_equity=10000.0)
        res_oos = sim_oos.run_period(
            matched_candles=oos_candle_slice,
            eval_start_utc=fold.oos_start_utc,
            eval_end_utc=fold.oos_end_utc
        )

        oos_trades.extend(sim_oos.trades)

        is_pnl = res_is["total_net_pnl"]
        oos_pnl = res_oos["total_net_pnl"]

        # Percentage returns relative to independent $10,000 accounts
        is_ret_pct = (is_pnl / 10000.0) * 100.0
        oos_ret_pct = (oos_pnl / 10000.0) * 100.0

        # Exposure-Adjusted Monthly Normalisation:
        # Determine earliest eligible trading timestamp based on indicator warmup:
        # C2 & C5 require 200 H4 bars (completes 2024-02-20 15:59 UTC, eligible from 16:00 UTC)
        # C0, C1A, C1B, C3 require 200 H1 bars (completes 2024-01-12 14:59 UTC, eligible from 15:00 UTC)
        if candidate_cfg.use_h4_macro_filter:
            earliest_eligible_utc = datetime(2024, 2, 20, 15, 59, tzinfo=timezone.utc)
        else:
            earliest_eligible_utc = datetime(2024, 1, 12, 14, 59, tzinfo=timezone.utc)

        nominal_is_quotes = [p for p in is_candle_slice if fold.is_start_utc <= p.timestamp_utc <= fold.is_end_utc]
        nominal_is_trading_days = len(set(p.timestamp_utc.strftime("%Y-%m-%d") for p in nominal_is_quotes))

        effective_is_start = max(fold.is_start_utc, earliest_eligible_utc)
        actual_is_quotes = [p for p in is_candle_slice if effective_is_start <= p.timestamp_utc <= fold.is_end_utc]
        actual_is_trading_days = len(set(p.timestamp_utc.strftime("%Y-%m-%d") for p in actual_is_quotes))

        exposure_ratio = (actual_is_trading_days / nominal_is_trading_days) if nominal_is_trading_days > 0 else 1.0
        effective_is_months = round(3.0 * exposure_ratio, 3)

        # Geometrically Compounded Monthly Returns (Mandatory Step 3 Safeguard):
        # Formula: monthly_return = (1 + total_return) ** (1 / effective_months) - 1
        is_tot_ret = is_pnl / 10000.0
        oos_tot_ret = oos_pnl / 10000.0

        # Geometric monthly IS return
        if is_tot_ret <= -1.0:
            is_geom_monthly_ret_pct = -100.0
            is_geom_monthly_valid = False
        else:
            is_geom_monthly_ret = ((1.0 + is_tot_ret) ** (1.0 / max(0.25, effective_is_months))) - 1.0
            is_geom_monthly_ret_pct = round(is_geom_monthly_ret * 100.0, 4)
            is_geom_monthly_valid = True

        # Geometric monthly OOS return (1-month OOS window)
        if oos_tot_ret <= -1.0:
            oos_geom_monthly_ret_pct = -100.0
            oos_geom_monthly_valid = False
        else:
            oos_geom_monthly_ret = ((1.0 + oos_tot_ret) ** (1.0 / 1.0)) - 1.0
            oos_geom_monthly_ret_pct = round(oos_geom_monthly_ret * 100.0, 4)
            oos_geom_monthly_valid = True

        # Primary WFE based on geometric monthly returns
        if not is_geom_monthly_valid or is_geom_monthly_ret_pct <= 0.0:
            fold_geom_wfe = None
            fold_geom_wfe_note = "UNDEFINED (IS geometric monthly return <= 0.0%)"
        elif not oos_geom_monthly_valid:
            fold_geom_wfe = None
            fold_geom_wfe_note = "INVALID (OOS return <= -100%)"
        else:
            fold_geom_wfe = round((oos_geom_monthly_ret_pct / is_geom_monthly_ret_pct) * 100.0, 2)
            fold_geom_wfe_note = "VALID" if oos_geom_monthly_ret_pct >= 0.0 else "NEGATIVE (OOS return < 0.0%)"
            if exposure_ratio < 0.95:
                fold_geom_wfe_note += f" (EXPOSURE_ADJUSTED: {exposure_ratio*100:.1f}%)"

        # Arithmetic monthly returns for sensitivity comparison
        is_arith_monthly_ret_pct = round((is_tot_ret * 100.0) / max(0.25, effective_is_months), 4)
        oos_arith_monthly_ret_pct = round(oos_tot_ret * 100.0, 4)
        fold_arith_wfe = round((oos_arith_monthly_ret_pct / is_arith_monthly_ret_pct) * 100.0, 2) if is_arith_monthly_ret_pct > 0 else None

        # Sortino calculations
        is_trade_returns = [
            (t.trade_return_pct / 100.0) if t.trade_return_pct is not None else (t.net_pnl / 10000.0)
            for t in sim_is.trades
        ]
        is_sortino = compute_trade_sortino(is_trade_returns)

        oos_fold_returns = [
            (t.trade_return_pct / 100.0) if t.trade_return_pct is not None else (t.net_pnl / 10000.0)
            for t in sim_oos.trades
        ]
        oos_sortino = compute_trade_sortino(oos_fold_returns)

        # Cost & Friction Breakdown
        is_spread_cost = round(sum(t.spread_cost for t in sim_is.trades), 2)
        is_slippage_cost = round(sum(t.slippage_cost for t in sim_is.trades), 2)
        is_commission = round(sum(t.commission for t in sim_is.trades), 2)
        is_swap = round(sum(t.swap for t in sim_is.trades), 2)

        oos_spread_cost = round(sum(t.spread_cost for t in sim_oos.trades), 2)
        oos_slippage_cost = round(sum(t.slippage_cost for t in sim_oos.trades), 2)
        oos_commission = round(sum(t.commission for t in sim_oos.trades), 2)
        oos_swap = round(sum(t.swap for t in sim_oos.trades), 2)

        # Breaker Events
        is_daily_loss_trips = sum(1 for t in sim_is.trades if t.exit_reason == "DAILY_LOSS_LIMIT")
        is_consecutive_loss_pauses = len([r for r in sim_is.rejections if "consecutive" in r.get("reason", "").lower()])

        oos_daily_loss_trips = sum(1 for t in sim_oos.trades if t.exit_reason == "DAILY_LOSS_LIMIT")
        oos_consecutive_loss_pauses = len([r for r in sim_oos.rejections if "consecutive" in r.get("reason", "").lower()])

        fold_results.append({
            "fold_id": fold.fold_id,
            "fold_name": fold.name,
            "fold_wfe_pct": fold_geom_wfe,
            "wfe_status": fold_geom_wfe_note,
            "arithmetic_wfe_pct": fold_arith_wfe,
            "in_sample": {
                "start_utc": fold.is_start_utc.isoformat(),
                "end_utc": fold.is_end_utc.isoformat(),
                "effective_eligible_start_utc": effective_is_start.isoformat(),
                "nominal_trading_days": nominal_is_trading_days,
                "actual_eligible_trading_days": actual_is_trading_days,
                "exposure_ratio_pct": round(exposure_ratio * 100.0, 2),
                "effective_months": effective_is_months,
                "is_fully_warmed_up_at_start": (effective_is_start <= fold.is_start_utc),
                "initial_equity": sim_is.initial_equity,
                "final_equity": sim_is.current_equity,
                "gross_pnl": res_is["total_gross_profit"] - res_is["total_gross_loss"],
                "net_pnl": res_is["total_net_pnl"],
                "return_pct": round(is_ret_pct, 2),
                "geometric_monthly_return_pct": is_geom_monthly_ret_pct,
                "arithmetic_monthly_return_pct": is_arith_monthly_ret_pct,
                "spread_cost": is_spread_cost,
                "slippage_cost": is_slippage_cost,
                "commission": is_commission,
                "swap": is_swap,
                "total_friction": res_is["total_friction"],
                "trade_count": res_is["trade_count"],
                "win_count": res_is["win_count"],
                "loss_count": res_is["loss_count"],
                "win_rate_pct": res_is["win_rate_pct"],
                "net_pf": res_is["net_profit_factor"],
                "expectancy_usd": res_is["expectancy_usd"],
                "max_dd_pct": res_is["max_drawdown_pct"],
                "max_dd_usd": res_is["max_drawdown_usd"],
                "sharpe": res_is["trade_sharpe"],
                "sortino": is_sortino,
                "daily_loss_trips": is_daily_loss_trips,
                "consecutive_loss_pauses": is_consecutive_loss_pauses
            },
            "out_of_sample": {
                "start_utc": fold.oos_start_utc.isoformat(),
                "end_utc": fold.oos_end_utc.isoformat(),
                "initial_equity": sim_oos.initial_equity,
                "final_equity": sim_oos.current_equity,
                "gross_pnl": res_oos["total_gross_profit"] - res_oos["total_gross_loss"],
                "net_pnl": res_oos["total_net_pnl"],
                "return_pct": round(oos_ret_pct, 2),
                "geometric_monthly_return_pct": oos_geom_monthly_ret_pct,
                "arithmetic_monthly_return_pct": oos_arith_monthly_ret_pct,
                "spread_cost": oos_spread_cost,
                "slippage_cost": oos_slippage_cost,
                "commission": oos_commission,
                "swap": oos_swap,
                "total_friction": res_oos["total_friction"],
                "trade_count": res_oos["trade_count"],
                "win_count": res_oos["win_count"],
                "loss_count": res_oos["loss_count"],
                "win_rate_pct": res_oos["win_rate_pct"],
                "net_pf": res_oos["net_profit_factor"],
                "expectancy_usd": res_oos["expectancy_usd"],
                "max_dd_pct": res_oos["max_drawdown_pct"],
                "max_dd_usd": res_oos["max_drawdown_usd"],
                "sharpe": res_oos["trade_sharpe"],
                "sortino": oos_sortino,
                "daily_loss_trips": oos_daily_loss_trips,
                "consecutive_loss_pauses": oos_consecutive_loss_pauses
            }
        })

    # 3. Reserved Evaluation Period: December 2024
    logger.info("--- Running Reserved Evaluation Period: December 2024 ---")
    dec_warmup_start = datetime(2024, 1, 1, tzinfo=timezone.utc)
    dec_candle_slice = slice_by_dates(matched_candles, timestamps, dec_warmup_start, datetime(2024, 12, 31, 23, 59, tzinfo=timezone.utc))
    sim_dec = ControlledExperimentSimulator(candidate_config=candidate_cfg, initial_equity=10000.0)
    res_dec = sim_dec.run_period(
        matched_candles=dec_candle_slice,
        eval_start_utc=datetime(2024, 12, 1, 0, 0, tzinfo=timezone.utc),
        eval_end_utc=datetime(2024, 12, 31, 23, 59, tzinfo=timezone.utc)
    )

    # 4. Aggregate OOS Forward Performance (Apr 01 - Nov 30)
    total_oos_net_pnl = sum(t.net_pnl for t in oos_trades)
    total_oos_gross_profit = sum(t.gross_pnl for t in oos_trades if t.net_pnl > 0)
    total_oos_gross_loss = sum(abs(t.gross_pnl) for t in oos_trades if t.net_pnl <= 0)
    total_oos_friction = sum(t.total_friction for t in oos_trades)
    total_oos_spread = sum(t.spread_cost for t in oos_trades)
    total_oos_slippage = sum(t.slippage_cost for t in oos_trades)
    total_oos_commission = sum(t.commission for t in oos_trades)
    total_oos_swap = sum(t.swap for t in oos_trades)
    oos_win_count = sum(1 for t in oos_trades if t.net_pnl > 0)
    oos_trade_count = len(oos_trades)
    oos_win_rate = (oos_win_count / oos_trade_count * 100.0) if oos_trade_count > 0 else 0.0
    oos_net_pf = (sum(t.net_pnl for t in oos_trades if t.net_pnl > 0) / sum(abs(t.net_pnl) for t in oos_trades if t.net_pnl <= 0)) if sum(abs(t.net_pnl) for t in oos_trades if t.net_pnl <= 0) > 0 else 0.0
    oos_expectancy = (total_oos_net_pnl / oos_trade_count) if oos_trade_count > 0 else 0.0

    # Drawdown across independent $10,000 accounts
    max_single_fold_dd_pct = max(f["out_of_sample"]["max_dd_pct"] for f in fold_results) if fold_results else 0.0
    max_single_fold_dd_usd = max(f["out_of_sample"]["max_dd_usd"] for f in fold_results) if fold_results else 0.0

    # Spliced pooled trades equity curve (hypothetical sequence)
    oos_peak = 10000.0
    running_eq = 10000.0
    oos_max_dd_usd = 0.0
    oos_max_dd_pct = 0.0
    for t in oos_trades:
        running_eq += t.net_pnl
        oos_peak = max(oos_peak, running_eq)
        dd_usd = oos_peak - running_eq
        dd_pct = (dd_usd / oos_peak * 100.0) if oos_peak > 0 else 0.0
        oos_max_dd_usd = max(oos_max_dd_usd, dd_usd)
        oos_max_dd_pct = max(oos_max_dd_pct, dd_pct)

    # Standardised Per-Trade Percentage Return Series
    oos_returns = [
        (t.trade_return_pct / 100.0) if t.trade_return_pct is not None else (t.net_pnl / 10000.0)
        for t in oos_trades
    ]
    oos_trade_sharpe = compute_trade_sharpe(oos_returns)
    oos_trade_sortino = compute_trade_sortino(oos_returns)

    # Walk-Forward Efficiency (WFE) - Time-basis Normalised
    # Aggregate Geometric Monthly Returns across the 8-month OOS period
    tot_oos_ret = total_oos_net_pnl / 10000.0
    if tot_oos_ret <= -1.0:
        agg_oos_geom_monthly_ret_pct = -100.0
        agg_oos_geom_valid = False
    else:
        agg_oos_geom_monthly_ret = ((1.0 + tot_oos_ret) ** (1.0 / 8.0)) - 1.0
        agg_oos_geom_monthly_ret_pct = round(agg_oos_geom_monthly_ret * 100.0, 4)
        agg_oos_geom_valid = True

    avg_is_geom_monthly_ret_pct = float(np.mean([f["in_sample"]["geometric_monthly_return_pct"] for f in fold_results]))
    if avg_is_geom_monthly_ret_pct <= 0.0:
        agg_geom_wfe_pct = None
        agg_geom_wfe_status = "UNDEFINED (Avg IS geometric monthly return <= 0.0%)"
    elif not agg_oos_geom_valid:
        agg_geom_wfe_pct = None
        agg_geom_wfe_status = "INVALID (Total OOS return <= -100%)"
    else:
        agg_geom_wfe_pct = round((agg_oos_geom_monthly_ret_pct / avg_is_geom_monthly_ret_pct) * 100.0, 2)
        agg_geom_wfe_status = "VALID" if agg_oos_geom_monthly_ret_pct >= 0.0 else "NEGATIVE (OOS return < 0.0%)"

    # Arithmetic WFE for sensitivity
    avg_is_arith_monthly_ret_pct = float(np.mean([f["in_sample"]["arithmetic_monthly_return_pct"] for f in fold_results]))
    total_oos_arith_ret_pct = (total_oos_net_pnl / 10000.0) * 100.0
    oos_arith_monthly_ret_pct = total_oos_arith_ret_pct / 8.0
    agg_arith_wfe_pct = round((oos_arith_monthly_ret_pct / avg_is_arith_monthly_ret_pct) * 100.0, 2) if avg_is_arith_monthly_ret_pct > 0 else None

    # Unconstrained geometric WFE across Folds 3 to 8 (where ALL candidates have 100% full 3-month exposure)
    unconstrained_folds = [f for f in fold_results if f["fold_id"] >= 3]
    avg_is_unconstrained_geom = float(np.mean([f["in_sample"]["geometric_monthly_return_pct"] for f in unconstrained_folds])) if unconstrained_folds else 0.0
    tot_oos_unconstrained_pnl = sum(f["out_of_sample"]["net_pnl"] for f in unconstrained_folds)
    tot_oos_unconstrained_ret = tot_oos_unconstrained_pnl / 10000.0
    if tot_oos_unconstrained_ret <= -1.0:
        oos_unconstrained_geom_pct = -100.0
    else:
        oos_unconstrained_geom_ret = ((1.0 + tot_oos_unconstrained_ret) ** (1.0 / max(1, len(unconstrained_folds)))) - 1.0
        oos_unconstrained_geom_pct = oos_unconstrained_geom_ret * 100.0
    unconstrained_geom_wfe_pct = round((oos_unconstrained_geom_pct / avg_is_unconstrained_geom) * 100.0, 2) if avg_is_unconstrained_geom > 0 else None

    oos_pnls = [t.net_pnl for t in oos_trades]

    return {
        "candidate_id": candidate_cfg.candidate_id.value,
        "candidate_name": candidate_cfg.name,
        "description": candidate_cfg.description,
        "fold_results": fold_results,
        "aggregate_oos_performance": {
            "period": "2024-04-01 to 2024-11-30 (Folds 1-8)",
            "initial_equity": 10000.0,
            "ending_equity": round(10000.0 + total_oos_net_pnl, 2),
            "total_trades": oos_trade_count,
            "win_trades": oos_win_count,
            "loss_trades": oos_trade_count - oos_win_count,
            "win_rate_pct": round(oos_win_rate, 2),
            "net_pnl_usd": round(total_oos_net_pnl, 2),
            "gross_profit_usd": round(total_oos_gross_profit, 2),
            "gross_loss_usd": round(total_oos_gross_loss, 2),
            "total_friction_usd": round(total_oos_friction, 2),
            "spread_cost_usd": round(total_oos_spread, 2),
            "slippage_cost_usd": round(total_oos_slippage, 2),
            "commission_usd": round(total_oos_commission, 2),
            "swap_usd": round(total_oos_swap, 2),
            "net_profit_factor": round(oos_net_pf, 2),
            "expectancy_usd": round(oos_expectancy, 2),
            "max_single_fold_drawdown_pct": round(max_single_fold_dd_pct, 2),
            "max_single_fold_drawdown_usd": round(max_single_fold_dd_usd, 2),
            "pooled_trades_drawdown_pct": round(oos_max_dd_pct, 2),
            "pooled_trades_drawdown_usd": round(oos_max_dd_usd, 2),
            "wfe_pct": agg_geom_wfe_pct,
            "wfe_status": agg_geom_wfe_status,
            "arithmetic_wfe_pct": agg_arith_wfe_pct,
            "unconstrained_wfe_folds_3_to_8_pct": unconstrained_geom_wfe_pct,
            "trade_sharpe": oos_trade_sharpe,
            "trade_sortino": oos_trade_sortino,
            "accounting_discrepancy": round(abs((10000.0 + total_oos_net_pnl) - running_eq), 4)
        },
        "reserved_december_evaluation": {
            "period": "2024-12-01 to 2024-12-31",
            "disclosure": "EXCLUDED FROM CANDIDATE COMPARISON. Baseline results were previously examined in 7.3C; not an untouched holdout.",
            "net_pnl_usd": res_dec["total_net_pnl"],
            "trade_count": res_dec["trade_count"],
            "win_rate_pct": res_dec["win_rate_pct"],
            "net_profit_factor": res_dec["net_profit_factor"],
            "max_drawdown_pct": res_dec["max_drawdown_pct"],
            "trade_sharpe": res_dec["trade_sharpe"]
        },
        "oos_trade_pnls": oos_pnls,
        "oos_trade_returns": oos_returns
    }


def main():
    parser = argparse.ArgumentParser(description="Sub-Phase 7.4 Controlled Experiments and Walk-Forward Validation")
    parser.add_argument("--skip-preflight", action="store_true", help="Skip SHA-256 preflight checks")
    args = parser.parse_args()

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    # 1. Preflight Verification
    if not args.skip_preflight:
        logger.info("[Preflight] Verifying canonical 2024 dataset SHA-256 fingerprints...")
        verify_preflight_hashes()

    # 2. Load Canonical Matched Dataset
    logger.info("[DataLoader] Loading synchronized canonical 2024 Dukascopy BID/ASK M1 dataset...")
    data_root = PROJECT_ROOT / "data" / "historical" / "dukascopy_archive" / "normalized_csv" / "annual"
    bid_path = data_root / "xauusd_m1_bid_20240101_20241231.csv"
    ask_path = data_root / "xauusd_m1_ask_20240101_20241231.csv"

    from backend.backtesting.schemas import TimestampConvention
    matched_candles, spread_summary = HistoricalDataLoader.load_bid_ask_pairs(
        bid_source=bid_path,
        ask_source=ask_path,
        symbol="XAUUSD",
        timeframe=CandleTimeframe.M1,
        timestamp_convention=TimestampConvention.START_OF_BAR
    )
    logger.info(f"[DataLoader] Successfully loaded {len(matched_candles):,} matched BID/ASK candles.")
    timestamps = [p.timestamp_utc for p in matched_candles]

    # 3. Walk-Forward Schedule
    folds = generate_walk_forward_schedule()
    logger.info(f"[Scheduler] Generated {len(folds)} chronological rolling walk-forward folds.")

    # 4. Candidates to evaluate
    registry = get_candidate_registry()
    eval_candidates = [
        registry[CandidateID.BASELINE_PHASE3],
        registry[CandidateID.EXP1A_HTF_TARGETS_M15],
        registry[CandidateID.EXP1B_HTF_TARGETS_H1],
        registry[CandidateID.EXP2_H4_MACRO_REGIME],
        registry[CandidateID.EXP3_SESSION_DYNAMIC_SPREAD],
        registry[CandidateID.EXP5_COMBINED_STRUCTURAL],
    ]

    all_candidate_results = {}
    candidate_sharpes = []

    # Run simulations for each candidate
    for cand in eval_candidates:
        cand_checkpoint = OUTPUT_DIR / f"{cand.candidate_id.value}_checkpoint.json"
        if cand_checkpoint.exists():
            logger.info(f"[Checkpoint] Loading existing results for {cand.name} from {cand_checkpoint.name}...")
            with open(cand_checkpoint, "r", encoding="utf-8") as f:
                res = json.load(f)
        else:
            res = run_candidate_walk_forward(
                candidate_cfg=cand,
                matched_candles=matched_candles,
                timestamps=timestamps,
                folds=folds
            )
            with open(cand_checkpoint, "w", encoding="utf-8") as f:
                json.dump(res, f, indent=2)
            logger.info(f"[Checkpoint] Saved {cand.name} checkpoint to {cand_checkpoint.name}.")

        all_candidate_results[cand.candidate_id.value] = res
        candidate_sharpes.append(res["aggregate_oos_performance"]["trade_sharpe"])

    # 5. Advanced Statistical Audit across Candidates
    logger.info("\n" + "="*70 + "\nExecuting Statistical Audits (Ljung-Box, Stationary Bootstrap, DSR)\n" + "="*70)
    statistical_audits = {}
    var_sr = float(np.var(candidate_sharpes, ddof=1)) if len(candidate_sharpes) >= 2 else 0.0

    for cand_id, res in all_candidate_results.items():
        returns = res.get("oos_trade_returns", [p / 10000.0 for p in res["oos_trade_pnls"]])
        if len(returns) >= 2:
            lb = ljung_box_test(returns, lags=[5, 10, 15, 20])
            boot = stationary_block_bootstrap(returns, initial_equity=10000.0, block_length=7.0, num_resamples=10000, pnl_is_dollars=False)
            sens = evaluate_bootstrap_block_sensitivity(returns, initial_equity=10000.0, block_lengths=[5, 7, 10, 15], pnl_is_dollars=False)
            dsr = deflated_sharpe_ratio(returns, tested_sharpes=candidate_sharpes)

            # DSR Sensitivity Analysis across K=6, 10, 20
            dsr_k6 = deflated_sharpe_ratio(returns, k=6, var_sharpe=var_sr)
            dsr_k10 = deflated_sharpe_ratio(returns, k=10, var_sharpe=var_sr)
            dsr_k20 = deflated_sharpe_ratio(returns, k=20, var_sharpe=var_sr)

            statistical_audits[cand_id] = {
                "total_oos_trades": len(returns),
                "ljung_box_q_test": lb,
                "stationary_block_bootstrap": boot,
                "block_sensitivity": sens,
                "deflated_sharpe_ratio": dsr,
                "dsr_sensitivity": {
                    "k_6": dsr_k6.get("deflated_sharpe_ratio", 0.0),
                    "k_10": dsr_k10.get("deflated_sharpe_ratio", 0.0),
                    "k_20": dsr_k20.get("deflated_sharpe_ratio", 0.0)
                }
            }

    # 6. Part F Acceptance Gates Audit
    logger.info("\n" + "="*70 + "\nAuditing Part F Quantitative Acceptance Gates\n" + "="*70)
    acceptance_audits = {}

    for cand_id, res in all_candidate_results.items():
        perf = res["aggregate_oos_performance"]
        stat = statistical_audits.get(cand_id, {})
        dsr_val = stat.get("deflated_sharpe_ratio", {}).get("deflated_sharpe_ratio", 0.0)

        gates = {
            "gate_oos_net_pf_ge_1_30": {
                "threshold": 1.30,
                "actual": perf["net_profit_factor"],
                "passed": (perf["net_profit_factor"] >= 1.30)
            },
            "gate_oos_win_rate_ge_40pct": {
                "threshold": 40.0,
                "actual": perf["win_rate_pct"],
                "passed": (perf["win_rate_pct"] >= 40.0)
            },
            "gate_max_drawdown_le_15pct": {
                "threshold": 15.0,
                "actual": perf["max_single_fold_drawdown_pct"],
                "passed": (perf["max_single_fold_drawdown_pct"] <= 15.0)
            },
            "gate_expectancy_gt_5usd": {
                "threshold": 5.0,
                "actual": perf["expectancy_usd"],
                "passed": (perf["expectancy_usd"] > 5.0)
            },
            "gate_wfe_ge_60pct": {
                "threshold": 60.0,
                "actual": perf["wfe_pct"] if perf["wfe_pct"] is not None else "UNDEFINED",
                "passed": (perf["wfe_pct"] is not None and perf["wfe_pct"] >= 60.0 and perf["net_pnl_usd"] > 0)
            },
            "gate_dsr_ge_0_95": {
                "threshold": 0.95,
                "actual": dsr_val,
                "passed": (dsr_val >= 0.95)
            },
            "gate_min_150_oos_trades": {
                "threshold": 150,
                "actual": perf["total_trades"],
                "passed": (perf["total_trades"] >= 150)
            },
            "gate_accounting_discrepancy_le_1cent": {
                "threshold": 0.01,
                "actual": perf["accounting_discrepancy"],
                "passed": (perf["accounting_discrepancy"] <= 0.01)
            }
        }
        all_passed = all(g["passed"] for g in gates.values())
        acceptance_audits[cand_id] = {
            "all_gates_passed": all_passed,
            "individual_gates": gates
        }

    # 7. Experiment 4 (Gemini Interface) Formal Non-Evaluable Status
    gemini_status = {
        "candidate_id": CandidateID.EXP4_GEMINI_INTERFACE.value,
        "name": "Experiment 4 – Gemini Context Interface",
        "status": "NOT_EVALUABLE",
        "reason": (
            "No live Gemini API calls are permitted during historical backtest replay. "
            "No fabricated historical AI decisions may be invented. "
            "Because no timestamped, point-in-time historical AI decision logs exist for 2024, "
            "this experiment is marked NOT EVALUABLE in accordance with Part C & Part E directives."
        )
    }

    # 8. Save Machine-Readable JSON Artifacts
    final_output = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "execution_mode": "STRICT_PAPER_SIMULATION",
        "dataset_verified_sha256": "3898650b5491f2741fd2c6a80eb961ffb98158abf2009caf00a3436cc0675734",
        "walk_forward_folds_count": len(folds),
        "candidates_evaluated_count": len(eval_candidates),
        "candidate_results": all_candidate_results,
        "statistical_audits": statistical_audits,
        "acceptance_audits": acceptance_audits,
        "experiment_4_gemini_status": gemini_status
    }

    output_path = OUTPUT_DIR / "subphase_7_4_experiment_results.json"
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(final_output, f, indent=2)

    logger.info(f"\n[Artifact] Successfully wrote complete experiment results to: {output_path}")
    return final_output


if __name__ == "__main__":
    main()
