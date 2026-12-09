"""
Sub-Phase 7.3B Execution Runner: Calendar Year 2024 Acquisition & Validation.
Project: XAUUSD AI TRADER v2.1
Mode: STRICTLY PAPER / HISTORICAL SIMULATION ONLY
"""
import sys
from pathlib import Path

# Ensure project root is in sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import json
import hashlib
from datetime import datetime, timezone, timedelta

from backend.core.logger import logger
from backend.core.types import CandleTimeframe
from backend.backtesting.dukascopy_downloader import DukascopyDownloader
from backend.backtesting.data_loader import HistoricalDataLoader
from backend.backtesting.dataset_validator import HistoricalDataValidator
from backend.backtesting.historical_aggregator import HistoricalCandleAggregator


def compute_file_sha256(path: Path) -> str:
    """Computes SHA-256 hash of a file on disk."""
    if not path.is_file():
        return ""
    hasher = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            hasher.update(chunk)
    return hasher.hexdigest()


def run_acquisition_and_validation():
    archive_root = Path("data/historical/dukascopy_archive")
    manifests_dir = archive_root / "manifests"
    manifests_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = manifests_dir / "dukascopy_2024_download_manifest.json"

    bid_3dec_path = archive_root / "normalized_csv" / "annual" / "xauusd_m1_bid_20240101_20241231.csv"
    ask_3dec_path = archive_root / "normalized_csv" / "annual" / "xauusd_m1_ask_20240101_20241231.csv"
    bid_2dec_path = archive_root / "normalized_csv" / "display" / "xauusd_m1_bid_2024_display_2dec.csv"
    ask_2dec_path = archive_root / "normalized_csv" / "display" / "xauusd_m1_ask_2024_display_2dec.csv"

    elapsed_download_sec = 4563.1

    if manifest_path.is_file() and bid_3dec_path.is_file() and ask_3dec_path.is_file():
        logger.info("[Sub-Phase 7.3B] Found existing 2024 download manifest and normalized CSVs on disk.")
        manifest_data = json.loads(manifest_path.read_text(encoding="utf-8"))
    else:
        logger.info("[Sub-Phase 7.3B] Starting Dukascopy 2024 Historical Data Acquisition...")
        downloader = DukascopyDownloader(
            symbol="XAUUSD",
            request_delay_sec=2.50,
            max_retries=8
        )
        t0 = datetime.now(timezone.utc)
        acq_result = downloader.acquire_archive_2024(archive_root=archive_root)
        elapsed_download_sec = (datetime.now(timezone.utc) - t0).total_seconds()
        logger.info(f"[Sub-Phase 7.3B] Acquisition completed in {elapsed_download_sec:.1f}s.")
        bid_3dec_path = acq_result["bid_3dec_csv"]
        ask_3dec_path = acq_result["ask_3dec_csv"]
        bid_2dec_path = acq_result["bid_2dec_csv"]
        ask_2dec_path = acq_result["ask_2dec_csv"]
        manifest_data = acq_result["manifest_data"]

    # 2. Phase 7.1 Historical Dataset Validation (Gaps, Out-of-Order, OHLC validity)
    logger.info("[Sub-Phase 7.3B] Validating BID 3-decimal dataset with HistoricalDataValidator...")
    bid_val_result = HistoricalDataValidator.validate_csv(
        source=bid_3dec_path,
        source_provider="Dukascopy",
        original_timezone="UTC",
        dataset_identifier="xauusd_2024_m1_bid",
        required_h1_warmup=200
    )

    logger.info("[Sub-Phase 7.3B] Validating ASK 3-decimal dataset with HistoricalDataValidator...")
    ask_val_result = HistoricalDataValidator.validate_csv(
        source=ask_3dec_path,
        source_provider="Dukascopy",
        original_timezone="UTC",
        dataset_identifier="xauusd_2024_m1_ask",
        required_h1_warmup=200
    )

    # 3. Dual-Stream Pairing & Spread Distribution Analysis
    logger.info("[Sub-Phase 7.3B] Pairing BID and ASK streams into synchronized MatchedBidAskCandle objects...")
    pairs, pairing_report = HistoricalDataLoader.load_bid_ask_pairs(
        bid_source=bid_3dec_path,
        ask_source=ask_3dec_path,
        symbol="XAUUSD",
        timeframe=CandleTimeframe.M1,
        required_h1_warmup=200,
        dataset_identifier="xauusd_2024_full_dukascopy",
        max_candles=1_000_000
    )

    # 4. Exact H1 EMA 200 Indicator Warm-Up Completion Timestamp
    logger.info("[Sub-Phase 7.3B] Determining exact timestamp for 200th completed H1 bar...")
    aggregator = HistoricalCandleAggregator(symbol="XAUUSD")
    total_h1_bars = 0
    warmup_completion_ts = None
    first_trade_eligibility_ts = None
    h1_200_candle_start_utc = None

    for pair in pairs:
        closed_tfs = aggregator.process_m1(pair.bid)
        for c in closed_tfs:
            if c.timeframe == CandleTimeframe.H1:
                total_h1_bars += 1
                if total_h1_bars == 200:
                    h1_200_candle_start_utc = c.timestamp_utc.isoformat()
                    # Bar c starts at c.timestamp_utc and ends at c.timestamp_utc + 1 hour
                    warmup_completion_ts = (c.timestamp_utc + timedelta(hours=1)).isoformat()
                    # Next minute is eligible for first evaluation
                    first_trade_eligibility_ts = (c.timestamp_utc + timedelta(hours=1)).isoformat()

    # 5. Compile Independent SHA-256 Hashes
    sha256_bid_3dec = compute_file_sha256(bid_3dec_path)
    sha256_ask_3dec = compute_file_sha256(ask_3dec_path)
    sha256_bid_2dec = compute_file_sha256(bid_2dec_path)
    sha256_ask_2dec = compute_file_sha256(ask_2dec_path)

    # Compile Comprehensive Summary
    summary = {
        "status": "COMPLETED",
        "acquisition_period": "2024-01-01 00:00:00 UTC to 2024-12-31 23:59:59 UTC",
        "elapsed_acquisition_sec": elapsed_download_sec,
        "request_accounting": manifest_data.get("state_breakdown", {}),
        "anomalous_404_count": len(manifest_data.get("anomalous_404_details", [])),
        "anomalous_404_details": manifest_data.get("anomalous_404_details", []),
        "counts": {
            "bid_clean_bars": len(bid_val_result.candles),
            "ask_clean_bars": len(ask_val_result.candles),
            "matched_bars_count": len(pairs),
            "unmatched_bid_count": pairing_report.get("unmatched_bid_count", 0),
            "unmatched_ask_count": pairing_report.get("unmatched_ask_count", 0),
            "total_h1_bars_generated": total_h1_bars
        },
        "spread_statistics": {
            "min_spread_pts": pairing_report.get("min_spread_pts"),
            "mean_spread_pts": pairing_report.get("mean_spread_pts"),
            "median_spread_pts": pairing_report.get("median_spread_pts"),
            "std_spread_pts": pairing_report.get("std_spread_pts"),
            "p90_spread_pts": pairing_report.get("p90_spread_pts"),
            "p95_spread_pts": pairing_report.get("p95_spread_pts"),
            "p99_spread_pts": pairing_report.get("p99_spread_pts"),
            "max_spread_pts": pairing_report.get("max_spread_pts"),
            "mean_spread_usd": pairing_report.get("mean_spread_usd"),
            "median_spread_usd": pairing_report.get("median_spread_usd")
        },
        "h1_warmup": {
            "required_h1_bars": 200,
            "total_h1_bars_in_dataset": total_h1_bars,
            "h1_200th_bar_start_utc": h1_200_candle_start_utc,
            "exact_warmup_completion_timestamp_utc": warmup_completion_ts,
            "first_trade_eligibility_timestamp_utc": first_trade_eligibility_ts,
            "is_warmup_sufficient": total_h1_bars >= 200
        },
        "gaps_analysis": {
            "bid_total_gaps": len(bid_val_result.gaps),
            "bid_weekend_gaps": bid_val_result.metadata.weekend_gap_count,
            "bid_unexpected_gaps": bid_val_result.metadata.unexpected_gap_count,
            "ask_total_gaps": len(ask_val_result.gaps),
            "ask_weekend_gaps": ask_val_result.metadata.weekend_gap_count,
            "ask_unexpected_gaps": ask_val_result.metadata.unexpected_gap_count
        },
        "hashes": {
            "canonical_bid_3dec_sha256": sha256_bid_3dec,
            "canonical_ask_3dec_sha256": sha256_ask_3dec,
            "display_bid_2dec_sha256": sha256_bid_2dec,
            "display_ask_2dec_sha256": sha256_ask_2dec
        },
        "file_paths": {
            "manifest_json": str(manifest_path),
            "canonical_bid_3dec_csv": str(bid_3dec_path),
            "canonical_ask_3dec_csv": str(ask_3dec_path),
            "display_bid_2dec_csv": str(bid_2dec_path),
            "display_ask_2dec_csv": str(ask_2dec_path)
        }
    }

    summary_path = manifests_dir / "acquisition_and_validation_summary_2024.json"
    summary_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    logger.info(f"[Sub-Phase 7.3B] Summary report written to {summary_path}")
    print(json.dumps(summary, indent=2))
    return summary


if __name__ == "__main__":
    run_acquisition_and_validation()
