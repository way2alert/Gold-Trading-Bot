"""
Sub-Phase 7.4 — Step 4 Runner: Annual Friction-Adjusted Backtests (2024 and 2025).
Project: XAUUSD AI TRADER v2.1
Mode: STRICT HISTORICAL SIMULATION ONLY

Executes:
1. Canonical Dukascopy 2024 Full Year (BID + ASK synchronized M1)
2. Canonical Dukascopy 2025 Full Year (BID + ASK synchronized M1)

Under:
- Corrected Convention B Stop Loss Execution Model
- Stage 1 Friction-Adjusted Position Sizing
- Stage 2 Pre-Fill Risk Revalidation & Downsizing
- Approved Phase 4 Risk Limits & Invariants
- Strict Accounting Reconciliation
"""
import sys
from pathlib import Path

# Ensure project root in sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import json
import hashlib
from datetime import datetime, timezone
from typing import Optional, Any
import numpy as np
import pandas as pd

from backend.core.logger import logger
from backend.core.types import CandleTimeframe
from backend.backtesting.schemas import (
    BacktestConfiguration,
    BacktestReport,
    HistoricalDataQualityReport,
    TimestampConvention,
    BacktestMode
)
from backend.backtesting.engine import HistoricalBacktestEngine
from backend.backtesting.data_loader import HistoricalDataLoader


# Canonical Approved Hashes
APPROVED_HASHES = {
    "2024_bid": "71db6fe7a3d8fb0a9934b584b715906b1d15e463d54df7d9d22fd93cf2eaa899",
    "2024_ask": "3898650b5491f2741fd2c6a80eb961ffb98158abf2009caf00a3436cc0675734",
    "2025_bid": "42feab7b6a609c4e5d2896b0d781e6e07777efa1dee1f625ef508055680b667d",
    "2025_ask": "026ea3ac21b13250cc586bb0ab1ef0f43c05ca02491acb245261b4f40ea4a6bc",
}

OUTPUT_DIR = PROJECT_ROOT / "data" / "historical" / "backtest_results" / "step7_4_friction_adjusted"


def compute_file_sha256(path: Path) -> str:
    """Computes SHA-256 hash of a file on disk."""
    if not path.is_file():
        return ""
    hasher = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            hasher.update(chunk)
    return hasher.hexdigest()


def verify_all_preflight_hashes() -> dict[str, Any]:
    """Verifies that all 4 canonical 3-decimal CSV files match approved SHA-256 fingerprints bit-for-bit."""
    d2024_bid = PROJECT_ROOT / "data" / "historical" / "dukascopy_archive" / "normalized_csv" / "annual" / "xauusd_m1_bid_20240101_20241231.csv"
    d2024_ask = PROJECT_ROOT / "data" / "historical" / "dukascopy_archive" / "normalized_csv" / "annual" / "xauusd_m1_ask_20240101_20241231.csv"
    d2025_bid = PROJECT_ROOT / "data" / "historical" / "dukascopy_2025" / "normalized_csv" / "annual" / "xauusd_m1_bid_20250101_20251231.csv"
    d2025_ask = PROJECT_ROOT / "data" / "historical" / "dukascopy_2025" / "normalized_csv" / "annual" / "xauusd_m1_ask_20250101_20251231.csv"

    files = [
        ("2024_bid", d2024_bid),
        ("2024_ask", d2024_ask),
        ("2025_bid", d2025_bid),
        ("2025_ask", d2025_ask),
    ]

    results = {}
    for key, path in files:
        if not path.is_file():
            raise FileNotFoundError(f"Canonical file missing: {path}")
        computed = compute_file_sha256(path)
        expected = APPROVED_HASHES[key]
        if computed != expected:
            raise ValueError(f"Hash mismatch on {key}: expected {expected}, got {computed}")
        results[key] = computed
        logger.info(f"[Preflight] Verified {key}: {computed} (100% bit-for-bit match)")

    return results


def get_step4_configuration() -> BacktestConfiguration:
    """Constructs BacktestConfiguration enforcing approved Step 7.4 parameters."""
    return BacktestConfiguration(
        mode=BacktestMode.HISTORICAL_STRATEGY,
        symbol="XAUUSD",
        initial_equity=10000.0,
        require_h1_warmup=True,
        min_h1_warmup_bars=200,
        max_allowed_spread_points=80.0,
        spread_points=30.0,
        entry_slippage_points=5.0,   # $0.05
        exit_slippage_points=5.0,    # $0.05
        gap_slippage_points=10.0,    # $0.10 approved default
        commission_per_lot=5.00,     # $5.00 round-turn
        swap_long_per_lot_day=-12.50,
        swap_short_per_lot_day=4.20,
        risk_per_trade_pct=0.5,
        max_daily_trades=3,
        max_daily_loss_pct=1.5,
        max_consecutive_losses=2,
        use_gemini_filter=False
    )


def reconcile_accounting(report: BacktestReport, tolerance: float = 0.01) -> dict[str, Any]:
    """Verifies fundamental accounting identities."""
    m = report.metrics
    init_eq = m.initial_equity
    final_eq = m.final_equity
    net_pnl = m.total_net_pnl
    gross_pnl = m.total_gross_pnl
    total_friction = m.total_friction_cost

    # Identity 1: Equity equation
    expected_final = round(init_eq + net_pnl, 2)
    equity_diff = round(abs(final_eq - expected_final), 4)
    equity_reconciled = (equity_diff <= tolerance)

    # Identity 2: Friction equation
    expected_net = round(gross_pnl - total_friction, 2)
    friction_diff = round(abs(net_pnl - expected_net), 4)
    friction_reconciled = (friction_diff <= tolerance)

    # Breakdown components
    comm = m.total_commission_paid
    slip = m.total_slippage_cost
    swap = m.total_swap_cost
    spread = m.total_spread_cost
    components_sum = round(comm + slip + swap + spread, 2)
    components_diff = round(abs(total_friction - components_sum), 4)
    components_reconciled = (components_diff <= tolerance)

    is_valid = equity_reconciled and friction_reconciled and components_reconciled

    return {
        "is_reconciled": is_valid,
        "initial_equity": init_eq,
        "final_equity": final_eq,
        "total_net_pnl": net_pnl,
        "total_gross_pnl": gross_pnl,
        "total_friction_cost": total_friction,
        "equity_reconciled": equity_reconciled,
        "friction_reconciled": friction_reconciled,
        "components_reconciled": components_reconciled,
        "discrepancies": {
            "equity_diff": equity_diff,
            "friction_diff": friction_diff,
            "components_diff": components_diff
        },
        "friction_breakdown": {
            "commission": comm,
            "slippage": slip,
            "swap": swap,
            "spread": spread
        }
    }


def compute_diagnostics(report: BacktestReport) -> dict[str, Any]:
    """Computes performance diagnostics including directional breakdown and serial correlation."""
    trades = report.trades
    total_trades = len(trades)

    if total_trades == 0:
        return {
            "total_trades": 0,
            "long_trades": 0,
            "short_trades": 0,
            "win_rate_pct": 0.0,
            "expectancy_usd": 0.0,
            "profit_factor": 0.0,
            "durbin_watson": 2.0,
            "autocorrelation_lag1": 0.0
        }

    long_trades = [t for t in trades if t.direction == "BUY"]
    short_trades = [t for t in trades if t.direction == "SELL"]

    long_wins = [t for t in long_trades if t.net_pnl > 0]
    short_wins = [t for t in short_trades if t.net_pnl > 0]

    long_net = sum(t.net_pnl for t in long_trades)
    short_net = sum(t.net_pnl for t in short_trades)

    long_gross = sum(t.gross_pnl for t in long_trades)
    short_gross = sum(t.gross_pnl for t in short_trades)

    long_friction = sum(t.total_friction for t in long_trades)
    short_friction = sum(t.total_friction for t in short_trades)

    durations_mins = [t.holding_duration_minutes for t in trades]
    avg_duration = float(np.mean(durations_mins)) if durations_mins else 0.0

    trade_pnls = np.array([t.net_pnl for t in trades], dtype=np.float64)

    # Serial correlation
    if total_trades > 2:
        diffs = np.diff(trade_pnls)
        denom_sq = np.sum(trade_pnls ** 2)
        dw_stat = float(np.sum(diffs ** 2) / denom_sq) if denom_sq > 0 else 2.0
        mean_pnl = np.mean(trade_pnls)
        numerator = np.sum((trade_pnls[:-1] - mean_pnl) * (trade_pnls[1:] - mean_pnl))
        denom = np.sum((trade_pnls - mean_pnl) ** 2)
        autocorr_lag1 = float(numerator / denom) if denom > 0 else 0.0
    else:
        dw_stat = 2.0
        autocorr_lag1 = 0.0

    return {
        "total_trades": total_trades,
        "avg_duration_minutes": round(avg_duration, 1),
        "durbin_watson": round(dw_stat, 4),
        "autocorrelation_lag1": round(autocorr_lag1, 4),
        "long_breakdown": {
            "count": len(long_trades),
            "wins": len(long_wins),
            "win_rate_pct": round(len(long_wins) / len(long_trades) * 100.0, 2) if long_trades else 0.0,
            "gross_pnl": round(long_gross, 2),
            "friction": round(long_friction, 2),
            "net_pnl": round(long_net, 2)
        },
        "short_breakdown": {
            "count": len(short_trades),
            "wins": len(short_wins),
            "win_rate_pct": round(len(short_wins) / len(short_trades) * 100.0, 2) if short_trades else 0.0,
            "gross_pnl": round(short_gross, 2),
            "friction": round(short_friction, 2),
            "net_pnl": round(short_net, 2)
        }
    }


def save_artifacts(
    prefix: str,
    report: BacktestReport,
    diagnostics: dict[str, Any],
    reconciliation: dict[str, Any],
    engine: HistoricalBacktestEngine,
    out_dir: Path
) -> dict[str, str]:
    """Saves summary JSON, trades CSV, equity curve CSV, and rejections CSV."""
    out_dir.mkdir(parents=True, exist_ok=True)

    summary_file = out_dir / f"{prefix}_summary.json"
    trades_file = out_dir / f"{prefix}_trades.csv"
    equity_file = out_dir / f"{prefix}_equity_curve.csv"
    rejections_file = out_dir / f"{prefix}_rejections.csv"

    # 1. Summary JSON
    summary_data = {
        "run_prefix": prefix,
        "dataset_identifier": report.dataset_identifier,
        "dataset_sha256": report.dataset_sha256,
        "execution_timestamp_utc": report.execution_timestamp_utc.isoformat(),
        "metrics": report.metrics.model_dump(mode="json"),
        "reconciliation": reconciliation,
        "diagnostics": diagnostics,
        "config_snapshot": report.config_snapshot.model_dump(mode="json"),
        "total_trades_count": len(report.trades),
        "total_equity_points_count": len(report.equity_curve),
        "total_rejections_count": len(engine._rejections),
        "daily_breakdown": [p.model_dump(mode="json") for p in report.daily_breakdown],
        "weekly_breakdown": [p.model_dump(mode="json") for p in report.weekly_breakdown],
        "monthly_breakdown": [p.model_dump(mode="json") for p in report.monthly_breakdown]
    }
    with open(summary_file, "w", encoding="utf-8") as f:
        json.dump(summary_data, f, indent=2)

    # 2. Trades CSV
    trade_dicts = []
    for t in report.trades:
        trade_dicts.append({
            "trade_id": t.trade_id,
            "symbol": t.symbol,
            "direction": t.direction,
            "entry_time_utc": t.entry_time_utc.isoformat(),
            "raw_entry_price": t.raw_entry_price,
            "entry_price": t.entry_price,
            "sl_price": t.sl_price,
            "tp_price": t.tp_price,
            "exit_time_utc": t.exit_time_utc.isoformat(),
            "raw_exit_price": t.raw_exit_price,
            "exit_price": t.exit_price,
            "exit_reason": t.exit_reason,
            "gross_pnl": t.gross_pnl,
            "net_pnl": t.net_pnl,
            "lots": t.lots,
            "commission": t.commission,
            "swap": t.swap,
            "slippage_cost": t.slippage_cost,
            "spread_cost": t.spread_cost,
            "total_friction": t.total_friction,
            "spread_points": t.spread_points,
            "slippage_points": t.slippage_points,
            "holding_duration_minutes": t.holding_duration_minutes,
            "gap_through_sl": t.gap_through_sl,
            "pessimistic_sl_tp_collision": t.pessimistic_sl_tp_collision
        })
    pd.DataFrame(trade_dicts).to_csv(trades_file, index=False)

    # 3. Equity Curve CSV
    equity_dicts = []
    for ep in report.equity_curve:
        equity_dicts.append({
            "timestamp_utc": ep.timestamp_utc.isoformat(),
            "equity": ep.equity,
            "drawdown_pct": ep.drawdown_pct,
            "open_unrealized_pnl": ep.open_unrealized_pnl
        })
    pd.DataFrame(equity_dicts).to_csv(equity_file, index=False)

    # 4. Rejections CSV
    pd.DataFrame(engine._rejections).to_csv(rejections_file, index=False)

    logger.info(f"[Artifacts] Saved {prefix} artifacts to {out_dir}")
    return {
        "summary": str(summary_file),
        "trades": str(trades_file),
        "equity_curve": str(equity_file),
        "rejections": str(rejections_file)
    }


def run_annual_backtest(year: int) -> tuple[BacktestReport, dict[str, Any], dict[str, Any], HistoricalBacktestEngine]:
    """Loads dataset for given year, runs backtest, reconciles accounting, and returns report."""
    logger.info("=" * 70)
    logger.info(f"[Step 4] Starting {year} Full-Year Friction-Adjusted Backtest...")

    if year == 2024:
        bid_path = PROJECT_ROOT / "data" / "historical" / "dukascopy_archive" / "normalized_csv" / "annual" / "xauusd_m1_bid_20240101_20241231.csv"
        ask_path = PROJECT_ROOT / "data" / "historical" / "dukascopy_archive" / "normalized_csv" / "annual" / "xauusd_m1_ask_20240101_20241231.csv"
        dataset_id = "xauusd_2024_canonical"
    elif year == 2025:
        bid_path = PROJECT_ROOT / "data" / "historical" / "dukascopy_2025" / "normalized_csv" / "annual" / "xauusd_m1_bid_20250101_20251231.csv"
        ask_path = PROJECT_ROOT / "data" / "historical" / "dukascopy_2025" / "normalized_csv" / "annual" / "xauusd_m1_ask_20250101_20251231.csv"
        dataset_id = "xauusd_2025_canonical"
    else:
        raise ValueError(f"Unsupported backtest year: {year}")

    logger.info(f"[{year}] Loading and synchronizing canonical BID and ASK datasets...")
    matched_pairs, spread_summary = HistoricalDataLoader.load_bid_ask_pairs(
        bid_source=bid_path,
        ask_source=ask_path,
        symbol="XAUUSD",
        timeframe=CandleTimeframe.M1,
        timestamp_convention=TimestampConvention.START_OF_BAR,
        required_h1_warmup=200,
        dataset_identifier=dataset_id
    )
    logger.info(f"[{year}] Matched {len(matched_pairs):,} M1 candles. Mean spread: {spread_summary['mean_spread_pts']:.2f} pts.")

    quality_report = spread_summary["bid_quality"]
    cfg = get_step4_configuration()

    engine = HistoricalBacktestEngine(config=cfg)
    report = engine.run(m1_candles=matched_pairs, quality_report=quality_report)

    reconciliation = reconcile_accounting(report)
    diagnostics = compute_diagnostics(report)

    logger.info(f"[{year}] Completed: {len(report.trades)} trades. Net PnL: ${report.metrics.total_net_pnl:.2f}. "
                f"Reconciled: {reconciliation['is_reconciled']}.")

    return report, diagnostics, reconciliation, engine


def main():
    logger.info("=" * 70)
    logger.info("[Sub-Phase 7.4 — Step 4] ANNUAL BACKTEST PIPELINE START")
    logger.info("=" * 70)

    # 1. Preflight Verification
    verify_all_preflight_hashes()

    # 2. Execute 2024 Backtest
    rep_2024, diag_2024, recon_2024, eng_2024 = run_annual_backtest(2024)
    save_artifacts("2024_friction_adjusted", rep_2024, diag_2024, recon_2024, eng_2024, OUTPUT_DIR)

    # 3. Execute 2025 Backtest
    rep_2025, diag_2025, recon_2025, eng_2025 = run_annual_backtest(2025)
    save_artifacts("2025_friction_adjusted", rep_2025, diag_2025, recon_2025, eng_2025, OUTPUT_DIR)

    # 4. Print Executive Metrics Summary
    print("\n" + "=" * 80)
    print("SUB-PHASE 7.4 — STEP 4: ANNUAL BACKTEST RESULTS SUMMARY")
    print("=" * 80)

    for year, rep, diag, recon in [
        (2024, rep_2024, diag_2024, recon_2024),
        (2025, rep_2025, diag_2025, recon_2025),
    ]:
        m = rep.metrics
        print(f"\n--- CALENDAR YEAR {year} ---")
        print(f"Total Trades:           {m.total_trades}")
        print(f"Win Rate:               {m.win_rate_pct:.2f}% ({m.winning_trades} wins, {m.losing_trades} losses)")
        print(f"Profit Factor (Net):    {m.profit_factor_net:.4f}")
        print(f"Profit Factor (Gross):  {m.profit_factor_gross:.4f}")
        print(f"Total Gross PnL:        ${m.total_gross_pnl:.2f}")
        print(f"Total Friction:         ${m.total_friction_cost:.2f}")
        print(f"  Spread Cost:          ${m.total_spread_cost:.2f}")
        print(f"  Commission:           ${m.total_commission_paid:.2f}")
        print(f"  Slippage Cost:        ${m.total_slippage_cost:.2f}")
        print(f"  Swap Cost:            ${m.total_swap_cost:.2f}")
        print(f"Total Net PnL:          ${m.total_net_pnl:.2f}")
        print(f"Final Equity:           ${m.final_equity:.2f} (Return: {((m.final_equity - m.initial_equity)/m.initial_equity)*100.0:.2f}%)")
        print(f"Max Equity Drawdown:    ${m.max_drawdown_absolute:.2f} ({m.max_drawdown_pct:.2f}%)")
        print(f"Expectancy:             ${m.expectancy_per_trade:.2f}/trade ({m.expectancy_pct_per_trade:.3f}%)")
        print(f"Accounting Reconciled:  {recon['is_reconciled']}")
        print(f"Long Trades:            {diag['long_breakdown']['count']} (Win: {diag['long_breakdown']['win_rate_pct']}%, Net: ${diag['long_breakdown']['net_pnl']:.2f})")
        print(f"Short Trades:           {diag['short_breakdown']['count']} (Win: {diag['short_breakdown']['win_rate_pct']}%, Net: ${diag['short_breakdown']['net_pnl']:.2f})")

    # Combined Summary
    total_trades_comb = rep_2024.metrics.total_trades + rep_2025.metrics.total_trades
    total_gross_comb = round(rep_2024.metrics.total_gross_pnl + rep_2025.metrics.total_gross_pnl, 2)
    total_fric_comb = round(rep_2024.metrics.total_friction_cost + rep_2025.metrics.total_friction_cost, 2)
    total_net_comb = round(rep_2024.metrics.total_net_pnl + rep_2025.metrics.total_net_pnl, 2)
    total_wins_comb = rep_2024.metrics.winning_trades + rep_2025.metrics.winning_trades
    comb_win_rate = round((total_wins_comb / total_trades_comb * 100.0), 2) if total_trades_comb > 0 else 0.0

    print("\n" + "=" * 80)
    print("COMBINED 2-YEAR (2024–2025) CONSOLIDATED METRICS")
    print("=" * 80)
    print(f"Total Trades:           {total_trades_comb}")
    print(f"Consolidated Win Rate:  {comb_win_rate:.2f}%")
    print(f"Total Gross PnL:        ${total_gross_comb:.2f}")
    print(f"Total Friction:         ${total_fric_comb:.2f}")
    print(f"Total Net PnL:          ${total_net_comb:.2f}")
    print(f"Net Expectancy:         ${total_net_comb / total_trades_comb:.2f}/trade" if total_trades_comb > 0 else "N/A")

    combined_summary = {
        "completed_at_utc": datetime.now(timezone.utc).isoformat(),
        "total_trades": total_trades_comb,
        "total_wins": total_wins_comb,
        "win_rate_pct": comb_win_rate,
        "total_gross_pnl": total_gross_comb,
        "total_friction": total_fric_comb,
        "total_net_pnl": total_net_comb,
        "year_2024": {
            "trades": rep_2024.metrics.total_trades,
            "gross_pnl": rep_2024.metrics.total_gross_pnl,
            "friction": rep_2024.metrics.total_friction_cost,
            "net_pnl": rep_2024.metrics.total_net_pnl,
            "win_rate_pct": rep_2024.metrics.win_rate_pct,
            "profit_factor_net": rep_2024.metrics.profit_factor_net,
            "max_drawdown_pct": rep_2024.metrics.max_drawdown_pct,
            "is_reconciled": recon_2024["is_reconciled"]
        },
        "year_2025": {
            "trades": rep_2025.metrics.total_trades,
            "gross_pnl": rep_2025.metrics.total_gross_pnl,
            "friction": rep_2025.metrics.total_friction_cost,
            "net_pnl": rep_2025.metrics.total_net_pnl,
            "win_rate_pct": rep_2025.metrics.win_rate_pct,
            "profit_factor_net": rep_2025.metrics.profit_factor_net,
            "max_drawdown_pct": rep_2025.metrics.max_drawdown_pct,
            "is_reconciled": recon_2025["is_reconciled"]
        }
    }
    with open(OUTPUT_DIR / "combined_2024_2025_summary.json", "w", encoding="utf-8") as f:
        json.dump(combined_summary, f, indent=2)

    logger.info("[Pipeline] All tasks completed successfully.")


if __name__ == "__main__":
    main()
