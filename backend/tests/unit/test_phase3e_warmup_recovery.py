"""
Phase 3E Offline Tests: H1/M15 Warmup Continuity & Restart Recovery (All 10 Scenarios).
Project: XAUUSD AI TRADER v2.1
Mode: STRICT PAPER / SIMULATION ONLY (Isolated tmp_path Files & Mock Adapters Only)
"""
import json
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest

from backend.core.types import Candle, CandleTimeframe
from backend.daemon.paper_runner import PaperSimulationDaemon
from backend.market_data.aggregator import CandleClosedEvent
from backend.market_data.buffer import CandleRingBuffer
from backend.market_data.massive_adapter import MassiveForexAdapter
from backend.market_data.replay_adapter import ReplayMarketDataAdapter
from backend.market_data.sifting_adapter import SiftingForexAdapter
from backend.market_data.warmup_cache import WarmupCacheManager
from backend.observation.models import PROVENANCE_LIVE_MASSIVE, PROVENANCE_SIFTINGIO_INDICATIVE_SPOT


def _make_candle(tf: CandleTimeframe, ts: datetime, price: float = 3650.0) -> Candle:
    return Candle(
        symbol="XAUUSD",
        timeframe=tf,
        timestamp_utc=ts,
        open=price,
        high=price + 1.0,
        low=price - 1.0,
        close=price + 0.5,
        volume=100.0,
        is_closed=True,
        tick_count=50,
    )


def _offline_massive() -> MassiveForexAdapter:
    a = MassiveForexAdapter(api_key="dummy-m-3e")
    a.connect = AsyncMock()
    a.disconnect = AsyncMock()
    return a


@pytest.mark.asyncio
async def test_phase3e_1_fresh_daemon_startup(tmp_path):
    daemon = PaperSimulationDaemon(
        db_path=str(tmp_path / "fresh.db"),
        provider=_offline_massive(),
        telemetry_path=str(tmp_path / "fresh_tel.json"),
    )
    await daemon.start()
    try:
        status = daemon.get_warmup_status()
        assert status["h1_bars"] == 0
        assert status["m15_bars"] == 0
        assert status["h1_warmed_up"] is False
        assert status["m15_warmed_up"] is False
        assert status["last_restore_reason"] == "MISSING_CACHE"
    finally:
        await daemon.stop()


def test_phase3e_2_h1_warmup_incomplete(tmp_path):
    cache_file = tmp_path / "h1_partial.json"
    mgr = WarmupCacheManager(cache_file, expected_provenance=PROVENANCE_LIVE_MASSIVE)
    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    buf = CandleRingBuffer(capacity=500)
    for i in range(199):
        buf.add_candle(_make_candle(CandleTimeframe.H1, now - timedelta(hours=199 - i)))
    mgr.save_from_buffer(buf, now_utc=now)

    restored_buf = CandleRingBuffer(capacity=500)
    res = mgr.restore_into_buffer(restored_buf, now_utc=now + timedelta(minutes=5))
    assert res.restored is True
    assert res.h1_restored == 199
    assert restored_buf.is_warmed_up(CandleTimeframe.H1, 200) is False


def test_phase3e_3_m15_warmup_incomplete(tmp_path):
    cache_file = tmp_path / "m15_partial.json"
    mgr = WarmupCacheManager(cache_file, expected_provenance=PROVENANCE_LIVE_MASSIVE)
    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    buf = CandleRingBuffer(capacity=500)
    for i in range(199):
        buf.add_candle(_make_candle(CandleTimeframe.M15, now - timedelta(minutes=15 * (199 - i))))
    mgr.save_from_buffer(buf, now_utc=now)

    restored_buf = CandleRingBuffer(capacity=500)
    res = mgr.restore_into_buffer(restored_buf, now_utc=now + timedelta(minutes=5))
    assert res.restored is True
    assert res.m15_restored == 199
    assert restored_buf.is_warmed_up(CandleTimeframe.M15, 200) is False


@pytest.mark.asyncio
async def test_phase3e_4_restart_after_partial_warmup(tmp_path):
    db_file = str(tmp_path / "partial_restart.db")
    tel_file = str(tmp_path / "partial_tel.json")
    cache_file = tmp_path / "partial_warmup.json"
    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)

    d1 = PaperSimulationDaemon(
        db_path=db_file,
        provider=_offline_massive(),
        telemetry_path=tel_file,
        warmup_cache_path=cache_file,
    )
    await d1.start()
    try:
        for i in range(120):
            await d1.on_candle_closed(CandleClosedEvent(candle=_make_candle(CandleTimeframe.H1, now - timedelta(hours=125 - i))))
            await d1.on_candle_closed(CandleClosedEvent(candle=_make_candle(CandleTimeframe.M15, now - timedelta(minutes=15 * (125 - i)))))
    finally:
        await d1.stop()

    d2 = PaperSimulationDaemon(
        db_path=db_file,
        provider=_offline_massive(),
        telemetry_path=tel_file,
        warmup_cache_path=cache_file,
    )
    await d2.start()
    try:
        st = d2.get_warmup_status()
        assert st["h1_bars"] == 120
        assert st["m15_bars"] == 120
        assert st["h1_warmed_up"] is False
        assert st["m15_warmed_up"] is False
        assert st["last_restore_reason"] == "RESTORED"
    finally:
        await d2.stop()


def test_phase3e_5_valid_recovery_completes_warmup(tmp_path):
    cache_file = tmp_path / "valid_full.json"
    mgr = WarmupCacheManager(cache_file, expected_provenance=PROVENANCE_LIVE_MASSIVE)
    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    buf = CandleRingBuffer(capacity=500)
    for i in range(210):
        buf.add_candle(_make_candle(CandleTimeframe.H1, now - timedelta(hours=210 - i)))
        buf.add_candle(_make_candle(CandleTimeframe.M15, now - timedelta(minutes=15 * (210 - i))))
    mgr.save_from_buffer(buf, now_utc=now)

    restored_buf = CandleRingBuffer(capacity=500)
    res = mgr.restore_into_buffer(restored_buf, now_utc=now + timedelta(minutes=5))
    assert res.restored is True
    assert res.h1_restored == 210
    assert res.m15_restored == 210
    assert restored_buf.is_warmed_up(CandleTimeframe.H1, 200) is True
    assert restored_buf.is_warmed_up(CandleTimeframe.M15, 200) is True


def test_phase3e_6_corrupt_cache_rejected_fail_closed(tmp_path):
    cache_file = tmp_path / "corrupt.json"
    cache_file.write_text("{corrupt-json-!!", encoding="utf-8")
    mgr = WarmupCacheManager(cache_file, expected_provenance=PROVENANCE_LIVE_MASSIVE)
    buf = CandleRingBuffer(capacity=500)
    res = mgr.restore_into_buffer(buf)
    assert res.restored is False
    assert res.reason == "CORRUPT_CACHE"
    assert buf.count(CandleTimeframe.H1) == 0

    # Also reject malformed/negative/partial candle payloads
    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    bad_payload = {
        "version": 1,
        "symbol": "XAUUSD",
        "provenance_source": PROVENANCE_LIVE_MASSIVE,
        "saved_at_utc": now.isoformat(),
        "m15_candles": [],
        "h1_candles": [
            {
                "symbol": "XAUUSD",
                "timeframe": "H1",
                "timestamp_utc": now.isoformat(),
                "open": 3650.0,
                "high": 3640.0,  # invalid high < open
                "low": 3649.0,
                "close": 3650.5,
                "volume": 10.0,
                "is_closed": True,
            }
        ],
    }
    cache_file.write_text(json.dumps(bad_payload), encoding="utf-8")
    res2 = mgr.restore_into_buffer(buf, now_utc=now + timedelta(minutes=1))
    assert res2.restored is False
    assert res2.reason == "CORRUPT_CACHE"
    assert buf.count(CandleTimeframe.H1) == 0


def test_phase3e_7_stale_cache_rejected(tmp_path):
    cache_file = tmp_path / "stale.json"
    mgr = WarmupCacheManager(
        cache_file, expected_provenance=PROVENANCE_LIVE_MASSIVE, max_cache_age_sec=3600.0
    )
    old_time = datetime.now(timezone.utc) - timedelta(hours=5)
    buf = CandleRingBuffer(capacity=500)
    buf.add_candle(_make_candle(CandleTimeframe.H1, old_time.replace(minute=0, second=0, microsecond=0)))
    mgr.save_from_buffer(buf, now_utc=old_time)

    restored_buf = CandleRingBuffer(capacity=500)
    res = mgr.restore_into_buffer(restored_buf, now_utc=datetime.now(timezone.utc))
    assert res.restored is False
    assert res.reason == "STALE_CACHE"
    assert restored_buf.count(CandleTimeframe.H1) == 0


def test_phase3e_8_provider_provenance_mismatch_and_untrusted_rejected(tmp_path):
    cache_file = tmp_path / "mismatch.json"
    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    buf = CandleRingBuffer(capacity=500)
    buf.add_candle(_make_candle(CandleTimeframe.H1, now - timedelta(hours=1)))

    # Save Sifting monitoring-only cache -> refuse restore into official Massive daemon (no mixing / no replay fallback)
    sifting_mgr = WarmupCacheManager(cache_file, expected_provenance=PROVENANCE_SIFTINGIO_INDICATIVE_SPOT)
    sifting_mgr.save_from_buffer(buf, now_utc=now)

    massive_mgr = WarmupCacheManager(cache_file, expected_provenance=PROVENANCE_LIVE_MASSIVE)
    out = CandleRingBuffer(capacity=500)
    res_sift = massive_mgr.restore_into_buffer(out, now_utc=now + timedelta(minutes=5))
    assert res_sift.restored is False
    assert res_sift.reason == "PROVENANCE_MISMATCH"
    assert out.count(CandleTimeframe.H1) == 0

    # Save Replay cache -> refuse restore into live Massive daemon
    replay_mgr = WarmupCacheManager(cache_file, expected_provenance="replay")
    replay_mgr.save_from_buffer(buf, now_utc=now)
    res_rep = massive_mgr.restore_into_buffer(out, now_utc=now + timedelta(minutes=5))
    assert res_rep.restored is False
    assert res_rep.reason == "PROVENANCE_MISMATCH"

    # Untrusted synthetic provenance -> always rejected
    synth_mgr = WarmupCacheManager(cache_file, expected_provenance="synthetic")
    synth_mgr.save_from_buffer(buf, now_utc=now)
    res_syn = massive_mgr.restore_into_buffer(out, now_utc=now + timedelta(minutes=5))
    assert res_syn.restored is False
    assert res_syn.reason == "UNTRUSTED_PROVENANCE"


def test_phase3e_9_duplicate_candle_deduplicated_on_restore(tmp_path):
    cache_file = tmp_path / "dups.json"
    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    t1 = now - timedelta(hours=2)
    t2 = now - timedelta(hours=1)
    c1 = _make_candle(CandleTimeframe.H1, t1).model_dump(mode="json")
    c2 = _make_candle(CandleTimeframe.H1, t2).model_dump(mode="json")
    payload = {
        "version": 1,
        "symbol": "XAUUSD",
        "provenance_source": PROVENANCE_LIVE_MASSIVE,
        "saved_at_utc": now.isoformat(),
        "m15_candles": [],
        "h1_candles": [c1, c1, c2],  # exact duplicate of t1
    }
    cache_file.write_text(json.dumps(payload), encoding="utf-8")

    mgr = WarmupCacheManager(cache_file, expected_provenance=PROVENANCE_LIVE_MASSIVE)
    out = CandleRingBuffer(capacity=500)
    res = mgr.restore_into_buffer(out, now_utc=now + timedelta(minutes=5))
    assert res.restored is True
    assert res.duplicates_skipped == 1
    assert res.h1_restored == 2
    assert out.count(CandleTimeframe.H1) == 2


@pytest.mark.asyncio
async def test_phase3e_10_clean_shutdown_and_restart_continuity(tmp_path):
    db_file = str(tmp_path / "clean_cycle.db")
    tel_file = str(tmp_path / "clean_tel.json")
    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)

    d1 = PaperSimulationDaemon(
        db_path=db_file,
        provider=_offline_massive(),
        telemetry_path=tel_file,
    )
    await d1.start()
    try:
        for i in range(205):
            await d1.on_candle_closed(CandleClosedEvent(candle=_make_candle(CandleTimeframe.H1, now - timedelta(hours=210 - i))))
            await d1.on_candle_closed(CandleClosedEvent(candle=_make_candle(CandleTimeframe.M15, now - timedelta(minutes=15 * (210 - i)))))
    finally:
        await d1.stop()

    d2 = PaperSimulationDaemon(
        db_path=db_file,
        provider=_offline_massive(),
        telemetry_path=tel_file,
    )
    await d2.start()
    try:
        st2 = d2.get_warmup_status()
        assert st2["h1_bars"] == 205
        assert st2["m15_bars"] == 205
        assert st2["h1_warmed_up"] is True
        assert st2["m15_warmed_up"] is True
        assert st2["last_restore_reason"] == "RESTORED"
    finally:
        await d2.stop()


def test_phase3e_11_weekend_gap_and_future_candle_validation(tmp_path):
    """Verifies weekend-spanning 210 H1 bars restore cleanly while future-dated candles fail closed."""
    cache_file = tmp_path / "weekend_gap.json"
    mgr = WarmupCacheManager(cache_file, expected_provenance=PROVENANCE_LIVE_MASSIVE)
    # Monday 12:00 UTC -> generate 210 active H1 bars skipping Sat & Sun pre-22:00 UTC
    ref_now = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
    bars: list[Candle] = []
    cursor = ref_now - timedelta(days=14)
    while len(bars) < 210 and cursor < ref_now:
        wd = cursor.weekday()
        hr = cursor.hour
        is_closed = (wd == 5) or (wd == 6 and hr < 22) or (wd == 4 and hr >= 22) or (wd in (0, 1, 2, 3) and hr == 22)
        if not is_closed:
            bars.append(_make_candle(CandleTimeframe.H1, cursor))
        cursor += timedelta(hours=1)

    buf = CandleRingBuffer(capacity=500)
    for b in bars:
        buf.add_candle(b)
    mgr.save_from_buffer(buf, now_utc=ref_now - timedelta(minutes=10))

    restored = CandleRingBuffer(capacity=500)
    res = mgr.restore_into_buffer(restored, now_utc=ref_now)
    assert res.restored is True
    assert res.h1_restored == len(bars)
    assert restored.is_warmed_up(CandleTimeframe.H1, 200) is True

    # Future-dated candle is rejected fail-closed as CORRUPT_CACHE
    payload = json.loads(cache_file.read_text(encoding="utf-8"))
    payload["h1_candles"].append(_make_candle(CandleTimeframe.H1, ref_now + timedelta(hours=2)).model_dump(mode="json"))
    cache_file.write_text(json.dumps(payload), encoding="utf-8")
    bad_buf = CandleRingBuffer(capacity=500)
    bad_res = mgr.restore_into_buffer(bad_buf, now_utc=ref_now)
    assert bad_res.restored is False
    assert bad_res.reason == "CORRUPT_CACHE"
    assert bad_buf.count(CandleTimeframe.H1) == 0


@pytest.mark.asyncio
async def test_phase3e_12_cold_start_historical_m1_backfill_and_error_resilience(tmp_path):
    """
    Verifies cold-start historical M1 backfill reconstructs M15 and H1 bars without firing
    live observation counters or failing on provider errors/empty responses.
    """
    # Build 210 active hours of contiguous M1 candles ending on a clean H1 boundary
    end_dt = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0) - timedelta(hours=1)
    m1_bars: list[Candle] = []
    # Find 205 active hours backwards (Mon-Thu style or respecting scheduled closures)
    # Use a deterministic active weekday window anchored relative to a recent active Tuesday
    cursor = end_dt - timedelta(days=13)
    while cursor <= end_dt:
        wd = cursor.weekday()
        hr = cursor.hour
        is_closed = (wd == 5) or (wd == 6 and hr < 22) or (wd == 4 and hr >= 22) or (wd in (0, 1, 2, 3) and hr == 22)
        if not is_closed:
            m1_bars.append(_make_candle(CandleTimeframe.M1, cursor, price=3660.0))
        cursor += timedelta(minutes=1)

    adapter = _offline_massive()
    adapter.fetch_historical_m1 = AsyncMock(return_value=m1_bars)

    db_file = str(tmp_path / "backfill_ok.db")
    tel_file = str(tmp_path / "backfill_tel.json")
    cache_file = tmp_path / "backfill_cache.json"

    daemon = PaperSimulationDaemon(
        db_path=db_file,
        provider=adapter,
        telemetry_path=tel_file,
        warmup_cache_path=cache_file,
    )
    await daemon.start()
    try:
        st = daemon.get_warmup_status()
        assert st["h1_bars"] >= 200
        assert st["m15_bars"] >= 200
        assert st["h1_warmed_up"] is True
        assert st["m15_warmed_up"] is True
        assert st["backfill"]["attempted"] is True
        assert st["backfill"]["status"] == "WARMED_UP"
        # Historical backfill must NEVER increment live observation quote/candle counters
        obs_snap = daemon.observation_runtime.get_current_snapshot()
        assert obs_snap["valid_quotes_count"] == 0
        assert obs_snap["h1_candles_count"] == 0
        assert cache_file.is_file()
    finally:
        await daemon.stop()

    # Provider error / rate limit must fail gracefully without crashing daemon startup
    err_adapter = _offline_massive()
    err_adapter.fetch_historical_m1 = AsyncMock(side_effect=RuntimeError("HTTP 429 rate limit"))
    daemon_err = PaperSimulationDaemon(
        db_path=str(tmp_path / "backfill_err.db"),
        provider=err_adapter,
        telemetry_path=str(tmp_path / "backfill_err_tel.json"),
        warmup_cache_path=tmp_path / "backfill_err_cache.json",
    )
    await daemon_err.start()
    try:
        st_err = daemon_err.get_warmup_status()
        assert st_err["h1_bars"] == 0
        assert st_err["h1_warmed_up"] is False
        assert st_err["backfill"]["status"] == "FETCH_ERROR"
    finally:
        await daemon_err.stop()

    # SiftingIO empty historical response must fail safely without fabricating bars
    sifting = SiftingForexAdapter(api_key="dummy-sifting-3e")
    sifting.connect = AsyncMock()
    sifting.disconnect = AsyncMock()
    daemon_sift = PaperSimulationDaemon(
        db_path=str(tmp_path / "backfill_sift.db"),
        provider=sifting,
        telemetry_path=str(tmp_path / "backfill_sift_tel.json"),
        warmup_cache_path=tmp_path / "backfill_sift_cache.json",
    )
    await daemon_sift.start()
    try:
        st_sift = daemon_sift.get_warmup_status()
        assert st_sift["h1_bars"] == 0
        assert st_sift["backfill"]["status"] == "EMPTY_RESPONSE"
    finally:
        await daemon_sift.stop()
