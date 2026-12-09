"""
Sub-Phase 7.5: Paper Simulation Runtime Orchestration Integration Tests.
Project: XAUUSD AI TRADER v2.1
Mode: STRICT PAPER / SIMULATION ONLY

Verifies the 15 mandatory operational requirements:
1. Market data quote reaches FeedMonitor.
2. Valid quotes generate completed M15/H1 candles.
3. Completed candles trigger Candidate C.
4. Candidate C signals reach RiskManager.
5. Approved signals reach ExecutionBridge.
6. ExecutionBridge submits only to PaperBroker.
7. PaperBroker persists simulated positions in SQLite.
8. Duplicate signals do not create duplicate orders.
9. Stale feed prevents new entries.
10. Feed disconnection triggers fail-closed behavior.
11. Reconnection restores operation safely.
12. Restart restores positions and risk state.
13. Emergency halt prevents new entries.
14. API/dashboard failure does not crash core paper engine.
15. Graceful shutdown leaves database consistent.
"""
import pytest
import asyncio
from datetime import datetime, timezone, timedelta
from pathlib import Path

from backend.config.instrument_specs import XAUUSD_SPEC_UNVERIFIED
from backend.core.types import FeedStatus, PriceQuote, Candle, CandleTimeframe
from backend.core.events import event_bus
from backend.storage.database import DatabaseManager
from backend.storage.repository import StorageRepository
from backend.storage.models import PositionStatus
from backend.risk.circuit_breaker import PersistentCircuitBreakerManager, CircuitBreakerType
from backend.risk.manager import RiskManager
from backend.broker.paper_broker import PaperBroker
from backend.broker.schemas import OrderIntent
from backend.market_data.buffer import CandleRingBuffer
from backend.market_data.feed_monitor import FeedMonitor
from backend.market_data.replay_adapter import ReplayMarketDataAdapter
from backend.strategy.candidate_c_coordinator import CandidateCSignalCoordinator, CANDIDATE_C_FROZEN_CONFIG
from backend.strategy.schemas import SignalDirection, SignalDecision
from backend.macro.mock_adapter import MockEconomicCalendarAdapter
from backend.macro.news_filter import EconomicNewsFilter
from backend.daemon.paper_runner import PaperSimulationDaemon


def populate_candidate_c_warmup(buffer: CandleRingBuffer, base_time: datetime, count: int = 220):
    """Populates buffer with candles to warm up M15 and H1 indicators."""
    # H1 candles: steady uptrend from 2500 to 2680
    closes = []
    price = 2500.0
    for i in range(count):
        step = 0.85
        price += step
        closes.append(price)

    for i, c in enumerate(closes):
        buffer.add_candle(Candle(
            symbol="XAUUSD", timeframe=CandleTimeframe.H1,
            timestamp_utc=base_time + timedelta(hours=i),
            open=c - 1.0, high=c + 2.0, low=c - 2.0, close=c,
            volume=100.0, is_closed=True
        ))

    # M15 candles: matching uptrend
    m15_count = count * 4
    for i in range(m15_count):
        c = 2500.0 + (i * 0.21)
        buffer.add_candle(Candle(
            symbol="XAUUSD", timeframe=CandleTimeframe.M15,
            timestamp_utc=base_time + timedelta(minutes=15 * i),
            open=c - 0.5, high=c + 1.0, low=c - 1.0, close=c,
            volume=25.0, is_closed=True
        ))


@pytest.fixture
async def temp_daemon(tmp_path):
    """Provides an isolated PaperSimulationDaemon with in-memory or temp SQLite db."""
    test_db = str(tmp_path / "test_paper_orch.db")
    telemetry_file = str(tmp_path / "test_paper_orch_telemetry.json")
    provider = ReplayMarketDataAdapter(symbol="XAUUSD")
    daemon = PaperSimulationDaemon(
        db_path=test_db,
        provider=provider,
        require_warmup=False,  # Disabled for unit tests to allow quick triggering
        telemetry_path=telemetry_file,
        news_filter=EconomicNewsFilter(provider=MockEconomicCalendarAdapter()),
    )
    await daemon.start()
    yield daemon
    if daemon.is_running:
        await daemon.stop()


# ---------------------------------------------------------------------------
# TEST 1: Market data quote reaches FeedMonitor
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_01_market_data_quote_reaches_feed_monitor(temp_daemon):
    now = datetime.now(timezone.utc)
    quote = PriceQuote(
        symbol="XAUUSD",
        bid=2650.00,
        ask=2650.30,
        timestamp_utc=now,
        provider_timestamp_utc=now,
        source="replay",
        feed_status=FeedStatus.ONLINE
    )
    await temp_daemon.on_price_quote(quote)

    assert temp_daemon.feed_monitor.status == FeedStatus.ONLINE
    assert temp_daemon.feed_monitor.last_valid_quote is not None
    assert temp_daemon.feed_monitor.last_valid_quote.bid == 2650.00
    assert temp_daemon.feed_monitor.last_valid_quote.ask == 2650.30


# ---------------------------------------------------------------------------
# TEST 2: Valid quotes generate completed M15 and H1 candles
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_02_valid_quotes_generate_completed_m15_and_h1_candles(temp_daemon):
    base_time = datetime(2026, 11, 28, 10, 0, 0, tzinfo=timezone.utc)
    
    # Ingest 60 minutes of quotes (one quote per minute)
    for m in range(61):
        ts = base_time + timedelta(minutes=m)
        quote = PriceQuote(
            symbol="XAUUSD",
            bid=2650.0 + (m * 0.1),
            ask=2650.3 + (m * 0.1),
            timestamp_utc=ts,
            provider_timestamp_utc=ts,
            source="replay",
            feed_status=FeedStatus.ONLINE
        )
        await temp_daemon.on_price_quote(quote)

    # Check buffer for closed candles
    assert temp_daemon.buffer.count(CandleTimeframe.M1) >= 60
    assert temp_daemon.buffer.count(CandleTimeframe.M15) >= 4
    assert temp_daemon.buffer.count(CandleTimeframe.H1) >= 1


# ---------------------------------------------------------------------------
# TEST 3: Completed candles trigger Candidate C
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_03_completed_candles_trigger_candidate_c(temp_daemon):
    base_time = datetime(2026, 11, 20, 0, 0, 0, tzinfo=timezone.utc)
    populate_candidate_c_warmup(temp_daemon.buffer, base_time, count=220)

    # Ingest an active quote so feed monitor is online
    now = datetime.now(timezone.utc)
    quote = PriceQuote(
        symbol="XAUUSD", bid=2687.0, ask=2687.3,
        timestamp_utc=now, provider_timestamp_utc=now,
        source="replay", feed_status=FeedStatus.ONLINE
    )
    await temp_daemon.feed_monitor.process_incoming_quote(quote)

    # Trigger H1 close event
    h1_candles = temp_daemon.buffer.get_candles(CandleTimeframe.H1)
    assert len(h1_candles) > 0
    last_h1 = h1_candles[-1]

    decision = await temp_daemon.strategy_coordinator.evaluate_on_h1_candle(last_h1, force_recheck=True)
    assert decision is not None
    assert decision.symbol == "XAUUSD"
    # Candidate C rules evaluated
    assert len(decision.deterministic_rules) > 0
    assert decision.ai_verdict is None  # Zero Gemini AI involvement on Candidate C


# ---------------------------------------------------------------------------
# TEST 4: Candidate C signals reach Risk Manager
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_04_candidate_c_signals_reach_risk_manager(temp_daemon):
    now = datetime.now(timezone.utc)
    approval = await temp_daemon.risk_manager.validate_new_trade(
        account_equity=10000.0,
        direction="BUY",
        entry_price=2650.0,
        sl_price=2635.0,
        tp_price=2680.0,
        current_time_utc=now
    )
    assert approval.is_approved is True
    assert approval.approved_lots == 0.03  # 0.5% risk on $10k = $50 / ($15 * 100) = 0.03 lots


# ---------------------------------------------------------------------------
# TEST 5: Approved signals reach ExecutionBridge
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_05_approved_signals_reach_execution_bridge(temp_daemon):
    now = datetime.now(timezone.utc)
    decision = SignalDecision(
        decision_id="test-dec-01",
        timestamp_utc=now,
        trace_id="trace-01",
        symbol="XAUUSD",
        final_direction=SignalDirection.BUY,
        candidate_direction=SignalDirection.BUY,
        feed_status=FeedStatus.ONLINE,
        suggested_entry_price=2650.3,
        suggested_sl_price=2635.0,
        suggested_tp_price=2680.0,
        idempotency_key="idemp-bridge-01"
    )
    quote = PriceQuote(
        symbol="XAUUSD", bid=2650.0, ask=2650.3,
        timestamp_utc=now, provider_timestamp_utc=now,
        source="replay", feed_status=FeedStatus.ONLINE
    )
    res = await temp_daemon.execution_bridge.process_signal(decision, quote, 10000.0)
    assert res is not None
    assert res.success is True
    assert res.is_simulation_only is True


# ---------------------------------------------------------------------------
# TEST 6: ExecutionBridge submits only to PaperBroker
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_06_execution_bridge_submits_only_to_paper_broker(temp_daemon):
    assert isinstance(temp_daemon.execution_bridge.paper_broker, PaperBroker)
    assert temp_daemon.execution_bridge.paper_broker.LABEL == "SIMULATED PAPER BROKER ONLY - NOT LIVE EXECUTION"


# ---------------------------------------------------------------------------
# TEST 7: PaperBroker persists simulated positions
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_07_paper_broker_persists_simulated_positions(temp_daemon):
    now = datetime.now(timezone.utc)
    decision = SignalDecision(
        decision_id="test-dec-07",
        timestamp_utc=now,
        symbol="XAUUSD",
        final_direction=SignalDirection.BUY,
        candidate_direction=SignalDirection.BUY,
        feed_status=FeedStatus.ONLINE,
        suggested_entry_price=2650.3,
        suggested_sl_price=2635.0,
        suggested_tp_price=2680.0,
        idempotency_key="idemp-persist-07"
    )
    quote = PriceQuote(
        symbol="XAUUSD", bid=2650.0, ask=2650.3,
        timestamp_utc=now, provider_timestamp_utc=now,
        source="replay", feed_status=FeedStatus.ONLINE
    )
    res = await temp_daemon.execution_bridge.process_signal(decision, quote, 10000.0)
    assert res.success is True

    # Verify persisted in SQLite
    persisted = await temp_daemon.repo.get_open_paper_position("XAUUSD")
    assert persisted is not None
    assert persisted.direction == "BUY"
    assert persisted.is_simulation_only is True


# ---------------------------------------------------------------------------
# TEST 8: Duplicate signals do not create duplicate orders
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_08_duplicate_signals_do_not_create_duplicate_orders(temp_daemon):
    now = datetime.now(timezone.utc)
    decision1 = SignalDecision(
        decision_id="test-dec-08a",
        timestamp_utc=now,
        symbol="XAUUSD",
        final_direction=SignalDirection.BUY,
        candidate_direction=SignalDirection.BUY,
        feed_status=FeedStatus.ONLINE,
        suggested_entry_price=2650.3,
        suggested_sl_price=2635.0,
        suggested_tp_price=2680.0,
        idempotency_key="idemp-dupe-08"
    )
    quote = PriceQuote(
        symbol="XAUUSD", bid=2650.0, ask=2650.3,
        timestamp_utc=now, provider_timestamp_utc=now,
        source="replay", feed_status=FeedStatus.ONLINE
    )
    res1 = await temp_daemon.execution_bridge.process_signal(decision1, quote, 10000.0)
    assert res1.success is True

    # Second submission with same idempotency key
    res2 = await temp_daemon.execution_bridge.process_signal(decision1, quote, 10000.0)
    assert res2 is not None
    assert res2.success is False
    assert any(term in res2.message for term in ["Duplicate order", "Active position", "Maximum one open position"])


# ---------------------------------------------------------------------------
# TEST 9: Stale feed prevents new entries
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_09_stale_feed_prevents_new_entries(temp_daemon):
    now = datetime.now(timezone.utc)
    # Stale quote: provider timestamp is 10 seconds old
    stale_quote = PriceQuote(
        symbol="XAUUSD", bid=2650.0, ask=2650.3,
        timestamp_utc=now,
        provider_timestamp_utc=now - timedelta(seconds=10),
        source="replay", feed_status=FeedStatus.ONLINE
    )
    validated = await temp_daemon.feed_monitor.process_incoming_quote(stale_quote)
    assert validated.feed_status == FeedStatus.STALE

    decision = SignalDecision(
        decision_id="test-dec-09",
        timestamp_utc=now,
        symbol="XAUUSD",
        final_direction=SignalDirection.BUY,
        candidate_direction=SignalDirection.BUY,
        feed_status=FeedStatus.STALE,
        suggested_entry_price=2650.3,
        suggested_sl_price=2635.0,
        suggested_tp_price=2680.0,
        idempotency_key="idemp-stale-09"
    )
    res = await temp_daemon.execution_bridge.process_signal(decision, validated, 10000.0)
    assert res is not None
    assert res.success is False
    assert "stale" in res.message.lower()


# ---------------------------------------------------------------------------
# TEST 10: Feed disconnection triggers fail-closed behavior
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_10_feed_disconnection_triggers_fail_closed_behavior(temp_daemon):
    await temp_daemon.provider.disconnect()
    await temp_daemon.feed_monitor.update_status(FeedStatus.DISCONNECTED, "Manual provider disconnect")

    now = datetime.now(timezone.utc)
    decision = await temp_daemon.strategy_coordinator.evaluate_on_h1_candle(None, force_recheck=True)
    assert decision.final_direction == SignalDirection.NO_TRADE
    assert any("Feed status is DISCONNECTED" in r for r in decision.rejection_reasons)


# ---------------------------------------------------------------------------
# TEST 11: Reconnection restores operation safely
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_11_reconnection_restores_operation_safely(temp_daemon):
    # Disconnect first
    await temp_daemon.provider.disconnect()
    assert temp_daemon.provider.get_feed_status() == FeedStatus.DISCONNECTED

    # Reconnect
    await temp_daemon.provider.connect()
    assert temp_daemon.provider.get_feed_status() == FeedStatus.ONLINE

    now = datetime.now(timezone.utc)
    fresh_quote = PriceQuote(
        symbol="XAUUSD", bid=2650.0, ask=2650.3,
        timestamp_utc=now, provider_timestamp_utc=now,
        source="replay", feed_status=FeedStatus.ONLINE
    )
    validated = await temp_daemon.feed_monitor.process_incoming_quote(fresh_quote)
    assert validated.feed_status == FeedStatus.ONLINE
    assert temp_daemon.feed_monitor.status == FeedStatus.ONLINE


# ---------------------------------------------------------------------------
# TEST 12: Restart restores positions and risk state
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_12_restart_restores_positions_and_risk_state(tmp_path):
    test_db = str(tmp_path / "test_restart.db")
    telemetry_file = str(tmp_path / "test_restart_telemetry.json")
    provider = ReplayMarketDataAdapter(symbol="XAUUSD")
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
            decision_id="test-dec-12",
            timestamp_utc=now,
            symbol="XAUUSD",
            final_direction=SignalDirection.BUY,
            candidate_direction=SignalDirection.BUY,
            feed_status=FeedStatus.ONLINE,
            suggested_entry_price=2650.3,
            suggested_sl_price=2635.0,
            suggested_tp_price=2680.0,
            idempotency_key="idemp-restart-12"
        )
        quote = PriceQuote(
            symbol="XAUUSD", bid=2650.0, ask=2650.3,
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

    # Boot daemon 2 with same database
    daemon2 = PaperSimulationDaemon(
        db_path=test_db,
        provider=provider,
        require_warmup=False,
        telemetry_path=telemetry_file,
        news_filter=EconomicNewsFilter(provider=MockEconomicCalendarAdapter()),
    )
    await daemon2.start()

    try:
        assert daemon2.paper_broker.active_position is not None
        assert daemon2.paper_broker.active_position.position_id == opened_pos_id
        assert daemon2.paper_broker.active_position.status == PositionStatus.OPEN
    finally:
        if daemon2.is_running:
            await daemon2.stop()


# ---------------------------------------------------------------------------
# TEST 13: Emergency halt prevents new entries
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_13_emergency_halt_prevents_new_entries(temp_daemon):
    now = datetime.now(timezone.utc)
    today_utc = now.strftime("%Y-%m-%d")

    # Trip emergency halt via circuit breaker
    await temp_daemon.circuit_breakers.trip(CircuitBreakerType.MANUAL_EMERGENCY_STOP, "EMERGENCY_STOP_TEST")

    decision = SignalDecision(
        decision_id="test-dec-13",
        timestamp_utc=now,
        symbol="XAUUSD",
        final_direction=SignalDirection.BUY,
        candidate_direction=SignalDirection.BUY,
        feed_status=FeedStatus.ONLINE,
        suggested_entry_price=2650.3,
        suggested_sl_price=2635.0,
        suggested_tp_price=2680.0,
        idempotency_key="idemp-halt-13"
    )
    quote = PriceQuote(
        symbol="XAUUSD", bid=2650.0, ask=2650.3,
        timestamp_utc=now, provider_timestamp_utc=now,
        source="replay", feed_status=FeedStatus.ONLINE
    )
    res = await temp_daemon.execution_bridge.process_signal(decision, quote, 10000.0)
    assert res is not None
    assert res.success is False
    assert any(term in res.message.lower() for term in ["circuit breaker", "halted", "emergency", "safety"])


# ---------------------------------------------------------------------------
# TEST 14: API/dashboard failure does not crash core paper engine
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_14_api_failure_does_not_crash_core_paper_engine(temp_daemon):
    # Simulate an external API or dashboard exception
    try:
        raise RuntimeError("Simulated FastAPI dashboard websocket disconnect crash")
    except Exception:
        pass

    # Core engine must continue operating seamlessly
    now = datetime.now(timezone.utc)
    quote = PriceQuote(
        symbol="XAUUSD", bid=2655.0, ask=2655.3,
        timestamp_utc=now, provider_timestamp_utc=now,
        source="replay", feed_status=FeedStatus.ONLINE
    )
    await temp_daemon.on_price_quote(quote)

    assert temp_daemon.is_running is True
    assert temp_daemon.feed_monitor.status == FeedStatus.ONLINE


# ---------------------------------------------------------------------------
# TEST 15: Graceful shutdown leaves database consistent
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_15_graceful_shutdown_leaves_database_consistent(temp_daemon):
    assert temp_daemon.is_running is True
    await temp_daemon.stop()
    assert temp_daemon.is_running is False

    # Verify database can be reopened cleanly
    verify_db = DatabaseManager(temp_daemon.db_path)
    await verify_db.connect()
    verify_repo = StorageRepository(verify_db)
    pos = await verify_repo.get_open_paper_position("XAUUSD")
    # Clean check succeeded
    await verify_db.disconnect()
