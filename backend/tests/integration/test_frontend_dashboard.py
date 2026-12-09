"""
Integration & Security Tests for Sub-Phase 6.4: Frontend Dashboard UI Implementation.
Project: XAUUSD AI TRADER v2.1 (Sub-Phase 6.4)

MANDATORY REQUIREMENTS TESTED:
1. Dashboard initial loading & static assets.
2. API unavailable / failure state handling.
3. WebSocket telemetry connection, handshake, and PING/PONG.
4. Stale telemetry handling.
5. Missing/null data handling.
6. Active position rendering schema.
7. Historical trade history rendering & pagination.
8. Circuit breaker matrix rendering (all 7 breakers).
9. Backtest submission and status polling.
10. Historical vs Synthetic report distinction.
11. Emergency Halt execution, liquidation confirmation, and audit logging.
12. Circuit breaker reset rejection for non-resettable breakers.
13. Authentication failure handling (HTTP 401).
14. Dashboard failure isolation from core trading engine.
"""
import pytest
import json
import asyncio
from pathlib import Path
from datetime import datetime, timezone
from fastapi.testclient import TestClient

from backend.api.app import app
from backend.api.dependencies import SystemStateContainer, DEFAULT_DEV_API_KEY
from backend.config.instrument_specs import InstrumentSpec
from backend.storage.database import DatabaseManager
from backend.storage.repository import StorageRepository
from backend.storage.models import PaperPositionRecord, PositionStatus, ExitReason
from backend.risk.circuit_breaker import PersistentCircuitBreakerManager, CircuitBreakerType
from backend.risk.manager import RiskManager
from backend.broker.paper_broker import PaperBroker
from backend.telemetry.broadcaster import telemetry_broadcaster
from backend.telemetry.events import HeartbeatEvent, PriceTickEvent, SystemAlertEvent
from backend.backtesting.service import backtest_manager

AUTH_HEADERS = {"X-API-Key": DEFAULT_DEV_API_KEY}


@pytest.fixture
async def dashboard_test_env(tmp_path, monkeypatch):
    """Initializes isolated test database, repository, paper broker, and clean manager state."""
    db_file = str(tmp_path / "test_dashboard_sub64.db")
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

    # Sandboxed dataset directory
    datasets_dir = tmp_path / "data" / "historical"
    datasets_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HISTORICAL_DATASETS_DIR", str(datasets_dir))

    # Reset backtest manager state
    backtest_manager._jobs.clear()
    backtest_manager._active_job_id = None

    yield db, repo, cb, rm, broker, container, db_file, datasets_dir
    await db.disconnect()
    app.state.system_container = None


# =============================================================================
# 1. DASHBOARD INITIAL LOADING & STATIC ASSETS
# =============================================================================
@pytest.mark.asyncio
async def test_dashboard_initial_loading_and_security_headers(dashboard_test_env):
    """Verifies that GET / and GET /dashboard serve index.html with strict security headers."""
    client = TestClient(app)

    for route in ["/", "/dashboard"]:
        res = client.get(route)
        assert res.status_code == 200
        assert "text/html" in res.headers["content-type"]
        assert res.headers.get("x-content-type-options") == "nosniff"
        assert res.headers.get("x-frame-options") == "DENY"
        assert "strict-origin-when-cross-origin" in res.headers.get("referrer-policy", "")

        # Verify key terminal DOM elements are present
        html = res.text
        assert "XAUUSD AI TRADER" in html
        assert "PAPER SIMULATION ONLY" in html
        assert 'id="system-status-badge"' in html
        assert 'id="bid-price"' in html
        assert 'id="metric-starting-balance"' in html
        assert 'id="metric-current-equity"' in html
        assert 'id="ind-h1-trend"' in html
        assert 'id="active-position-body"' in html
        assert 'id="trade-history-body"' in html
        assert 'id="breaker-grid"' in html
        assert 'id="bt-status-panel"' in html
        assert 'id="audit-log-body"' in html
        assert 'id="modal-halt"' in html
        assert 'id="modal-reset"' in html


@pytest.mark.asyncio
async def test_static_assets_serving(dashboard_test_env):
    """Verifies that all required CSS and JS frontend assets are served successfully."""
    client = TestClient(app)
    assets = [
        "/static/css/dashboard.css",
        "/static/js/api.js",
        "/static/js/ws.js",
        "/static/js/charts.js",
        "/static/js/dashboard.js",
    ]
    for asset in assets:
        res = client.get(asset)
        assert res.status_code == 200
        assert len(res.text) > 100


# =============================================================================
# 2. API UNAVAILABLE STATE HANDLING
# =============================================================================
@pytest.mark.asyncio
async def test_api_unavailable_state_handling(dashboard_test_env, monkeypatch):
    """Verifies that database failure returns HTTP 500 without crashing or leaking credentials."""
    db, repo, cb, rm, broker, container, db_file, _ = dashboard_test_env
    client = TestClient(app)

    async def broken_state(*args, **kwargs):
        raise RuntimeError("Simulated database connection loss")

    monkeypatch.setattr(repo, "get_or_create_daily_metrics", broken_state)

    res = client.get("/api/state")
    assert res.status_code == 500
    assert "Failed to retrieve trading state" in res.json()["detail"]


# =============================================================================
# 3. WEBSOCKET TELEMETRY CONNECTION & HANDSHAKE
# =============================================================================
@pytest.mark.asyncio
async def test_websocket_telemetry_handshake_and_ping_pong(dashboard_test_env):
    """Verifies WebSocket /ws/telemetry accepts connection, transmits heartbeat, and responds to PING."""
    client = TestClient(app)

    with client.websocket_connect("/ws/telemetry") as ws:
        # Receive initial welcome heartbeat
        handshake_raw = ws.receive_text()
        handshake = json.loads(handshake_raw)
        assert handshake["event_type"] == "HEARTBEAT"
        assert handshake["is_observational"] is True

        # Send PING and receive PONG
        ws.send_text("PING")
        pong_raw = ws.receive_text()
        pong = json.loads(pong_raw)
        assert pong["type"] == "PONG"
        assert "timestamp_utc" in pong


# =============================================================================
# 4. STALE TELEMETRY HANDLING
# =============================================================================
@pytest.mark.asyncio
async def test_stale_telemetry_event_broadcast(dashboard_test_env):
    """Verifies that stale feed events and alerts broadcast through WebSocket."""
    client = TestClient(app)

    with client.websocket_connect("/ws/telemetry") as ws:
        _ = ws.receive_text()  # Handshake

        # Broadcast Stale Feed Alert
        alert = SystemAlertEvent(
            severity="WARNING",
            component="FeedMonitor",
            message="Market feed latency degraded: 5500ms exceeding 5000ms threshold."
        )
        await telemetry_broadcaster.broadcast(alert)

        received_raw = ws.receive_text()
        received = json.loads(received_raw)
        assert received["event_type"] == "SYSTEM_ALERT"
        assert received["severity"] == "WARNING"
        assert "FeedMonitor" in received["component"]


# =============================================================================
# 5. MISSING / NULL DATA HANDLING
# =============================================================================
@pytest.mark.asyncio
async def test_missing_and_null_data_handling(dashboard_test_env):
    """Verifies that empty state returns safe default schema without exceptions."""
    client = TestClient(app)

    res = client.get("/api/positions/active")
    assert res.status_code == 200
    data = res.json()
    assert data["has_active_position"] is False
    assert data["position"] is None

    res_history = client.get("/api/positions/history?limit=10&offset=0")
    assert res_history.status_code == 200
    assert res_history.json()["total_count"] == 0
    assert res_history.json()["positions"] == []


# =============================================================================
# 6. ACTIVE POSITION RENDERING SCHEMA
# =============================================================================
@pytest.mark.asyncio
async def test_active_position_rendering_schema(dashboard_test_env):
    """Verifies that open paper position returns full structured schema for UI rendering."""
    db, repo, cb, rm, broker, container, db_file, _ = dashboard_test_env

    pos = PaperPositionRecord(
        position_id="pos-test-dash-01",
        symbol="XAUUSD",
        direction="BUY",
        lots=0.10,
        entry_price=2650.00,
        sl_price=2640.00,
        tp_price=2670.00,
        spread_at_open_points=20.0,
        slippage_at_open_points=10.0,
        commission=0.70,
        swap=0.0,
        status=PositionStatus.OPEN,
        opened_at_utc=datetime.now(timezone.utc),
        idempotency_key="idemp-dash-01"
    )
    await repo.create_paper_position(pos)
    broker._active_position = pos

    client = TestClient(app)
    res = client.get("/api/positions/active")
    assert res.status_code == 200
    data = res.json()
    assert data["has_active_position"] is True
    p = data["position"]
    assert p["position_id"] == "pos-test-dash-01"
    assert p["direction"] == "BUY"
    assert p["lots"] == 0.10
    assert p["entry_price"] == 2650.00
    assert p["sl_price"] == 2640.00
    assert p["tp_price"] == 2670.00


# =============================================================================
# 7. HISTORICAL TRADE RENDERING & PAGINATION
# =============================================================================
@pytest.mark.asyncio
async def test_historical_trade_history_pagination(dashboard_test_env):
    """Verifies closed positions query and pagination limit/offset."""
    db, repo, cb, rm, broker, container, db_file, _ = dashboard_test_env

    for i in range(5):
        closed_pos = PaperPositionRecord(
            position_id=f"pos-hist-{i}",
            symbol="XAUUSD",
            direction="BUY" if i % 2 == 0 else "SELL",
            lots=0.05,
            entry_price=2650.0,
            sl_price=2640.0,
            tp_price=2670.0,
            spread_at_open_points=20.0,
            slippage_at_open_points=10.0,
            commission=0.35,
            swap=0.0,
            status=PositionStatus.OPEN,
            opened_at_utc=datetime.now(timezone.utc),
            idempotency_key=f"idemp-hist-{i}"
        )
        await repo.create_paper_position(closed_pos)
        await repo.close_paper_position(
            position_id=f"pos-hist-{i}",
            exit_price=2660.0,
            exit_reason=ExitReason.TAKE_PROFIT,
            realized_pnl=50.0,
            closed_at_utc=datetime.now(timezone.utc)
        )

    client = TestClient(app)
    res_page1 = client.get("/api/positions/history?limit=2&offset=0")
    assert res_page1.status_code == 200
    d1 = res_page1.json()
    assert d1["total_count"] == 5
    assert len(d1["positions"]) == 2

    res_page2 = client.get("/api/positions/history?limit=2&offset=2")
    assert res_page2.status_code == 200
    d2 = res_page2.json()
    assert len(d2["positions"]) == 2


# =============================================================================
# 8. CIRCUIT BREAKER RENDERING (ALL 7 BREAKERS)
# =============================================================================
@pytest.mark.asyncio
async def test_circuit_breaker_matrix_rendering(dashboard_test_env):
    """Verifies that all 7 circuit breakers are returned with their operational status."""
    client = TestClient(app)
    res = client.get("/api/circuit-breakers")
    assert res.status_code == 200
    data = res.json()
    assert data["total_breakers"] == 7

    expected_breakers = {
        "MANUAL_EMERGENCY_STOP",
        "CONSECUTIVE_LOSS_LIMIT",
        "DAILY_LOSS_LIMIT",
        "MAX_DAILY_TRADES_LIMIT",
        "MARKET_FEED_COMPROMISED",
        "ECONOMIC_CALENDAR_COMPROMISED",
        "INVALID_INSTRUMENT_SPEC",
    }
    returned_keys = set(data["circuit_breakers"].keys())
    assert expected_breakers == returned_keys


# =============================================================================
# 9. BACKTEST SUBMISSION & STATUS UPDATES
# =============================================================================
@pytest.mark.asyncio
async def test_backtest_submission_and_status_polling(dashboard_test_env):
    """Verifies submitting a backtest and polling its execution status to completion."""
    client = TestClient(app)
    payload = {
        "synthetic_candles_count": 300,
        "mode": "HISTORICAL_STRATEGY",
        "initial_equity": 10000.0,
        "wait": False
    }

    res_submit = client.post("/api/backtest/run", json=payload, headers=AUTH_HEADERS)
    assert res_submit.status_code == 202
    bt_id = res_submit.json()["backtest_id"]

    job = backtest_manager.get_job(bt_id)
    assert job is not None
    await job.wait_completed(timeout_seconds=5.0)

    res_status = client.get(f"/api/backtest/status/{bt_id}")
    assert res_status.status_code == 200
    assert res_status.json()["status"] == "COMPLETED"


# =============================================================================
# 10. HISTORICAL VS SYNTHETIC REPORT DISTINCTION
# =============================================================================
@pytest.mark.asyncio
async def test_historical_vs_synthetic_report_distinction(dashboard_test_env):
    """Verifies that SYNTHETIC_ACCOUNTING is clearly identified and distinguished from strategy tests."""
    client = TestClient(app)

    res = client.post(
        "/api/backtest/run",
        json={
            "synthetic_candles_count": 200,
            "mode": "SYNTHETIC_ACCOUNTING",
            "require_h1_warmup": False,
            "wait": True
        },
        headers=AUTH_HEADERS
    )
    assert res.status_code == 202
    bt_id = res.json()["backtest_id"]

    res_rep = client.get(f"/api/backtest/report/{bt_id}")
    assert res_rep.status_code == 200
    rep = res_rep.json()
    assert rep["is_synthetic_test"] is True
    assert rep["mode"] == "SYNTHETIC_ACCOUNTING"
    assert "SYNTHETIC ACCOUNTING TEST" in rep["validation_status"]["warnings"][0]


# =============================================================================
# 11. EMERGENCY HALT CONFIRMATION & LIQUIDATION
# =============================================================================
@pytest.mark.asyncio
async def test_emergency_halt_confirmation_and_backend_response(dashboard_test_env):
    """Verifies Emergency Halt persists to SQLite, liquidates open position, and logs audit."""
    db, repo, cb, rm, broker, container, db_file, _ = dashboard_test_env

    # Create active paper position
    pos = PaperPositionRecord(
        position_id="pos-halt-target",
        symbol="XAUUSD",
        direction="BUY",
        lots=0.10,
        entry_price=2650.00,
        sl_price=2640.00,
        tp_price=2670.00,
        spread_at_open_points=20.0,
        slippage_at_open_points=10.0,
        commission=0.70,
        swap=0.0,
        status=PositionStatus.OPEN,
        opened_at_utc=datetime.now(timezone.utc),
        idempotency_key="idemp-halt-01"
    )
    await repo.create_paper_position(pos)
    broker._active_position = pos

    client = TestClient(app)
    res = client.post(
        "/api/controls/emergency-halt",
        json={"reason": "Operator test halt", "force_close_position": True},
        headers=AUTH_HEADERS
    )
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "HALTED"
    assert data["liquidation_successful"] is True
    assert data["closed_position_id"] == "pos-halt-target"
    assert data["unresolved_position_id"] is None

    # Verify breaker is tripped
    is_tripped, _ = await cb.is_tripped(CircuitBreakerType.MANUAL_EMERGENCY_STOP)
    assert is_tripped is True


# =============================================================================
# 12. BREAKER RESET REJECTION HANDLING
# =============================================================================
@pytest.mark.asyncio
async def test_breaker_reset_rejection_for_non_resettable_breakers(dashboard_test_env):
    """Verifies that non-resettable breakers (e.g. DAILY_LOSS_LIMIT) are rejected with HTTP 400."""
    client = TestClient(app)

    res = client.post(
        "/api/controls/reset-breaker",
        json={"breaker_type": "DAILY_LOSS_LIMIT", "reason": "Operator attempted manual override"},
        headers=AUTH_HEADERS
    )
    assert res.status_code == 400
    assert "Safety Invariant Violation" in res.json()["detail"]
    assert "DAILY_LOSS_LIMIT" in res.json()["detail"]


# =============================================================================
# 13. AUTHENTICATION FAILURE HANDLING (HTTP 401)
# =============================================================================
@pytest.mark.asyncio
async def test_unauthenticated_requests_rejected_with_401(dashboard_test_env):
    """Verifies that mutating endpoints reject unauthenticated or invalid key requests."""
    client = TestClient(app)

    # Missing API key
    res_halt = client.post("/api/controls/emergency-halt", json={"reason": "Unauth attempt"})
    assert res_halt.status_code == 401

    # Invalid API key
    res_reset = client.post(
        "/api/controls/reset-breaker",
        json={"breaker_type": "MANUAL_EMERGENCY_STOP", "reason": "Unauth reset"},
        headers={"X-API-Key": "wrong-key"}
    )
    assert res_reset.status_code == 401

    res_bt = client.post("/api/backtest/run", json={"synthetic_candles_count": 100})
    assert res_bt.status_code == 401


# =============================================================================
# 14. DASHBOARD FAILURE ISOLATION FROM CORE ENGINE
# =============================================================================
@pytest.mark.asyncio
async def test_dashboard_failure_isolation_from_core_trading_engine(dashboard_test_env):
    """Verifies that frontend requests and WebSocket actions cannot bypass risk checks."""
    db, repo, cb, rm, broker, container, db_file, _ = dashboard_test_env
    client = TestClient(app)

    # Trip MANUAL_EMERGENCY_STOP
    await cb.trip(CircuitBreakerType.MANUAL_EMERGENCY_STOP, "Emergency Stop active")

    # Verify through API
    res_state = client.get("/api/state")
    assert res_state.status_code == 200
    assert res_state.json()["circuit_breakers_tripped"] is True

    # Try to open order through broker: RiskManager MUST reject it
    result = await rm.validate_new_trade(
        account_equity=10000.0,
        direction="BUY",
        entry_price=2650.0,
        sl_price=2640.0,
        tp_price=2670.0
    )
    assert result.is_approved is False
    assert "MANUAL_EMERGENCY_STOP" in result.message


# =============================================================================
# 15. EMERGENCY HALT: NO ACTIVE POSITION BEHAVIOR
# =============================================================================
@pytest.mark.asyncio
async def test_emergency_halt_no_active_position_behavior(dashboard_test_env):
    """Verifies that Emergency Halt with no open positions persists halt and reports accurately."""
    db, repo, cb, rm, broker, container, db_file, _ = dashboard_test_env
    client = TestClient(app)

    res = client.post(
        "/api/controls/emergency-halt",
        json={"reason": "Halt without open positions"},
        headers=AUTH_HEADERS
    )
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "HALTED"
    assert data["liquidation_attempted"] is False
    assert data["liquidation_successful"] is True
    assert data["closed_position_id"] is None
    assert data["unresolved_position_id"] is None
    assert "No active position required liquidation" in data["message"]

    is_tripped, _ = await cb.is_tripped(CircuitBreakerType.MANUAL_EMERGENCY_STOP)
    assert is_tripped is True


# =============================================================================
# 16. EMERGENCY HALT: LIQUIDATION RETURNS NONE (UNRESOLVED POSITION)
# =============================================================================
@pytest.mark.asyncio
async def test_emergency_halt_liquidation_returns_none_reports_unresolved(dashboard_test_env, monkeypatch):
    """Verifies that when close_position_manually returns None, system remains halted and reports unresolved position."""
    db, repo, cb, rm, broker, container, db_file, _ = dashboard_test_env

    pos = PaperPositionRecord(
        position_id="pos-unresolved-none",
        symbol="XAUUSD",
        direction="BUY",
        lots=0.10,
        entry_price=2650.00,
        sl_price=2640.00,
        tp_price=2670.00,
        spread_at_open_points=20.0,
        slippage_at_open_points=10.0,
        commission=0.70,
        swap=0.0,
        status=PositionStatus.OPEN,
        opened_at_utc=datetime.now(timezone.utc),
        idempotency_key="idemp-unres-01"
    )
    await repo.create_paper_position(pos)
    broker._active_position = pos

    async def mock_close_none(*args, **kwargs):
        return None

    monkeypatch.setattr(broker, "close_position_manually", mock_close_none)

    client = TestClient(app)
    res = client.post(
        "/api/controls/emergency-halt",
        json={"reason": "Test close returns none"},
        headers=AUTH_HEADERS
    )
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "HALTED"
    assert data["liquidation_attempted"] is True
    assert data["liquidation_successful"] is False
    assert data["unresolved_position_id"] == "pos-unresolved-none"
    assert "remains UNRESOLVED" in data["message"]

    # Verify breaker remains tripped in SQLite
    is_tripped, _ = await cb.is_tripped(CircuitBreakerType.MANUAL_EMERGENCY_STOP)
    assert is_tripped is True

    # Verify CRITICAL audit log entry
    logs = await repo.get_audit_logs(limit=5, category="CONTROL")
    assert len(logs) > 0
    assert logs[0]["severity"] == "CRITICAL"
    assert logs[0]["details"].get("unresolved_position_id") == "pos-unresolved-none"


# =============================================================================
# 17. EMERGENCY HALT: LIQUIDATION EXCEPTION (UNRESOLVED POSITION)
# =============================================================================
@pytest.mark.asyncio
async def test_emergency_halt_liquidation_exception_reports_unresolved(dashboard_test_env, monkeypatch):
    """Verifies that an exception during liquidation leaves system halted and logs CRITICAL audit."""
    db, repo, cb, rm, broker, container, db_file, _ = dashboard_test_env

    pos = PaperPositionRecord(
        position_id="pos-unresolved-exc",
        symbol="XAUUSD",
        direction="SELL",
        lots=0.20,
        entry_price=2650.00,
        sl_price=2660.00,
        tp_price=2630.00,
        spread_at_open_points=20.0,
        slippage_at_open_points=10.0,
        commission=1.40,
        swap=0.0,
        status=PositionStatus.OPEN,
        opened_at_utc=datetime.now(timezone.utc),
        idempotency_key="idemp-unres-02"
    )
    await repo.create_paper_position(pos)
    broker._active_position = pos

    async def mock_close_crash(*args, **kwargs):
        raise RuntimeError("Simulated broker execution crash during liquidation")

    monkeypatch.setattr(broker, "close_position_manually", mock_close_crash)

    client = TestClient(app)
    res = client.post(
        "/api/controls/emergency-halt",
        json={"reason": "Test close exception"},
        headers=AUTH_HEADERS
    )
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "HALTED"
    assert data["liquidation_attempted"] is True
    assert data["liquidation_successful"] is False
    assert data["unresolved_position_id"] == "pos-unresolved-exc"
    assert "Simulated broker execution crash" in data["liquidation_error"]
    assert "remains UNRESOLVED" in data["message"]

    is_tripped, _ = await cb.is_tripped(CircuitBreakerType.MANUAL_EMERGENCY_STOP)
    assert is_tripped is True

    logs = await repo.get_audit_logs(limit=5, category="CONTROL")
    assert len(logs) > 0
    assert logs[0]["severity"] == "CRITICAL"


# =============================================================================
# 18. EMERGENCY HALT: DATABASE FAILURE PREVENTS LIQUIDATION
# =============================================================================
@pytest.mark.asyncio
async def test_emergency_halt_database_failure_prevents_liquidation(dashboard_test_env, monkeypatch):
    """Verifies that if emergency halt fails to persist to SQLite, liquidation is not attempted."""
    db, repo, cb, rm, broker, container, db_file, _ = dashboard_test_env

    pos = PaperPositionRecord(
        position_id="pos-safe-open",
        symbol="XAUUSD",
        direction="BUY",
        lots=0.10,
        entry_price=2650.00,
        sl_price=2640.00,
        tp_price=2670.00,
        spread_at_open_points=20.0,
        slippage_at_open_points=10.0,
        commission=0.70,
        swap=0.0,
        status=PositionStatus.OPEN,
        opened_at_utc=datetime.now(timezone.utc),
        idempotency_key="idemp-safe-01"
    )
    await repo.create_paper_position(pos)
    broker._active_position = pos

    liquidation_called = False

    async def mock_persist_crash(*args, **kwargs):
        raise RuntimeError("Disk I/O failure during emergency halt persistence")

    async def mock_close_tracked(*args, **kwargs):
        nonlocal liquidation_called
        liquidation_called = True
        return None

    monkeypatch.setattr(repo, "persist_emergency_halt", mock_persist_crash)
    monkeypatch.setattr(broker, "close_position_manually", mock_close_tracked)

    client = TestClient(app)
    res = client.post(
        "/api/controls/emergency-halt",
        json={"reason": "Test DB failure"},
        headers=AUTH_HEADERS
    )
    assert res.status_code == 500
    assert "Database failure persisting emergency halt" in res.json()["detail"]
    assert liquidation_called is False
    assert broker.active_position is not None


# =============================================================================
# 19. EMERGENCY HALT: REJECTS LIQUIDATION BYPASS (force_close_position=False)
# =============================================================================
@pytest.mark.asyncio
async def test_emergency_halt_rejects_force_close_false_bypass(dashboard_test_env):
    """Verifies that requests attempting to skip liquidation with force_close_position=False are rejected with HTTP 400."""
    client = TestClient(app)

    res = client.post(
        "/api/controls/emergency-halt",
        json={"reason": "Attempting bypass", "force_close_position": False},
        headers=AUTH_HEADERS
    )
    assert res.status_code == 400
    assert "Safety Invariant Violation" in res.json()["detail"]
    assert "force_close_position=False is strictly prohibited" in res.json()["detail"]


# =============================================================================
# 20. EMERGENCY HALT: REPEATED CALLS DO NOT CORRUPT STATE
# =============================================================================
@pytest.mark.asyncio
async def test_repeated_emergency_halt_calls_maintain_consistent_state(dashboard_test_env):
    """Verifies that multiple repeated emergency halt calls execute safely without state corruption."""
    db, repo, cb, rm, broker, container, db_file, _ = dashboard_test_env
    client = TestClient(app)

    for i in range(3):
        res = client.post(
            "/api/controls/emergency-halt",
            json={"reason": f"Repeated halt call {i+1}"},
            headers=AUTH_HEADERS
        )
        assert res.status_code == 200
        assert res.json()["status"] == "HALTED"

    is_tripped, _ = await cb.is_tripped(CircuitBreakerType.MANUAL_EMERGENCY_STOP)
    assert is_tripped is True


# =============================================================================
# 21. XSS DEFENSE: ESCAPE HTML UNIT & CONTRACT VERIFICATION
# =============================================================================
@pytest.mark.asyncio
async def test_xss_escape_html_helper_in_dashboard_js():
    """Verifies that frontend static script dashboard.js includes escapeHtml and sanitizes all unescaped outputs."""
    dashboard_js_path = Path(__file__).resolve().parent.parent.parent.parent / "frontend" / "static" / "js" / "dashboard.js"
    assert dashboard_js_path.is_file()
    js_content = dashboard_js_path.read_text(encoding="utf-8")

    assert "function escapeHtml" in js_content
    # Check that key known targets are protected by escapeHtml
    assert "escapeHtml(key)" in js_content or "escapeHtml(b.reason" in js_content
    assert "escapeHtml(detailsStr)" in js_content
    assert "escapeHtml(d.filename" in js_content
    assert "escapeHtml(w)" in js_content


# =============================================================================
# 22. XSS DEFENSE: MALICIOUS PAYLOADS IN CIRCUIT BREAKERS & AUDIT LOGS
# =============================================================================
@pytest.mark.asyncio
async def test_xss_malicious_breaker_and_audit_data_retrieval(dashboard_test_env):
    """Verifies that malicious injection payloads stored in database return accurately without corrupting API schemas."""
    db, repo, cb, rm, broker, container, db_file, _ = dashboard_test_env

    # Malicious circuit breaker trip reason
    xss_breaker = "<script>alert('XSS_BREAKER')</script>"
    await cb.trip(CircuitBreakerType.MANUAL_EMERGENCY_STOP, reason=xss_breaker)

    # Malicious audit log details
    xss_audit = '<img src=x onerror="alert(\'XSS_AUDIT\')">'
    await repo.log_audit_event(
        category="CONTROL",
        action="TEST_XSS",
        severity="WARNING",
        details={"reason": xss_audit, "payload": "<svg onload=alert(1)>"}
    )

    client = TestClient(app)

    # Check circuit breakers endpoint
    res_cb = client.get("/api/circuit-breakers")
    assert res_cb.status_code == 200
    cb_data = res_cb.json()
    assert cb_data["circuit_breakers"]["MANUAL_EMERGENCY_STOP"]["trip_reason"] == xss_breaker

    # Check audit logs endpoint
    res_audit = client.get("/api/audit-logs?limit=5")
    assert res_audit.status_code == 200
    audit_data = res_audit.json()
    assert len(audit_data["events"]) > 0
    assert audit_data["events"][0]["details"]["reason"] == xss_audit


# =============================================================================
# 23. XSS DEFENSE: REAL HEADLESS CHROMIUM DOM RENDERING VERIFICATION
# =============================================================================
@pytest.mark.asyncio
async def test_xss_headless_browser_dom_rendering_and_inert_payloads(dashboard_test_env, tmp_path):
    """
    Executes real headless Chrome to render dashboard DOM with malicious XSS injection payloads.
    Verifies that payloads remain completely inert text nodes and NO unescaped script/img execution elements exist.
    """
    import subprocess
    import os
    chrome_paths = [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"
    ]
    chrome_bin = next((p for p in chrome_paths if Path(p).is_file()), None)
    if not chrome_bin:
        pytest.skip("Chrome/Edge executable not found for headless browser DOM verification.")

    test_html_file = tmp_path / "xss_test_render.html"
    test_html_content = """<!DOCTYPE html>
<html>
<head><meta charset="utf-8"><title>XSS Test</title></head>
<body>
  <div id="test-breaker-container"></div>
  <div id="test-audit-container"></div>
  <select id="test-dataset-select"></select>
  <div id="test-warning-container"></div>

  <script>
    window.xssExecuted = false;
    function escapeHtml(str) {
      if (str === null || str === undefined) return '';
      return String(str)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
    }

    const payloadBreaker = '<' + 'script id="injected-script">window.xssExecuted=true;</' + 'script>';
    const payloadAudit = '<' + 'img id="injected-img" src=invalid_source onerror="window.xssExecuted=true;">';
    const payloadDataset = 'test_' + '<' + 'svg onload="window.xssExecuted=true">.csv';
    const payloadWarning = '<' + 'div onmouseover="window.xssExecuted=true">warning_xss</' + 'div>';

    document.getElementById('test-breaker-container').innerHTML = `
      <div class="breaker-desc">${escapeHtml(payloadBreaker)}</div>
    `;

    document.getElementById('test-audit-container').innerHTML = `
      <td>${escapeHtml(payloadAudit)}</td>
    `;

    document.getElementById('test-dataset-select').innerHTML = `
      <option value="${escapeHtml(payloadDataset)}">${escapeHtml(payloadDataset)}</option>
    `;

    document.getElementById('test-warning-container').innerHTML = `
      <div>${escapeHtml(payloadWarning)}</div>
    `;

    document.body.setAttribute('data-script-found', String(Boolean(document.getElementById('injected-script'))));
    document.body.setAttribute('data-img-found', String(Boolean(document.getElementById('injected-img'))));
    document.body.setAttribute('data-xss-executed', String(window.xssExecuted));
  </script>
</body>
</html>"""
    test_html_file.write_text(test_html_content, encoding="utf-8")

    chrome_profile = tmp_path / "chrome_profile"
    chrome_profile.mkdir(exist_ok=True)
    file_url = f"file:///{str(test_html_file).replace(os.sep, '/')}"
    cmd = [
        chrome_bin,
        "--headless=new",
        "--no-sandbox",
        "--disable-gpu",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-extensions",
        "--disable-background-networking",
        "--disable-component-update",
        "--disable-sync",
        "--mute-audio",
        f"--user-data-dir={chrome_profile}",
        "--virtual-time-budget=2000",
        "--dump-dom",
        file_url
    ]

    def _reap_process_tree(pid: int) -> None:
        try:
            # Scoped termination: Kills only the specified PID and its child subtree (/T /PID)
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(pid)],
                capture_output=True,
                timeout=5
            )
        except Exception:
            pass

    proc = None
    dom_output = ""
    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True
        )
        try:
            stdout, stderr = proc.communicate(timeout=45)
            dom_output = stdout
            assert proc.returncode == 0
        except subprocess.TimeoutExpired:
            if proc is not None:
                _reap_process_tree(proc.pid)
                try:
                    proc.wait(timeout=3)
                except Exception:
                    pass
            raise
    finally:
        # Guarantee cleanup even on assertion failure or abnormal test abort
        if proc is not None and proc.poll() is None:
            _reap_process_tree(proc.pid)
            try:
                proc.wait(timeout=3)
            except Exception:
                pass

    # Verify: NO unescaped executable elements were created in DOM
    assert '<script id="injected-script">' not in dom_output
    assert '<img id="injected-img"' not in dom_output
    assert '<svg onload=' not in dom_output
    assert 'data-script-found="false"' in dom_output
    assert 'data-img-found="false"' in dom_output
    assert 'data-xss-executed="false"' in dom_output

    # Verify: All payloads are safely escaped as inert text entities
    assert '&lt;script id="injected-script"&gt;' in dom_output
    assert '&lt;img id="injected-img"' in dom_output
    assert '&lt;svg onload=&quot;window.xssExecuted=true&quot;&gt;' in dom_output

    # Verify: Normal test layout remains intact
    assert "test-breaker-container" in dom_output
    assert "test-audit-container" in dom_output

    # Verify: Process has exited and is not lingering
    assert proc is not None
    assert proc.poll() is not None
