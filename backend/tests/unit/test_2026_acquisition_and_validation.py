import hashlib
import json
import lzma
import struct
import urllib.error
import urllib.request
from datetime import datetime, timezone, timedelta
from pathlib import Path

import pytest

from backend.core.types import CandleTimeframe
from backend.strategy.candidate_c_coordinator import CANDIDATE_C_FROZEN_CONFIG
from backend.strategy.htf_schemas import HTFStrategyVariant, HTFSessionFilterMode
from backend.backtesting.dukascopy_downloader import DukascopyDownloader
from backend.backtesting.run_2026_acquisition import (
    verify_prior_canonical_integrity,
    resolve_2026_ytd_window,
    classify_2026_gap,
    get_frozen_candidate_c_backtest_config,
    acquire_and_validate_2026_ytd,
    evaluate_acceptance_criteria,
    run_2026_candidate_c_validation,
    compute_file_sha256,
)


def _pack_bi5_day(candles: list[tuple[int, float, float, float, float, float]]) -> bytes:
    raw = bytearray()
    for sec_off, op, cl, lo, hi, vol in candles:
        raw.extend(
            struct.pack(
                ">IIIIIf",
                sec_off,
                int(round(op * 1000.0)),
                int(round(cl * 1000.0)),
                int(round(lo * 1000.0)),
                int(round(hi * 1000.0)),
                vol,
            )
        )
    return lzma.compress(bytes(raw))


class TestDukascopy2026AcquisitionAndIntegrity:
    def test_prior_canonical_2024_and_2025_integrity_verified(self):
        """Preflight confirms approved 2024 and 2025 canonical CSVs remain untouched."""
        res = verify_prior_canonical_integrity()
        assert res["verified"] is True, f"Preflight errors: {res['errors']}"
        assert set(res["hashes"].keys()) == {"2024_bid", "2024_ask", "2025_bid", "2025_ask"}

    def test_frozen_candidate_c_parameters_preserved(self):
        """Candidate C and Phase 4 risk config must stay frozen without parameter tuning."""
        assert CANDIDATE_C_FROZEN_CONFIG.variant == HTFStrategyVariant.CANDIDATE_C_H1_M15
        assert CANDIDATE_C_FROZEN_CONFIG.signal_timeframe == CandleTimeframe.H1
        assert CANDIDATE_C_FROZEN_CONFIG.confirmation_timeframe == CandleTimeframe.M15
        assert CANDIDATE_C_FROZEN_CONFIG.session_mode == HTFSessionFilterMode.ALL_SESSIONS
        assert CANDIDATE_C_FROZEN_CONFIG.adx_threshold == 22.0
        assert CANDIDATE_C_FROZEN_CONFIG.atr_sl_multiplier == 1.5
        assert CANDIDATE_C_FROZEN_CONFIG.atr_tp_multiplier == 3.0
        assert CANDIDATE_C_FROZEN_CONFIG.max_allowed_spread_points == 80.0
        assert CANDIDATE_C_FROZEN_CONFIG.min_h1_warmup_bars == 200

        bt_cfg = get_frozen_candidate_c_backtest_config()
        assert bt_cfg.initial_equity == 10000.0
        assert bt_cfg.risk_per_trade_pct == 0.5
        assert bt_cfg.max_daily_loss_pct == 1.5
        assert bt_cfg.max_daily_trades == 3
        assert bt_cfg.max_consecutive_losses == 2
        assert bt_cfg.use_gemini_filter is False

    def test_ytd_window_resolution_and_gap_classification(self):
        start, end = resolve_2026_ytd_window(now_utc=datetime(2026, 6, 15, 14, 30, tzinfo=timezone.utc))
        assert start == datetime(2026, 1, 1, tzinfo=timezone.utc)
        assert end == datetime(2026, 6, 14, tzinfo=timezone.utc)

        with pytest.raises(ValueError):
            resolve_2026_ytd_window(end_date_utc=datetime(2025, 12, 31, tzinfo=timezone.utc))

        assert classify_2026_gap(
            datetime(2026, 1, 2, 22, 0, tzinfo=timezone.utc),
            datetime(2026, 1, 4, 23, 0, tzinfo=timezone.utc),
        ) == "WEEKEND_CLOSURE"
        assert classify_2026_gap(
            datetime(2026, 4, 2, 20, 58, tzinfo=timezone.utc),
            datetime(2026, 4, 5, 22, 0, tzinfo=timezone.utc),
        ) == "MARKET_HOLIDAY"
        assert classify_2026_gap(
            datetime(2026, 1, 19, 19, 28, tzinfo=timezone.utc),
            datetime(2026, 1, 19, 23, 0, tzinfo=timezone.utc),
        ) == "MARKET_HOLIDAY"
        assert classify_2026_gap(
            datetime(2026, 1, 6, 22, 0, tzinfo=timezone.utc),
            datetime(2026, 1, 6, 23, 0, tzinfo=timezone.utc),
        ) == "DAILY_ROLLOVER"
        assert classify_2026_gap(
            datetime(2026, 6, 10, 20, 59, tzinfo=timezone.utc),
            datetime(2026, 6, 10, 22, 0, tzinfo=timezone.utc),
        ) == "DAILY_ROLLOVER"
        assert classify_2026_gap(
            datetime(2026, 1, 6, 10, 0, tzinfo=timezone.utc),
            datetime(2026, 1, 6, 14, 0, tzinfo=timezone.utc),
        ) == "UNEXPECTED_WEEKDAY_GAP"

    def test_retry_on_429_and_corrupt_cache_recovery(self, tmp_path, monkeypatch):
        """Verifies exponential backoff retry on HTTP 429 and automatic re-download of corrupt cached .bi5."""
        import time as pytime

        monkeypatch.setattr(pytime, "sleep", lambda _: None)

        day_dt = datetime(2026, 1, 5, tzinfo=timezone.utc)
        valid_payload = _pack_bi5_day([(60, 2650.0, 2651.0, 2649.5, 2651.5, 12.5)])

        dl = DukascopyDownloader(symbol="XAUUSD", download_dir=tmp_path, request_delay_sec=0.0, max_retries=3)
        raw_dir = tmp_path / "raw_bi5" / "2026"
        raw_dir.mkdir(parents=True, exist_ok=True)
        corrupt_file = raw_dir / "XAUUSD_2026_00_05_BID_candles_min_1.bi5"
        corrupt_file.write_bytes(b"corrupted-not-valid-lzma")

        attempts = {"count": 0}

        class FakeResp:
            status = 200
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def read(self):
                return valid_payload

        def fake_urlopen(req, timeout=30):
            attempts["count"] += 1
            if attempts["count"] == 1:
                raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {"Retry-After": "1"}, None)
            return FakeResp()

        monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

        raw_path, data_bytes, log_entry = dl.download_daily_bi5(day_dt, "BID", target_dir=raw_dir)
        assert attempts["count"] == 2
        assert log_entry["recovered_corrupt_cache"] is True
        assert log_entry["request_state"] == "SUCCESS_ACTIVE"
        assert log_entry["was_cached"] is False
        assert data_bytes == valid_payload
        assert raw_path.read_bytes() == valid_payload

    def test_deduplication_and_chronological_sort(self):
        t2 = datetime(2026, 1, 5, 0, 2, tzinfo=timezone.utc)
        t1 = datetime(2026, 1, 5, 0, 1, tzinfo=timezone.utc)
        rows = [
            {"timestamp_utc": t2, "timestamp_str": "2026-01-05 00:02:00", "open": 2650.0, "high": 2651.0, "low": 2649.0, "close": 2650.5, "volume": 1.0},
            {"timestamp_utc": t1, "timestamp_str": "2026-01-05 00:01:00", "open": 2649.0, "high": 2650.0, "low": 2648.0, "close": 2649.5, "volume": 1.0},
            {"timestamp_utc": t2, "timestamp_str": "2026-01-05 00:02:00", "open": 2650.0, "high": 2651.0, "low": 2649.0, "close": 2650.6, "volume": 2.0},
        ]
        ordered, dup_count = DukascopyDownloader.deduplicate_and_sort_candles(rows)
        assert dup_count == 1
        assert len(ordered) == 2
        assert ordered[0]["timestamp_utc"] == t1
        assert ordered[1]["timestamp_utc"] == t2
        assert ordered[1]["close"] == 2650.6

    def test_incomplete_or_anomalous_404_dataset_cannot_pass_validation(self, tmp_path, monkeypatch):
        """Incomplete data (ANOMALOUS_404 / insufficient H1 warmup) fails closed and blocks OOS validation."""
        import time as pytime

        monkeypatch.setattr(pytime, "sleep", lambda _: None)

        bid_payload = _pack_bi5_day([(i * 60, 2650.0, 2650.5, 2649.5, 2651.0, 5.0) for i in range(60)])
        ask_payload = _pack_bi5_day([(i * 60, 2650.3, 2650.8, 2649.8, 2651.3, 5.0) for i in range(60)])

        def fake_urlopen(req, timeout=30):
            url = req.full_url
            if "/2026/00/02/" in url:
                raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)

            payload = bid_payload if "BID_" in url else ask_payload

            class FakeResp:
                status = 200
                def __enter__(self):
                    return self
                def __exit__(self, *args):
                    return False
                def read(self):
                    return payload

            return FakeResp()

        monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

        summary = acquire_and_validate_2026_ytd(
            archive_root=tmp_path / "dukascopy_2026_test",
            end_date_utc=datetime(2026, 1, 2, tzinfo=timezone.utc),
            request_delay_sec=0.0,
            max_retries=2,
            verify_prior_archives=False,
        )
        assert summary["status"] == "INCOMPLETE_OR_INVALID_DATASET"
        assert summary["anomalous_404_count"] == 2
        assert summary["completeness_failures"]

        oos_res = run_2026_candidate_c_validation(summary, output_dir=tmp_path / "oos_out")
        assert oos_res["status"] == "BLOCKED_INCOMPLETE_DATASET"

    def test_anti_leakage_guard_rejects_2025_data_and_verifies_sha256_manifest(self, tmp_path):
        """
        Ensures 2026 validation rejects any CSV containing pre-2026 candles (2025 selection leakage)
        and verifies SHA-256 disk parity.
        """
        bid_csv = tmp_path / "bid.csv"
        ask_csv = tmp_path / "ask.csv"
        lines_bid = ["timestamp,open,high,low,close,volume\n"]
        lines_ask = ["timestamp,open,high,low,close,volume\n"]
        # Deliberately include a 2025 candle
        t0 = datetime(2025, 12, 31, 23, 0, tzinfo=timezone.utc)
        for i in range(10):
            ts = (t0 + timedelta(minutes=i)).strftime("%Y-%m-%d %H:%M:%S")
            lines_bid.append(f"{ts},2650.000,2651.000,2649.000,2650.500,1.0000\n")
            lines_ask.append(f"{ts},2650.300,2651.300,2649.300,2650.800,1.0000\n")
        bid_csv.write_bytes("".join(lines_bid).encode("utf-8"))
        ask_csv.write_bytes("".join(lines_ask).encode("utf-8"))

        fake_summary = {
            "status": "READY_FOR_HISTORICAL_VALIDATION",
            "acquisition_period": "2026-01-01 to 2026-01-15",
            "counts": {"matched_bars_count": 10, "total_h1_bars_generated": 200},
            "h1_warmup": {"exact_warmup_completion_timestamp_utc": "2026-01-14T00:00:00+00:00"},
            "hashes": {
                "canonical_bid_3dec_sha256": compute_file_sha256(bid_csv),
                "canonical_ask_3dec_sha256": compute_file_sha256(ask_csv),
            },
            "file_paths": {
                "canonical_bid_3dec_csv": str(bid_csv),
                "canonical_ask_3dec_csv": str(ask_csv),
            },
        }
        with pytest.raises(ValueError, match="leakage"):
            run_2026_candidate_c_validation(fake_summary, output_dir=tmp_path / "oos_leak")

    def test_acceptance_criteria_evaluation_logic(self):
        passing = evaluate_acceptance_criteria(
            {
                "trade_count": 120,
                "net_profit_factor": 1.32,
                "expectancy_usd_per_trade": 8.5,
                "net_pnl_usd": 1020.0,
                "max_drawdown_pct": 6.4,
                "win_rate_pct": 44.0,
            },
            is_dataset_complete=True,
        )
        assert passing["classification"] == "PASSED_OUT_OF_SAMPLE_ACCEPTANCE"

        failing_npf = evaluate_acceptance_criteria(
            {
                "trade_count": 120,
                "net_profit_factor": 1.10,
                "expectancy_usd_per_trade": 2.0,
                "net_pnl_usd": 240.0,
                "max_drawdown_pct": 8.0,
                "win_rate_pct": 42.0,
            },
            is_dataset_complete=True,
        )
        assert failing_npf["classification"] == "FAILED_OUT_OF_SAMPLE_ACCEPTANCE"
        assert failing_npf["phase2_acceptance_gates"]["npf_ge_1_25_pass"] is False

        incomplete = evaluate_acceptance_criteria(
            {
                "trade_count": 120,
                "net_profit_factor": 1.50,
                "expectancy_usd_per_trade": 10.0,
                "net_pnl_usd": 1200.0,
                "max_drawdown_pct": 5.0,
                "win_rate_pct": 48.0,
            },
            is_dataset_complete=False,
        )
        assert incomplete["classification"] == "BLOCKED_INCOMPLETE_DATASET"
