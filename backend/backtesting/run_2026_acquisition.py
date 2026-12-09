"""
Phase 2 Runner: 2026 YTD Dukascopy BID/ASK Acquisition, Validation, and
Untouched Out-of-Sample Candidate C Validation.

Project: XAUUSD AI TRADER v2.1
Mode: STRICTLY HISTORICAL SIMULATION ONLY (ZERO LIVE BROKER CONNECTIVITY)

Guarantees:
1. Preserves existing 2024 and 2025 canonical datasets (SHA-256 preflight verification).
2. Prevents lookahead and 2025 selection-data leakage (evaluates strictly on >= 2026-01-01 UTC).
3. Runs the exact frozen Candidate C configuration (`CANDIDATE_C_FROZEN_CONFIG`).
4. Never fabricates missing market bars and never treats incomplete datasets as valid.
"""
import sys
import argparse
import hashlib
import json
from dataclasses import asdict
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Optional

import numpy as np
import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.core.logger import logger
from backend.core.types import CandleTimeframe
from backend.strategy.candidate_c_coordinator import CANDIDATE_C_FROZEN_CONFIG
from backend.backtesting.dukascopy_downloader import (
    DukascopyDownloader,
    compute_standardized_spread_stats_pts,
)
from backend.backtesting.data_loader import HistoricalDataLoader
from backend.backtesting.dataset_validator import HistoricalDataValidator
from backend.backtesting.historical_aggregator import HistoricalCandleAggregator
from backend.backtesting.htf_engine import HTFBacktestEngine
from backend.backtesting.schemas import (
    BacktestConfiguration,
    BacktestMode,
    BacktestReport,
    TimestampConvention,
)
from backend.backtesting.statistical_tests import generate_statistical_audit_report


CANONICAL_2024_BID_HASH = "71db6fe7a3d8fb0a9934b584b715906b1d15e463d54df7d9d22fd93cf2eaa899"
CANONICAL_2024_ASK_HASH = "3898650b5491f2741fd2c6a80eb961ffb98158abf2009caf00a3436cc0675734"
CANONICAL_2025_BID_HASH = "42feab7b6a609c4e5d2896b0d781e6e07777efa1dee1f625ef508055680b667d"
CANONICAL_2025_ASK_HASH = "026ea3ac21b13250cc586bb0ab1ef0f43c05ca02491acb245261b4f40ea4a6bc"

HISTORICAL_2026_START = datetime(2026, 1, 1, tzinfo=timezone.utc)
DEFAULT_2026_ARCHIVE_ROOT = PROJECT_ROOT / "data" / "historical" / "dukascopy_2026"
DEFAULT_2026_OOS_OUTPUT_DIR = PROJECT_ROOT / "data" / "historical" / "backtest_results" / "phase2_2026_oos"


def compute_file_sha256(path: Path) -> str:
    """Computes SHA-256 hex digest of a file on disk."""
    if not path.is_file():
        return ""
    hasher = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            hasher.update(chunk)
    return hasher.hexdigest()


def verify_prior_canonical_integrity(project_root: Path = PROJECT_ROOT) -> dict[str, Any]:
    """
    Preflight check verifying approved 2024 and 2025 canonical CSVs remain
    completely intact and unmodified before touching any 2026 pipeline.
    """
    targets = [
        (
            "2024_bid",
            project_root / "data/historical/dukascopy_archive/normalized_csv/annual/xauusd_m1_bid_20240101_20241231.csv",
            CANONICAL_2024_BID_HASH,
        ),
        (
            "2024_ask",
            project_root / "data/historical/dukascopy_archive/normalized_csv/annual/xauusd_m1_ask_20240101_20241231.csv",
            CANONICAL_2024_ASK_HASH,
        ),
        (
            "2025_bid",
            project_root / "data/historical/dukascopy_2025/normalized_csv/annual/xauusd_m1_bid_20250101_20251231.csv",
            CANONICAL_2025_BID_HASH,
        ),
        (
            "2025_ask",
            project_root / "data/historical/dukascopy_2025/normalized_csv/annual/xauusd_m1_ask_20250101_20251231.csv",
            CANONICAL_2025_ASK_HASH,
        ),
    ]
    hashes: dict[str, str] = {}
    errors: list[str] = []

    for label, path, expected in targets:
        if not path.is_file():
            errors.append(f"{label}: canonical file missing at {path}")
            continue
        actual = compute_file_sha256(path)
        hashes[label] = actual
        if actual != expected:
            errors.append(f"{label}: SHA-256 mismatch (expected {expected}, got {actual})")

    return {
        "verified": len(errors) == 0,
        "hashes": hashes,
        "errors": errors,
    }


def resolve_2026_ytd_window(
    end_date_utc: Optional[datetime] = None,
    now_utc: Optional[datetime] = None,
) -> tuple[datetime, datetime]:
    """
    Resolves the strict 2026 YTD UTC calendar window [2026-01-01, end_date].
    Defaults to yesterday UTC (last completed daily Dukascopy container).
    """
    ref_now = now_utc or datetime.now(timezone.utc)
    if ref_now.tzinfo is None:
        ref_now = ref_now.replace(tzinfo=timezone.utc)
    else:
        ref_now = ref_now.astimezone(timezone.utc)

    if end_date_utc is None:
        resolved_end = datetime(ref_now.year, ref_now.month, ref_now.day, tzinfo=timezone.utc) - timedelta(days=1)
    else:
        ed = end_date_utc if end_date_utc.tzinfo else end_date_utc.replace(tzinfo=timezone.utc)
        ed = ed.astimezone(timezone.utc)
        resolved_end = datetime(ed.year, ed.month, ed.day, tzinfo=timezone.utc)

    if resolved_end < HISTORICAL_2026_START or resolved_end.year != 2026:
        raise ValueError(
            f"Resolved 2026 YTD end_date {resolved_end.date()} is outside valid 2026 calendar scope."
        )
    return HISTORICAL_2026_START, resolved_end


def classify_2026_gap(start_ts: datetime, end_ts: datetime) -> str:
    """Classifies a detected gap in 2026 XAUUSD M1 history without fabricating bars."""
    duration_min = (end_ts - start_ts).total_seconds() / 60.0
    holiday_dates = {
        "2026-01-01",  # New Year's Day
        "2026-01-19",  # MLK Jr. Day (CME Bullion early close)
        "2026-02-16",  # Presidents' Day (CME Bullion early close)
        "2026-04-03",  # Good Friday (CME Bullion closed)
        "2026-05-25",  # Memorial Day (CME Bullion early close)
        "2026-06-19",  # Juneteenth (CME Bullion early close)
        "2026-07-03",  # US Independence Day observed (CME Bullion early close)
        "2026-09-07",  # Labor Day (CME Bullion early close)
        "2026-11-26",  # Thanksgiving Day (CME Bullion early close)
        "2026-12-25",  # Christmas Day
    }
    cur = start_ts.date()
    end_d = end_ts.date()
    while cur <= end_d:
        if cur.strftime("%Y-%m-%d") in holiday_dates:
            return "MARKET_HOLIDAY"
        cur += timedelta(days=1)

    if start_ts.weekday() in (4, 5, 6) and end_ts.weekday() in (6, 0) and duration_min >= 1200:
        return "WEEKEND_CLOSURE"

    # Standard EST rollover (~21:55-23:05 UTC) OR US DST EDT rollover (~20:55-22:05 UTC)
    if (20 <= start_ts.hour <= 23) and (start_ts.hour > 20 or start_ts.minute >= 50) and duration_min <= 75:
        return "DAILY_ROLLOVER"

    if duration_min <= 15:
        return "MINOR_LIQUIDITY_GAP"

    return "UNEXPECTED_WEEKDAY_GAP"


def get_frozen_candidate_c_backtest_config(
    entry_slippage: float = 5.0,
    exit_slippage: float = 5.0,
    gap_slippage: float = 10.0,
    commission_per_lot: float = 5.00,
) -> BacktestConfiguration:
    """
    Exact frozen backtest configuration matching Sub-Phase 7.5 Candidate C selection setup.
    No parameter modifications permitted.
    """
    return BacktestConfiguration(
        mode=BacktestMode.HISTORICAL_STRATEGY,
        symbol="XAUUSD",
        initial_equity=10000.0,
        require_h1_warmup=True,
        min_h1_warmup_bars=200,
        max_allowed_spread_points=CANDIDATE_C_FROZEN_CONFIG.max_allowed_spread_points,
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
        use_gemini_filter=False,
    )


def acquire_and_validate_2026_ytd(
    archive_root: Path = DEFAULT_2026_ARCHIVE_ROOT,
    end_date_utc: Optional[datetime] = None,
    request_delay_sec: float = 0.35,
    max_retries: int = 8,
    force_redownload: bool = False,
    downloader: Optional[DukascopyDownloader] = None,
    verify_prior_archives: bool = True,
) -> dict[str, Any]:
    """
    Acquires available 2026 YTD Dukascopy BID/ASK data, verifies dataset integrity,
    and returns structured validation summary (fail-closed if incomplete).
    """
    logger.info("=" * 80)
    logger.info("PHASE 2: 2026 YTD DUKASCOPY BID/ASK ACQUISITION & VALIDATION")
    logger.info("=" * 80)

    preflight: dict[str, Any] = {"verified": True, "hashes": {}, "errors": []}
    if verify_prior_archives:
        preflight = verify_prior_canonical_integrity()
        if not preflight["verified"]:
            raise RuntimeError(f"FATAL preflight failure on 2024/2025 canonical archives: {preflight['errors']}")
        logger.info("[Preflight] Approved 2024 & 2025 canonical archives verified untouched.")

    start_day, end_day = resolve_2026_ytd_window(end_date_utc=end_date_utc)
    expected_days = (end_day - start_day).days + 1
    expected_requests = expected_days * 2

    archive_root = Path(archive_root)
    manifests_dir = archive_root / "manifests"
    reports_dir = archive_root / "reports"
    manifests_dir.mkdir(parents=True, exist_ok=True)
    reports_dir.mkdir(parents=True, exist_ok=True)

    dl = downloader or DukascopyDownloader(
        symbol="XAUUSD",
        download_dir=archive_root,
        request_delay_sec=request_delay_sec,
        max_retries=max_retries,
    )

    t0 = datetime.now(timezone.utc)
    acq_result = dl.acquire_archive_range(
        start_date=start_day,
        end_date=end_day,
        archive_root=archive_root,
        year_label="ytd_2026",
        raw_subdir="2026",
        manifest_filename="dukascopy_2026_download_manifest.json",
        force_redownload=force_redownload,
    )
    elapsed_sec = round((datetime.now(timezone.utc) - t0).total_seconds(), 2)

    manifest_data = acq_result["manifest_data"]
    bid_3dec_path = Path(acq_result["bid_3dec_csv"])
    ask_3dec_path = Path(acq_result["ask_3dec_csv"])
    bid_2dec_path = Path(acq_result["bid_2dec_csv"])
    ask_2dec_path = Path(acq_result["ask_2dec_csv"])
    manifest_path = Path(acq_result["manifest_path"])

    req_acct = manifest_data.get("state_breakdown", {})
    dedup_info = manifest_data.get("deduplication", {})

    # Independent CSV Validation & BID/ASK Pairing
    bid_val_result = HistoricalDataValidator.validate_csv(
        source=bid_3dec_path,
        source_provider="Dukascopy",
        original_timezone="UTC",
        dataset_identifier="xauusd_2026_ytd_m1_bid",
        required_h1_warmup=200,
    )
    ask_val_result = HistoricalDataValidator.validate_csv(
        source=ask_3dec_path,
        source_provider="Dukascopy",
        original_timezone="UTC",
        dataset_identifier="xauusd_2026_ytd_m1_ask",
        required_h1_warmup=200,
    )

    pairs, pairing_report = HistoricalDataLoader.load_bid_ask_pairs(
        bid_source=bid_3dec_path,
        ask_source=ask_3dec_path,
        symbol="XAUUSD",
        timeframe=CandleTimeframe.M1,
        timestamp_convention=TimestampConvention.START_OF_BAR,
        required_h1_warmup=200,
        dataset_identifier="xauusd_2026_ytd_dukascopy",
        max_candles=1_000_000,
    )

    # Anti-leakage range verification
    min_ts = pairs[0].timestamp_utc if pairs else None
    max_ts = pairs[-1].timestamp_utc if pairs else None
    has_pre_2026_leakage = any(p.timestamp_utc < HISTORICAL_2026_START for p in pairs)
    has_post_window_leakage = any(p.timestamp_utc > (end_day + timedelta(days=1)) for p in pairs)

    # Granular Spread + Negative Spread Check (standardized $0.01 points)
    spread_std = compute_standardized_spread_stats_pts(pairs)
    negative_spread_count = int(spread_std["negative_spread_count"])
    max_spread = float(spread_std["max_spread_pts"])
    max_spread_ts = spread_std["max_spread_timestamp_utc"]

    # Warmup Completion Audit (strictly from 2026 history itself)
    aggregator = HistoricalCandleAggregator(symbol="XAUUSD")
    total_h1_bars = 0
    h1_200_start_utc = None
    warmup_completion_ts = None
    for pair in pairs:
        closed = aggregator.process_m1(pair.bid)
        for c in closed:
            if c.timeframe == CandleTimeframe.H1:
                total_h1_bars += 1
                if total_h1_bars == 200:
                    h1_200_start_utc = c.timestamp_utc.isoformat()
                    warmup_completion_ts = (c.timestamp_utc + timedelta(hours=1)).isoformat()

    # Gap classification & missing data accounting
    gap_breakdown = {
        "WEEKEND_CLOSURE": 0,
        "MARKET_HOLIDAY": 0,
        "DAILY_ROLLOVER": 0,
        "MINOR_LIQUIDITY_GAP": 0,
        "UNEXPECTED_WEEKDAY_GAP": 0,
    }
    detailed_gaps: list[dict[str, Any]] = []
    for g in bid_val_result.gaps:
        cat = classify_2026_gap(g.start_timestamp_utc, g.end_timestamp_utc)
        gap_breakdown[cat] = gap_breakdown.get(cat, 0) + 1
        detailed_gaps.append(
            {
                "start_utc": g.start_timestamp_utc.isoformat(),
                "end_utc": g.end_timestamp_utc.isoformat(),
                "duration_minutes": g.gap_duration_minutes,
                "missing_bars": g.missing_bars,
                "category": cat,
            }
        )

    # Completeness & Integrity Gate (cannot treat incomplete data as validated)
    completeness_failures: list[str] = []
    if manifest_data.get("total_requests", 0) != expected_requests:
        completeness_failures.append(
            f"Incomplete request count: {manifest_data.get('total_requests', 0)}/{expected_requests}."
        )
    if req_acct.get("ANOMALOUS_404", 0) > 0:
        completeness_failures.append(f"Anomalous 404 responses detected: {req_acct.get('ANOMALOUS_404')}.")
    if req_acct.get("CORRUPTED_PAYLOAD", 0) > 0:
        completeness_failures.append(f"Corrupted payloads detected: {req_acct.get('CORRUPTED_PAYLOAD')}.")
    if req_acct.get("HTTP_OR_NETWORK_ERROR", 0) > 0:
        completeness_failures.append(
            f"HTTP/network download failures detected: {req_acct.get('HTTP_OR_NETWORK_ERROR')}."
        )
    if bid_val_result.metadata.invalid_rows > 0 or ask_val_result.metadata.invalid_rows > 0:
        completeness_failures.append(
            f"Invalid OHLC/timestamp rows detected: bid={bid_val_result.metadata.invalid_rows}, "
            f"ask={ask_val_result.metadata.invalid_rows}."
        )
    if bid_val_result.metadata.out_of_order_count > 0 or ask_val_result.metadata.out_of_order_count > 0:
        completeness_failures.append(
            f"Out-of-order timestamps detected: bid={bid_val_result.metadata.out_of_order_count}, "
            f"ask={ask_val_result.metadata.out_of_order_count}."
        )
    if any("SYNTHETIC TEST FIXTURE" in w for w in (bid_val_result.metadata.quality_warnings + ask_val_result.metadata.quality_warnings)):
        completeness_failures.append("Dataset flagged as synthetic fixture rather than authentic market history.")
    if gap_breakdown.get("UNEXPECTED_WEEKDAY_GAP", 0) > 0:
        completeness_failures.append(
            f"Unexpected weekday trading gaps detected: {gap_breakdown.get('UNEXPECTED_WEEKDAY_GAP')}."
        )
    if pairing_report.get("unmatched_bid_count", 0) > 0 or pairing_report.get("unmatched_ask_count", 0) > 0:
        completeness_failures.append(
            f"Unmatched BID/ASK bars: bid={pairing_report.get('unmatched_bid_count')}, "
            f"ask={pairing_report.get('unmatched_ask_count')}."
        )
    if negative_spread_count > 0:
        completeness_failures.append(f"Negative spread bars detected: {negative_spread_count}.")
    if total_h1_bars < 200:
        completeness_failures.append(f"Insufficient H1 warmup bars: {total_h1_bars} < 200.")
    if has_pre_2026_leakage or has_post_window_leakage:
        completeness_failures.append("Timestamp range violated strict 2026 YTD window boundaries.")

    readiness = (
        "READY_FOR_HISTORICAL_VALIDATION"
        if not completeness_failures
        else "INCOMPLETE_OR_INVALID_DATASET"
    )

    sha256_bid_3dec = compute_file_sha256(bid_3dec_path)
    sha256_ask_3dec = compute_file_sha256(ask_3dec_path)
    sha256_bid_2dec = compute_file_sha256(bid_2dec_path)
    sha256_ask_2dec = compute_file_sha256(ask_2dec_path)

    summary = {
        "status": readiness,
        "completeness_failures": completeness_failures,
        "acquisition_period": f"{start_day.strftime('%Y-%m-%d')} 00:00:00 UTC to {end_day.strftime('%Y-%m-%d')} 23:59:59 UTC",
        "total_calendar_days": expected_days,
        "planned_requests": expected_requests,
        "completed_requests": manifest_data.get("total_requests", 0),
        "elapsed_acquisition_sec": elapsed_sec,
        "preflight_prior_canonical_integrity": preflight,
        "request_accounting": req_acct,
        "deduplication": dedup_info,
        "anomalous_404_count": req_acct.get("ANOMALOUS_404", 0),
        "anomalous_404_details": manifest_data.get("anomalous_404_details", []),
        "failed_request_details": manifest_data.get("failed_request_details", []),
        "counts": {
            "bid_clean_bars": len(bid_val_result.candles),
            "ask_clean_bars": len(ask_val_result.candles),
            "matched_bars_count": len(pairs),
            "unmatched_bid_count": pairing_report.get("unmatched_bid_count", 0),
            "unmatched_ask_count": pairing_report.get("unmatched_ask_count", 0),
            "bid_invalid_rows": bid_val_result.metadata.invalid_rows,
            "ask_invalid_rows": ask_val_result.metadata.invalid_rows,
            "bid_out_of_order": bid_val_result.metadata.out_of_order_count,
            "ask_out_of_order": ask_val_result.metadata.out_of_order_count,
            "negative_spread_count": negative_spread_count,
            "total_h1_bars_generated": total_h1_bars,
        },
        "timestamps": {
            "bid_first_ts": bid_val_result.candles[0].timestamp_utc.isoformat() if bid_val_result.candles else None,
            "bid_last_ts": bid_val_result.candles[-1].timestamp_utc.isoformat() if bid_val_result.candles else None,
            "ask_first_ts": ask_val_result.candles[0].timestamp_utc.isoformat() if ask_val_result.candles else None,
            "ask_last_ts": ask_val_result.candles[-1].timestamp_utc.isoformat() if ask_val_result.candles else None,
            "has_pre_2026_leakage": has_pre_2026_leakage,
            "has_post_window_leakage": has_post_window_leakage,
        },
        "spread_statistics": {
            "min_spread_pts": pairing_report.get("min_spread_pts"),
            "mean_spread_pts": pairing_report.get("mean_spread_pts"),
            "median_spread_pts": pairing_report.get("median_spread_pts"),
            "std_spread_pts": pairing_report.get("std_spread_pts"),
            "p90_spread_pts": pairing_report.get("p90_spread_pts"),
            "p95_spread_pts": pairing_report.get("p95_spread_pts"),
            "p99_spread_pts": pairing_report.get("p99_spread_pts"),
            "max_spread_pts": max_spread,
            "max_spread_timestamp_utc": max_spread_ts,
            "negative_spread_count": negative_spread_count,
        },
        "gap_classification": gap_breakdown,
        "unexpected_weekday_gaps": [g for g in detailed_gaps if g["category"] == "UNEXPECTED_WEEKDAY_GAP"],
        "h1_warmup": {
            "required_h1_bars": 200,
            "total_h1_bars_in_dataset": total_h1_bars,
            "h1_200th_bar_start_utc": h1_200_start_utc,
            "exact_warmup_completion_timestamp_utc": warmup_completion_ts,
            "first_trade_eligibility_timestamp_utc": warmup_completion_ts,
            "is_warmup_sufficient": total_h1_bars >= 200,
        },
        "hashes": {
            "canonical_bid_3dec_sha256": sha256_bid_3dec,
            "canonical_ask_3dec_sha256": sha256_ask_3dec,
            "canonical_bid_content_sha256": bid_val_result.metadata.sha256_hash,
            "canonical_ask_content_sha256": ask_val_result.metadata.sha256_hash,
            "display_bid_2dec_sha256": sha256_bid_2dec,
            "display_ask_2dec_sha256": sha256_ask_2dec,
        },
        "file_paths": {
            "manifest_json": str(manifest_path),
            "canonical_bid_3dec_csv": str(bid_3dec_path),
            "canonical_ask_3dec_csv": str(ask_3dec_path),
            "display_bid_2dec_csv": str(bid_2dec_path),
            "display_ask_2dec_csv": str(ask_2dec_path),
        },
    }

    summary_json_path = manifests_dir / "acquisition_and_validation_summary_2026.json"
    summary_json_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    acq_report_path = reports_dir / "2026_acquisition_final_report.md"
    acq_report_path.write_text(_format_acquisition_markdown(summary), encoding="utf-8")
    summary["file_paths"]["summary_json"] = str(summary_json_path)
    summary["file_paths"]["acquisition_report_md"] = str(acq_report_path)
    return summary


def evaluate_acceptance_criteria(metrics_summary: dict[str, Any], is_dataset_complete: bool) -> dict[str, Any]:
    """
    Compares 2026 OOS Candidate C metrics against documented Phase 2 acceptance gates:
    - Net Profit Factor >= 1.25
    - Positive Expectancy (expectancy_usd_per_trade > 0)
    - Maximum Drawdown <= 15.0%
    Also reports Sub-Phase 7.5 stricter benchmark thresholds for reference.
    """
    npf = float(metrics_summary.get("net_profit_factor", 0.0))
    exp = float(metrics_summary.get("expectancy_usd_per_trade", 0.0))
    dd = float(metrics_summary.get("max_drawdown_pct", 0.0))
    trades = int(metrics_summary.get("trade_count", 0))
    net_pnl = float(metrics_summary.get("net_pnl_usd", 0.0))
    wr = float(metrics_summary.get("win_rate_pct", 0.0))

    phase2_gates = {
        "dataset_complete_pass": bool(is_dataset_complete),
        "sample_size_ge_30_pass": trades >= 30,
        "npf_ge_1_25_pass": npf >= 1.25,
        "positive_expectancy_pass": (exp > 0.0 and net_pnl > 0.0),
        "max_drawdown_le_15_pct_pass": dd <= 15.0,
    }
    subphase_7_5_reference = {
        "npf_ge_1_30_pass": npf >= 1.30,
        "expectancy_ge_5_00_pass": exp >= 5.00,
        "win_rate_ge_40_pct_pass": wr >= 40.0,
    }

    if not is_dataset_complete:
        classification = "BLOCKED_INCOMPLETE_DATASET"
    elif trades < 30:
        classification = "INSUFFICIENT_SAMPLE_SIZE"
    elif all(phase2_gates.values()):
        classification = "PASSED_OUT_OF_SAMPLE_ACCEPTANCE"
    else:
        classification = "FAILED_OUT_OF_SAMPLE_ACCEPTANCE"

    return {
        "classification": classification,
        "phase2_acceptance_gates": phase2_gates,
        "subphase_7_5_reference_gates": subphase_7_5_reference,
    }


def _extract_candidate_c_metrics(report: BacktestReport, cost_multiplier: float = 1.0) -> dict[str, Any]:
    trades = report.trades
    n = len(trades)
    if n > 0:
        gross_pnl = round(sum(t.gross_pnl for t in trades), 2)
        spread_cost = round(sum(t.spread_cost for t in trades), 2)
        slippage_cost = round(sum(t.slippage_cost for t in trades), 2)
        commission = round(sum(t.commission for t in trades), 2)
        swap = round(sum(t.swap for t in trades), 2)
        total_friction = round(sum(t.total_friction for t in trades), 2)
        net_pnl = round(sum(t.net_pnl for t in trades), 2)

        wins = [t for t in trades if t.net_pnl > 0]
        losses = [t for t in trades if t.net_pnl < 0]
        win_rate = round((len(wins) / n) * 100.0, 2)

        gross_wins = sum(t.gross_pnl for t in trades if t.gross_pnl > 0)
        gross_loss = abs(sum(t.gross_pnl for t in trades if t.gross_pnl < 0))
        gpf = round(gross_wins / gross_loss, 4) if gross_loss > 0 else 0.0

        net_wins = sum(t.net_pnl for t in wins)
        net_loss = abs(sum(t.net_pnl for t in losses))
        npf = round(net_wins / net_loss, 4) if net_loss > 0 else (999.0 if net_wins > 0 else 0.0)

        expectancy = round(net_pnl / n, 2)
        avg_duration = round(float(np.mean([t.holding_duration_minutes for t in trades])), 1)

        buy_trades = [t for t in trades if t.direction == "BUY"]
        sell_trades = [t for t in trades if t.direction == "SELL"]
        buy_net = round(sum(t.net_pnl for t in buy_trades), 2)
        sell_net = round(sum(t.net_pnl for t in sell_trades), 2)
        buy_wr = round(len([t for t in buy_trades if t.net_pnl > 0]) / len(buy_trades) * 100.0, 2) if buy_trades else 0.0
        sell_wr = round(len([t for t in sell_trades if t.net_pnl > 0]) / len(sell_trades) * 100.0, 2) if sell_trades else 0.0
    else:
        gross_pnl = spread_cost = slippage_cost = commission = swap = total_friction = net_pnl = 0.0
        win_rate = gpf = npf = expectancy = avg_duration = 0.0
        buy_net = sell_net = buy_wr = sell_wr = 0.0
        buy_trades = sell_trades = []

    initial_equity = round(report.metrics.initial_equity, 2)
    final_equity = round(report.metrics.final_equity, 2)
    ret_pct = round(((final_equity / initial_equity) - 1.0) * 100.0, 2) if initial_equity > 0 else 0.0

    return {
        "cost_multiplier": cost_multiplier,
        "initial_equity": initial_equity,
        "final_equity": final_equity,
        "net_pnl_usd": net_pnl,
        "return_pct": ret_pct,
        "gross_pnl_usd": gross_pnl,
        "total_friction_usd": total_friction,
        "spread_cost_usd": spread_cost,
        "slippage_cost_usd": slippage_cost,
        "commission_usd": commission,
        "swap_usd": swap,
        "trade_count": n,
        "win_rate_pct": win_rate,
        "gross_profit_factor": gpf,
        "net_profit_factor": npf,
        "expectancy_usd_per_trade": expectancy,
        "max_drawdown_pct": round(report.metrics.max_drawdown_pct, 2),
        "max_drawdown_usd": round(report.metrics.max_drawdown_absolute, 2),
        "risk_reward_ratio": round(report.metrics.risk_reward_ratio, 4),
        "average_win_usd": round(report.metrics.average_win, 2),
        "average_loss_usd": round(report.metrics.average_loss, 2),
        "max_consecutive_wins": report.metrics.max_consecutive_wins,
        "max_consecutive_losses": report.metrics.max_consecutive_losses,
        "accounting_reconciliation_error": report.metrics.accounting_reconciliation_error,
        "is_fully_reconciled": report.metrics.is_fully_reconciled,
        "avg_holding_duration_minutes": avg_duration,
        "buy_trade_count": len(buy_trades),
        "buy_net_pnl_usd": buy_net,
        "buy_win_rate_pct": buy_wr,
        "sell_trade_count": len(sell_trades),
        "sell_net_pnl_usd": sell_net,
        "sell_win_rate_pct": sell_wr,
        "buy_share_pct": round((len(buy_trades) / n) * 100.0, 2) if n > 0 else 0.0,
        "sell_share_pct": round((len(sell_trades) / n) * 100.0, 2) if n > 0 else 0.0,
        "monthly_breakdown": [m.model_dump(mode="json") for m in report.monthly_breakdown],
        "first_trade_entry_utc": trades[0].entry_time_utc.isoformat() if trades else None,
        "last_trade_exit_utc": trades[-1].exit_time_utc.isoformat() if trades else None,
    }


def run_2026_candidate_c_validation(
    acquisition_summary: dict[str, Any],
    output_dir: Path = DEFAULT_2026_OOS_OUTPUT_DIR,
) -> dict[str, Any]:
    """
    Executes the untouched 2026 out-of-sample Candidate C validation backtest
    exclusively on verified 2026 YTD canonical data.
    """
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    if acquisition_summary.get("status") != "READY_FOR_HISTORICAL_VALIDATION":
        blocked = {
            "status": "BLOCKED_INCOMPLETE_DATASET",
            "reason": acquisition_summary.get("completeness_failures", ["Dataset incomplete or invalid."]),
            "acquisition_status": acquisition_summary.get("status"),
        }
        (output_dir / "candidate_c_2026_oos_report.json").write_text(
            json.dumps(blocked, indent=2), encoding="utf-8"
        )
        return blocked

    bid_csv = Path(acquisition_summary["file_paths"]["canonical_bid_3dec_csv"])
    ask_csv = Path(acquisition_summary["file_paths"]["canonical_ask_3dec_csv"])

    pairs_2026, pairing_summary = HistoricalDataLoader.load_bid_ask_pairs(
        bid_source=bid_csv,
        ask_source=ask_csv,
        symbol="XAUUSD",
        timeframe=CandleTimeframe.M1,
        timestamp_convention=TimestampConvention.START_OF_BAR,
        required_h1_warmup=200,
        dataset_identifier="XAUUSD_2026_YTD_CANONICAL",
        max_candles=1_000_000,
    )

    if not pairs_2026 or any(p.timestamp_utc < HISTORICAL_2026_START for p in pairs_2026):
        raise ValueError("Data leakage guard triggered: non-2026 bars present in 2026 OOS input.")

    quality_report = pairing_summary["bid_quality"]
    base_cfg = get_frozen_candidate_c_backtest_config()
    engine = HTFBacktestEngine(config=base_cfg, htf_config=CANDIDATE_C_FROZEN_CONFIG)
    base_report = engine.run(pairs_2026, quality_report=quality_report, eval_start_utc=None)

    warmup_ts_str = acquisition_summary.get("h1_warmup", {}).get("exact_warmup_completion_timestamp_utc")
    if warmup_ts_str and base_report.trades:
        warmup_dt = datetime.fromisoformat(warmup_ts_str)
        if base_report.trades[0].entry_time_utc < warmup_dt:
            raise AssertionError(
                f"Lookahead/warmup violation: first trade entered at {base_report.trades[0].entry_time_utc} "
                f"before H1 EMA200 warmup completion {warmup_dt}."
            )

    base_metrics = _extract_candidate_c_metrics(base_report, cost_multiplier=1.0)

    # Cost sensitivity stress runs (+50%, +100% friction) matching Sub-Phase 7.5 methodology
    stress_results: list[dict[str, Any]] = []
    for tag, mult, e_slip, x_slip, g_slip, comm in (
        ("STRESS_PLUS_50_PCT", 1.5, 7.5, 7.5, 15.0, 7.50),
        ("STRESS_PLUS_100_PCT", 2.0, 10.0, 10.0, 20.0, 10.00),
    ):
        s_cfg = get_frozen_candidate_c_backtest_config(
            entry_slippage=e_slip,
            exit_slippage=x_slip,
            gap_slippage=g_slip,
            commission_per_lot=comm,
        )
        s_rep = HTFBacktestEngine(config=s_cfg, htf_config=CANDIDATE_C_FROZEN_CONFIG).run(
            pairs_2026, quality_report=quality_report, eval_start_utc=None
        )
        s_metrics = _extract_candidate_c_metrics(s_rep, cost_multiplier=mult)
        s_metrics["scenario"] = tag
        stress_results.append(s_metrics)

    # Statistical audit
    trade_pnls = [float(t.net_pnl) for t in base_report.trades]
    stat_audit = generate_statistical_audit_report(
        trade_pnls=trade_pnls,
        initial_equity=10000.0,
        k_trials=1,
        pnl_is_dollars=True,
    )

    acceptance = evaluate_acceptance_criteria(base_metrics, is_dataset_complete=True)

    trades_csv_path = output_dir / "candidate_c_2026_oos_trades.csv"
    if base_report.trades:
        tdf = pd.DataFrame([t.model_dump() for t in base_report.trades])
        tdf.to_csv(trades_csv_path, index=False)
    else:
        pd.DataFrame([]).to_csv(trades_csv_path, index=False)

    full_report = {
        "status": "COMPLETED",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "strategy_config": {
            k: (v.value if hasattr(v, "value") else v)
            for k, v in asdict(CANDIDATE_C_FROZEN_CONFIG).items()
        },
        "backtest_config": base_cfg.model_dump(mode="json"),
        "dataset_integrity": {
            "acquisition_period": acquisition_summary["acquisition_period"],
            "matched_bars_count": acquisition_summary["counts"]["matched_bars_count"],
            "total_h1_bars": acquisition_summary["counts"]["total_h1_bars_generated"],
            "warmup_completion_utc": warmup_ts_str,
            "canonical_bid_sha256": acquisition_summary["hashes"]["canonical_bid_3dec_sha256"],
            "canonical_ask_sha256": acquisition_summary["hashes"]["canonical_ask_3dec_sha256"],
            "zero_2025_leakage_verified": True,
        },
        "base_metrics": base_metrics,
        "cost_sensitivity_stress": stress_results,
        "statistical_audit": stat_audit,
        "acceptance_evaluation": acceptance,
        "artifacts": {
            "trades_csv": str(trades_csv_path),
            "report_json": str(output_dir / "candidate_c_2026_oos_report.json"),
            "report_md": str(output_dir / "candidate_c_2026_oos_validation_report.md"),
        },
    }

    (output_dir / "candidate_c_2026_oos_report.json").write_text(
        json.dumps(full_report, indent=2, default=str), encoding="utf-8"
    )
    (output_dir / "candidate_c_2026_oos_validation_report.md").write_text(
        _format_oos_validation_markdown(full_report), encoding="utf-8"
    )
    return full_report


def _format_acquisition_markdown(s: dict[str, Any]) -> str:
    req = s["request_accounting"]
    counts = s["counts"]
    spreads = s["spread_statistics"]
    gaps = s["gap_classification"]
    hashes = s["hashes"]
    warmup = s["h1_warmup"]
    ts = s["timestamps"]
    dedup = s["deduplication"]

    return f"""# XAUUSD AI TRADER v2.1 — Phase 2: 2026 YTD Historical Acquisition & Validation Report

- **Generated (UTC):** {datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")}
- **Symbol:** XAUUSD
- **Period:** {s["acquisition_period"]} ({s["total_calendar_days"]} days)
- **Status:** `{s["status"]}`
- **Execution Mode:** STRICT HISTORICAL SIMULATION ONLY (Zero Live Trading, Zero Fabrication)

## 1. Prior Canonical Integrity (2024 & 2025 Non-Overwrite Guard)
- **Preflight Verified:** `{s["preflight_prior_canonical_integrity"]["verified"]}`
- **2024 BID SHA-256:** `{s["preflight_prior_canonical_integrity"]["hashes"].get("2024_bid", "N/A")}`
- **2024 ASK SHA-256:** `{s["preflight_prior_canonical_integrity"]["hashes"].get("2024_ask", "N/A")}`
- **2025 BID SHA-256:** `{s["preflight_prior_canonical_integrity"]["hashes"].get("2025_bid", "N/A")}`
- **2025 ASK SHA-256:** `{s["preflight_prior_canonical_integrity"]["hashes"].get("2025_ask", "N/A")}`

## 2. Request Accounting & Recovery
- **Planned Requests:** {s["planned_requests"]} ({s["total_calendar_days"]} days x BID/ASK)
- **Completed Requests:** {s["completed_requests"]}
- **SUCCESS_ACTIVE:** {req.get("SUCCESS_ACTIVE", 0)}
- **EXPECTED_CLOSURE:** {req.get("EXPECTED_CLOSURE", 0)}
- **ANOMALOUS_404:** {req.get("ANOMALOUS_404", 0)}
- **EMPTY_PAYLOAD:** {req.get("EMPTY_PAYLOAD", 0)}
- **CORRUPTED_PAYLOAD:** {req.get("CORRUPTED_PAYLOAD", 0)}
- **HTTP_OR_NETWORK_ERROR:** {req.get("HTTP_OR_NETWORK_ERROR", 0)}
- **Corrupt Cached Containers Re-Downloaded:** {dedup.get("recovered_corrupt_cache_count", 0)}
- **Duplicates Removed (BID / ASK):** {dedup.get("bid_duplicates_removed", 0)} / {dedup.get("ask_duplicates_removed", 0)}

## 3. Candle Counts, Alignment & Warmup
- **BID Clean M1 Bars:** {counts["bid_clean_bars"]:,}
- **ASK Clean M1 Bars:** {counts["ask_clean_bars"]:,}
- **Synchronized Pairs:** {counts["matched_bars_count"]:,}
- **Unmatched (BID / ASK):** {counts["unmatched_bid_count"]} / {counts["unmatched_ask_count"]}
- **Out-of-Order (BID / ASK):** {counts["bid_out_of_order"]} / {counts["ask_out_of_order"]}
- **Negative Spread Bars:** {counts["negative_spread_count"]}
- **First / Last Timestamp (BID):** `{ts["bid_first_ts"]}` -> `{ts["bid_last_ts"]}`
- **Total H1 Bars:** {counts["total_h1_bars_generated"]:,}
- **H1 EMA200 Warmup Completion (UTC):** `{warmup["exact_warmup_completion_timestamp_utc"]}`

## 4. Spread Statistics (pts, $0.01)
- **Min / Mean / Median:** {spreads["min_spread_pts"]:.1f} / {spreads["mean_spread_pts"]:.2f} / {spreads["median_spread_pts"]:.2f} pts
- **P90 / P95 / P99 / Max:** {spreads["p90_spread_pts"]:.2f} / {spreads["p95_spread_pts"]:.2f} / {spreads["p99_spread_pts"]:.2f} / {spreads["max_spread_pts"]:.1f} pts (`{spreads["max_spread_timestamp_utc"]}`)

## 5. Gap Classification
| Gap Category | Count |
| :--- | :--- |
| `WEEKEND_CLOSURE` | {gaps.get("WEEKEND_CLOSURE", 0)} |
| `MARKET_HOLIDAY` | {gaps.get("MARKET_HOLIDAY", 0)} |
| `DAILY_ROLLOVER` | {gaps.get("DAILY_ROLLOVER", 0)} |
| `MINOR_LIQUIDITY_GAP` | {gaps.get("MINOR_LIQUIDITY_GAP", 0)} |
| `UNEXPECTED_WEEKDAY_GAP` | {gaps.get("UNEXPECTED_WEEKDAY_GAP", 0)} |

## 6. Canonical SHA-256 Manifests
- **Canonical BID 3-dec SHA-256:** `{hashes["canonical_bid_3dec_sha256"]}`
- **Canonical ASK 3-dec SHA-256:** `{hashes["canonical_ask_3dec_sha256"]}`
- **Display BID 2-dec SHA-256:** `{hashes["display_bid_2dec_sha256"]}`
- **Display ASK 2-dec SHA-256:** `{hashes["display_ask_2dec_sha256"]}`
"""


def _format_oos_validation_markdown(r: dict[str, Any]) -> str:
    m = r["base_metrics"]
    acc = r["acceptance_evaluation"]
    gates = acc["phase2_acceptance_gates"]
    ds = r["dataset_integrity"]
    stat = r["statistical_audit"]
    boot = stat.get("stationary_block_bootstrap_audit", {})
    dsr = stat.get("deflated_sharpe_ratio_audit", {})
    pnl_ci = boot.get("net_pnl_ci", {})
    dd_ci = boot.get("max_drawdown_pct_ci", {})
    sharpe_ci = boot.get("sharpe_ci", {})
    stress_rows = "\n".join(
        f"| `{s['scenario']}` | {s['cost_multiplier']:.1f}x | {s['trade_count']} | ${s['net_pnl_usd']:.2f} | {s['net_profit_factor']:.4f} | ${s['expectancy_usd_per_trade']:.2f} | {s['max_drawdown_pct']:.2f}% |"
        for s in r["cost_sensitivity_stress"]
    )

    return f"""# Candidate C — 2026 Untouched Out-of-Sample Quantitative Validation Report

- **Generated (UTC):** {r["generated_at_utc"]}
- **Strategy:** Frozen Candidate C (`H1 Signal / M15 Confirm / H1 ATR 1.5x SL, 3.0x TP / ADX>=22 / Spread<=80pts / ALL_SESSIONS`)
- **Dataset Period:** {ds["acquisition_period"]}
- **Canonical BID SHA-256:** `{ds["canonical_bid_sha256"]}`
- **Canonical ASK SHA-256:** `{ds["canonical_ask_sha256"]}`
- **H1 Warmup Completion (UTC):** `{ds["warmup_completion_utc"]}`
- **Overall Classification:** `{acc["classification"]}`

## 1. Base Modeled Friction Performance (1.0x Friction)
| Metric | Value |
| :--- | :--- |
| Trade Count | {m["trade_count"]} |
| Net Profit / Loss | ${m["net_pnl_usd"]:.2f} ({m["return_pct"]:.2f}%) |
| Final Equity | ${m["final_equity"]:.2f} |
| Net Profit Factor (NPF) | {m["net_profit_factor"]:.4f} |
| Gross Profit Factor (GPF) | {m["gross_profit_factor"]:.4f} |
| Expectancy ($ / trade) | ${m["expectancy_usd_per_trade"]:.2f} |
| Win Rate | {m["win_rate_pct"]:.2f}% |
| Avg Win / Avg Loss / R:R | ${m["average_win_usd"]:.2f} / ${m["average_loss_usd"]:.2f} / {m["risk_reward_ratio"]:.2f} |
| Max Drawdown | {m["max_drawdown_pct"]:.2f}% (${m["max_drawdown_usd"]:.2f}) |
| Max Consecutive Wins / Losses | {m["max_consecutive_wins"]} / {m["max_consecutive_losses"]} |
| Gross PnL / Total Friction | ${m["gross_pnl_usd"]:.2f} / ${m["total_friction_usd"]:.2f} |
| Avg Holding Duration | {m["avg_holding_duration_minutes"]:.1f} min |
| BUY Trades / PnL / Win Rate | {m["buy_trade_count"]} ({m["buy_share_pct"]:.1f}%) / ${m["buy_net_pnl_usd"]:.2f} / {m["buy_win_rate_pct"]:.2f}% |
| SELL Trades / PnL / Win Rate | {m["sell_trade_count"]} ({m["sell_share_pct"]:.1f}%) / ${m["sell_net_pnl_usd"]:.2f} / {m["sell_win_rate_pct"]:.2f}% |
| Accounting Reconciled (Error) | `{m["is_fully_reconciled"]}` (`${m["accounting_reconciliation_error"]:.4f}`) |

## 2. Acceptance Criteria Evaluation
| Criterion | Result | Passed |
| :--- | :--- | :--- |
| Complete Verified 2026 Dataset | `{r["dataset_integrity"]["matched_bars_count"]:,}` pairs | `{gates["dataset_complete_pass"]}` |
| Sample Size >= 30 Trades | `{m["trade_count"]}` | `{gates["sample_size_ge_30_pass"]}` |
| NPF >= 1.25 | `{m["net_profit_factor"]:.4f}` | `{gates["npf_ge_1_25_pass"]}` |
| Positive Expectancy (> $0) | `${m["expectancy_usd_per_trade"]:.2f}` | `{gates["positive_expectancy_pass"]}` |
| Max Drawdown <= 15.0% | `{m["max_drawdown_pct"]:.2f}%` | `{gates["max_drawdown_le_15_pct_pass"]}` |

## 3. Cost Sensitivity Stress Scenarios
| Scenario | Multiplier | Trades | Net PnL | NPF | Expectancy | Max DD |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
{stress_rows}

## 4. Statistical Audit Summary
- **Per-Trade Sharpe / PSR / DSR (k=1):** `{dsr.get("estimated_sharpe", "N/A")}` / PSR `{dsr.get("probabilistic_sharpe_ratio", "N/A")}` / DSR `{dsr.get("deflated_sharpe_ratio", "N/A")}` (Significant @ 5%: `{dsr.get("is_statistically_significant_5pct")}`)
- **Block Bootstrap Net PnL Mean / 95% CI:** `${pnl_ci.get("mean", "N/A")}` (`[${pnl_ci.get("ci_95_lower", "N/A")}, ${pnl_ci.get("ci_95_upper", "N/A")}]`)
- **Block Bootstrap Max DD Mean / 95% CI:** `{dd_ci.get("mean", "N/A")}%` (`[{dd_ci.get("ci_95_lower", "N/A")}%, {dd_ci.get("ci_95_upper", "N/A")}%]`)
- **Block Bootstrap Per-Trade Sharpe CI:** `{sharpe_ci.get("mean", "N/A")}` (`[{sharpe_ci.get("ci_95_lower", "N/A")}, {sharpe_ci.get("ci_95_upper", "N/A")}]`)
"""


def load_verified_2026_summary(
    summary_path: Path = DEFAULT_2026_ARCHIVE_ROOT / "manifests" / "acquisition_and_validation_summary_2026.json",
) -> dict[str, Any]:
    """Loads an already-certified 2026 acquisition summary after verifying canonical CSV SHA-256 hashes."""
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    if summary.get("status") != "READY_FOR_HISTORICAL_VALIDATION":
        raise RuntimeError(f"Summary at {summary_path} is not READY_FOR_HISTORICAL_VALIDATION ({summary.get('status')}).")
    bid_csv = Path(summary["file_paths"]["canonical_bid_3dec_csv"])
    ask_csv = Path(summary["file_paths"]["canonical_ask_3dec_csv"])
    if compute_file_sha256(bid_csv) != summary["hashes"]["canonical_bid_3dec_sha256"]:
        raise RuntimeError("Canonical 2026 BID CSV SHA-256 mismatch against summary manifest!")
    if compute_file_sha256(ask_csv) != summary["hashes"]["canonical_ask_3dec_sha256"]:
        raise RuntimeError("Canonical 2026 ASK CSV SHA-256 mismatch against summary manifest!")
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Phase 2: 2026 YTD Dukascopy Acquisition & Candidate C OOS Validation")
    parser.add_argument("--end-date", type=str, default=None, help="UTC end date YYYY-MM-DD (default: yesterday UTC)")
    parser.add_argument("--request-delay", type=float, default=0.35, help="Seconds delay between uncached Dukascopy HTTP calls")
    parser.add_argument("--max-retries", type=int, default=8, help="Max download retries per file")
    parser.add_argument("--force-redownload", action="store_true", help="Redownload raw .bi5 containers even if cached")
    parser.add_argument("--skip-backtest", action="store_true", help="Run acquisition and validation only")
    parser.add_argument("--from-summary", action="store_true", help="Use verified acquisition_and_validation_summary_2026.json directly for OOS backtest")
    args = parser.parse_args()

    if args.from_summary:
        acq_summary = load_verified_2026_summary()
    else:
        end_dt = datetime.strptime(args.end_date, "%Y-%m-%d").replace(tzinfo=timezone.utc) if args.end_date else None
        acq_summary = acquire_and_validate_2026_ytd(
            end_date_utc=end_dt,
            request_delay_sec=args.request_delay,
            max_retries=args.max_retries,
            force_redownload=args.force_redownload,
        )
    logger.info(f"[Phase 2] Acquisition & Validation Status: {acq_summary['status']}")
    if not args.skip_backtest:
        oos_report = run_2026_candidate_c_validation(acq_summary)
        logger.info(
            f"[Phase 2] Candidate C 2026 OOS Status: {oos_report.get('status')} | "
            f"Classification: {oos_report.get('acceptance_evaluation', {}).get('classification', 'N/A')}"
        )


if __name__ == "__main__":
    main()
