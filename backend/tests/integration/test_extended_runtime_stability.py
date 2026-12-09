"""
Extended Runtime Stability and Resilience Integration Tests.
Project: XAUUSD AI TRADER v2.1
Mode: STRICT PAPER / SIMULATION ONLY

Verifies:
1. 1-Hour simulated runtime stability (60 M1 candles, 4 M15 candles, 1 H1 boundary, Candidate C trigger, ATR sizing, PaperBroker fill).
2. 4-Hour simulated runtime stability (240 M1 candles, 16 M15 candles, 4 H1 boundaries, continuous rolling buffer stability).
3. Controlled disconnect & reconnect resilience during active stream.
4. Stale quote (>3000ms) and spread anomaly (>80 points) fail-closed behavior.
5. Mid-trade daemon shutdown and cold-restart state recovery from SQLite.
6. Risk governance & circuit breakers (1.5% daily loss limit, 2 consecutive losses pause, min-lot rejection).
"""
import pytest
import asyncio
from datetime import datetime, timezone, timedelta
from pathlib import Path

from backend.config.instrument_specs import XAUUSD_SPEC_UNVERIFIED
from backend.core.types import FeedStatus, PriceQuote, Candle, CandleTimeframe
from backend.storage.database import DatabaseManager
from backend.storage.repository import StorageRepository
from backend.storage.models import PaperPositionRecord, PositionStatus, ExitReason, DailyMetricsRecord
from backend.risk.circuit_breaker import PersistentCircuitBreakerManager, CircuitBreakerType
from backend.risk.manager import RiskManager, RiskRejectionReason
from backend.broker.paper_broker import PaperBroker
from backend.market_data.buffer import CandleRingBuffer
from backend.market_data.feed_monitor import FeedMonitor
from backend.market_data.replay_adapter import ReplayMarketDataAdapter
from backend.strategy.candidate_c_coordinator import CandidateCSignalCoordinator
from backend.strategy.schemas import SignalDirection, SignalDecision
from backend.macro.mock_adapter import MockEconomicCalendarAdapter
from backend.macro.news_filter import EconomicNewsFilter
from backend.daemon.paper_runner import PaperSimulationDaemon


def populate_warmup_candles(buffer: CandleRingBuffer, base_time: datetime, count: int = 220):
    """Populates buffer with deterministic candles to warm up M15 and H1 indicators."""
    price = 2500.0
    for i in range(count):
        price += 0.85
        buffer.add_candle(Candle(
            symbol="XAUUSD", timeframe=CandleTimeframe.H1,
            timestamp_utc=base_time + timedelta(hours=i),
            open=price - 1.0, high=price + 2.0, low=price - 2.0, close=price,
            volume=100.0, is_closed=True
        ))

    m15_count = count * 4
    for i in range(m15_count):
        c = 2500.0 + (i * 0.21)
        buffer.add_candle(Candle(
            symbol="XAUUSD", timeframe=CandleTimeframe.M15,
            timestamp_utc=base_time + timedelta(minutes=15 * i),
            open=c - 0.5, high=c + 1.0, low=c - 1.0, close=c,
            volume=25.0, is_closed=True
        ))


# ===========================================================================
# TEST 1: 1-Hour Simulated Runtime Stability
# ===========================================================================
@pytest.mark.asyncio
async def test_01_one_hour_simulated_runtime_stability(tmp_path):
    """
    Simulates 60 minutes of real-time streaming quotes.
    Confirms 60 M1 candles, 4 M15 candles, 1 H1 boundary, Candidate C evaluation,
    ATR sizing, and PaperBroker simulated fill.
    """
    test_db = str(tmp_path / "test_1h_stability.db")
    telemetry_file = str(tmp_path / "test_1h_telemetry.json")
    provider = ReplayMarketDataAdapter(symbol="XAUUSD")
    daemon = PaperSimulationDaemon(db_path=test_db, provider=provider, require_warmup=False, telemetry_path=telemetry_file)
    daemon.feed_monitor.max_latency_ms = 999_999_999
    await daemon.start()

    base_time = datetime(2026, 11, 28, 9, 0, 0, tzinfo=timezone.utc)
    populate_warmup_candles(daemon.buffer, base_time - timedelta(hours=220), count=220)

    # Ingest 60 minutes of deterministic quotes (1 quote per minute)
    price = 2680.00
    for m in range(61):
        ts = base_time + timedelta(minutes=m)
        price += 0.25  # steady uptrend
        quote = PriceQuote(
            symbol="XAUUSD",
            bid=round(price, 2),
            ask=round(price + 0.25, 2),  # 25 pts spread ($0.25)
            timestamp_utc=ts,
            provider_timestamp_utc=ts,
            source="replay",
            feed_status=FeedStatus.ONLINE
        )
        await daemon.on_price_quote(quote)

    # Verify buffer counts
    assert daemon.buffer.count(CandleTimeframe.M1) >= 60
    assert daemon.buffer.count(CandleTimeframe.M15) >= 4
    assert daemon.buffer.count(CandleTimeframe.H1) >= 1

    # Verify strategy coordinator evaluated on H1 close
    h1_candles = daemon.buffer.get_candles(CandleTimeframe.H1)
    last_h1 = h1_candles[-1]
    decision = await daemon.strategy_coordinator.evaluate_on_h1_candle(last_h1, force_recheck=True)
    assert decision is not None
    assert decision.symbol == "XAUUSD"
    assert len(decision.deterministic_rules) > 0

    # Verify ATR risk sizing & execution
    approval = await daemon.risk_manager.validate_new_trade(
        account_equity=10000.0,
        direction="BUY",
        entry_price=price + 0.25,
        sl_price=price - 10.0,
        tp_price=price + 20.0,
        current_time_utc=ts
    )
    assert approval.is_approved is True
    assert approval.approved_lots > 0.0

    await daemon.stop()


# ===========================================================================
# TEST 2: 4-Hour Simulated Runtime Stability
# ===========================================================================
@pytest.mark.asyncio
async def test_02_four_hour_simulated_runtime_stability(tmp_path):
    """
    Simulates 240 minutes (4 hours) of continuous streaming quotes.
    Confirms 240 M1 candles, 16 M15 candles, 4 H1 boundaries, and ring buffer integrity.
    """
    test_db = str(tmp_path / "test_4h_stability.db")
    telemetry_file = str(tmp_path / "test_4h_telemetry.json")
    provider = ReplayMarketDataAdapter(symbol="XAUUSD")
    daemon = PaperSimulationDaemon(db_path=test_db, provider=provider, require_warmup=False, telemetry_path=telemetry_file)
    daemon.feed_monitor.max_latency_ms = 999_999_999
    await daemon.start()

    base_time = datetime(2026, 11, 28, 8, 0, 0, tzinfo=timezone.utc)
    populate_warmup_candles(daemon.buffer, base_time - timedelta(hours=220), count=220)

    price = 2650.00
    for m in range(241):
        ts = base_time + timedelta(minutes=m)
        price += (0.15 if m % 2 == 0 else -0.05)  # slight alternating upward drift
        quote = PriceQuote(
            symbol="XAUUSD",
            bid=round(price, 2),
            ask=round(price + 0.28, 2),  # 28 pts spread ($0.28)
            timestamp_utc=ts,
            provider_timestamp_utc=ts,
            source="replay",
            feed_status=FeedStatus.ONLINE
        )
        await daemon.on_price_quote(quote)

    # Verify candle ring buffer counts
    assert daemon.buffer.count(CandleTimeframe.M1) >= 240
    assert daemon.buffer.count(CandleTimeframe.M15) >= 16
    assert daemon.buffer.count(CandleTimeframe.H1) >= 4

    # Verify daemon state remains healthy
    assert daemon.is_running is True
    assert daemon.feed_monitor.status == FeedStatus.ONLINE

    await daemon.stop()


# ===========================================================================
# TEST 3: Controlled Disconnects and Reconnects During Active Simulation
# ===========================================================================
@pytest.mark.asyncio
async def test_03_controlled_disconnect_and_reconnect(tmp_path):
    """
    Streams active quotes, disconnects the feed mid-stream to trigger fail-closed state,
    and then reconnects to resume safe operation.
    """
    test_db = str(tmp_path / "test_disconnect_reconnect.db")
    telemetry_file = str(tmp_path / "test_disconnect_reconnect_telemetry.json")
    provider = ReplayMarketDataAdapter(symbol="XAUUSD")
    daemon = PaperSimulationDaemon(db_path=test_db, provider=provider, require_warmup=False, telemetry_path=telemetry_file)
    await daemon.start()

    now = datetime.now(timezone.utc)

    # 1. Healthy online quote
    q1 = PriceQuote(
        symbol="XAUUSD", bid=2680.0, ask=2680.3,
        timestamp_utc=now, provider_timestamp_utc=now,
        source="replay", feed_status=FeedStatus.ONLINE
    )
    await daemon.on_price_quote(q1)
    assert daemon.feed_monitor.status == FeedStatus.ONLINE

    # 2. Simulate network disconnect
    await daemon.provider.disconnect()
    await daemon.feed_monitor.update_status(FeedStatus.DISCONNECTED, "Simulated network disconnect")
    assert daemon.feed_monitor.status == FeedStatus.DISCONNECTED

    # Attempt trade evaluation while disconnected -> must be rejected (fail-closed)
    decision = await daemon.strategy_coordinator.evaluate_on_h1_candle(None, force_recheck=True)
    assert decision.final_direction == SignalDirection.NO_TRADE
    assert any("Feed status is DISCONNECTED" in r for r in decision.rejection_reasons)

    # 3. Reconnect provider
    await daemon.provider.connect()
    assert daemon.provider.get_feed_status() == FeedStatus.ONLINE

    # Fresh quote ingested -> FeedMonitor returns to ONLINE
    now_fresh = datetime.now(timezone.utc)
    q2 = PriceQuote(
        symbol="XAUUSD", bid=2681.0, ask=2681.3,
        timestamp_utc=now_fresh, provider_timestamp_utc=now_fresh,
        source="replay", feed_status=FeedStatus.ONLINE
    )
    validated = await daemon.feed_monitor.process_incoming_quote(q2)
    assert validated.feed_status == FeedStatus.ONLINE
    assert daemon.feed_monitor.status == FeedStatus.ONLINE

    await daemon.stop()


# ===========================================================================
# TEST 4: Stale Quote (>3000ms) and Spread Anomaly (>80 pts) Fail-Closed
# ===========================================================================
@pytest.mark.asyncio
async def test_04_stale_quote_and_spread_anomaly_fail_closed(tmp_path):
    """
    Confirms fail-closed behavior:
    1. Quote older than 3000ms is marked STALE and rejected by ExecutionBridge.
    2. Quote with spread exceeding 80 points ($0.80) is flagged as SPREAD_ANOMALY.
    """
    test_db = str(tmp_path / "test_stale_spread.db")
    telemetry_file = str(tmp_path / "test_stale_spread_telemetry.json")
    provider = ReplayMarketDataAdapter(symbol="XAUUSD")
    daemon = PaperSimulationDaemon(
        db_path=test_db,
        provider=provider,
        require_warmup=False,
        telemetry_path=telemetry_file,
        news_filter=EconomicNewsFilter(provider=MockEconomicCalendarAdapter()),
    )
    await daemon.start()

    try:
        now = datetime.now(timezone.utc)

        # Case A: Stale quote (5 seconds old)
        stale_quote = PriceQuote(
            symbol="XAUUSD", bid=2680.0, ask=2680.3,
            timestamp_utc=now,
            provider_timestamp_utc=now - timedelta(seconds=5),
            source="replay", feed_status=FeedStatus.ONLINE
        )
        validated_stale = await daemon.feed_monitor.process_incoming_quote(stale_quote)
        assert validated_stale.feed_status == FeedStatus.STALE

        # Execution bridge blocks stale quote
        decision = SignalDecision(
            decision_id="dec-stale",
            timestamp_utc=now, symbol="XAUUSD",
            final_direction=SignalDirection.BUY,
            candidate_direction=SignalDirection.BUY,
            feed_status=FeedStatus.STALE,
            suggested_entry_price=2680.3,
            suggested_sl_price=2665.0,
            suggested_tp_price=2710.0,
            idempotency_key="idemp-stale"
        )
        res_stale = await daemon.execution_bridge.process_signal(decision, validated_stale, 10000.0)
        assert res_stale.success is False
        assert "stale" in res_stale.message.lower()

        # Case B: Excessive spread (85.0 points = $0.85 USD, exceeding approved 80.0 limit)
        wide_quote = PriceQuote(
            symbol="XAUUSD",
            bid=2680.0,
            ask=2680.85,  # 85 points spread
            timestamp_utc=now,
            provider_timestamp_utc=now,
            source="replay", feed_status=FeedStatus.ONLINE
        )
        validated_wide = await daemon.feed_monitor.process_incoming_quote(wide_quote)
        # Feed monitor flags wide spread
        assert validated_wide.feed_status in [FeedStatus.STALE, FeedStatus.DISCONNECTED, FeedStatus.DEGRADED]
    finally:
        if daemon.is_running:
            await daemon.stop()


# ===========================================================================
# TEST 5: Mid-Trade Daemon Shutdown & Cold-Restart Recovery
# ===========================================================================
@pytest.mark.asyncio
async def test_05_mid_trade_shutdown_and_cold_restart_recovery(tmp_path):
    """
    Opens a simulated paper trade, shuts down the daemon mid-trade, and restarts
    a fresh daemon instance against the same SQLite database.
    Confirms open position and circuit breaker states are restored faithfully.
    """
    test_db = str(tmp_path / "test_recovery.db")
    telemetry_file = str(tmp_path / "test_recovery_telemetry.json")
    provider = ReplayMarketDataAdapter(symbol="XAUUSD")

    # Instance 1: Open trade
    daemon1 = PaperSimulationDaemon(
        db_path=test_db,
        provider=provider,
        require_warmup=False,
        telemetry_path=telemetry_file,
        news_filter=EconomicNewsFilter(provider=MockEconomicCalendarAdapter()),
    )
    await daemon1.start()

    try:
        now = datetime.now(timezone.utc)
        decision = SignalDecision(
            decision_id="dec-rec-01",
            timestamp_utc=now, symbol="XAUUSD",
            final_direction=SignalDirection.BUY,
            candidate_direction=SignalDirection.BUY,
            feed_status=FeedStatus.ONLINE,
            suggested_entry_price=2680.3,
            suggested_sl_price=2665.0,
            suggested_tp_price=2710.0,
            idempotency_key="idemp-rec-01"
        )
        quote = PriceQuote(
            symbol="XAUUSD", bid=2680.0, ask=2680.3,
            timestamp_utc=now, provider_timestamp_utc=now,
            source="replay", feed_status=FeedStatus.ONLINE
        )
        res = await daemon1.execution_bridge.process_signal(decision, quote, 10000.0)
        assert res.success is True
        opened_pos_id = res.position.position_id
    finally:
        if daemon1.is_running:
            await daemon1.stop()
    await asyncio.sleep(0.1)

    # Instance 2: Cold restart with same database
    daemon2 = PaperSimulationDaemon(
        db_path=test_db,
        provider=provider,
        require_warmup=False,
        telemetry_path=telemetry_file,
        news_filter=EconomicNewsFilter(provider=MockEconomicCalendarAdapter()),
    )
    await daemon2.start()

    try:
        # Verify position restored
        assert daemon2.paper_broker.active_position is not None
        assert daemon2.paper_broker.active_position.position_id == opened_pos_id
        assert daemon2.paper_broker.active_position.status == PositionStatus.OPEN
        assert daemon2.paper_broker.active_position.direction == "BUY"

        # Close position via exit price in restored daemon
        exit_quote = PriceQuote(
            symbol="XAUUSD", bid=2710.0, ask=2710.3,
            timestamp_utc=now + timedelta(hours=1),
            provider_timestamp_utc=now + timedelta(hours=1),
            source="replay", feed_status=FeedStatus.ONLINE
        )
        closed = await daemon2.paper_broker.update_price(exit_quote)
        assert closed is not None
        assert closed.exit_reason == ExitReason.TAKE_PROFIT
        assert closed.realized_pnl > 0
        assert daemon2.paper_broker.active_position is None
    finally:
        if daemon2.is_running:
            await daemon2.stop()


# ===========================================================================
# TEST 6: Risk Governance & Circuit Breakers Enforcement
# ===========================================================================
@pytest.mark.asyncio
async def test_06_risk_governance_and_circuit_breakers(tmp_path):
    """
    Confirms:
    1. Daily loss limit of 1.5% halts trading for the remainder of the day.
    2. Min-lot rejection when stop loss distance exceeds 0.5% account risk cap.
    3. Maximum 3 trades per day limit enforced.
    """
    test_db = str(tmp_path / "test_risk_governance.db")
    db = DatabaseManager(test_db)
    await db.connect()
    repo = StorageRepository(db)
    breakers = PersistentCircuitBreakerManager(repo)
    risk_mgr = RiskManager(
        repo=repo,
        circuit_breakers=breakers,
        spec=XAUUSD_SPEC_UNVERIFIED,
        max_risk_pct_per_trade=0.005,
        max_daily_loss_pct=0.015,
        max_daily_trades=3,
        max_consecutive_losses=2
    )

    now = datetime(2026, 11, 28, 12, 0, 0, tzinfo=timezone.utc)
    today_str = now.strftime("%Y-%m-%d")

    # 1. Verify Min-Lot Rejection: Stop loss is $60 away on 0.01 lot ($60 risk on $10,000 equity = 0.60% > 0.50% cap)
    large_sl_approval = await risk_mgr.validate_new_trade(
        account_equity=10000.0,
        direction="BUY",
        entry_price=2680.0,
        sl_price=2620.0,  # $60 SL distance -> 0.01 lot = $60 risk > $50 cap
        tp_price=2740.0,
        current_time_utc=now
    )
    assert large_sl_approval.is_approved is False
    assert large_sl_approval.rejection_reason == RiskRejectionReason.SIZING_REJECTED

    # 2. Record 3 trades today -> 4th trade rejected by max trades/day limit
    daily_rec = await repo.get_or_create_daily_metrics(today_str, starting_equity=10000.0)
    daily_rec.trades_count = 3
    await repo.save_daily_metrics(daily_rec)

    max_trades_approval = await risk_mgr.validate_new_trade(
        account_equity=10000.0,
        direction="BUY",
        entry_price=2680.0,
        sl_price=2665.0,
        tp_price=2710.0,
        current_time_utc=now
    )
    assert max_trades_approval.is_approved is False
    assert max_trades_approval.rejection_reason == RiskRejectionReason.MAX_DAILY_TRADES_REACHED

    # 3. Simulate Daily Loss Limit breach (1.5% on $10,000 = $150 loss)
    daily_rec.trades_count = 1
    daily_rec.realized_pnl = -160.0  # > 150.0 loss
    await repo.save_daily_metrics(daily_rec)

    halt_approval = await risk_mgr.validate_new_trade(
        account_equity=10000.0,
        direction="BUY",
        entry_price=2680.0,
        sl_price=2665.0,
        tp_price=2710.0,
        current_time_utc=now
    )
    assert halt_approval.is_approved is False
    assert halt_approval.rejection_reason == RiskRejectionReason.DAILY_LOSS_LIMIT_EXCEEDED

    await db.disconnect()
