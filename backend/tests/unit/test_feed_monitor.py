import pytest
from datetime import datetime, timezone, timedelta
from backend.core.types import FeedStatus, PriceQuote, UnrealizedPnLState
from backend.market_data.feed_monitor import (
    FeedMonitor,
    StaleDataFillLockoutException
)


@pytest.mark.asyncio
async def test_feed_monitor_healthy_quote():
    """Verify healthy, fresh incoming quote transitions status to ONLINE."""
    monitor = FeedMonitor(max_latency_ms=3000, max_allowed_spread_points=80.0)
    now_utc = datetime.now(timezone.utc)

    quote = PriceQuote(
        symbol="XAUUSD",
        bid=2650.10,
        ask=2650.40,  # 30 pts spread
        timestamp_utc=now_utc,
        provider_timestamp_utc=now_utc,
        source="twelvedata"
    )

    processed = await monitor.process_incoming_quote(quote)
    assert processed.is_stale is False
    assert processed.feed_status == FeedStatus.ONLINE
    assert monitor.status == FeedStatus.ONLINE
    assert monitor.can_simulate_fills() is True
    # Should not raise
    monitor.assert_fill_allowed()


@pytest.mark.asyncio
async def test_feed_monitor_stale_latency_rejection():
    """Verify that quote with provider lag > 3000ms is marked STALE and locks out fills."""
    monitor = FeedMonitor(max_latency_ms=3000)
    now_utc = datetime.now(timezone.utc)
    stale_provider_time = now_utc - timedelta(milliseconds=3500)

    quote = PriceQuote(
        symbol="XAUUSD",
        bid=2650.10,
        ask=2650.40,
        timestamp_utc=now_utc,
        provider_timestamp_utc=stale_provider_time,
        source="twelvedata"
    )

    processed = await monitor.process_incoming_quote(quote)
    assert processed.is_stale is True
    assert processed.feed_status == FeedStatus.STALE
    assert monitor.status == FeedStatus.STALE
    assert monitor.can_simulate_fills() is False

    with pytest.raises(StaleDataFillLockoutException):
        monitor.assert_fill_allowed()


@pytest.mark.asyncio
async def test_feed_monitor_spread_anomaly_rejection():
    """Verify that abnormal spread (> 80.0 points) transitions status to DEGRADED."""
    monitor = FeedMonitor(max_allowed_spread_points=80.0)
    now_utc = datetime.now(timezone.utc)

    # Spread: 2651.00 - 2650.00 = $1.00 = 100 points (> 80 pts limit)
    quote = PriceQuote(
        symbol="XAUUSD",
        bid=2650.00,
        ask=2651.00,
        timestamp_utc=now_utc,
        provider_timestamp_utc=now_utc,
        source="twelvedata"
    )

    processed = await monitor.process_incoming_quote(quote)
    assert processed.feed_status == FeedStatus.DEGRADED
    assert monitor.status == FeedStatus.DEGRADED
    assert monitor.can_simulate_fills() is False


@pytest.mark.asyncio
async def test_feed_monitor_silence_heartbeat():
    """Verify feed silence beyond timeout transitions status to STALE."""
    monitor = FeedMonitor(stale_timeout_sec=5.0)
    now_utc = datetime.now(timezone.utc) - timedelta(seconds=6.0)

    # Ingest old quote
    quote = PriceQuote(
        symbol="XAUUSD",
        bid=2650.10,
        ask=2650.40,
        timestamp_utc=now_utc,
        provider_timestamp_utc=now_utc,
        source="twelvedata"
    )
    await monitor.process_incoming_quote(quote)
    # Manually simulate passage of time on internal tracker
    monitor._last_received_time_utc = now_utc

    status = await monitor.check_heartbeat()
    assert status == FeedStatus.STALE
    assert monitor.can_simulate_fills() is False


def test_unrealized_pnl_telemetry_during_outage():
    """Verify unrealized PnL is properly annotated when feed is degraded or disconnected."""
    monitor = FeedMonitor()
    # 1. Disconnected
    monitor._status = FeedStatus.DISCONNECTED
    pnl_snapshot = monitor.get_unrealized_pnl_snapshot(open_position={"current_pnl": 150.0})
    assert pnl_snapshot.state == UnrealizedPnLState.UNAVAILABLE
    assert pnl_snapshot.unrealized_pnl is None

    # 2. Stale
    monitor._status = FeedStatus.STALE
    now_utc = datetime.now(timezone.utc)
    monitor._last_valid_quote = PriceQuote(
        symbol="XAUUSD",
        bid=2650.0,
        ask=2650.3,
        timestamp_utc=now_utc,
        provider_timestamp_utc=now_utc,
        source="twelvedata"
    )
    pnl_snapshot = monitor.get_unrealized_pnl_snapshot(open_position={"estimated_pnl": 120.0})
    assert pnl_snapshot.state == UnrealizedPnLState.LAST_KNOWN_STALE
    assert pnl_snapshot.unrealized_pnl == 120.0
    assert pnl_snapshot.last_valid_price == 2650.15
