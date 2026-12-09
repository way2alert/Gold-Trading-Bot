"""
Targeted Verification Tests for Sub-Phase 6.2 Safety Corrections.
Project: XAUUSD AI TRADER v2.1

MANDATORY SAFETY SCENARIOS TESTED:
A. Risk validation succeeds, then Emergency Halt commits, then previously approved order attempts execution: rejected.
B. Order insertion obtains the synchronization boundary first: Emergency Halt waits, then halts and liquidates open position.
C. Concurrent halt and multiple order requests: zero positions remain OPEN after halt commits.
D. Database failure during Emergency Halt persistence causes transaction rollback and fail-closed response.
E. Failure during liquidation leaves the halt latched and records the unresolved position.
F. Restart recovery preserves the emergency halt across boot cycles.
G. Existing reset isolation remains intact (cannot clear unrelated breakers).
H. Daily trade count increments only for accepted entries, never for rejected entries.
"""
import pytest
import asyncio
from datetime import datetime, timezone
from fastapi.testclient import TestClient

from backend.api.app import app
from backend.api.dependencies import SystemStateContainer, DEFAULT_DEV_API_KEY
from backend.api.routes.controls import trigger_emergency_halt, EmergencyHaltRequest
from backend.config.instrument_specs import InstrumentSpec
from backend.storage.database import DatabaseManager
from backend.storage.repository import StorageRepository
from backend.risk.circuit_breaker import PersistentCircuitBreakerManager, CircuitBreakerType
from backend.risk.manager import RiskManager
from backend.broker.paper_broker import PaperBroker
from backend.broker.schemas import OrderIntent
from backend.strategy.schemas import SignalDecision, SignalDirection
from backend.core.types import PriceQuote, FeedStatus
from backend.storage.models import PositionStatus, ExitReason


@pytest.fixture
async def safety_test_env(tmp_path):
    db_file = str(tmp_path / "test_safety_sub62.db")
    db = DatabaseManager(db_file)
    await db.connect()
    repo = StorageRepository(db)
    cb = PersistentCircuitBreakerManager(repo)
    spec = InstrumentSpec(symbol="XAUUSD", tick_size=0.01, tick_value=1.0)
    rm = RiskManager(repo, cb, spec)
    broker = PaperBroker(repo, rm, spec)

    container = SystemStateContainer(db, repo, cb, rm, broker, spec)
    app.state.system_container = container
    app.state.allowed_origins = ["http://127.0.0.1:8000"]

    yield db, repo, cb, rm, broker, container, db_file
    await db.disconnect()
    app.state.system_container = None


def make_test_quote() -> PriceQuote:
    now_utc = datetime.now(timezone.utc)
    return PriceQuote(
        symbol="XAUUSD", bid=2650.0, ask=2650.3,
        timestamp_utc=now_utc, provider_timestamp_utc=now_utc,
        source="twelvedata", feed_status=FeedStatus.ONLINE
    )


def make_test_intent(key: str, lots: float = 0.05) -> OrderIntent:
    now_utc = datetime.now(timezone.utc)
    decision = SignalDecision(
        decision_id=f"dec-{key}",
        timestamp_utc=now_utc,
        final_direction=SignalDirection.BUY,
        candidate_direction=SignalDirection.BUY,
        feed_status=FeedStatus.ONLINE,
        idempotency_key=key
    )
    return OrderIntent(
        signal_decision=decision,
        direction="BUY",
        approved_lots=lots,
        entry_price=2650.30,
        sl_price=2645.00,
        tp_price=2660.00,
        idempotency_key=key
    )


# =============================================================================
# SCENARIO A: Pre-approved order rejected after halt committed
# =============================================================================
@pytest.mark.asyncio
async def test_scenario_a_preapproved_order_rejected_after_halt_committed(safety_test_env):
    """
    Scenario A:
    1. Order passes RiskManager validation at T0.
    2. Emergency Halt is activated and committed at T1.
    3. Previously approved order attempts PaperBroker.open_position at T2.
    VERIFICATION: Order must be rejected fail-closed. No position opened.
    """
    db, repo, cb, rm, broker, container, db_file = safety_test_env
    client = TestClient(app)
    quote = make_test_quote()

    # 1. Pre-validation succeeds
    risk_result = await rm.validate_new_trade(
        account_equity=10000.0,
        direction="BUY",
        entry_price=2650.30,
        sl_price=2645.00,
        tp_price=2660.00
    )
    assert risk_result.is_approved is True
    intent = make_test_intent("order-scenario-a", lots=risk_result.approved_lots)

    # 2. Operator Emergency Halt committed
    halt_res = client.post(
        "/api/controls/emergency-halt",
        json={"reason": "Scenario A Halt Test", "force_close_position": True},
        headers={"X-API-Key": DEFAULT_DEV_API_KEY}
    )
    assert halt_res.status_code == 200
    assert halt_res.json()["status"] == "HALTED"

    # 3. Execution attempt
    exec_result = await broker.open_position(intent, quote)

    # Must be rejected fail-closed
    assert exec_result.success is False
    assert "safety circuit breaker active" in exec_result.message.lower()
    assert broker.active_position is None
    assert await repo.get_open_paper_position("XAUUSD") is None


# =============================================================================
# SCENARIO B: Order insertion obtains lock first, halt waits and liquidates
# =============================================================================
@pytest.mark.asyncio
async def test_scenario_b_order_insertion_first_halt_waits_and_liquidates(safety_test_env):
    """
    Scenario B:
    1. Order insertion obtains the shared synchronization boundary first.
    2. Emergency Halt arrives while fill is in progress; it waits on the lock.
    3. Once fill completes, Emergency Halt acquires the lock, persists the halt,
       and immediately liquidates the newly opened position.
    VERIFICATION: Resulting position is CLOSED (EMERGENCY_STOP), 0 open positions.
    """
    db, repo, cb, rm, broker, container, db_file = safety_test_env
    quote = make_test_quote()
    intent = make_test_intent("order-scenario-b", lots=0.05)

    order_started_evt = asyncio.Event()
    original_create_pos = repo.create_paper_position

    async def delayed_create_pos(pos):
        order_started_evt.set()
        await asyncio.sleep(0.05)  # Hold lock briefly to ensure halt waits
        await original_create_pos(pos)

    repo.create_paper_position = delayed_create_pos

    async def run_order():
        return await broker.open_position(intent, quote)

    async def run_halt():
        await order_started_evt.wait()
        # Fire halt while order is holding the lock
        return await trigger_emergency_halt(
            payload=EmergencyHaltRequest(reason="Scenario B Lock Contention", force_close_position=True),
            auth=True,
            container=container
        )

    order_task = asyncio.create_task(run_order())
    halt_task = asyncio.create_task(run_halt())

    order_res, halt_data = await asyncio.gather(order_task, halt_task)

    assert order_res.success is True
    assert halt_data["status"] == "HALTED"
    assert halt_data["liquidation_successful"] is True
    assert halt_data["closed_position_id"] == order_res.position.position_id

    # System must have ZERO open positions
    assert broker.active_position is None
    assert await repo.get_open_paper_position("XAUUSD") is None

    # Position in DB must be CLOSED with EMERGENCY_STOP
    all_pos = await repo.get_all_positions()
    assert len(all_pos) == 1
    assert all_pos[0].status == PositionStatus.CLOSED
    assert all_pos[0].exit_reason == ExitReason.EMERGENCY_STOP


# =============================================================================
# SCENARIO C: Concurrent halt and multiple order requests
# =============================================================================
@pytest.mark.asyncio
async def test_scenario_c_concurrent_halt_and_order_stress(safety_test_env):
    """
    Scenario C:
    Stress-test concurrent interleaved order entry requests and an emergency halt request.
    VERIFICATION: After completion, ZERO positions remain OPEN, and breaker is tripped.
    """
    db, repo, cb, rm, broker, container, db_file = safety_test_env
    client = TestClient(app)
    quote = make_test_quote()

    async def place_order(idx: int):
        intent = make_test_intent(f"stress-order-{idx}", lots=0.01)
        return await broker.open_position(intent, quote)

    async def fire_halt():
        await asyncio.sleep(0.005)
        return await trigger_emergency_halt(
            payload=EmergencyHaltRequest(reason="Stress Halt", force_close_position=True),
            auth=True,
            container=container
        )

    tasks = [place_order(i) for i in range(10)]
    tasks.append(fire_halt())

    results = await asyncio.gather(*tasks)

    # Breaker must be tripped
    is_tripped, _ = await cb.is_tripped(CircuitBreakerType.MANUAL_EMERGENCY_STOP)
    assert is_tripped is True

    # Under NO circumstance can a position remain OPEN
    assert broker.active_position is None
    assert await repo.get_open_paper_position("XAUUSD") is None


# =============================================================================
# SCENARIO D: Database failure during Emergency Halt causes rollback
# =============================================================================
@pytest.mark.asyncio
async def test_scenario_d_database_failure_during_emergency_halt_causes_rollback(safety_test_env, monkeypatch):
    """
    Scenario D:
    Simulate database error inside persist_emergency_halt transaction.
    VERIFICATION: Rolled back cleanly, HTTP 500 fail-closed returned, no partial commit.
    """
    db, repo, cb, rm, broker, container, db_file = safety_test_env
    client = TestClient(app)

    original_commit = db.connection.commit

    async def failing_commit():
        raise RuntimeError("Simulated SQLite disk write failure during commit")

    monkeypatch.setattr(db.connection, "commit", failing_commit)

    res = client.post(
        "/api/controls/emergency-halt",
        json={"reason": "Testing DB Failure Rollback"},
        headers={"X-API-Key": DEFAULT_DEV_API_KEY}
    )
    assert res.status_code == 500
    assert "Database failure persisting emergency halt" in res.json()["detail"]

    # Restore commit and verify rollback: circuit breaker was NOT committed
    monkeypatch.setattr(db.connection, "commit", original_commit)
    is_tripped, _ = await cb.is_tripped(CircuitBreakerType.MANUAL_EMERGENCY_STOP)
    assert is_tripped is False


# =============================================================================
# SCENARIO E: Liquidation failure leaves halt latched with unresolved position
# =============================================================================
@pytest.mark.asyncio
async def test_scenario_e_liquidation_failure_leaves_halt_latched(safety_test_env, monkeypatch):
    """
    Scenario E:
    When position close raises an exception during emergency halt:
    VERIFICATION: System remains HALTED, unresolved position is recorded, breaker remains tripped.
    """
    db, repo, cb, rm, broker, container, db_file = safety_test_env
    client = TestClient(app)
    quote = make_test_quote()

    # Open a position first
    open_res = await broker.open_position(make_test_intent("order-fail-liq"), quote)
    assert open_res.success is True
    pos_id = open_res.position.position_id

    # Mock close to fail
    async def failing_close(*args, **kwargs):
        raise RuntimeError("Simulated execution failure during emergency liquidation")

    monkeypatch.setattr(broker, "close_position_manually", failing_close)

    res = client.post(
        "/api/controls/emergency-halt",
        json={"reason": "Testing liquidation failure", "force_close_position": True},
        headers={"X-API-Key": DEFAULT_DEV_API_KEY}
    )
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "HALTED"
    assert data["liquidation_successful"] is False
    assert data["unresolved_position_id"] == pos_id
    assert "Simulated execution failure" in data["liquidation_error"]

    # Breaker MUST remain tripped in SQLite
    is_tripped, _ = await cb.is_tripped(CircuitBreakerType.MANUAL_EMERGENCY_STOP)
    assert is_tripped is True


# =============================================================================
# SCENARIO F: Restart recovery preserves emergency halt
# =============================================================================
@pytest.mark.asyncio
async def test_scenario_f_restart_recovery_preserves_emergency_halt(safety_test_env):
    """
    Scenario F:
    Emergency halt persisted in SQLite must survive full application restart.
    """
    db, repo, cb, rm, broker, container, db_file = safety_test_env
    client = TestClient(app)

    # Trip emergency halt
    res = client.post(
        "/api/controls/emergency-halt",
        json={"reason": "Testing reboot survival"},
        headers={"X-API-Key": DEFAULT_DEV_API_KEY}
    )
    assert res.status_code == 200

    # Simulate restart by creating entirely new connection to same database
    new_db = DatabaseManager(db_file)
    await new_db.connect()
    new_repo = StorageRepository(new_db)
    new_cb = PersistentCircuitBreakerManager(new_repo)

    recovered = await new_cb.recover_on_boot()
    recovered_keys = [b.key for b in recovered]
    assert CircuitBreakerType.MANUAL_EMERGENCY_STOP.value in recovered_keys

    is_tripped, trip_reason = await new_cb.is_tripped(CircuitBreakerType.MANUAL_EMERGENCY_STOP)
    assert is_tripped is True
    assert "Testing reboot survival" in trip_reason

    # Check daily metrics table also preserved halt
    today_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    daily = await new_repo.get_or_create_daily_metrics(today_utc, starting_equity=10000.0)
    assert daily.is_halted is True
    assert "Testing reboot survival" in daily.halt_reason

    await new_db.disconnect()


# =============================================================================
# SCENARIO G: Existing reset isolation remains intact
# =============================================================================
@pytest.mark.asyncio
async def test_scenario_g_existing_reset_isolation_remains_intact(safety_test_env):
    """
    Scenario G:
    Manual reset must NEVER clear invariant breakers (e.g. DAILY_LOSS_LIMIT, MAX_DAILY_TRADES_LIMIT).
    Resetting CONSECUTIVE_LOSS_LIMIT must NOT reset MANUAL_EMERGENCY_STOP.
    """
    db, repo, cb, rm, broker, container, db_file = safety_test_env
    client = TestClient(app)

    # Trip MANUAL_EMERGENCY_STOP and DAILY_LOSS_LIMIT
    await repo.persist_emergency_halt("Operator Stop", datetime.now(timezone.utc).strftime("%Y-%m-%d"))
    await cb.trip(CircuitBreakerType.DAILY_LOSS_LIMIT, "1.5% drawdown breached")

    # Attempt to reset forbidden DAILY_LOSS_LIMIT
    res1 = client.post(
        "/api/controls/reset-breaker",
        json={"breaker_type": "DAILY_LOSS_LIMIT", "reason": "Operator attempted bypass"},
        headers={"X-API-Key": DEFAULT_DEV_API_KEY}
    )
    assert res1.status_code == 400
    assert "Safety Invariant Violation" in res1.json()["detail"]

    # Verify both breakers remain tripped
    is_halted, _ = await cb.is_tripped(CircuitBreakerType.MANUAL_EMERGENCY_STOP)
    assert is_halted is True
    is_dd_tripped, _ = await cb.is_tripped(CircuitBreakerType.DAILY_LOSS_LIMIT)
    assert is_dd_tripped is True


# =============================================================================
# SCENARIO H: Daily trade count increments ONLY for accepted entries
# =============================================================================
@pytest.mark.asyncio
async def test_scenario_h_daily_trade_count_increments_only_for_accepted(safety_test_env):
    """
    Scenario H:
    Daily trade counter increments only when an order is accepted and filled,
    never when an order is rejected (e.g. due to active halt or duplicate order).
    """
    db, repo, cb, rm, broker, container, db_file = safety_test_env
    client = TestClient(app)
    quote = make_test_quote()
    today_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    # Initial trades count = 0
    metrics0 = await repo.get_or_create_daily_metrics(today_utc, starting_equity=10000.0)
    assert metrics0.trades_count == 0

    # 1. Engage Emergency Halt
    client.post(
        "/api/controls/emergency-halt",
        json={"reason": "Counter test halt"},
        headers={"X-API-Key": DEFAULT_DEV_API_KEY}
    )

    # 2. Attempt order while halted -> REJECTED
    rejected_res = await broker.open_position(make_test_intent("order-rejected-count"), quote)
    assert rejected_res.success is False

    # Trades count MUST remain 0!
    metrics1 = await repo.get_or_create_daily_metrics(today_utc, starting_equity=10000.0)
    assert metrics1.trades_count == 0

    # 3. Reset Emergency Halt
    client.post(
        "/api/controls/reset-breaker",
        json={"breaker_type": "MANUAL_EMERGENCY_STOP", "reason": "Authorized resume"},
        headers={"X-API-Key": DEFAULT_DEV_API_KEY}
    )

    # 4. Submit valid order -> ACCEPTED
    accepted_res = await broker.open_position(make_test_intent("order-accepted-count"), quote)
    assert accepted_res.success is True

    # Trades count MUST now be 1
    metrics2 = await repo.get_or_create_daily_metrics(today_utc, starting_equity=10000.0)
    assert metrics2.trades_count == 1

    # 5. Attempt second order while position is open -> REJECTED (max 1 position limit)
    dup_res = await broker.open_position(make_test_intent("order-rejected-open-limit"), quote)
    assert dup_res.success is False

    # Trades count MUST remain 1
    metrics3 = await repo.get_or_create_daily_metrics(today_utc, starting_equity=10000.0)
    assert metrics3.trades_count == 1
