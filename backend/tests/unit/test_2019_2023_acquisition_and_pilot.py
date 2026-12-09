"""
Unit Tests for Stage 2E: 2019-2023 Dukascopy Pilot, Holiday/DST Logic, Rate Limits,
Corrupt Cache Recovery, Checkpoints, Standardized Spreads, and Canonical Preservation.
"""
import json
import lzma
import struct
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from backend.backtesting.dukascopy_downloader import (
    ALL_KNOWN_BULLION_HOLIDAYS,
    DukascopyDownloader,
    classify_xauusd_gap,
    compute_standardized_spread_stats_pts,
    is_us_dst_utc,
)
from backend.backtesting.run_2019_2023_acquisition import (
    PILOT_WINDOWS_2019_2023,
    acquire_and_validate_historical_year,
    run_2019_2023_pilot,
    verify_existing_2024_2026_integrity,
)
from backend.backtesting.bid_ask_model import MatchedBidAskCandle
from backend.core.types import Candle, CandleTimeframe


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


def _make_pair(ts: datetime, bid_c: float, ask_c: float) -> MatchedBidAskCandle:
    b = Candle(timestamp_utc=ts, symbol="XAUUSD", timeframe=CandleTimeframe.M1, open=bid_c, high=bid_c + 0.1, low=bid_c - 0.1, close=bid_c, volume=1.0)
    a = Candle(timestamp_utc=ts, symbol="XAUUSD", timeframe=CandleTimeframe.M1, open=ask_c, high=ask_c + 0.1, low=ask_c - 0.1, close=ask_c, volume=1.0)
    return MatchedBidAskCandle(
        timestamp_utc=ts,
        bid=b,
        ask=a,
        spread_open_usd=round(ask_c - bid_c, 4),
        spread_close_usd=round(ask_c - bid_c, 4),
        spread_open_points=round((ask_c - bid_c) * 100.0, 2),
        spread_close_points=round((ask_c - bid_c) * 100.0, 2),
    )


class TestStage2EIntegrityHolidaysAndSpreads:

    def test_existing_2024_2026_canonical_integrity_preserved(self):
        res = verify_existing_2024_2026_integrity()
        assert res["verified"] is True, f"Preflight errors: {res['errors']}"
        assert set(res["hashes"].keys()) == {"2024_bid", "2024_ask", "2025_bid", "2025_ask", "2026_bid", "2026_ask"}

    def test_historical_holidays_and_us_dst_rollover_classification(self):
        for dt_str in ("2019-04-19", "2020-04-10", "2021-04-02", "2022-06-20", "2023-06-19"):
            assert dt_str in ALL_KNOWN_BULLION_HOLIDAYS

        # US DST (July) daily rollover starts ~20:59 UTC
        assert is_us_dst_utc(datetime(2021, 7, 14, 20, 59, tzinfo=timezone.utc)) is True
        assert (
            classify_xauusd_gap(
                datetime(2021, 7, 14, 20, 59, tzinfo=timezone.utc),
                datetime(2021, 7, 14, 22, 0, tzinfo=timezone.utc),
            )
            == "DAILY_ROLLOVER"
        )
        # US EST (Jan) daily rollover starts ~21:59 UTC
        assert is_us_dst_utc(datetime(2021, 1, 14, 21, 59, tzinfo=timezone.utc)) is False
        assert (
            classify_xauusd_gap(
                datetime(2021, 1, 14, 21, 59, tzinfo=timezone.utc),
                datetime(2021, 1, 14, 23, 0, tzinfo=timezone.utc),
            )
            == "DAILY_ROLLOVER"
        )
        # US holiday early close ~19:28-23:00 UTC in 2019
        assert (
            classify_xauusd_gap(
                datetime(2019, 1, 21, 19, 28, tzinfo=timezone.utc),
                datetime(2019, 1, 21, 23, 0, tzinfo=timezone.utc),
            )
            == "MARKET_HOLIDAY"
        )
        # Unexpected regular weekday outage
        assert (
            classify_xauusd_gap(
                datetime(2020, 6, 10, 12, 0, tzinfo=timezone.utc),
                datetime(2020, 6, 10, 15, 0, tzinfo=timezone.utc),
            )
            == "UNEXPECTED_WEEKDAY_GAP"
        )

    def test_standardized_spread_reporting_0_01_pts(self):
        t0 = datetime(2021, 5, 4, 10, 0, tzinfo=timezone.utc)
        pairs = [
            _make_pair(t0, 1780.00, 1780.25),
            _make_pair(t0 + timedelta(minutes=1), 1780.10, 1780.50),
            _make_pair(t0 + timedelta(minutes=2), 1780.20, 1781.20),
        ]
        stats = compute_standardized_spread_stats_pts(pairs)
        assert stats["unit"] == "pts ($0.01 USD/oz)"
        assert stats["min_spread_pts"] == 25.0
        assert stats["max_spread_pts"] == 100.0
        assert stats["negative_spread_count"] == 0


class TestStage2ERateLimitsCheckpointsAndPilot:

    def test_rate_limit_pause_and_resumable_checkpoint_recovery(self, tmp_path, monkeypatch):
        import time as pytime
        monkeypatch.setattr(pytime, "sleep", lambda _: None)

        day1_bid = _pack_bi5_day([(i * 60, 1500.0, 1500.5, 1499.5, 1501.0, 5.0) for i in range(60)])
        day1_ask = _pack_bi5_day([(i * 60, 1500.3, 1500.8, 1499.8, 1501.3, 5.0) for i in range(60)])
        mode = {"allow_day2": False}
        calls: list[str] = []

        class FakeResp:
            def __init__(self, payload: bytes):
                self._payload = payload
                self.status = 200
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def read(self):
                return self._payload

        def fake_urlopen(req, timeout=30):
            url = req.full_url
            calls.append(url)
            if "/2020/00/07/" in url and not mode["allow_day2"]:
                raise urllib.error.HTTPError(url, 429, "Too Many Requests", {"Retry-After": "1"}, None)
            return FakeResp(day1_bid if "BID_" in url else day1_ask)

        monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

        dl = DukascopyDownloader(symbol="XAUUSD", download_dir=tmp_path, request_delay_sec=0.0, max_retries=1, abort_on_consecutive_429=1)
        res1 = dl.acquire_archive_range(
            start_date=datetime(2020, 1, 6, tzinfo=timezone.utc),
            end_date=datetime(2020, 1, 8, tzinfo=timezone.utc),
            archive_root=tmp_path,
            year_label="pilot_2020",
            raw_subdir="2020",
            manifest_filename="manifest_2020.json",
            stop_on_rate_limit=True,
            checkpoint_interval_days=1,
        )
        m1 = res1["manifest_data"]
        assert m1["status"] == "PAUSED_RATE_LIMIT_429"
        assert m1["paused_by_rate_limit"] is True
        assert m1["state_breakdown"]["RATE_LIMITED_429"] == 1
        # Must NOT have attempted day 3 (2020-01-08) after stopping conservatively on 429
        assert all("/2020/00/08/" not in u for u in calls)
        assert Path(m1["checkpoint_path"]).is_file()

        # Now clear rate-limit and resume; day 1 must come from disk cache cleanly
        calls.clear()
        mode["allow_day2"] = True
        res2 = dl.acquire_archive_range(
            start_date=datetime(2020, 1, 6, tzinfo=timezone.utc),
            end_date=datetime(2020, 1, 8, tzinfo=timezone.utc),
            archive_root=tmp_path,
            year_label="pilot_2020",
            raw_subdir="2020",
            manifest_filename="manifest_2020.json",
            stop_on_rate_limit=True,
            checkpoint_interval_days=1,
        )
        m2 = res2["manifest_data"]
        assert m2["status"] == "COMPLETED"
        assert m2["paused_by_rate_limit"] is False
        assert m2["total_requests"] == 6
        assert all("/2020/00/06/" not in u for u in calls)

    def test_corrupt_cache_recovery_in_24_byte_alignment(self, tmp_path, monkeypatch):
        import time as pytime
        monkeypatch.setattr(pytime, "sleep", lambda _: None)

        raw_dir = tmp_path / "raw_bi5" / "2019"
        raw_dir.mkdir(parents=True, exist_ok=True)
        bad_file = raw_dir / "XAUUSD_2019_00_07_BID_candles_min_1.bi5"
        # Valid LZMA stream, but payload length (10B) violates 24-byte Dukascopy record framing
        bad_file.write_bytes(lzma.compress(b"1234567890"))

        valid_payload = _pack_bi5_day([(60, 1290.0, 1290.5, 1289.5, 1291.0, 4.0)])

        class FakeResp:
            status = 200
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def read(self):
                return valid_payload

        monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=30: FakeResp())

        dl = DukascopyDownloader(symbol="XAUUSD", download_dir=tmp_path, request_delay_sec=0.0, max_retries=2)
        _, bytes_out, log_entry = dl.download_daily_bi5(datetime(2019, 1, 7, tzinfo=timezone.utc), "BID", target_dir=raw_dir)
        assert log_entry["recovered_corrupt_cache"] is True
        assert log_entry["request_state"] == "SUCCESS_ACTIVE"
        assert bytes_out == valid_payload

    def test_pilot_authorization_gate_pass_and_fail_closed(self, tmp_path, monkeypatch):
        import time as pytime
        monkeypatch.setattr(pytime, "sleep", lambda _: None)

        base_prices = {2019: 1290.0, 2020: 1560.0, 2021: 1850.0, 2022: 1800.0, 2023: 1880.0}

        def build_full_day(px: float, spread: float) -> tuple[bytes, bytes]:
            # Build 1380 continuous bars (skipping 22:00..22:59 daily rollover -> 23 H1 bars/day -> 115 H1 bars in 5 days)
            b_rows = []
            a_rows = []
            for m in range(1440):
                if 22 * 60 <= m < 23 * 60:
                    continue
                b_rows.append((m * 60, px, px + 0.2, px - 0.3, px + 0.4, 2.0))
                a_rows.append((m * 60, px + spread, px + spread + 0.2, px + spread - 0.3, px + spread + 0.4, 2.0))
            return _pack_bi5_day(b_rows), _pack_bi5_day(a_rows)

        day_cache = {yr: build_full_day(px, 0.30) for yr, px in base_prices.items()}

        class FakeResp:
            def __init__(self, payload: bytes):
                self._payload = payload
                self.status = 200
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def read(self):
                return self._payload

        def fake_urlopen_ok(req, timeout=30):
            url = req.full_url
            for yr in base_prices:
                if f"/{yr}/" in url:
                    return FakeResp(day_cache[yr][0] if "BID_" in url else day_cache[yr][1])
            raise AssertionError(f"Unexpected URL {url}")

        monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen_ok)

        res_ok = run_2019_2023_pilot(
            pilot_root=tmp_path / "pilot_ok",
            request_delay_sec=0.0,
            max_retries=1,
            verify_existing_archives=False,
        )
        assert res_ok["bulk_acquisition_authorized"] is True
        assert Path(res_ok["report_paths"]["markdown"]).is_file()
        for yr in range(2019, 2024):
            assert res_ok["pilot_results_by_year"][str(yr)]["status"] == "PASSED"

        # Now inject wrong price scaling (0.1x = $129 instead of $1290) in 2019 -> must deny bulk acquisition
        bad_bid, bad_ask = build_full_day(129.0, 0.30)

        def fake_urlopen_bad_scale(req, timeout=30):
            url = req.full_url
            if "/2019/" in url:
                return FakeResp(bad_bid if "BID_" in url else bad_ask)
            return fake_urlopen_ok(req, timeout)

        monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen_bad_scale)
        res_bad = run_2019_2023_pilot(
            pilot_root=tmp_path / "pilot_bad",
            request_delay_sec=0.0,
            max_retries=1,
            verify_existing_archives=False,
        )
        assert res_bad["bulk_acquisition_authorized"] is False
        assert res_bad["pilot_results_by_year"]["2019"]["status"] == "BLOCKED_OR_FAILED"

        with pytest.raises(RuntimeError, match="NOT authorized"):
            acquire_and_validate_historical_year(
                year=2019,
                archive_parent=tmp_path,
                pilot_summary_path=Path(res_bad["report_paths"]["json"]),
                verify_existing_archives=False,
            )

    def test_validate_acquired_range_handles_zero_ask_on_partial_429(self, tmp_path):
        from backend.backtesting.run_2019_2023_acquisition import _validate_acquired_range

        bid_3 = tmp_path / "bid3.csv"
        ask_3 = tmp_path / "ask3.csv"
        bid_2 = tmp_path / "bid2.csv"
        ask_2 = tmp_path / "ask2.csv"
        manifest = tmp_path / "manifest.json"
        bid_3.write_text("timestamp,open,high,low,close,volume\n2019-01-01T23:00:00Z,1282.000,1282.500,1281.900,1282.200,1.0000\n", encoding="utf-8")
        ask_3.write_text("timestamp,open,high,low,close,volume\n", encoding="utf-8")
        bid_2.write_text("timestamp,open,high,low,close,volume\n", encoding="utf-8")
        ask_2.write_text("timestamp,open,high,low,close,volume\n", encoding="utf-8")
        manifest.write_text("{}", encoding="utf-8")

        res = _validate_acquired_range(
            year=2019,
            acq_result={
                "manifest_data": {
                    "paused_by_rate_limit": True,
                    "rate_limit_pause_details": {"date": "2019-01-01", "side": "ASK"},
                    "total_requests": 2,
                    "state_breakdown": {"RATE_LIMITED_429": 1},
                },
                "bid_3dec_csv": str(bid_3),
                "ask_3dec_csv": str(ask_3),
                "bid_2dec_csv": str(bid_2),
                "ask_2dec_csv": str(ask_2),
                "manifest_path": str(manifest),
                "bid_clean_count": 1,
                "ask_clean_count": 0,
            },
            start_day=datetime(2019, 1, 1, tzinfo=timezone.utc),
            end_day=datetime(2019, 12, 31, tzinfo=timezone.utc),
            expected_min_h1_bars=5000,
            require_h1_warmup_200=True,
        )
        assert res["status"] == "BLOCKED_OR_FAILED"
        assert any("HTTP 429" in f for f in res["failures"])
        assert any("No usable BID/ASK" in f for f in res["failures"])

    def test_proactive_batch_cooldown_counts_only_uncached_requests(self, tmp_path, monkeypatch):
        import time as pytime
        import urllib.request

        sleeps: list[float] = []
        monkeypatch.setattr(pytime, "sleep", lambda s: sleeps.append(s))

        day_bid = _pack_bi5_day([(60, 1290.0, 1290.5, 1289.5, 1290.2, 5.0)])
        day_ask = _pack_bi5_day([(60, 1290.3, 1290.8, 1289.8, 1290.5, 5.0)])

        class FakeResp:
            def __init__(self, payload: bytes):
                self._payload = payload
                self.status = 200
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def read(self):
                return self._payload

        monkeypatch.setattr(
            urllib.request,
            "urlopen",
            lambda req, timeout=30: FakeResp(day_bid if "BID_" in req.full_url else day_ask),
        )

        # Pre-populate Day 1 (cached) -> 2 uncached requests total on Day 2 -> triggers exactly 1 cooldown
        raw_dir = tmp_path / "raw_bi5" / "2019"
        raw_dir.mkdir(parents=True, exist_ok=True)
        (raw_dir / "XAUUSD_2019_00_06_BID_candles_min_1.bi5").write_bytes(day_bid)
        (raw_dir / "XAUUSD_2019_00_06_ASK_candles_min_1.bi5").write_bytes(day_ask)

        dl = DukascopyDownloader(symbol="XAUUSD", download_dir=tmp_path, request_delay_sec=0.0, max_retries=1)
        res = dl.acquire_archive_range(
            start_date=datetime(2019, 1, 6, tzinfo=timezone.utc),
            end_date=datetime(2019, 1, 7, tzinfo=timezone.utc),
            archive_root=tmp_path,
            year_label="batch_test",
            raw_subdir="2019",
            manifest_filename="manifest_batch.json",
            batch_size=2,
            batch_cooldown_sec=45.0,
        )
        assert res["manifest_data"]["status"] == "COMPLETED"
        assert sleeps.count(45.0) == 1
