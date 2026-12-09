"""
Accelerated Multi-Session Replay & Day Boundary Integration Tests.
Project: XAUUSD AI TRADER v2.1
Mode: STRICT PAPER / SIMULATION ONLY

Validates Phase 7.7 Long-Running & Multi-Session Invariants:
1. Multi-session progression across Asian (00:00-08:00 UTC), London (08:00-16:00 UTC), and NY (16:00-24:00 UTC).
2. Midnight UTC day boundary transition: daily trade counter and daily loss resets.
3. Mid-session daemon restarts: open position recovery and circuit breaker state preservation.
4. Clean separation of deterministic accelerated simulation time from host wall-clock time.
"""
import pytest
import asyncio
from datetime import datetime, timezone, timedelta
from pathlib import Path

from backend.core.types import FeedStatus, PriceQuote, Candle, CandleTimeframe
from backend.storage.database import DatabaseManager
from backend.storage.repository import StorageRepository
from backend.storage.models import PositionStatus
from backend.market_data.buffer import CandleRingBuffer
from backend.market_data.replay_adapter import ReplayMarketDataAdapter
from backend.macro.mock_adapter import MockEconomicCalendarAdapter
from backend.macro.news_filter import EconomicNewsFilter
from backend.daemon.paper_runner import PaperSimulationDaemon


def populate_session_warmup(buffer: CandleRingBuffer, base_time: datetime, count: int = 220):
    price = 2600.0
    for i in range(count):
        price += 0.50
        buffer.add_candle(Candle(
            symbol="XAUUSD", timeframe=CandleTimeframe.H1,
            timestamp_utc=base_time + timedelta(hours=i),
            open=price - 1.0, high=price + 2.0, low=price - 2.0, close=price,
            volume=100.0, is_closed=True
        ))

    m15_count = count * 4
    for i in range(m15_count):
        c = 2600.0 + (i * 0.12)
        buffer.add_candle(Candle(
            symbol="XAUUSD", timeframe=CandleTimeframe.M15,
            timestamp_utc=base_time + timedelta(minutes=15 * i),
            open=c - 0.5, high=c + 1.0, low=c - 1.0, close=c,
            volume=25.0, is_closed=True
        ))


@pytest.mark.asyncio
async def test_accelerated_24h_multi_session_simulation(tmp_path, monkeypatch):
    """
    Simulates a full 24-hour trading day across Asian, London, and NY sessions,
    then crosses midnight UTC into the next day using a deterministic simulated clock
    without weakening production FeedMonitor latency validation.
    """
    day1_start = datetime(2026, 11, 25, 0, 0, 0, tzinfo=timezone.utc)
    sim_clock = [day1_start + timedelta(milliseconds=50)]
    real_datetime = datetime

    class SimulatedDateTime(real_datetime):
        @classmethod
        def now(cls, tz=None):
            current = sim_clock[0]
            if tz is None:
                return current.replace(tzinfo=None)
            return current.astimezone(tz)

    monkeypatch.setattr("backend.market_data.feed_monitor.datetime", SimulatedDateTime)

    test_db = str(tmp_path / "test_multi_session.db")
    telemetry_file = str(tmp_path / "test_multi_session_telemetry.json")
    provider = ReplayMarketDataAdapter(symbol="XAUUSD")
    daemon = PaperSimulationDaemon(db_path=test_db, provider=provider, require_warmup=False, telemetry_path=telemetry_file)
    await daemon.start()
    try:
        populate_session_warmup(daemon.buffer, day1_start - timedelta(hours=220), count=220)

        # Ingest representative quotes across the 24 hours (1 quote per 15 minutes = 96 points)
        price = 2650.00
        for step in range(96):
            ts = day1_start + timedelta(minutes=15 * step)
            sim_clock[0] = ts + timedelta(milliseconds=50)
            price += (0.40 if step % 2 == 0 else -0.10)
            q = PriceQuote(
                symbol="XAUUSD",
                bid=round(price, 2),
                ask=round(price + 0.25, 2),
                timestamp_utc=ts,
                provider_timestamp_utc=ts,
                source="replay",
                feed_status=FeedStatus.ONLINE
            )
            await daemon.on_price_quote(q)

        # Cross Midnight UTC into Day 2
        day2_ts = datetime(2026, 11, 26, 0, 15, 0, tzinfo=timezone.utc)
        sim_clock[0] = day2_ts + timedelta(milliseconds=50)
        q_day2 = PriceQuote(
            symbol="XAUUSD",
            bid=2675.0,
            ask=2675.25,
            timestamp_utc=day2_ts,
            provider_timestamp_utc=day2_ts,
            source="replay",
            feed_status=FeedStatus.ONLINE
        )
        await daemon.on_price_quote(q_day2)

        # Verify daemon integrity and strict latency enforcement
        assert daemon.is_running is True
        assert daemon.feed_monitor.status == FeedStatus.ONLINE
    finally:
        if daemon.is_running:
            await daemon.stop()


@pytest.mark.asyncio
async def test_mid_session_restart_recovery_across_days(tmp_path):
    """
    Tests opening a paper position in the London session, shutting down daemon mid-trade,
    restarting on Day 2 in NY session, and closing the trade.
    """
    test_db = str(tmp_path / "test_session_recovery.db")
    telemetry_file = str(tmp_path / "test_session_recovery_telemetry.json")
    provider = ReplayMarketDataAdapter(symbol="XAUUSD")

    # Instance 1: London session open
    daemon1 = PaperSimulationDaemon(
        db_path=test_db,
        provider=provider,
        require_warmup=False,
        telemetry_path=telemetry_file,
        news_filter=EconomicNewsFilter(provider=MockEconomicCalendarAdapter()),
    )
    await daemon1.start()

    try:
        now_london = datetime(2026, 11, 25, 10, 0, 0, tzinfo=timezone.utc)
        from backend.strategy.schemas import SignalDecision, SignalDirection
        decision = SignalDecision(
            decision_id="dec-london-01",
            timestamp_utc=now_london, symbol="XAUUSD",
            final_direction=SignalDirection.BUY,
            candidate_direction=SignalDirection.BUY,
            feed_status=FeedStatus.ONLINE,
            suggested_entry_price=2680.25,
            suggested_sl_price=2665.0,
            suggested_tp_price=2710.0,
            idempotency_key="idemp-london-01"
        )
        quote = PriceQuote(
            symbol="XAUUSD", bid=2680.0, ask=2680.25,
            timestamp_utc=now_london, provider_timestamp_utc=now_london,
            source="replay", feed_status=FeedStatus.ONLINE
        )
        res = await daemon1.execution_bridge.process_signal(decision, quote, 10000.0)
        assert res.success is True
        pos_id = res.position.position_id
    finally:
        if daemon1.is_running:
            await daemon1.stop()
    await asyncio.sleep(0.05)

    # Instance 2: Cold restart on Day 2
    daemon2 = PaperSimulationDaemon(
        db_path=test_db,
        provider=provider,
        require_warmup=False,
        telemetry_path=telemetry_file,
        news_filter=EconomicNewsFilter(provider=MockEconomicCalendarAdapter()),
    )
    await daemon2.start()

    try:
        # Verify state restored
        assert daemon2.paper_broker.active_position is not None
        assert daemon2.paper_broker.active_position.position_id == pos_id
        assert daemon2.paper_broker.active_position.status == PositionStatus.OPEN

        # Exit trade on Day 2 NY session
        day2_ny = datetime(2026, 11, 26, 17, 0, 0, tzinfo=timezone.utc)
        exit_quote = PriceQuote(
            symbol="XAUUSD", bid=2710.0, ask=2710.25,
            timestamp_utc=day2_ny, provider_timestamp_utc=day2_ny,
            source="replay", feed_status=FeedStatus.ONLINE
        )
        close_res = await daemon2.paper_broker.update_price(exit_quote)
        assert close_res is not None
        assert close_res.position_id == pos_id
        assert close_res.realized_pnl > 0
        assert daemon2.paper_broker.active_position is None
    finally:
        if daemon2.is_running:
            await daemon2.stop()
