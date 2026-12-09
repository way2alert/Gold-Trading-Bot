"""
Phase 3A Offline Tests: ObservationLifecycleTracker Runtime Integration.
Project: XAUUSD AI TRADER v2.1
Mode: STRICT PAPER / SIMULATION ONLY (Isolated tmp_path SQLite DBs)
"""
import sqlite3
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest

from backend.core.types import Candle, CandleTimeframe, FeedStatus, PriceQuote
from backend.daemon.paper_runner import PaperSimulationDaemon
from backend.market_data.aggregator import CandleClosedEvent
from backend.market_data.massive_adapter import MassiveForexAdapter
from backend.market_data.replay_adapter import ReplayMarketDataAdapter
from backend.market_data.sifting_adapter import SiftingForexAdapter
from backend.market_data.twelvedata_adapter import TwelveDataAdapter
from backend.observation.models import (
    ObservationDayStatus,
    PROVENANCE_LIVE_MASSIVE,
    PROVENANCE_SIFTINGIO_INDICATIVE_SPOT,
    PROVENANCE_TWELVEDATA_STREAM,
)
from backend.observation.runtime import ObservationRuntimeManager, resolve_provider_provenance
from backend.observation.tracker import ObservationLifecycleTracker
from backend.strategy.engine import SignalGeneratedEvent
from backend.strategy.schemas import SignalDecision, SignalDirection


def test_phase3a_provider_provenance_resolution():
    assert resolve_provider_provenance(MassiveForexAdapter(api_key="dummy-m")) == PROVENANCE_LIVE_MASSIVE
    assert resolve_provider_provenance(SiftingForexAdapter(api_key="dummy-s")) == PROVENANCE_SIFTINGIO_INDICATIVE_SPOT
    assert resolve_provider_provenance(TwelveDataAdapter(api_key="dummy-t")) == PROVENANCE_TWELVEDATA_STREAM
    assert resolve_provider_provenance(ReplayMarketDataAdapter()) == "replay"
    assert resolve_provider_provenance(None) == "none"


@pytest.mark.asyncio
async def test_phase3a_daemon_lifecycle_intraday_shutdown_and_restart_continuity(tmp_path):
    db_file = str(tmp_path / "phase3a_runtime.db")
    tel_file = str(tmp_path / "phase3a_tel.json")
    now_utc = datetime.now(timezone.utc)

    # Session 1: Massive adapter (offline mocked transport), accumulate quotes, M1 candle, signal, and stop mid-day
    adapter1 = MassiveForexAdapter(api_key="dummy-massive-3a")
    adapter1.connect = AsyncMock()
    adapter1.disconnect = AsyncMock()
    daemon1 = PaperSimulationDaemon(
        db_path=db_file,
        provider=adapter1,
        require_warmup=False,
        telemetry_path=tel_file,
    )
    await daemon1.start()

    assert daemon1.observation_runtime.data_source == PROVENANCE_LIVE_MASSIVE
    assert await daemon1.observation_tracker.get_metadata("valid_counter_started") == "false"
    assert await daemon1.observation_tracker.get_metadata("feed_provenance") == PROVENANCE_LIVE_MASSIVE

    # Feed 2 live quotes across current UTC day (avoiding midnight wrap by pinning inside current UTC day if needed)
    q_ts = now_utc.replace(hour=12, minute=0, second=5, microsecond=0)
    if q_ts.date() != now_utc.date():
        q_ts = now_utc
    # FeedMonitor checks real datetime.now(timezone.utc) when now_utc isn't injected -> use now_utc cleanly
    for i in range(2):
        ts = datetime.now(timezone.utc)
        q = PriceQuote(
            symbol="XAUUSD",
            bid=2685.10 + i * 0.05,
            ask=2685.40 + i * 0.05,
            timestamp_utc=ts,
            provider_timestamp_utc=ts,
            source="massive_ws",
        )
        await daemon1.on_price_quote(q)

    # Dispatch an explicit closed M1 candle and a rejected signal event
    c_ts = daemon1._start_time_utc.replace(second=0, microsecond=0)
    await daemon1.on_candle_closed(
        CandleClosedEvent(
            candle=Candle(
                symbol="XAUUSD",
                timeframe=CandleTimeframe.M1,
                timestamp_utc=c_ts,
                open=2685.1,
                high=2685.5,
                low=2685.0,
                close=2685.3,
                volume=10.0,
                tick_count=2,
            )
        )
    )
    await daemon1.on_signal_generated(
        SignalGeneratedEvent(
            decision=SignalDecision(
                decision_id="sig-3a-1",
                timestamp_utc=daemon1._start_time_utc,
                symbol="XAUUSD",
                final_direction=SignalDirection.NO_TRADE,
                candidate_direction=SignalDirection.NO_TRADE,
                feed_status=FeedStatus.ONLINE,
                rejection_reasons=["ADX below threshold"],
                idempotency_key="idemp-3a-1",
            )
        )
    )

    await daemon1.stop()

    today_str = daemon1.observation_runtime.current_date_utc
    assert today_str is not None
    rec1 = await daemon1.observation_tracker.get_daily_summary(today_str)
    assert rec1 is not None
    assert rec1.data_source == PROVENANCE_LIVE_MASSIVE
    assert rec1.valid_quotes_count == 2
    assert rec1.m1_candles_count >= 1
    assert rec1.signals_generated == 1
    assert "ADX below threshold" in rec1.rejection_reasons
    # Mid-day shutdown must NEVER prematurely claim VALID_OBSERVATION_DAY
    assert rec1.status != ObservationDayStatus.VALID_OBSERVATION_DAY
    assert rec1.is_valid_for_60d_goal is False

    # Session 2: Cold restart on same DB & UTC day preserves prior counts and avoids duplicate rows
    adapter2 = MassiveForexAdapter(api_key="dummy-massive-3a")
    adapter2.connect = AsyncMock()
    adapter2.disconnect = AsyncMock()
    daemon2 = PaperSimulationDaemon(
        db_path=db_file,
        provider=adapter2,
        require_warmup=False,
        telemetry_path=tel_file,
    )
    await daemon2.start()

    ts2 = datetime.now(timezone.utc)
    await daemon2.on_price_quote(
        PriceQuote(
            symbol="XAUUSD",
            bid=2686.00,
            ask=2686.30,
            timestamp_utc=ts2,
            provider_timestamp_utc=ts2,
            source="massive_ws",
        )
    )
    await daemon2.stop()

    rec2 = await daemon2.observation_tracker.get_daily_summary(today_str)
    assert rec2 is not None
    assert rec2.valid_quotes_count == 3  # 2 from session 1 + 1 from session 2
    assert rec2.created_at_utc == rec1.created_at_utc
    assert rec2.observation_day_index == rec1.observation_day_index

    conn = sqlite3.connect(db_file)
    try:
        cnt = conn.execute("SELECT COUNT(*) FROM observation_daily_audit").fetchone()[0]
        assert cnt == 1
    finally:
        conn.close()


@pytest.mark.asyncio
async def test_phase3a_monitoring_only_never_qualifies_on_finalize_and_records_errors(tmp_path):
    db_file = str(tmp_path / "phase3a_sifting.db")
    tracker = ObservationLifecycleTracker(db_path=db_file)
    sifting = SiftingForexAdapter(api_key="dummy-sifting-3a")
    runtime = ObservationRuntimeManager(tracker=tracker, provider=sifting)

    open_weekday = datetime(2026, 12, 1, 10, 0, 0, tzinfo=timezone.utc)  # Tuesday
    await runtime.initialize(now_utc=open_weekday, feed_status=FeedStatus.ONLINE)

    # Exceed ALL numeric quality thresholds using SIFTINGIO_INDICATIVE_SPOT
    for _ in range(5100):
        runtime.record_validated_quote(
            PriceQuote(
                symbol="XAUUSD",
                bid=2685.00,
                ask=2685.30,
                timestamp_utc=open_weekday,
                provider_timestamp_utc=open_weekday,
                source=PROVENANCE_SIFTINGIO_INDICATIVE_SPOT,
                feed_status=FeedStatus.ONLINE,
            )
        )
    for _ in range(1250):
        runtime.record_closed_candle(CandleTimeframe.M1)
    for _ in range(21):
        runtime.record_closed_candle(CandleTimeframe.H1)

    summary = await runtime.finalize_day()
    assert summary.data_source == PROVENANCE_SIFTINGIO_INDICATIVE_SPOT
    assert summary.is_valid_for_60d_goal is False
    assert summary.status == ObservationDayStatus.INCOMPLETE_OBSERVATION_DAY

    lifecycle = await tracker.get_lifecycle_summary()
    assert lifecycle.valid_observation_days == 0
    assert lifecycle.calendar_days_elapsed == 0

    # Also verify system error marks SYSTEM_FAILURE_DAY even on Massive
    db_err = str(tmp_path / "phase3a_err.db")
    err_tracker = ObservationLifecycleTracker(db_path=db_err)
    err_runtime = ObservationRuntimeManager(
        tracker=err_tracker, provider=MassiveForexAdapter(api_key="dummy-m")
    )
    await err_runtime.initialize(now_utc=open_weekday, feed_status=FeedStatus.ONLINE)
    err_runtime.record_error()
    err_summary = await err_runtime.finalize_day()
    assert err_summary.status == ObservationDayStatus.SYSTEM_FAILURE_DAY
    assert err_summary.is_valid_for_60d_goal is False
    assert err_summary.system_errors_count == 1
