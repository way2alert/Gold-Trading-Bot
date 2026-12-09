"""
Integration Tests for Sub-Phase 6.2: State Inspection, Authentication & Emergency Controls.
Project: XAUUSD AI TRADER v2.1

MANDATORY SAFETY REQUIREMENTS TESTED:
1. Unauthorized halt/reset rejection (401 Unauthorized, 403 Forbidden on invalid origin).
2. Valid authenticated emergency halt engagement.
3. Halt persistence across application restart.
4. Halt blocks new paper entries fail-closed.
5. Liquidation failure keeps the system halted and reports unresolved position.
6. Reset cannot clear unrelated daily loss, trade count, feed, or spec circuit breakers.
7. Concurrent emergency halt and order entry requests.
8. Database failure fail-closed handling.
9. Read-only endpoints: /api/state, /api/positions/active, /api/positions/history,
   /api/circuit-breakers, /api/audit-logs.
"""
import pytest
import asyncio
from datetime import datetime, timezone
from fastapi.testclient import TestClient

from backend.api.app import app
from backend.api.dependencies import (
    SystemStateContainer,
    DEFAULT_DEV_API_KEY
)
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
async def api_test_env(tmp_path):
    """Initializes an isolated SQLite database and test system container."""
    db_file = str(tmp_path / "test_api_sub62.db")
    db = DatabaseManager(db_file)
    await db.connect()
    repo = StorageRepository(db)
    cb = PersistentCircuitBreakerManager(repo)
    spec = InstrumentSpec(symbol="XAUUSD", tick_size=0.01, tick_value=1.0)
    rm = RiskManager(repo, cb, spec)
    broker = PaperBroker(repo, rm, spec)

    container = SystemStateContainer(db, repo, cb, rm, broker, spec)
    app.state.system_container = container
    app.state.allowed_origins = [
        "http://127.0.0.1:8000",
        "http://localhost:8000",
        "http://127.0.0.1:3000",
        "http://localhost:3000",
    ]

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


def make_test_intent(key: str) -> OrderIntent:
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
        approved_lots=0.10,
        entry_price=2650.30,
        sl_price=2645.00,
        tp_price=2660.00,
        idempotency_key=key
    )


# =============================================================================
# 1. AUTHENTICATION & SECURITY TESTS
# =============================================================================

def test_unauthorized_control_requests_rejected(api_test_env):
    """
    MANDATORY REQUIREMENT:
    Control endpoints MUST reject requests without valid credentials with 401 Unauthorized.
    Tokens must never be logged or leaked.
    """
    client = TestClient(app)

    # 1. Missing header
    res1 = client.post("/api/controls/emergency-halt", json={"reason": "Testing unauthorized"})
    assert res1.status_code == 401
    assert "Unauthorized" in res1.json()["detail"]

    # 2. Invalid token
    res2 = client.post(
        "/api/controls/emergency-halt",
        json={"reason": "Testing bad token"},
        headers={"X-API-Key": "invalid-wrong-token-1234"}
    )
    assert res2.status_code == 401

    # 3. Invalid Origin / CSRF attempt
    res3 = client.post(
        "/api/controls/emergency-halt",
        json={"reason": "Testing CSRF origin"},
        headers={
            "X-API-Key": DEFAULT_DEV_API_KEY,
            "Origin": "http://malicious-phishing-attacker.com"
        }
    )
    assert res3.status_code == 403
    assert "Forbidden" in res3.json()["detail"]


# =============================================================================
# 2. EMERGENCY HALT & LIQUIDATION TESTS
# =============================================================================

@pytest.mark.asyncio
async def test_valid_authenticated_emergency_halt_liquidates_position(api_test_env):
    """
    MANDATORY REQUIREMENT:
    1. Authenticated halt persists halt state before anything else.
    2. Liquidates active paper position via existing PaperBroker mechanism.
    3. Records action in SQLite audit logs.
    """
    db, repo, cb, rm, broker, container, db_file = api_test_env
    client = TestClient(app)

    # Open a paper position first
    quote = make_test_quote()
    intent = make_test_intent("order-halt-1")
    open_res = await broker.open_position(intent, quote)
    assert open_res.success is True
    assert broker.active_position is not None

    # Call emergency halt endpoint with valid token
    response = client.post(
        "/api/controls/emergency-halt",
        json={"reason": "Manual Operator Test Kill Switch", "force_close_position": True},
        headers={"X-API-Key": DEFAULT_DEV_API_KEY}
    )
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "HALTED"
    assert data["liquidation_successful"] is True
    assert data["closed_position_id"] == open_res.position.position_id
    assert data["unresolved_position_id"] is None

    # Verify PaperBroker in-memory position closed
    assert broker.active_position is None

    # Verify SQLite database position closed
    db_pos = await repo.get_open_paper_position(container.spec.symbol)
    assert db_pos is None

    # Verify circuit breaker is tripped in SQLite
    is_tripped, reason = await cb.is_tripped(CircuitBreakerType.MANUAL_EMERGENCY_STOP)
    assert is_tripped is True
    assert "Manual Operator Test Kill Switch" in reason

    # Verify SQLite audit log entry
    logs = await repo.get_audit_logs(limit=10, category="CONTROL")
    assert len(logs) >= 1
    assert logs[0]["action"] == "EMERGENCY_HALT"
    assert logs[0]["details"]["liquidation_successful"] is True


@pytest.mark.asyncio
async def test_halt_persistence_across_restart(api_test_env):
    """
    MANDATORY REQUIREMENT:
    Halt state must persist in SQLite and survive application restarts.
    """
    db, repo, cb, rm, broker, container, db_file = api_test_env
    client = TestClient(app)

    # Trigger emergency halt
    res = client.post(
        "/api/controls/emergency-halt",
        json={"reason": "Survival restart test"},
        headers={"X-API-Key": DEFAULT_DEV_API_KEY}
    )
    assert res.status_code == 200

    # Simulate full application restart by initializing a brand new DB connection & manager
    new_db = DatabaseManager(db_file)
    await new_db.connect()
    new_repo = StorageRepository(new_db)
    new_cb = PersistentCircuitBreakerManager(new_repo)

    # Recover on boot
    recovered = await new_cb.recover_on_boot()
    recovered_keys = [b.key for b in recovered]
    assert CircuitBreakerType.MANUAL_EMERGENCY_STOP.value in recovered_keys

    is_tripped, _ = await new_cb.is_tripped(CircuitBreakerType.MANUAL_EMERGENCY_STOP)
    assert is_tripped is True
    await new_db.disconnect()


@pytest.mark.asyncio
async def test_halt_blocks_subsequent_paper_entries(api_test_env):
    """
    MANDATORY REQUIREMENT:
    While emergency halt is active, all subsequent paper order attempts must be rejected.
    """
    db, repo, cb, rm, broker, container, db_file = api_test_env
    client = TestClient(app)

    # Trigger emergency halt
    client.post(
        "/api/controls/emergency-halt",
        json={"reason": "Testing entry block"},
        headers={"X-API-Key": DEFAULT_DEV_API_KEY}
    )

    # Attempt to open an order while halted
    quote = make_test_quote()
    intent = make_test_intent("order-blocked-by-halt")
    exec_result = await broker.open_position(intent, quote)
    assert exec_result.success is False
    assert "circuit breaker" in exec_result.message.lower() or "halted" in exec_result.message.lower()

    # Must be rejected because risk manager detects tripped breaker
    risk_approval = await rm.validate_new_trade(
        account_equity=10000.0,
        direction="BUY",
        entry_price=2650.30,
        sl_price=2645.00,
        tp_price=2660.00,
        current_time_utc=datetime.now(timezone.utc)
    )
    assert risk_approval.is_approved is False
    assert "circuit breaker is active" in risk_approval.message.lower()
    assert "MANUAL_EMERGENCY_STOP" in risk_approval.message


@pytest.mark.asyncio
async def test_liquidation_failure_keeps_system_halted(api_test_env, monkeypatch):
    """
    MANDATORY REQUIREMENT:
    If liquidation fails (e.g. database error during close), the system MUST REMAIN HALTED
    and explicitly report the unresolved position.
    """
    db, repo, cb, rm, broker, container, db_file = api_test_env
    client = TestClient(app)

    # Open paper position
    quote = make_test_quote()
    intent = make_test_intent("order-fail-liquidation")
    open_res = await broker.open_position(intent, quote)
    assert open_res.success is True
    pos_id = open_res.position.position_id

    # Monkeypatch paper broker close to simulate a database failure during close
    async def failing_close(*args, **kwargs):
        raise RuntimeError("Simulated database write lock during close!")

    monkeypatch.setattr(broker, "close_position_manually", failing_close)

    # Trigger emergency halt
    res = client.post(
        "/api/controls/emergency-halt",
        json={"reason": "Failure test", "force_close_position": True},
        headers={"X-API-Key": DEFAULT_DEV_API_KEY}
    )
    assert res.status_code == 200
    data = res.json()

    # System MUST remain halted!
    assert data["status"] == "HALTED"
    assert data["liquidation_successful"] is False
    assert data["unresolved_position_id"] == pos_id
    assert "Simulated database write lock" in data["liquidation_error"]

    # Verify breaker is STILL tripped in SQLite
    is_tripped, _ = await cb.is_tripped(CircuitBreakerType.MANUAL_EMERGENCY_STOP)
    assert is_tripped is True

    # Audit log recorded with CRITICAL severity
    logs = await repo.get_audit_logs(limit=5, category="CONTROL")
    assert logs[0]["severity"] == "CRITICAL"
    assert logs[0]["details"]["unresolved_position_id"] == pos_id


# =============================================================================
# 3. MANUAL RESET & SAFETY INVARIANT TESTS
# =============================================================================

@pytest.mark.asyncio
async def test_manual_reset_cannot_clear_unrelated_breakers(api_test_env):
    """
    MANDATORY REQUIREMENT:
    Manual reset must NEVER clear unrelated daily drawdown (1.5%), daily trades (3),
    feed disconnect, economic calendar, or unverified spec protections.
    """
    db, repo, cb, rm, broker, container, db_file = api_test_env
    client = TestClient(app)

    # Trip Daily Loss Limit
    await cb.trip(CircuitBreakerType.DAILY_LOSS_LIMIT, "1.5% limit breached")

    # Attempt to manually reset DAILY_LOSS_LIMIT
    res1 = client.post(
        "/api/controls/reset-breaker",
        json={"breaker_type": "DAILY_LOSS_LIMIT", "reason": "Operator attempted manual bypass"},
        headers={"X-API-Key": DEFAULT_DEV_API_KEY}
    )
    assert res1.status_code == 400
    assert "Safety Invariant Violation" in res1.json()["detail"]

    # Verify DAILY_LOSS_LIMIT remains TRIPPED
    is_tripped, _ = await cb.is_tripped(CircuitBreakerType.DAILY_LOSS_LIMIT)
    assert is_tripped is True

    # Test other forbidden breakers
    forbidden = ["MAX_DAILY_TRADES_LIMIT", "MARKET_FEED_COMPROMISED", "ECONOMIC_CALENDAR_COMPROMISED", "INVALID_INSTRUMENT_SPEC"]
    for fb in forbidden:
        res = client.post(
            "/api/controls/reset-breaker",
            json={"breaker_type": fb, "reason": "Attempting illegal reset"},
            headers={"X-API-Key": DEFAULT_DEV_API_KEY}
        )
        assert res.status_code == 400
        assert "Safety Invariant Violation" in res.json()["detail"]


@pytest.mark.asyncio
async def test_authorized_manual_reset_of_emergency_halt(api_test_env):
    """
    Verifies that MANUAL_EMERGENCY_STOP can be reset with valid reason and authentication.
    """
    db, repo, cb, rm, broker, container, db_file = api_test_env
    client = TestClient(app)

    # Trip emergency halt
    await cb.trip(CircuitBreakerType.MANUAL_EMERGENCY_STOP, "Operator test")
    is_tripped, _ = await cb.is_tripped(CircuitBreakerType.MANUAL_EMERGENCY_STOP)
    assert is_tripped is True

    # Reset authorized
    res = client.post(
        "/api/controls/reset-breaker",
        json={"breaker_type": "MANUAL_EMERGENCY_STOP", "reason": "Market conditions verified healthy by senior trader"},
        headers={"X-API-Key": DEFAULT_DEV_API_KEY}
    )
    assert res.status_code == 200
    assert res.json()["status"] == "RESET_SUCCESS"

    # Verify untripped
    is_tripped, _ = await cb.is_tripped(CircuitBreakerType.MANUAL_EMERGENCY_STOP)
    assert is_tripped is False


# =============================================================================
# 4. READ-ONLY ENDPOINTS & INSPECTION TESTS
# =============================================================================

@pytest.mark.asyncio
async def test_read_only_endpoints(api_test_env):
    """
    Verifies all 5 read-only REST endpoints:
    1. GET /api/state
    2. GET /api/positions/active
    3. GET /api/positions/history
    4. GET /api/circuit-breakers
    5. GET /api/audit-logs
    """
    db, repo, cb, rm, broker, container, db_file = api_test_env
    client = TestClient(app)

    # 1. State endpoint
    r_state = client.get("/api/state")
    assert r_state.status_code == 200
    s_data = r_state.json()
    assert s_data["mode"] == "PAPER_SIMULATION_ONLY"
    assert s_data["broker_specifications"] == "UNVERIFIED"
    assert "daily_metrics" in s_data

    # 2. Positions active
    r_pos_active = client.get("/api/positions/active")
    assert r_pos_active.status_code == 200
    assert r_pos_active.json()["has_active_position"] is False

    # Open position and verify it appears
    quote = make_test_quote()
    intent = make_test_intent("ro-pos-1")
    await broker.open_position(intent, quote)

    r_pos_active2 = client.get("/api/positions/active")
    assert r_pos_active2.status_code == 200
    assert r_pos_active2.json()["has_active_position"] is True
    assert r_pos_active2.json()["position"]["symbol"] == "XAUUSD"

    # Close position manually
    await broker.close_position_manually(exit_reason=ExitReason.MANUAL_CLOSE)

    # 3. Positions history
    r_hist = client.get("/api/positions/history?limit=10&offset=0")
    assert r_hist.status_code == 200
    h_data = r_hist.json()
    assert h_data["total_count"] >= 1
    assert h_data["positions"][0]["status"] == "CLOSED"

    # 4. Circuit breakers endpoint
    r_cb = client.get("/api/circuit-breakers")
    assert r_cb.status_code == 200
    cb_data = r_cb.json()
    assert cb_data["total_breakers"] == 7
    assert "DAILY_LOSS_LIMIT" in cb_data["circuit_breakers"]
    assert "MANUAL_EMERGENCY_STOP" in cb_data["circuit_breakers"]

    # 5. Audit logs endpoint
    await repo.log_audit_event("TEST", "INSPECTION", "INFO", {"detail": "unit test"})
    r_audit = client.get("/api/audit-logs?limit=5")
    assert r_audit.status_code == 200
    a_data = r_audit.json()
    assert a_data["count"] >= 1
    assert a_data["events"][0]["category"] == "TEST"


# =============================================================================
# 5. CONCURRENCY & DATABASE RESILIENCE
# =============================================================================

@pytest.mark.asyncio
async def test_concurrent_halt_and_entry_requests(api_test_env):
    """
    Verifies that simultaneous emergency halt and order entry requests
    cannot result in an open position remaining unhalted.
    """
    db, repo, cb, rm, broker, container, db_file = api_test_env
    client = TestClient(app)

    quote = make_test_quote()
    intent = make_test_intent("order-concurrent-race")

    async def run_order():
        return await broker.open_position(intent, quote)

    async def run_halt():
        return await trigger_emergency_halt(
            payload=EmergencyHaltRequest(reason="Concurrent race halt", force_close_position=True),
            auth=True,
            container=container
        )

    # Execute concurrently
    order_task = asyncio.create_task(run_order())
    halt_task = asyncio.create_task(run_halt())

    order_res, halt_res = await asyncio.gather(order_task, halt_task)
    assert halt_res["status"] == "HALTED"

    # Invariant: Halt is guaranteed tripped
    is_tripped, _ = await cb.is_tripped(CircuitBreakerType.MANUAL_EMERGENCY_STOP)
    assert is_tripped is True

    # If the order managed to open, the broker active position must be None or closed
    assert broker.active_position is None


@pytest.mark.asyncio
async def test_database_failure_fail_closed_handling(api_test_env, monkeypatch):
    """
    Verifies that SQLite failure during state or control operations
    returns 500 fail-closed without crashing the server.
    """
    db, repo, cb, rm, broker, container, db_file = api_test_env
    client = TestClient(app)

    async def broken_is_tripped(*args, **kwargs):
        raise RuntimeError("Simulated SQLite disk I/O failure!")

    monkeypatch.setattr(cb, "is_tripped", broken_is_tripped)

    # 1. State endpoint under DB failure -> 500 Internal Server Error
    res = client.get("/api/state")
    assert res.status_code == 500
    assert "Failed to retrieve trading state" in res.json()["detail"]
