"""
Phase 3B Offline Tests: FeedMonitor 5s Watchdog & Structured Rejected Quote Gate.
Project: XAUUSD AI TRADER v2.1
Mode: STRICT PAPER / SIMULATION ONLY (Isolated tmp_path DBs, Zero Live Network)
"""
import asyncio
import json
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest

from backend.core.types import FeedStatus, PriceQuote
from backend.daemon.paper_runner import PaperSimulationDaemon
from backend.market_data.feed_monitor import FeedMonitor, QuoteValidationResult
from backend.market_data.massive_adapter import MassiveForexAdapter
from backend.market_data.sifting_adapter import SiftingForexAdapter


@pytest.mark.asyncio
async def test_phase3b_structured_quote_validation_blocks_aggregator_and_heartbeat_refresh(tmp_path):
    """
    Invalid, stale, future-skewed, duplicate, out-of-order, and wide-spread quotes return
    explicit QuoteValidationResult(accepted=False), never enter QuoteToCandleAggregator,
    and never refresh _last_received_time_utc.
    """
    db_file = str(tmp_path / "phase3b_gate.db")
    tel_file = str(tmp_path / "phase3b_tel.json")
    adapter = SiftingForexAdapter(api_key="dummy-sifting-3b")
    adapter.connect = AsyncMock()
    adapter.disconnect = AsyncMock()

    daemon = PaperSimulationDaemon(
        db_path=db_file,
        provider=adapter,
        require_warmup=False,
        telemetry_path=tel_file,
        watchdog_interval_sec=5.0,
    )
    assert daemon.watchdog_interval_sec == 5.0
    await daemon.start()

    t0 = datetime.now(timezone.utc)
    # 1. Accepted healthy quote initializes valid cache & heartbeat timestamp
    q_ok = PriceQuote(
        symbol="XAUUSD",
        bid=2685.10,
        ask=2685.40,
        timestamp_utc=t0,
        provider_timestamp_utc=t0,
        source="SIFTINGIO_INDICATIVE_SPOT",
    )
    await daemon.on_price_quote(q_ok)
    assert daemon.feed_monitor.status == FeedStatus.ONLINE
    assert daemon.quote_aggregator._tick_count == 1
    valid_hb = daemon.feed_monitor._last_received_time_utc
    assert valid_hb is not None

    # Direct validate_quote check: future clock skew preserves raw negative lag_ms (never clamped)
    q_future = PriceQuote(
        symbol="XAUUSD",
        bid=2685.15,
        ask=2685.45,
        timestamp_utc=t0,
        provider_timestamp_utc=t0 + timedelta(seconds=5),
        source="SIFTINGIO_INDICATIVE_SPOT",
    )
    res_future = await daemon.feed_monitor.validate_quote(q_future, now_utc=t0)
    assert isinstance(res_future, QuoteValidationResult)
    assert res_future.accepted is False
    assert res_future.rejection_code == "CLOCK_SKEW"
    assert res_future.raw_lag_ms is not None and res_future.raw_lag_ms < -3000.0
    assert daemon.feed_monitor._last_received_time_utc == valid_hb

    # Restore ONLINE with newer valid quote before testing daemon gate on invalid/dup/ooo/wide/stale
    t1 = datetime.now(timezone.utc)
    q_ok2 = PriceQuote(
        symbol="XAUUSD",
        bid=2685.20,
        ask=2685.50,
        timestamp_utc=t1,
        provider_timestamp_utc=t1,
        source="SIFTINGIO_INDICATIVE_SPOT",
    )
    await daemon.on_price_quote(q_ok2)
    valid_hb_2 = daemon.feed_monitor._last_received_time_utc
    assert daemon.quote_aggregator._tick_count == 2

    bad_quotes = [
        # Duplicate
        PriceQuote(symbol="XAUUSD", bid=2685.20, ask=2685.50, timestamp_utc=datetime.now(timezone.utc), provider_timestamp_utc=t1, source="SIFTINGIO_INDICATIVE_SPOT"),
        # Out-of-order
        PriceQuote(symbol="XAUUSD", bid=2685.00, ask=2685.30, timestamp_utc=datetime.now(timezone.utc), provider_timestamp_utc=t1 - timedelta(seconds=1), source="SIFTINGIO_INDICATIVE_SPOT"),
        # Wide spread (100 pts)
        PriceQuote(symbol="XAUUSD", bid=2685.00, ask=2686.00, timestamp_utc=datetime.now(timezone.utc), provider_timestamp_utc=datetime.now(timezone.utc), source="SIFTINGIO_INDICATIVE_SPOT"),
        # Inverted
        PriceQuote(symbol="XAUUSD", bid=2685.50, ask=2685.40, timestamp_utc=datetime.now(timezone.utc), provider_timestamp_utc=datetime.now(timezone.utc), source="SIFTINGIO_INDICATIVE_SPOT"),
        # Stale
        PriceQuote(symbol="XAUUSD", bid=2685.00, ask=2685.30, timestamp_utc=datetime.now(timezone.utc), provider_timestamp_utc=datetime.now(timezone.utc) - timedelta(seconds=8), source="SIFTINGIO_INDICATIVE_SPOT"),
    ]
    for bq in bad_quotes:
        await daemon.on_price_quote(bq)

    assert daemon.quote_aggregator._tick_count == 2  # Zero rejected quotes entered CandleAggregator!
    assert daemon.feed_monitor._last_received_time_utc == valid_hb_2
    assert daemon.feed_monitor.status != FeedStatus.ONLINE

    snap = daemon._record_telemetry_snapshot(is_final=False)
    fm_tel = snap["feed_monitor_telemetry"]
    assert fm_tel["rejected_quotes_count"] >= 6
    assert fm_tel["duplicate_quotes_count"] == 1
    assert fm_tel["out_of_order_quotes_count"] == 1
    assert fm_tel["clock_skew_quotes_count"] == 1
    assert fm_tel["last_rejected_reason"] is not None

    await daemon.stop()


@pytest.mark.asyncio
async def test_phase3b_watchdog_loop_dedup_exception_resilience_and_shutdown(tmp_path):
    """
    Verifies:
    - Single watchdog task even if start() is called twice
    - Watchdog survives check_heartbeat() exceptions and records error
    - Silence transitions feed to STALE and persists status
    - Shutdown cancels & awaits cleanly
    """
    db_file = str(tmp_path / "phase3b_wd.db")
    tel_file = str(tmp_path / "phase3b_wd_tel.json")
    adapter = MassiveForexAdapter(api_key="dummy-m-wd")
    adapter.connect = AsyncMock()
    adapter.disconnect = AsyncMock()

    fm = FeedMonitor(stale_timeout_sec=0.08)
    daemon = PaperSimulationDaemon(
        db_path=db_file,
        provider=adapter,
        feed_monitor=fm,
        require_warmup=False,
        telemetry_path=tel_file,
        watchdog_interval_sec=0.05,
    )
    await daemon.start()
    first_task = daemon._heartbeat_task
    assert first_task is not None and not first_task.done()

    # Second start() is ignored cleanly without spawning duplicate watchdog
    await daemon.start()
    assert daemon._heartbeat_task is first_task

    # Ingest valid quote -> ONLINE
    now = datetime.now(timezone.utc)
    await daemon.on_price_quote(
        PriceQuote(symbol="XAUUSD", bid=2685.10, ask=2685.40, timestamp_utc=now, provider_timestamp_utc=now, source="massive_ws")
    )
    assert daemon.feed_monitor.status == FeedStatus.ONLINE

    # Wait past stale_timeout_sec -> watchdog transitions to STALE
    await asyncio.sleep(0.18)
    assert daemon.feed_monitor.status == FeedStatus.STALE
    assert daemon.feed_monitor.get_telemetry_snapshot()["last_heartbeat_timestamp_utc"] is not None

    # Inject a transient exception in check_heartbeat -> loop must survive and continue running
    orig_hb = fm.check_heartbeat
    calls = 0

    async def flaky_hb():
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("transient watchdog blip")
        return await orig_hb()

    fm.check_heartbeat = flaky_hb  # type: ignore[method-assign]
    await asyncio.sleep(0.15)
    assert calls >= 2
    assert daemon._heartbeat_task is not None and not daemon._heartbeat_task.done()
    assert daemon.observation_runtime._state.system_errors_count >= 1

    await daemon.stop()
    assert daemon._heartbeat_task is None
    assert first_task.done()

    persisted = await daemon.observation_tracker.get_daily_summary(daemon.observation_runtime.current_date_utc)
    assert persisted is not None
    assert persisted.feed_status == FeedStatus.STALE.value
    assert json.loads(open(tel_file, encoding="utf-8").read())["feed_monitor_telemetry"]["feed_status"] == FeedStatus.STALE.value
