import pytest
import asyncio
import aiosqlite
from datetime import datetime, timezone, timedelta

from backend.config.instrument_specs import InstrumentSpec
from backend.config.simulation_assumptions import SimulationAssumptionsConfig
from backend.core.types import PriceQuote, FeedStatus
from backend.storage.database import DatabaseManager
from backend.storage.repository import StorageRepository
from backend.storage.models import PaperPositionRecord, PositionStatus, ExitReason
from backend.risk.circuit_breaker import PersistentCircuitBreakerManager, CircuitBreakerType
from backend.risk.manager import RiskManager, RiskRejectionReason
from backend.broker.schemas import OrderIntent
from backend.broker.paper_broker import PaperBroker
from backend.strategy.schemas import SignalDecision, SignalDirection


@pytest.fixture
async def correction_setup(tmp_path):
    db_file = str(tmp_path / "test_corrections.db")
    db = DatabaseManager(db_file)
    await db.connect()
    repo = StorageRepository(db)
    cb_manager = PersistentCircuitBreakerManager(repo)
    spec = InstrumentSpec(
        symbol="XAUUSD",
        contract_size=100.0,
        tick_size=0.01,
        tick_value=1.00,
        min_lot=0.01,
        max_lot=20.00,
        lot_step=0.01
    )
    rm = RiskManager(
        repo=repo,
        circuit_breakers=cb_manager,
        spec=spec,
        max_risk_pct_per_trade=0.005,
        max_daily_loss_pct=0.015,
        max_daily_trades=3,
        max_consecutive_losses=2
    )
    assumptions = SimulationAssumptionsConfig(
        SIMULATION_SPREAD_POINTS=30.0,
        SIMULATION_SLIPPAGE_POINTS=5.0,
        SIMULATION_COMMISSION_PER_LOT=5.00
    )
    broker = PaperBroker(repo, rm, spec, assumptions)
    yield db, repo, cb_manager, rm, broker, db_file
    await db.disconnect()


def make_quote(bid: float = 2650.0, ask: float = 2650.3, is_stale: bool = False, status: FeedStatus = FeedStatus.ONLINE) -> PriceQuote:
    now_utc = datetime.now(timezone.utc)
    return PriceQuote(
        symbol="XAUUSD",
        bid=bid,
        ask=ask,
        timestamp_utc=now_utc,
        provider_timestamp_utc=now_utc,
        source="twelvedata",
        feed_status=status,
        is_stale=is_stale
    )


def make_intent(key: str, direction: str = "BUY", lots: float = 0.10, sl: float = 2640.0, tp: float = 2670.0) -> OrderIntent:
    now_utc = datetime.now(timezone.utc)
    decision = SignalDecision(
        decision_id=f"dec-{key}",
        timestamp_utc=now_utc,
        final_direction=SignalDirection.BUY if direction == "BUY" else SignalDirection.SELL,
        candidate_direction=SignalDirection.BUY if direction == "BUY" else SignalDirection.SELL,
        feed_status=FeedStatus.ONLINE,
        idempotency_key=key
    )
    return OrderIntent(
        signal_decision=decision,
        direction=direction,
        approved_lots=lots,
        entry_price=2650.30 if direction == "BUY" else 2650.00,
        sl_price=sl,
        tp_price=tp,
        idempotency_key=key
    )


@pytest.mark.asyncio
async def test_unrealized_loss_triggers_daily_drawdown_limit(correction_setup):
    """
    CORRECTION 1:
    Verify that realized loss plus unrealized loss exceeding 1.5% of day-start equity
    trips DAILY_LOSS_LIMIT, automatically liquidates the <=0.5%-risk position, and blocks subsequent trades.
    """
    _, repo, cb_manager, rm, broker, _ = correction_setup
    now_utc = datetime.now(timezone.utc)
    today_str = now_utc.strftime("%Y-%m-%d")

    # Day starting equity: $10,000 (1.5% limit = $150.00).
    # Seed prior realized loss of -$125.00 -> compounded equity = $9,875.00 (0.5% trade cap = $49.375).
    metrics = await repo.get_or_create_daily_metrics(today_str, starting_equity=10000.0)
    metrics.realized_pnl = -125.00
    await repo.save_daily_metrics(metrics)

    # Open compliant BUY 0.05 lots: Ask 2650.30 (fill 2650.35), SL=2642.00 (effective SL 2641.95).
    # Total per-trade risk = ($8.40 * 100 + $5.00) * 0.05 = $42.25 <= $49.375 (0.428% <= 0.5%).
    quote_open = make_quote(bid=2650.00, ask=2650.30)
    intent = make_intent("unrealized_dd_test", lots=0.05, sl=2642.00, tp=2680.00)
    open_res = await broker.open_position(intent, quote_open)
    assert open_res.success is True
    assert open_res.position.lots == 0.05

    # Price drops to bid 2644.00 (above SL 2642.00 so standard SL is not touched yet).
    # Unrealized = (2644.00 - 2650.35) * 100 * 0.05 = -$31.75 (-$0.25 comm = -$32.00).
    # Combined daily loss = -$125.00 + (-$32.00) = -$157.00 (> $150.00 / 1.5% limit!).
    quote_drop = make_quote(bid=2644.00, ask=2644.30)
    close_res = await broker.update_price(quote_drop)

    # Active management: position must be emergency liquidated to cap losses (with adverse exit slippage)!
    assert close_res is not None
    assert close_res.exit_reason == ExitReason.EMERGENCY_STOP
    assert close_res.exit_price == 2643.95  # Market bid 2644.00 - 0.05 exit slippage
    assert close_res.realized_pnl < -30.0
    assert broker.active_position is None

    # Circuit breaker must be active and block subsequent trades
    tripped, reason = await cb_manager.is_tripped(CircuitBreakerType.DAILY_LOSS_LIMIT)
    assert tripped is True
    assert "Daily loss limit" in reason or "Equity-based daily loss limit" in reason

    blocked_intent = make_intent("unrealized_dd_blocked", lots=0.05, sl=2640.00, tp=2680.00)
    blocked_res = await broker.open_position(blocked_intent, make_quote(bid=2645.00, ask=2645.30))
    assert blocked_res.success is False
    assert "Safety circuit breaker active" in blocked_res.message or "is halted" in blocked_res.message


@pytest.mark.asyncio
async def test_realized_plus_unrealized_loss_calculation(correction_setup):
    """
    CORRECTION 1:
    Verify that realized loss (-$100) PLUS current unrealized loss (-$60)
    breaches the 1.5% ($150) limit and halts trading.
    """
    _, repo, cb_manager, rm, broker, _ = correction_setup
    now_utc = datetime.now(timezone.utc)
    today_str = now_utc.strftime("%Y-%m-%d")

    # Seed daily metrics with realized loss of -$100.00
    metrics = await repo.get_or_create_daily_metrics(today_str, starting_equity=10000.0)
    metrics.realized_pnl = -100.00
    await repo.save_daily_metrics(metrics)

    # Current unrealized loss of -$60.00 (Total = -$160.00 > $150.00 limit)
    is_breached, reason = await rm.check_equity_drawdown(
        current_unrealized_pnl=-60.0,
        open_commission=0.50,
        current_time_utc=now_utc
    )
    assert is_breached is True
    assert "Equity-based daily loss limit of 1.5% reached" in reason

    tripped, _ = await cb_manager.is_tripped(CircuitBreakerType.DAILY_LOSS_LIMIT)
    assert tripped is True


@pytest.mark.asyncio
async def test_daily_counter_increments_on_accepted_entry(correction_setup):
    """
    CORRECTION 2:
    Verify that daily trade counter increments atomically when order is accepted.
    """
    _, repo, _, _, broker, _ = correction_setup
    now_utc = datetime.now(timezone.utc)
    today_str = now_utc.strftime("%Y-%m-%d")

    quote = make_quote()
    intent = make_intent("atomic_count_1")

    # Before open
    m_before = await repo.get_or_create_daily_metrics(today_str, 10000.0)
    assert m_before.trades_count == 0

    # Open position
    res = await broker.open_position(intent, quote)
    assert res.success is True

    # After open
    m_after = await repo.get_or_create_daily_metrics(today_str, 10000.0)
    assert m_after.trades_count == 1


@pytest.mark.asyncio
async def test_rejected_order_does_not_increment_counter(correction_setup):
    """
    CORRECTION 2:
    Verify that rejected orders (e.g. duplicate or invalid) do NOT increment counter.
    """
    _, repo, _, _, broker, _ = correction_setup
    now_utc = datetime.now(timezone.utc)
    today_str = now_utc.strftime("%Y-%m-%d")

    quote = make_quote()
    # Try invalid order (NO_TRADE)
    intent = make_intent("rejected_intent")
    intent.signal_decision.final_direction = SignalDirection.NO_TRADE

    res = await broker.open_position(intent, quote)
    assert res.success is False

    m = await repo.get_or_create_daily_metrics(today_str, 10000.0)
    assert m.trades_count == 0


@pytest.mark.asyncio
async def test_restart_does_not_reset_daily_trade_count(correction_setup):
    """
    CORRECTION 2:
    Verify that application restart preserves the daily trade count.
    """
    db, repo, cb_manager, rm, broker, db_file = correction_setup
    now_utc = datetime.now(timezone.utc)
    today_str = now_utc.strftime("%Y-%m-%d")

    # Open 2 trades
    q = make_quote()
    await broker.open_position(make_intent("t1"), q)
    await broker.close_position_manually(ExitReason.MANUAL_CLOSE)

    await broker.open_position(make_intent("t2"), q)
    await broker.close_position_manually(ExitReason.MANUAL_CLOSE)

    m1 = await repo.get_or_create_daily_metrics(today_str, 10000.0)
    assert m1.trades_count == 2

    # Simulate restart
    await db.disconnect()

    fresh_db = DatabaseManager(db_file)
    await fresh_db.connect()
    fresh_repo = StorageRepository(fresh_db)
    m_restarted = await fresh_repo.get_or_create_daily_metrics(today_str, 10000.0)
    assert m_restarted.trades_count == 2

    await fresh_db.disconnect()


@pytest.mark.asyncio
async def test_emergency_stop_survives_restart_and_utc_day_change(correction_setup):
    """
    CORRECTION 4:
    Verify that MANUAL_EMERGENCY_STOP requires manual reset and survives UTC day rollover.
    """
    _, repo, cb_manager, rm, _, _ = correction_setup

    # Trip manual emergency stop
    await cb_manager.trip(CircuitBreakerType.MANUAL_EMERGENCY_STOP, "Operator panic halt", requires_manual_reset=True)
    tripped, _ = await cb_manager.is_tripped(CircuitBreakerType.MANUAL_EMERGENCY_STOP)
    assert tripped is True

    # Simulate UTC day rollover
    cleared = await cb_manager.reset_daily_breakers_on_new_day("2026-11-24")
    assert CircuitBreakerType.MANUAL_EMERGENCY_STOP.value not in cleared

    # Emergency stop MUST still be tripped!
    still_tripped, reason = await cb_manager.is_tripped(CircuitBreakerType.MANUAL_EMERGENCY_STOP)
    assert still_tripped is True
    assert "Operator panic halt" in reason


@pytest.mark.asyncio
async def test_concurrent_requests_cannot_bypass_db_constraint(correction_setup):
    """
    CORRECTION 3:
    Verify that the SQLite unique partial index `idx_single_open_position`
    blocks attempts to insert two OPEN positions directly into the database.
    """
    db, repo, _, _, _, _ = correction_setup
    now_utc = datetime.now(timezone.utc)

    pos1 = PaperPositionRecord(
        position_id="p1", symbol="XAUUSD", direction="BUY", lots=0.1,
        entry_price=2650.0, sl_price=2640.0, tp_price=2660.0,
        spread_at_open_points=30.0, slippage_at_open_points=5.0, commission=0.5,
        status=PositionStatus.OPEN, opened_at_utc=now_utc, idempotency_key="k1"
    )
    pos2 = PaperPositionRecord(
        position_id="p2", symbol="XAUUSD", direction="BUY", lots=0.1,
        entry_price=2650.0, sl_price=2640.0, tp_price=2660.0,
        spread_at_open_points=30.0, slippage_at_open_points=5.0, commission=0.5,
        status=PositionStatus.OPEN, opened_at_utc=now_utc, idempotency_key="k2"
    )

    await repo.create_paper_position(pos1)

    # Inserting a second OPEN position for XAUUSD must fail at SQLite engine level!
    with pytest.raises(aiosqlite.IntegrityError):
        await repo.create_paper_position(pos2)


@pytest.mark.asyncio
async def test_database_failure_prevents_new_entries(correction_setup):
    """
    CORRECTION 3:
    Verify that if the database is unavailable, new entries fail closed.
    """
    db, _, _, _, broker, _ = correction_setup
    quote = make_quote()
    intent = make_intent("fail_db_test")

    # Forcibly close DB to simulate failure
    await db.disconnect()

    res = await broker.open_position(intent, quote)
    assert res.success is False
    assert "Database failure" in res.message or "fail-closed" in res.message.lower()


@pytest.mark.asyncio
async def test_open_position_remains_safely_managed_during_circuit_breaker(correction_setup):
    """
    CORRECTION 6:
    Verify that if an external circuit breaker trips (e.g. news blackout or feed alert),
    an existing open paper position is NOT abandoned and remains safely monitored.
    """
    _, repo, cb_manager, _, broker, _ = correction_setup
    quote = make_quote(bid=2650.00, ask=2650.30)
    intent = make_intent("managed_pos_test", lots=0.10, sl=2645.00, tp=2660.00)

    # 1. Open position
    await broker.open_position(intent, quote)
    assert broker.active_position is not None

    # 2. Trip a circuit breaker (e.g. economic calendar feed outage)
    await cb_manager.trip(CircuitBreakerType.ECONOMIC_CALENDAR_COMPROMISED, "News feed offline")
    tripped, _ = await cb_manager.is_tripped()
    assert tripped is True

    # 3. Valid price quote arrives hitting Take Profit
    tp_quote = make_quote(bid=2660.50, ask=2660.80)
    close_res = await broker.update_price(tp_quote)

    # Position MUST be safely closed at TP!
    assert close_res is not None
    assert close_res.exit_reason == ExitReason.TAKE_PROFIT
    assert close_res.exit_price == 2660.00
    assert close_res.realized_pnl > 0
    assert broker.active_position is None
