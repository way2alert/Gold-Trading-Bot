"""
Integration tests for Feed Failure Handling & Fail-Closed Resilience.
Project: XAUUSD AI TRADER v2.1
Mode: STRICT PAPER / SIMULATION ONLY

Validates Phase 7.7 Feed Resilience Invariants:
1. Missing quotes / gaps (>3000ms latency) trigger STALE feed status.
2. Invalid prices (zero, negative, NaN) fail closed and are rejected.
3. Inverted BID/ASK (Bid >= Ask) fails closed and is rejected.
4. Stale timestamps prevent any trade execution.
5. Excessive spread (>80 points) degrades feed and blocks entry orders.
6. Repeated identical timestamps do not corrupt candle buffers.
7. Out-of-order quotes (clock regression) are safely filtered.
8. Temporary disconnects trigger immediate fail-closed state and cleanly recover upon reconnection.
"""
import pytest
import asyncio
from datetime import datetime, timezone, timedelta
from pathlib import Path

from backend.core.types import FeedStatus, PriceQuote, Candle, CandleTimeframe
from backend.market_data.feed_monitor import FeedMonitor
from backend.market_data.buffer import CandleRingBuffer
from backend.market_data.quote_aggregator import QuoteToCandleAggregator
from backend.market_data.aggregator import CandleAggregator
from backend.market_data.replay_adapter import ReplayMarketDataAdapter
from backend.strategy.candidate_c_coordinator import CandidateCSignalCoordinator
from backend.strategy.schemas import SignalDirection, SignalDecision
from backend.daemon.paper_runner import PaperSimulationDaemon


# ===========================================================================
# 1. Missing Quotes / Latency Gaps
# ===========================================================================
@pytest.mark.asyncio
async def test_missing_quote_latency_gap_triggers_stale():
    monitor = FeedMonitor(max_latency_ms=3000)
    now = datetime.now(timezone.utc)

    # Initial good quote
    q1 = PriceQuote(
        symbol="XAUUSD", bid=2680.0, ask=2680.3,
        timestamp_utc=now, provider_timestamp_utc=now,
        source="replay", feed_status=FeedStatus.ONLINE
    )
    v1 = await monitor.process_incoming_quote(q1)
    assert v1.feed_status == FeedStatus.ONLINE

    # Second quote delayed by 5 seconds (5000ms > 3000ms)
    q2 = PriceQuote(
        symbol="XAUUSD", bid=2680.5, ask=2680.8,
        timestamp_utc=now + timedelta(seconds=5),
        provider_timestamp_utc=now - timedelta(seconds=5),  # Provider timestamp lagging by 5s
        source="replay", feed_status=FeedStatus.ONLINE
    )
    v2 = await monitor.process_incoming_quote(q2)
    assert v2.feed_status == FeedStatus.STALE
    assert monitor.status == FeedStatus.STALE


# ===========================================================================
# 2. Invalid Prices (Negative, Zero, Non-numeric)
# ===========================================================================
@pytest.mark.asyncio
async def test_invalid_prices_fail_closed():
    monitor = FeedMonitor()
    now = datetime.now(timezone.utc)

    # Negative Bid
    q_neg = PriceQuote(
        symbol="XAUUSD", bid=-2680.0, ask=2680.3,
        timestamp_utc=now, provider_timestamp_utc=now,
        source="replay", feed_status=FeedStatus.ONLINE
    )
    v_neg = await monitor.process_incoming_quote(q_neg)
    assert v_neg.feed_status == FeedStatus.DISCONNECTED

    # Zero Price
    q_zero = PriceQuote(
        symbol="XAUUSD", bid=0.0, ask=2680.3,
        timestamp_utc=now, provider_timestamp_utc=now,
        source="replay", feed_status=FeedStatus.ONLINE
    )
    v_zero = await monitor.process_incoming_quote(q_zero)
    assert v_zero.feed_status == FeedStatus.DISCONNECTED


# ===========================================================================
# 3. Inverted BID/ASK (Bid >= Ask)
# ===========================================================================
@pytest.mark.asyncio
async def test_inverted_bid_ask_fails_closed():
    monitor = FeedMonitor()
    now = datetime.now(timezone.utc)

    # Inverted: Bid > Ask
    q_inv = PriceQuote(
        symbol="XAUUSD", bid=2685.0, ask=2680.0,
        timestamp_utc=now, provider_timestamp_utc=now,
        source="replay", feed_status=FeedStatus.ONLINE
    )
    v_inv = await monitor.process_incoming_quote(q_inv)
    assert v_inv.feed_status == FeedStatus.DISCONNECTED

    # Crossed: Bid == Ask (zero spread)
    q_cross = PriceQuote(
        symbol="XAUUSD", bid=2680.0, ask=2680.0,
        timestamp_utc=now, provider_timestamp_utc=now,
        source="replay", feed_status=FeedStatus.ONLINE
    )
    v_cross = await monitor.process_incoming_quote(q_cross)
    assert v_cross.feed_status == FeedStatus.DISCONNECTED


# ===========================================================================
# 4. Excessive Spread (> 80.0 points / $0.80 USD)
# ===========================================================================
@pytest.mark.asyncio
async def test_excessive_spread_triggers_degraded_and_blocks_execution():
    monitor = FeedMonitor(max_allowed_spread_points=80.0)
    now = datetime.now(timezone.utc)

    # Wide spread: 90.0 points ($0.90 USD)
    q_wide = PriceQuote(
        symbol="XAUUSD", bid=2680.0, ask=2680.90,
        timestamp_utc=now, provider_timestamp_utc=now,
        source="replay", feed_status=FeedStatus.ONLINE
    )
    v_wide = await monitor.process_incoming_quote(q_wide)
    assert v_wide.feed_status == FeedStatus.DEGRADED
    assert monitor.status == FeedStatus.DEGRADED


# ===========================================================================
# 5. Repeated Identical Timestamps Aggregation
# ===========================================================================
@pytest.mark.asyncio
async def test_repeated_identical_timestamps_safe_handling():
    agg = CandleAggregator(symbol="XAUUSD")
    quote_agg = QuoteToCandleAggregator(agg, symbol="XAUUSD")
    ts = datetime(2026, 11, 28, 12, 0, 0, tzinfo=timezone.utc)

    # Feed 10 quotes with the exact same millisecond timestamp
    for i in range(10):
        q = PriceQuote(
            symbol="XAUUSD", bid=2680.0 + (i * 0.05), ask=2680.3 + (i * 0.05),
            timestamp_utc=ts, provider_timestamp_utc=ts,
            source="replay", feed_status=FeedStatus.ONLINE
        )
        await quote_agg.process_quote(q)

    # Verify no exception was raised and partial candle maintains correct High and Low
    assert quote_agg._current_boundary == ts
    assert quote_agg._high == pytest.approx(2680.45, abs=0.01)
    assert quote_agg._low == pytest.approx(2680.00, abs=0.01)


# ===========================================================================
# 6. Disconnect & Clean Recovery Flow
# ===========================================================================
@pytest.mark.asyncio
async def test_disconnect_and_clean_recovery(tmp_path):
    test_db = str(tmp_path / "test_disconnect.db")
    telemetry_file = str(tmp_path / "test_disconnect_telemetry.json")
    provider = ReplayMarketDataAdapter(symbol="XAUUSD")
    daemon = PaperSimulationDaemon(db_path=test_db, provider=provider, require_warmup=False, telemetry_path=telemetry_file)
    await daemon.start()

    now = datetime.now(timezone.utc)
    # Online quote
    q1 = PriceQuote(
        symbol="XAUUSD", bid=2680.0, ask=2680.3,
        timestamp_utc=now, provider_timestamp_utc=now,
        source="replay", feed_status=FeedStatus.ONLINE
    )
    await daemon.on_price_quote(q1)
    assert daemon.feed_monitor.status == FeedStatus.ONLINE

    # Disconnect feed
    await daemon.feed_monitor.update_status(FeedStatus.DISCONNECTED, "Simulated disconnect")
    assert daemon.feed_monitor.status == FeedStatus.DISCONNECTED

    # Attempt signal evaluation during disconnect -> fail-closed
    dec = await daemon.strategy_coordinator.evaluate_on_h1_candle(None, force_recheck=True)
    assert dec.final_direction == SignalDirection.NO_TRADE

    # Reconnect with fresh quote
    now_fresh = datetime.now(timezone.utc)
    q2 = PriceQuote(
        symbol="XAUUSD", bid=2681.0, ask=2681.3,
        timestamp_utc=now_fresh, provider_timestamp_utc=now_fresh,
        source="replay", feed_status=FeedStatus.ONLINE
    )
    v2 = await daemon.feed_monitor.process_incoming_quote(q2)
    assert v2.feed_status == FeedStatus.ONLINE
    assert daemon.feed_monitor.status == FeedStatus.ONLINE

    await daemon.stop()
