"""
Phase B3 Integration Tests: Trade Preview & Guarded PAPER SANDBOX Trading APIs.
Project: XAUUSD AI TRADER v2.1
Mode: STRICT PAPER / SIMULATION ONLY
"""
import pytest
from datetime import datetime, timezone
from fastapi.testclient import TestClient

from backend.api.app import app
from backend.api.dependencies import (
    SystemStateContainer,
    SandboxStateContainer,
    DEFAULT_DEV_API_KEY,
)
from backend.config.instrument_specs import XAUUSD_SPEC_UNVERIFIED
from backend.core.types import PriceQuote
from backend.storage.database import DatabaseManager
from backend.storage.repository import StorageRepository
from backend.risk.circuit_breaker import PersistentCircuitBreakerManager
from backend.risk.manager import RiskManager
from backend.broker.paper_broker import PaperBroker
from backend.broker.execution_bridge import ExecutionBridge
from backend.market_data.feed_monitor import FeedMonitor
from backend.market_data.buffer import CandleRingBuffer

AUTH_HEADERS = {"X-API-Key": DEFAULT_DEV_API_KEY}


@pytest.fixture
async def trading_test_env(tmp_path):
    primary_db = DatabaseManager(str(tmp_path / "primary_b3.db"))
    sandbox_db = DatabaseManager(str(tmp_path / "sandbox_b3.db"))
    await primary_db.connect()
    await sandbox_db.connect()

    spec = XAUUSD_SPEC_UNVERIFIED
    p_repo = StorageRepository(primary_db)
    p_cb = PersistentCircuitBreakerManager(p_repo)
    p_rm = RiskManager(p_repo, p_cb, spec)
    p_pb = PaperBroker(p_repo, p_rm, spec)

    s_repo = StorageRepository(sandbox_db)
    s_cb = PersistentCircuitBreakerManager(s_repo)
    s_rm = RiskManager(s_repo, s_cb, spec)
    s_pb = PaperBroker(s_repo, s_rm, spec)
    s_bridge = ExecutionBridge(s_rm, s_pb)
    sandbox = SandboxStateContainer(
        sandbox_db, s_repo, s_cb, s_rm, s_pb, s_bridge, spec=spec, db_path=str(tmp_path / "sandbox_b3.db")
    )

    fm = FeedMonitor()
    buf = CandleRingBuffer(capacity=100)
    app.state.system_container = SystemStateContainer(
        primary_db, p_repo, p_cb, p_rm, p_pb, spec,
        feed_monitor=fm,
        candle_buffer=buf,
        sandbox_container=sandbox,
        db_path=str(tmp_path / "primary_b3.db"),
        provider_name="sifting",
    )
    app.state.allowed_origins = ["http://127.0.0.1:8000", "http://localhost:8000"]

    yield fm, p_repo, s_repo, s_pb
    await sandbox_db.disconnect()
    await primary_db.disconnect()
    app.state.system_container = None


@pytest.mark.asyncio
async def test_trade_preview_blocks_disconnected_and_validates_online(trading_test_env):
    fm, _, _, _ = trading_test_env
    client = TestClient(app)

    # 1. Disconnected feed -> fail closed
    res_fail = client.post("/api/trade/preview", json={"direction": "BUY", "sl_price": 2670.0, "tp_price": 2700.0})
    assert res_fail.status_code == 200
    assert res_fail.json()["is_approved"] is False
    assert "DISCONNECTED" in res_fail.json()["message"]

    # 2. Online fresh feed -> server-side RiskManager sizing calculation
    now = datetime.now(timezone.utc)
    await fm.process_incoming_quote(
        PriceQuote(
            symbol="XAUUSD",
            bid=2680.00,
            ask=2680.40,
            timestamp_utc=now,
            provider_timestamp_utc=now,
            source="SIFTINGIO_INDICATIVE_SPOT",
        )
    )
    res_ok = client.post("/api/trade/preview", json={"direction": "BUY", "sl_price": 2670.0, "tp_price": 2700.0})
    assert res_ok.status_code == 200
    d = res_ok.json()
    assert d["is_approved"] is True
    assert d["entry_price"] == 2680.40  # BUY enters ASK
    assert d["position_size_lots"] > 0
    assert d["risk_percentage"] <= 0.5


@pytest.mark.asyncio
async def test_sandbox_paper_order_isolation_idempotency_and_close(trading_test_env):
    fm, p_repo, s_repo, s_pb = trading_test_env
    now = datetime.now(timezone.utc)
    await fm.process_incoming_quote(
        PriceQuote(
            symbol="XAUUSD",
            bid=2680.00,
            ask=2680.40,
            timestamp_utc=now,
            provider_timestamp_utc=now,
            source="SIFTINGIO_INDICATIVE_SPOT",
        )
    )

    client = TestClient(app)

    # 1. Unauthorized rejected
    res_unauth = client.post(
        "/api/trade/paper-order",
        json={"direction": "BUY", "sl_price": 2670.0, "tp_price": 2700.0, "idempotency_key": "sbx-key-001", "confirmed": True},
    )
    assert res_unauth.status_code == 401

    # 2. Non-sandbox mode strictly forbidden
    res_primary = client.post(
        "/api/trade/paper-order",
        json={"direction": "BUY", "sl_price": 2670.0, "tp_price": 2700.0, "idempotency_key": "sbx-key-001", "confirmed": True, "mode": "PRIMARY_PAPER"},
        headers=AUTH_HEADERS,
    )
    assert res_primary.status_code == 403

    # 3. Valid PAPER_SANDBOX order succeeds and isolates primary DB
    res_fill = client.post(
        "/api/trade/paper-order",
        json={"direction": "BUY", "sl_price": 2670.0, "tp_price": 2700.0, "idempotency_key": "sbx-key-001", "confirmed": True, "mode": "PAPER_SANDBOX"},
        headers=AUTH_HEADERS,
    )
    assert res_fill.status_code == 200
    assert res_fill.json()["mode"] == "PAPER_SANDBOX"
    assert res_fill.json()["position"]["direction"] == "BUY"

    # Primary DB remains 100% untouched
    assert len(await p_repo.get_all_positions()) == 0
    assert len(await s_repo.get_all_positions()) == 1

    # 4. Duplicate idempotency_key rejected with 409
    res_dup = client.post(
        "/api/trade/paper-order",
        json={"direction": "BUY", "sl_price": 2670.0, "tp_price": 2700.0, "idempotency_key": "sbx-key-001", "confirmed": True, "mode": "PAPER_SANDBOX"},
        headers=AUTH_HEADERS,
    )
    assert res_dup.status_code == 409

    # 5. Manual close in sandbox succeeds cleanly
    res_close = client.post(
        "/api/trade/close-position",
        json={"target_mode": "PAPER_SANDBOX", "confirmed": True, "reason": "Test sandbox close"},
        headers=AUTH_HEADERS,
    )
    assert res_close.status_code == 200
    assert res_close.json()["exit_reason"] == "MANUAL_CLOSE"
    assert s_pb.active_position is None
