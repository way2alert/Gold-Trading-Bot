"""
Stage 2E Runner: 2019-2023 Dukascopy XAUUSD BID/ASK Pilot & Year-by-Year Acquisition Pipeline.
Project: XAUUSD AI TRADER v2.1
Mode: STRICTLY HISTORICAL DATA ACQUISITION AND VALIDATION ONLY

Safety Guarantees:
1. Verifies existing 2024, 2025, and 2026 YTD canonical CSV SHA-256 hashes before any action.
2. Enforces conservative pacing, pause-on-429 rate-limit protection, and resumable checkpoints.
3. Never bypasses HTTP 429 or fabricates/interpolates missing market bars.
4. Standardizes spread reporting to $0.01 points (1 pt = $0.01 USD/oz).
5. Blocks bulk acquisition unless all five pilot years (2019-2023) pass every integrity gate.
"""
import argparse
import hashlib
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.core.logger import logger
from backend.core.types import CandleTimeframe
from backend.backtesting.data_loader import HistoricalDataLoader
from backend.backtesting.dataset_validator import HistoricalDataValidator
from backend.backtesting.dukascopy_downloader import (
    DukascopyDownloader,
    classify_xauusd_gap,
    compute_standardized_spread_stats_pts,
)
from backend.backtesting.historical_aggregator import HistoricalCandleAggregator
from backend.backtesting.schemas import TimestampConvention


CANONICAL_2024_BID_HASH = "71db6fe7a3d8fb0a9934b584b715906b1d15e463d54df7d9d22fd93cf2eaa899"
CANONICAL_2024_ASK_HASH = "3898650b5491f2741fd2c6a80eb961ffb98158abf2009caf00a3436cc0675734"
CANONICAL_2025_BID_HASH = "42feab7b6a609c4e5d2896b0d781e6e07777efa1dee1f625ef508055680b667d"
CANONICAL_2025_ASK_HASH = "026ea3ac21b13250cc586bb0ab1ef0f43c05ca02491acb245261b4f40ea4a6bc"
CANONICAL_2026_BID_HASH = "0a538a619c872b72fc35e5275a787c689d12e4e607341d50d40a22f4dd3d9ff7"
CANONICAL_2026_ASK_HASH = "c497b5309926ee0a7c8caa2325e7e46edb927862c3389459f193933a1617ba42"

DEFAULT_PILOT_2019_2023_ROOT = PROJECT_ROOT / "data" / "historical" / "dukascopy_2019_2023_pilot"
DEFAULT_ARCHIVE_PARENT = PROJECT_ROOT / "data" / "historical"

# Five consecutive clean Mon-Fri regular trading days per year (avoiding Jan 1 and MLK Jr. Day)
PILOT_WINDOWS_2019_2023: dict[int, tuple[datetime, datetime]] = {
    2019: (datetime(2019, 1, 7, tzinfo=timezone.utc), datetime(2019, 1, 11, tzinfo=timezone.utc)),
    2020: (datetime(2020, 1, 6, tzinfo=timezone.utc), datetime(2020, 1, 10, tzinfo=timezone.utc)),
    2021: (datetime(2021, 1, 11, tzinfo=timezone.utc), datetime(2021, 1, 15, tzinfo=timezone.utc)),
    2022: (datetime(2022, 1, 10, tzinfo=timezone.utc), datetime(2022, 1, 14, tzinfo=timezone.utc)),
    2023: (datetime(2023, 1, 9, tzinfo=timezone.utc), datetime(2023, 1, 13, tzinfo=timezone.utc)),
}

# Historical plausibility bounds verifying POINT_FACTOR=1000.0 and spread sanity ($0.01 points)
HISTORICAL_REGIME_PLAUSIBILITY: dict[int, dict[str, float]] = {
    2019: {"min_price_usd": 1100.0, "max_price_usd": 1650.0, "min_mean_spread_pts": 5.0, "max_mean_spread_pts": 120.0},
    2020: {"min_price_usd": 1350.0, "max_price_usd": 2150.0, "min_mean_spread_pts": 5.0, "max_mean_spread_pts": 150.0},
    2021: {"min_price_usd": 1600.0, "max_price_usd": 2050.0, "min_mean_spread_pts": 5.0, "max_mean_spread_pts": 120.0},
    2022: {"min_price_usd": 1550.0, "max_price_usd": 2100.0, "min_mean_spread_pts": 5.0, "max_mean_spread_pts": 120.0},
    2023: {"min_price_usd": 1650.0, "max_price_usd": 2200.0, "min_mean_spread_pts": 5.0, "max_mean_spread_pts": 120.0},
}


def compute_file_sha256(path: Path) -> str:
    """Computes SHA-256 hex digest of a file on disk."""
    if not path.is_file():
        return ""
    hasher = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            hasher.update(chunk)
    return hasher.hexdigest()


def verify_existing_2024_2026_integrity(project_root: Path = PROJECT_ROOT) -> dict[str, Any]:
    """
    Preflight check verifying existing 2024, 2025, and 2026 canonical CSVs
    remain bit-for-bit untouched before running any pre-2024 download/validation.
    """
    targets = [
        ("2024_bid", project_root / "data/historical/dukascopy_archive/normalized_csv/annual/xauusd_m1_bid_20240101_20241231.csv", CANONICAL_2024_BID_HASH),
        ("2024_ask", project_root / "data/historical/dukascopy_archive/normalized_csv/annual/xauusd_m1_ask_20240101_20241231.csv", CANONICAL_2024_ASK_HASH),
        ("2025_bid", project_root / "data/historical/dukascopy_2025/normalized_csv/annual/xauusd_m1_bid_20250101_20251231.csv", CANONICAL_2025_BID_HASH),
        ("2025_ask", project_root / "data/historical/dukascopy_2025/normalized_csv/annual/xauusd_m1_ask_20250101_20251231.csv", CANONICAL_2025_ASK_HASH),
    ]
    ytd_bid = project_root / "data/historical/dukascopy_2026/normalized_csv/ytd_2026/xauusd_m1_bid_20260101_20261201.csv"
    ytd_ask = project_root / "data/historical/dukascopy_2026/normalized_csv/ytd_2026/xauusd_m1_ask_20260101_20261201.csv"
    ann_bid = project_root / "data/historical/dukascopy_2026/normalized_csv/annual_2026/xauusd_m1_bid_20260101_20261231.csv"
    ann_ask = project_root / "data/historical/dukascopy_2026/normalized_csv/annual_2026/xauusd_m1_ask_20260101_20261231.csv"
    ann_manifest = project_root / "data/historical/dukascopy_2026/normalized_csv/annual_2026/xauusd_m1_2026_manifest.json"

    if ytd_bid.is_file() or ytd_ask.is_file() or not (ann_bid.is_file() and ann_ask.is_file() and ann_manifest.is_file()):
        targets.extend([
            ("2026_bid", ytd_bid, CANONICAL_2026_BID_HASH),
            ("2026_ask", ytd_ask, CANONICAL_2026_ASK_HASH),
        ])
    else:
        try:
            m26 = json.loads(ann_manifest.read_text(encoding="utf-8"))
            targets.extend([
                ("2026_bid", ann_bid, str(m26.get("bid_file_sha256", ""))),
                ("2026_ask", ann_ask, str(m26.get("ask_file_sha256", ""))),
            ])
        except Exception:
            targets.extend([
                ("2026_bid", ann_bid, ""),
                ("2026_ask", ann_ask, ""),
            ])

    hashes: dict[str, str] = {}
    errors: list[str] = []
    for label, path, expected in targets:
        if not path.is_file():
            errors.append(f"{label}: canonical file missing at {path}")
            continue
        if not expected:
            errors.append(f"{label}: missing expected SHA-256 hash")
            continue
        actual = compute_file_sha256(path)
        hashes[label] = actual
        if actual != expected:
            errors.append(f"{label}: SHA-256 mismatch (expected {expected}, got {actual})")
    return {"verified": len(errors) == 0, "hashes": hashes, "errors": errors}


def _evaluate_price_and_spread_plausibility(
    year: int,
    pairs: list[Any],
    spread_stats: dict[str, Any],
) -> tuple[bool, list[str], dict[str, Any]]:
    """Checks XAUUSD price bounds (verifying POINT_FACTOR=1000.0) and spread plausibility ($0.01 pts)."""
    bounds = HISTORICAL_REGIME_PLAUSIBILITY[year]
    failures: list[str] = []
    if not pairs:
        return False, ["Zero synchronized BID/ASK bars available for scaling check."], {}

    bid_lows = [float(p.bid.low) for p in pairs]
    bid_highs = [float(p.bid.high) for p in pairs]
    min_p = round(min(bid_lows), 3)
    max_p = round(max(bid_highs), 3)
    mean_p = round(sum(float(p.bid.close) for p in pairs) / len(pairs), 2)
    mean_sp = float(spread_stats["mean_spread_pts"])

    if min_p < bounds["min_price_usd"] or max_p > bounds["max_price_usd"]:
        failures.append(
            f"XAUUSD {year} price range [${min_p:.2f}, ${max_p:.2f}] outside plausible "
            f"[${bounds['min_price_usd']:.0f}, ${bounds['max_price_usd']:.0f}] (check POINT_FACTOR=1000.0)."
        )
    if not (bounds["min_mean_spread_pts"] <= mean_sp <= bounds["max_mean_spread_pts"]):
        failures.append(
            f"Mean spread {mean_sp:.2f} pts ($0.01/pt) outside plausible {year} range "
            f"[{bounds['min_mean_spread_pts']:.1f}, {bounds['max_mean_spread_pts']:.1f}]."
        )

    return (
        len(failures) == 0,
        failures,
        {"min_bid_usd": min_p, "max_bid_usd": max_p, "mean_bid_usd": mean_p},
    )


def _validate_acquired_range(
    year: int,
    acq_result: dict[str, Any],
    start_day: datetime,
    end_day: datetime,
    expected_min_h1_bars: int,
    require_h1_warmup_200: bool,
) -> dict[str, Any]:
    """Shared strict validation pipeline for both 5-day pilots and full calendar years."""
    manifest_data = acq_result["manifest_data"]
    req_acct = manifest_data.get("state_breakdown", {})
    dedup_info = manifest_data.get("deduplication", {})
    bid_3dec_path = Path(acq_result["bid_3dec_csv"])
    ask_3dec_path = Path(acq_result["ask_3dec_csv"])
    bid_2dec_path = Path(acq_result["bid_2dec_csv"])
    ask_2dec_path = Path(acq_result["ask_2dec_csv"])
    manifest_path = Path(acq_result["manifest_path"])

    expected_days = (end_day - start_day).days + 1
    expected_requests = expected_days * 2

    failures: list[str] = []
    if manifest_data.get("paused_by_rate_limit"):
        failures.append(f"HTTP 429 rate limit paused acquisition: {manifest_data.get('rate_limit_pause_details')}")
    if manifest_data.get("total_requests", 0) != expected_requests:
        failures.append(f"Incomplete requests: {manifest_data.get('total_requests', 0)}/{expected_requests}.")
    for key in ("ANOMALOUS_404", "CORRUPTED_PAYLOAD", "HTTP_OR_NETWORK_ERROR", "RATE_LIMITED_429"):
        if req_acct.get(key, 0) > 0:
            failures.append(f"{key} count={req_acct.get(key)}.")

    pairs: list[Any] = []
    pairing_report: dict[str, Any] = {}
    bid_val_meta: dict[str, Any] = {}
    ask_val_meta: dict[str, Any] = {}
    spread_stats = compute_standardized_spread_stats_pts([])
    price_stats: dict[str, Any] = {}
    gap_breakdown = {
        "WEEKEND_CLOSURE": 0,
        "MARKET_HOLIDAY": 0,
        "DAILY_ROLLOVER": 0,
        "MINOR_LIQUIDITY_GAP": 0,
        "UNEXPECTED_WEEKDAY_GAP": 0,
    }
    detailed_gaps: list[dict[str, Any]] = []
    total_h1_bars = 0
    h1_200_start_utc: Optional[str] = None
    warmup_completion_ts: Optional[str] = None

    if (
        bid_3dec_path.is_file()
        and ask_3dec_path.is_file()
        and acq_result.get("bid_clean_count", 0) > 0
        and acq_result.get("ask_clean_count", 0) > 0
    ):
        bid_val = HistoricalDataValidator.validate_csv(
            source=bid_3dec_path,
            source_provider="Dukascopy",
            original_timezone="UTC",
            dataset_identifier=f"xauusd_{year}_m1_bid",
            required_h1_warmup=200 if require_h1_warmup_200 else 1,
        )
        ask_val = HistoricalDataValidator.validate_csv(
            source=ask_3dec_path,
            source_provider="Dukascopy",
            original_timezone="UTC",
            dataset_identifier=f"xauusd_{year}_m1_ask",
            required_h1_warmup=200 if require_h1_warmup_200 else 1,
        )
        bid_val_meta = {
            "invalid_rows": bid_val.metadata.invalid_rows,
            "out_of_order_count": bid_val.metadata.out_of_order_count,
            "sha256_content": bid_val.metadata.sha256_hash,
            "warnings": bid_val.metadata.quality_warnings,
        }
        ask_val_meta = {
            "invalid_rows": ask_val.metadata.invalid_rows,
            "out_of_order_count": ask_val.metadata.out_of_order_count,
            "sha256_content": ask_val.metadata.sha256_hash,
            "warnings": ask_val.metadata.quality_warnings,
        }

        if bid_val.metadata.invalid_rows > 0 or ask_val.metadata.invalid_rows > 0:
            failures.append(
                f"Invalid OHLC/timestamp rows: bid={bid_val.metadata.invalid_rows}, ask={ask_val.metadata.invalid_rows}."
            )
        if bid_val.metadata.out_of_order_count > 0 or ask_val.metadata.out_of_order_count > 0:
            failures.append(
                f"Out-of-order rows: bid={bid_val.metadata.out_of_order_count}, ask={ask_val.metadata.out_of_order_count}."
            )

        pairs, pairing_report = HistoricalDataLoader.load_bid_ask_pairs(
            bid_source=bid_3dec_path,
            ask_source=ask_3dec_path,
            symbol="XAUUSD",
            timeframe=CandleTimeframe.M1,
            timestamp_convention=TimestampConvention.START_OF_BAR,
            required_h1_warmup=200 if require_h1_warmup_200 else 1,
            dataset_identifier=f"xauusd_{year}_dukascopy",
            max_candles=1_000_000,
        )
        if pairing_report.get("unmatched_bid_count", 0) > 0 or pairing_report.get("unmatched_ask_count", 0) > 0:
            failures.append(
                f"Unmatched BID/ASK bars: bid={pairing_report.get('unmatched_bid_count')}, "
                f"ask={pairing_report.get('unmatched_ask_count')}."
            )

        spread_stats = compute_standardized_spread_stats_pts(pairs)
        if spread_stats["negative_spread_count"] > 0:
            failures.append(f"Negative spreads detected: {spread_stats['negative_spread_count']}.")

        plausible_ok, plaus_errs, price_stats = _evaluate_price_and_spread_plausibility(year, pairs, spread_stats)
        if not plausible_ok:
            failures.extend(plaus_errs)

        # Year-boundary check
        if pairs:
            if any(p.timestamp_utc.year != year for p in pairs):
                failures.append(f"Out-of-year timestamp leakage detected outside calendar year {year}.")

        # H1 aggregation & gap classification
        agg = HistoricalCandleAggregator(symbol="XAUUSD")
        for p in pairs:
            for c in agg.process_m1(p.bid):
                if c.timeframe == CandleTimeframe.H1:
                    total_h1_bars += 1
                    if total_h1_bars == 200:
                        h1_200_start_utc = c.timestamp_utc.isoformat()
                        warmup_completion_ts = (c.timestamp_utc + timedelta(hours=1)).isoformat()

        if total_h1_bars < expected_min_h1_bars:
            failures.append(f"Insufficient H1 bars: {total_h1_bars} < {expected_min_h1_bars}.")

        for g in bid_val.gaps:
            cat = classify_xauusd_gap(g.start_timestamp_utc, g.end_timestamp_utc)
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
        if gap_breakdown.get("UNEXPECTED_WEEKDAY_GAP", 0) > 0:
            failures.append(f"Unexpected weekday gaps detected: {gap_breakdown['UNEXPECTED_WEEKDAY_GAP']}.")
    else:
        failures.append("No usable BID/ASK M1 candles parsed for validation.")

    status = "PASSED" if not failures else "BLOCKED_OR_FAILED"
    return {
        "year": year,
        "status": status,
        "failures": failures,
        "period": f"{start_day.strftime('%Y-%m-%d')} to {end_day.strftime('%Y-%m-%d')}",
        "planned_requests": expected_requests,
        "completed_requests": manifest_data.get("total_requests", 0),
        "request_accounting": req_acct,
        "deduplication": dedup_info,
        "counts": {
            "bid_clean_bars": acq_result.get("bid_clean_count", 0),
            "ask_clean_bars": acq_result.get("ask_clean_count", 0),
            "matched_bars_count": len(pairs),
            "unmatched_bid_count": pairing_report.get("unmatched_bid_count", 0),
            "unmatched_ask_count": pairing_report.get("unmatched_ask_count", 0),
            "total_h1_bars": total_h1_bars,
        },
        "timestamps": {
            "first_utc": pairs[0].timestamp_utc.isoformat() if pairs else None,
            "last_utc": pairs[-1].timestamp_utc.isoformat() if pairs else None,
        },
        "ohlc_validation": {"bid": bid_val_meta, "ask": ask_val_meta},
        "price_scaling": price_stats,
        "spread_statistics": spread_stats,
        "gap_classification": gap_breakdown,
        "unexpected_weekday_gaps": [g for g in detailed_gaps if g["category"] == "UNEXPECTED_WEEKDAY_GAP"],
        "h1_warmup": {
            "required_h1_bars": 200 if require_h1_warmup_200 else expected_min_h1_bars,
            "total_h1_bars": total_h1_bars,
            "h1_200th_bar_start_utc": h1_200_start_utc,
            "warmup_completion_utc": warmup_completion_ts,
        },
        "hashes": {
            "canonical_bid_3dec_sha256": compute_file_sha256(bid_3dec_path),
            "canonical_ask_3dec_sha256": compute_file_sha256(ask_3dec_path),
            "display_bid_2dec_sha256": compute_file_sha256(bid_2dec_path),
            "display_ask_2dec_sha256": compute_file_sha256(ask_2dec_path),
        },
        "file_paths": {
            "manifest_json": str(manifest_path),
            "checkpoint_json": manifest_data.get("checkpoint_path"),
            "canonical_bid_3dec_csv": str(bid_3dec_path),
            "canonical_ask_3dec_csv": str(ask_3dec_path),
        },
        "requests_log": manifest_data.get("requests_log", []),
    }


def run_2019_2023_pilot(
    pilot_root: Path = DEFAULT_PILOT_2019_2023_ROOT,
    years: tuple[int, ...] = (2019, 2020, 2021, 2022, 2023),
    request_delay_sec: float = 3.0,
    max_retries: int = 2,
    abort_on_consecutive_429: int = 2,
    force_redownload: bool = False,
    verify_existing_archives: bool = True,
    batch_size: int = 0,
    batch_cooldown_sec: float = 0.0,
) -> dict[str, Any]:
    """
    Executes the conservative 5-trading-day-per-year pilot for 2019-2023.
    Does NOT trigger bulk acquisition. Respects HTTP 429 rate limits cleanly.
    """
    logger.info("=" * 80)
    logger.info("STAGE 2E: 2019-2023 5-TRADING-DAY HISTORICAL DATA PILOT")
    logger.info("=" * 80)

    preflight = {"verified": True, "hashes": {}, "errors": []}
    if verify_existing_archives:
        preflight = verify_existing_2024_2026_integrity()
        if not preflight["verified"]:
            raise RuntimeError(f"FATAL preflight error on 2024-2026 canonical archives: {preflight['errors']}")
        logger.info("[Preflight] Existing 2024, 2025, and 2026 canonical SHA-256 hashes verified untouched.")

    pilot_root = Path(pilot_root)
    pilot_root.mkdir(parents=True, exist_ok=True)

    year_results: dict[str, Any] = {}
    halted_on_rate_limit = False

    for yr in years:
        if yr not in PILOT_WINDOWS_2019_2023:
            raise ValueError(f"Unsupported pilot year {yr}; expected 2019-2023.")
        s_day, e_day = PILOT_WINDOWS_2019_2023[yr]
        yr_root = pilot_root / str(yr)
        dl = DukascopyDownloader(
            symbol="XAUUSD",
            download_dir=yr_root,
            request_delay_sec=request_delay_sec,
            max_retries=max_retries,
            abort_on_consecutive_429=abort_on_consecutive_429,
        )
        acq_res = dl.acquire_archive_range(
            start_date=s_day,
            end_date=e_day,
            archive_root=yr_root,
            year_label=f"pilot_{yr}",
            raw_subdir=str(yr),
            manifest_filename=f"dukascopy_{yr}_pilot_manifest.json",
            force_redownload=force_redownload,
            stop_on_rate_limit=True,
            checkpoint_interval_days=1,
        )
        val_summary = _validate_acquired_range(
            year=yr,
            acq_result=acq_res,
            start_day=s_day,
            end_day=e_day,
            expected_min_h1_bars=90,
            require_h1_warmup_200=False,
        )
        year_results[str(yr)] = val_summary
        if acq_res["manifest_data"].get("paused_by_rate_limit"):
            halted_on_rate_limit = True
            logger.warning(f"[Stage 2E Pilot] Halting remaining years due to HTTP 429 rate limit during {yr}.")
            break

    all_five_passed = (
        len(year_results) == len(years)
        and all(year_results[str(y)]["status"] == "PASSED" for y in years)
        and not halted_on_rate_limit
    )

    payload = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "stage": "Stage 2E - 2019-2023 5-Day Historical Data Pilot",
        "preflight_2024_2026_integrity": preflight,
        "years_requested": list(years),
        "years_evaluated": [int(k) for k in year_results.keys()],
        "halted_on_rate_limit": halted_on_rate_limit,
        "bulk_acquisition_authorized": all_five_passed,
        "authorization_reason": (
            "ALL_FIVE_PILOT_YEARS_PASSED_INTEGRITY_AND_SCALING"
            if all_five_passed
            else "BLOCKED_OR_INCOMPLETE_PILOT_VERIFICATION"
        ),
        "pilot_results_by_year": year_results,
    }

    json_path = pilot_root / "pilot_summary_2019_2023.json"
    md_path = pilot_root / "pilot_report_2019_2023.md"
    json_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    md_path.write_text(_format_pilot_markdown(payload), encoding="utf-8")
    payload["report_paths"] = {"json": str(json_path), "markdown": str(md_path)}
    return payload


def acquire_and_validate_historical_year(
    year: int,
    archive_parent: Path = DEFAULT_ARCHIVE_PARENT,
    pilot_summary_path: Path = DEFAULT_PILOT_2019_2023_ROOT / "pilot_summary_2019_2023.json",
    request_delay_sec: float = 3.0,
    max_retries: int = 8,
    abort_on_consecutive_429: int = 3,
    force_redownload: bool = False,
    verify_existing_archives: bool = True,
    batch_size: int = 0,
    batch_cooldown_sec: float = 0.0,
) -> dict[str, Any]:
    """
    Prepared year-by-year 2019-2023 acquisition & SHA-256 validation runner.
    Enforces hard pilot authorization gate: fails closed unless all 5 pilot years passed.
    """
    if year not in range(2019, 2024):
        raise ValueError(f"Year must be within 2019-2023; got {year}.")

    if not pilot_summary_path.is_file():
        raise RuntimeError(f"Bulk acquisition blocked: pilot report missing at {pilot_summary_path}.")
    pilot_data = json.loads(pilot_summary_path.read_text(encoding="utf-8"))
    if not pilot_data.get("bulk_acquisition_authorized"):
        raise RuntimeError(
            f"Bulk acquisition NOT authorized by pilot ({pilot_data.get('authorization_reason')})."
        )

    if verify_existing_archives:
        preflight = verify_existing_2024_2026_integrity()
        if not preflight["verified"]:
            raise RuntimeError(f"FATAL preflight error on 2024-2026 canonical archives: {preflight['errors']}")

    archive_root = Path(archive_parent) / f"dukascopy_{year}"
    manifests_dir = archive_root / "manifests"
    reports_dir = archive_root / "reports"
    manifests_dir.mkdir(parents=True, exist_ok=True)
    reports_dir.mkdir(parents=True, exist_ok=True)

    s_day = datetime(year, 1, 1, tzinfo=timezone.utc)
    e_day = datetime(year, 12, 31, tzinfo=timezone.utc)
    dl = DukascopyDownloader(
        symbol="XAUUSD",
        download_dir=archive_root,
        request_delay_sec=request_delay_sec,
        max_retries=max_retries,
        abort_on_consecutive_429=abort_on_consecutive_429,
    )
    acq_res = dl.acquire_archive_range(
        start_date=s_day,
        end_date=e_day,
        archive_root=archive_root,
        year_label=f"annual_{year}",
        raw_subdir=str(year),
        manifest_filename=f"dukascopy_{year}_download_manifest.json",
        force_redownload=force_redownload,
        stop_on_rate_limit=True,
        checkpoint_interval_days=5,
        batch_size=batch_size,
        batch_cooldown_sec=batch_cooldown_sec,
    )
    summary = _validate_acquired_range(
        year=year,
        acq_result=acq_res,
        start_day=s_day,
        end_day=e_day,
        expected_min_h1_bars=5000,
        require_h1_warmup_200=True,
    )
    sum_path = manifests_dir / f"acquisition_and_validation_summary_{year}.json"
    sum_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    summary["summary_json_path"] = str(sum_path)
    return summary


def _format_pilot_markdown(p: dict[str, Any]) -> str:
    rows: list[str] = []
    for yr in p["years_requested"]:
        r = p["pilot_results_by_year"].get(str(yr))
        if not r:
            rows.append(f"| {yr} | `{PILOT_WINDOWS_2019_2023[yr][0].date()}..{PILOT_WINDOWS_2019_2023[yr][1].date()}` | `NOT_RUN (Halted)` | 0 | 0 | N/A | N/A | Halted after prior 429 |")
            continue
        sp = r["spread_statistics"]
        ps = r["price_scaling"]
        price_str = f"${ps.get('min_bid_usd', 0):.2f}–${ps.get('max_bid_usd', 0):.2f}" if ps else "N/A"
        sp_str = f"{sp['mean_spread_pts']:.2f} / {sp['p95_spread_pts']:.2f} / {sp['max_spread_pts']:.2f}" if r["counts"]["matched_bars_count"] else "N/A"
        rows.append(
            f"| {yr} | `{r['period']}` | `{r['status']}` | "
            f"{r['counts']['bid_clean_bars']} / {r['counts']['ask_clean_bars']} | "
            f"{r['counts']['matched_bars_count']} (unm:{r['counts']['unmatched_bid_count']}/{r['counts']['unmatched_ask_count']}) | "
            f"{price_str} | {sp_str} | `{r['hashes']['canonical_bid_3dec_sha256'][:12]}...` |"
        )
    table = "\n".join(rows)
    return f"""# Stage 2E: 2019-2023 5-Trading-Day Dukascopy Pilot Report

- **Generated (UTC):** {p["generated_at_utc"]}
- **Preflight 2024-2026 Untouched:** `{p["preflight_2024_2026_integrity"]["verified"]}`
- **Halted on HTTP 429 Rate Limit:** `{p["halted_on_rate_limit"]}`
- **Bulk Acquisition Authorized:** `{p["bulk_acquisition_authorized"]}` (`{p["authorization_reason"]}`)

| Year | Pilot Window (UTC) | Status | BID / ASK Bars | Synced Pairs | BID Price Range | Spread Mean / P95 / Max ($0.01 pt) | BID SHA-256 Prefix |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
{table}
"""


def main() -> None:
    parser = argparse.ArgumentParser(description="Stage 2E: 2019-2023 Dukascopy Pilot & Acquisition Pipeline")
    parser.add_argument("--execute-bulk", action="store_true", help="Run full year-by-year 2019-2023 acquisition (ONLY permitted if 5-year pilot passed).")
    parser.add_argument("--years", type=int, nargs="+", default=[2019, 2020, 2021, 2022, 2023], help="Years to process")
    parser.add_argument("--request-delay", type=float, default=3.0, help="Seconds delay between uncached HTTP calls")
    parser.add_argument("--max-retries", type=int, default=2, help="Max retries per file (conservative)")
    parser.add_argument("--force-redownload", action="store_true", help="Redownload cached .bi5 containers")
    parser.add_argument("--batch-size", type=int, default=0, help="Proactive cooldown after N uncached requests (0=disabled)")
    parser.add_argument("--batch-cooldown", type=float, default=0.0, help="Seconds to sleep between uncached batches")
    args = parser.parse_args()

    if not args.execute_bulk:
        res = run_2019_2023_pilot(
            years=tuple(args.years),
            request_delay_sec=args.request_delay,
            max_retries=args.max_retries,
            force_redownload=args.force_redownload,
        )
        logger.info(
            f"[Stage 2E Pilot] Finished. Bulk authorized={res['bulk_acquisition_authorized']} "
            f"| Report: {res['report_paths']['markdown']}"
        )
    else:
        for yr in args.years:
            res = acquire_and_validate_historical_year(
                year=yr,
                request_delay_sec=args.request_delay,
                max_retries=args.max_retries,
                force_redownload=args.force_redownload,
                batch_size=args.batch_size,
                batch_cooldown_sec=args.batch_cooldown,
            )
            logger.info(f"[Stage 2E Bulk {yr}] Status: {res['status']} | Bars: {res['counts']['matched_bars_count']}")
            if res["status"] != "PASSED":
                logger.warning(f"[Stage 2E Bulk {yr}] Stopping remaining years due to {res['status']}: {res['failures']}")
                break


if __name__ == "__main__":
    main()
