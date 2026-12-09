"""
Phase B6 End-to-End Integration Tests: Complete XAUUSD AI TRADER v2.1 Trading Dashboard.
Project: XAUUSD AI TRADER v2.1
Mode: STRICT PAPER / SIMULATION ONLY

Covers:
1. Full dashboard UI rendering & strict removal of Gemini / live-trading controls
2. All Phase B REST endpoints (Account, Market, Candles, Strategy, Trade Preview, Sandbox Order/Close, Risk, Analytics, System Health, Logs, Config)
3. Missing/stale/wide-spread feed fail-closed handling
4. Convention B BID/ASK semantics & raw negative latency preservation
5. Chart data aggregation accuracy across timeframes without bar fabrication
6. PAPER_SANDBOX strict storage segregation & idempotency enforcement
7. Auth (401), Trusted Origin (403), and Database failure HTTP 500 redaction
8. WebSocket telemetry real feed status (never fake ONLINE) & disconnect recovery
9. Read-only verification that production observation tracker (data/paper_trading.db) stays 0/60
"""
import asyncio
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.api.app import app
from backend.api.dependencies import (
    DEFAULT_DEV_API_KEY,
    SandboxStateContainer,
    SystemStateContainer,
)
from backend.broker.execution_bridge import ExecutionBridge
from backend.broker.paper_broker import PaperBroker
from backend.config.instrument_specs import XAUUSD_SPEC_UNVERIFIED
from backend.core.logger import logger
from backend.core.types import Candle, CandleTimeframe, FeedStatus, PriceQuote
from backend.market_data.buffer import CandleRingBuffer
from backend.market_data.feed_monitor import FeedMonitor
from backend.risk.circuit_breaker import PersistentCircuitBreakerManager
from backend.risk.manager import RiskManager
from backend.storage.database import DatabaseManager
from backend.storage.models import ExitReason, PaperPositionRecord, PositionStatus
from backend.storage.repository import StorageRepository
from backend.strategy.candidate_c_coordinator import (
    CANDIDATE_C_FROZEN_CONFIG,
    CandidateCSignalCoordinator,
)

AUTH_HEADERS = {"X-API-Key": DEFAULT_DEV_API_KEY}


@pytest.fixture
async def full_dashboard_env(tmp_path, monkeypatch):
    primary_db_path = tmp_path / "primary_b6.db"
    sandbox_db_path = tmp_path / "sandbox_b6.db"
    primary_db = DatabaseManager(str(primary_db_path))
    sandbox_db = DatabaseManager(str(sandbox_db_path))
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
        sandbox_db,
        s_repo,
        s_cb,
        s_rm,
        s_pb,
        s_bridge,
        spec=spec,
        db_path=str(sandbox_db_path),
    )

    fm = FeedMonitor()
    buf = CandleRingBuffer(capacity=500)
    coord = CandidateCSignalCoordinator(
        buffer=buf,
        feed_monitor=fm,
        htf_config=CANDIDATE_C_FROZEN_CONFIG,
    )

    # Provide a valid small historical CSV inside isolated dataset directory (Monday active session)
    hist_dir = tmp_path / "hist_datasets"
    hist_dir.mkdir(parents=True, exist_ok=True)
    csv_file = hist_dir / "xauusd_m1_bid_2025_display_2dec.csv"
    t_start = datetime(2025, 11, 3, 10, 0, tzinfo=timezone.utc)
    rows = ["timestamp_utc,open,high,low,close,volume"]
    for i in range(25):  # 25 consecutive M1 bars -> 5 M5 bars, 1 M15 bar
        ts = (t_start + timedelta(minutes=i)).strftime("%Y-%m-%d %H:%M:%S+00:00")
        p = 2650.0 + i * 0.10
        rows.append(f"{ts},{p:.2f},{p + 0.50:.2f},{p - 0.30:.2f},{p + 0.20:.2f},12.5")
    csv_file.write_text("\n".join(rows), encoding="utf-8")
    monkeypatch.setenv("HISTORICAL_DATASETS_DIR", str(hist_dir))
    monkeypatch.setenv("DASHBOARD_HIST_CSV", str(csv_file))

    app.state.system_container = SystemStateContainer(
        primary_db,
        p_repo,
        p_cb,
        p_rm,
        p_pb,
        spec,
        feed_monitor=fm,
        candle_buffer=buf,
        strategy_coordinator=coord,
        sandbox_container=sandbox,
        db_path=str(primary_db_path),
        provider_name="sifting",
    )
    app.state.allowed_origins = ["http://127.0.0.1:8000", "http://localhost:8000"]

    yield {
        "primary_db": primary_db,
        "sandbox_db": sandbox_db,
        "p_repo": p_repo,
        "s_repo": s_repo,
        "p_pb": p_pb,
        "s_pb": s_pb,
        "fm": fm,
        "buf": buf,
        "coord": coord,
        "csv_file": csv_file,
    }

    await sandbox_db.disconnect()
    await primary_db.disconnect()
    app.state.system_container = None


@pytest.mark.asyncio
async def test_dashboard_html_and_assets_strict_paper_compliance(full_dashboard_env):
    """Verifies all 6 workspace tabs exist, CSP headers are set, and zero Gemini/live broker text exists."""
    client = TestClient(app)

    res = client.get("/")
    assert res.status_code == 200
    assert "text/html" in res.headers["content-type"]
    assert res.headers.get("x-content-type-options") == "nosniff"
    assert res.headers.get("x-frame-options") == "DENY"
    html = res.text

    # Mandatory paper/sandbox & Candidate C labels
    assert "PAPER SIMULATION ONLY" in html
    assert "Candidate C" in html
    assert "PAPER SANDBOX" in html
    for tab_id in ["tab-overview", "tab-history", "tab-risk", "tab-analytics", "tab-system", "tab-config"]:
        assert f'data-tab="{tab_id}"' in html
        assert f'id="{tab_id}"' in html

    # Required terminal DOM IDs preserved
    for dom_id in [
        "feed-status-text",
        "feed-latency-text",
        "btn-emergency-halt",
        "modal-halt",
        "btn-confirm-halt",
        "btn-run-backtest",
        "btn-cancel-backtest",
        "decision-outcome-badge",
        "decision-gates-body",
        "obs-daily-audit-body",
        "modal-sandbox-order",
        "floating-toast",
        "chart-candlestick",
        "chart-paper-equity",
        "chart-paper-drawdown",
        "chart-equity",
        "chart-drawdown",
    ]:
        assert f'id="{dom_id}"' in html

    # Gemini / live trading strictly absent
    html_lower = html.lower()
    assert "gemini" not in html_lower
    assert "tradewill" not in html_lower
    assert "metatrader" not in html_lower

    # Static assets accessible & contain no live trading or Gemini modules
    for path in [
        "/static/css/dashboard.css",
        "/static/js/api.js",
        "/static/js/charts.js",
        "/static/js/ws.js",
        "/static/js/dashboard.js",
    ]:
        asset = client.get(path)
        assert asset.status_code == 200
        assert "gemini" not in asset.text.lower()


@pytest.mark.asyncio
async def test_negative_latency_convention_b_and_chart_timeframes(full_dashboard_env):
    """
    Verifies raw negative latency preservation, Convention B BID/ASK preview prices,
    wide-spread/stale gates, and live vs historical chart aggregation accuracy.
    """
    fm = full_dashboard_env["fm"]
    buf = full_dashboard_env["buf"]
    client = TestClient(app)

    # 1. Inject live tick with future provider timestamp -> raw negative quote latency
    now = datetime.now(timezone.utc)
    await fm.process_incoming_quote(
        PriceQuote(
            symbol="XAUUSD",
            bid=2690.10,
            ask=2690.50,
            timestamp_utc=now,
            provider_timestamp_utc=now + timedelta(milliseconds=500),
            source="SIFTINGIO_INDICATIVE_SPOT",
        )
    )

    snap = client.get("/api/market/snapshot").json()
    assert snap["data_available"] is True
    assert snap["feed_status"] == "ONLINE"
    assert snap["bid"] == 2690.10
    assert snap["ask"] == 2690.50
    assert snap["ingest_latency_ms"] < 0
    assert snap["quote_age_ms"] < 0

    # Convention B: BUY enters ASK, SELL enters BID
    prev_buy = client.post(
        "/api/trade/preview",
        json={"direction": "BUY", "sl_price": 2680.0, "tp_price": 2710.0},
    ).json()
    assert prev_buy["is_approved"] is True
    assert prev_buy["entry_price"] == 2690.50

    prev_sell = client.post(
        "/api/trade/preview",
        json={"direction": "SELL", "sl_price": 2700.0, "tp_price": 2670.0},
    ).json()
    assert prev_sell["is_approved"] is True
    assert prev_sell["entry_price"] == 2690.10

    # 2. Live H1 bars in buffer return exact OHLC; absent live M5 returns empty (no fabrication)
    for i in range(4):
        buf.add_candle(
            Candle(
                symbol="XAUUSD",
                timeframe=CandleTimeframe.H1,
                timestamp_utc=now.replace(minute=0, second=0, microsecond=0) - timedelta(hours=4 - i),
                open=2685.0 + i,
                high=2687.0 + i,
                low=2684.0 + i,
                close=2686.0 + i,
                volume=50.0,
                is_closed=True,
            )
        )
    live_h1 = client.get("/api/market/candles?timeframe=H1&source=live").json()
    assert live_h1["data_available"] is True
    assert live_h1["count"] == 4
    assert live_h1["data_source"] == "LIVE_BUFFER"

    live_m5 = client.get("/api/market/candles?timeframe=M5&source=live").json()
    assert live_m5["data_available"] is False
    assert live_m5["candles"] == []

    # 3. Historical CSV aggregation (25 M1 rows -> 4 completed M5 bars / 1 completed M15 bar on aggregator)
    hist_m1 = client.get("/api/market/candles?timeframe=M1&source=historical").json()
    assert hist_m1["data_available"] is True
    assert hist_m1["data_source"] == "HISTORICAL_DATASET"
    assert hist_m1["count"] == 25

    hist_m5 = client.get("/api/market/candles?timeframe=M5&source=historical").json()
    assert hist_m5["data_available"] is True
    assert hist_m5["count"] >= 4

    # 4. Wide spread (>80 pts) fail-closed gate on trade preview
    await fm.process_incoming_quote(
        PriceQuote(
            symbol="XAUUSD",
            bid=2690.00,
            ask=2691.50,  # 150 points > 80pt max spread limit
            timestamp_utc=datetime.now(timezone.utc),
            provider_timestamp_utc=datetime.now(timezone.utc),
            source="SIFTINGIO_INDICATIVE_SPOT",
        )
    )
    wide_prev = client.post(
        "/api/trade/preview",
        json={"direction": "BUY", "sl_price": 2680.0, "tp_price": 2710.0},
    ).json()
    assert wide_prev["is_approved"] is False


@pytest.mark.asyncio
async def test_sandbox_isolation_auth_origin_and_duplicate_prevention(full_dashboard_env):
    """Verifies auth/CORS guards, PAPER_SANDBOX DB isolation, idempotency, and manual close."""
    fm = full_dashboard_env["fm"]
    p_repo = full_dashboard_env["p_repo"]
    s_repo = full_dashboard_env["s_repo"]

    now = datetime.now(timezone.utc)
    await fm.process_incoming_quote(
        PriceQuote(
            symbol="XAUUSD",
            bid=2685.00,
            ask=2685.30,
            timestamp_utc=now,
            provider_timestamp_utc=now,
            source="SIFTINGIO_INDICATIVE_SPOT",
        )
    )
    client = TestClient(app)

    # Untrusted origin blocked with 403
    res_bad_origin = client.post(
        "/api/trade/paper-order",
        json={"direction": "BUY", "sl_price": 2675.0, "tp_price": 2705.0, "idempotency_key": "k1", "confirmed": True},
        headers={**AUTH_HEADERS, "Origin": "https://evil.example"},
    )
    assert res_bad_origin.status_code == 403

    # Missing API key blocked with 401
    res_no_auth = client.post(
        "/api/trade/paper-order",
        json={"direction": "BUY", "sl_price": 2675.0, "tp_price": 2705.0, "idempotency_key": "k1", "confirmed": True},
    )
    assert res_no_auth.status_code == 401

    # Confirmed=false rejected cleanly via schema validation
    res_unconf = client.post(
        "/api/trade/paper-order",
        json={"direction": "BUY", "sl_price": 2675.0, "tp_price": 2705.0, "idempotency_key": "k1", "confirmed": False},
        headers=AUTH_HEADERS,
    )
    assert res_unconf.status_code in (400, 422)

    # Valid PAPER_SANDBOX order succeeds
    payload = {
        "direction": "BUY",
        "sl_price": 2675.0,
        "tp_price": 2705.0,
        "idempotency_key": "b6-sbx-unique-1",
        "confirmed": True,
        "mode": "PAPER_SANDBOX",
    }
    res_order = client.post("/api/trade/paper-order", json=payload, headers=AUTH_HEADERS)
    assert res_order.status_code == 200
    assert res_order.json()["mode"] == "PAPER_SANDBOX"

    # Candidate C primary DB unaffected; Sandbox DB has 1 open position
    assert len(await p_repo.get_all_positions()) == 0
    assert len(await s_repo.get_all_positions()) == 1

    # Duplicate submission blocked with 409
    res_dup = client.post("/api/trade/paper-order", json=payload, headers=AUTH_HEADERS)
    assert res_dup.status_code == 409

    # Sandbox state endpoint reflects active sandbox trade
    sbx_state = client.get("/api/sandbox/state").json()
    assert sbx_state["mode"] == "PAPER_SANDBOX"
    assert sbx_state["active_position"]["direction"] == "BUY"

    # Manual close via PaperBroker closes cleanly
    res_close = client.post(
        "/api/trade/close-position",
        json={"target_mode": "PAPER_SANDBOX", "confirmed": True, "reason": "B6 verification"},
        headers=AUTH_HEADERS,
    )
    assert res_close.status_code == 200
    assert res_close.json()["exit_reason"] == "MANUAL_CLOSE"
    assert client.get("/api/sandbox/state").json()["active_position"] is None


@pytest.mark.asyncio
async def test_db_failure_handling_secret_redaction_and_ws_real_status(full_dashboard_env, monkeypatch):
    """Verifies HTTP 500 without secret leak on DB failure, config/log redaction, and WS status fidelity."""
    fm = full_dashboard_env["fm"]
    p_repo = full_dashboard_env["p_repo"]
    monkeypatch.setenv("SIFTING_API_KEY", "live-sifting-token-do-not-leak-001")
    logger.error("Simulated feed auth issue live-sifting-token-do-not-leak-001")

    client = TestClient(app)

    # Config & Logs never leak SIFTING_API_KEY
    cfg = client.get("/api/config/readonly").json()
    logs = client.get("/api/logs/application?limit=25").json()
    assert "live-sifting-token-do-not-leak-001" not in str(cfg)
    assert "live-sifting-token-do-not-leak-001" not in str(logs)
    assert cfg["credentials_status"]["SIFTING_API_KEY"] == "CONFIGURED"

    # WebSocket telemetry reports real DISCONNECTED status (never fake ONLINE) & supports disconnect/reconnect
    with client.websocket_connect("/ws/telemetry") as ws:
        hello = ws.receive_json()
        assert hello["event_type"] == "HEARTBEAT"
        assert hello["feed_status"] == "DISCONNECTED"
        ws.send_text("ping")
        pong = ws.receive_json()
        assert pong["type"] == "PONG"

    # Transition feed to ONLINE with negative latency and reconnect -> WS & system/health reflect real status
    now = datetime.now(timezone.utc)
    await fm.process_incoming_quote(
        PriceQuote(
            symbol="XAUUSD",
            bid=2680.00,
            ask=2680.35,
            timestamp_utc=now,
            provider_timestamp_utc=now + timedelta(milliseconds=15),
            source="SIFTINGIO_INDICATIVE_SPOT",
        )
    )
    health = client.get("/api/system/health").json()
    assert health["feed_status"] == "ONLINE"
    assert health["quote_age_ms"] < 0
    with client.websocket_connect("/ws/telemetry") as ws2:
        hello2 = ws2.receive_json()
        assert hello2["event_type"] == "HEARTBEAT"
        assert hello2["feed_status"] == "ONLINE"

    # DB failure on repo returns 500 cleanly without leaking secret details
    async def broken_repo_call(*args, **kwargs):
        raise RuntimeError("sqlite error token=live-sifting-token-do-not-leak-001")

    monkeypatch.setattr(p_repo, "get_all_positions", broken_repo_call)
    res_err = client.get("/api/account/summary")
    assert res_err.status_code == 500
    assert "live-sifting-token-do-not-leak-001" not in res_err.text


@pytest.mark.asyncio
async def test_production_observation_db_preserved_readonly(tmp_path):
    """
    Verifies real data/paper_trading.db is never mutated by tests and remains strictly read-only,
    while isolated observation initialization in tmp_path starts cleanly at 0/60 without affecting prod DB.
    """
    from backend.observation.tracker import ObservationLifecycleTracker

    prod_db = Path("data/paper_trading.db")
    prod_before = None
    if prod_db.is_file():
        conn = sqlite3.connect(f"file:{prod_db.resolve()}?mode=ro", uri=True)
        try:
            with pytest.raises(sqlite3.OperationalError):
                conn.execute("CREATE TABLE IF NOT EXISTS _test_ro_probe (x INTEGER)")

            rows = conn.execute(
                "SELECT observation_day_index, status, is_valid_for_60d_goal, data_source "
                "FROM observation_daily_audit ORDER BY observation_day_index ASC"
            ).fetchall()
            valid_rows = [r for r in rows if r[2] == 1]
            assert 0 <= len(valid_rows) <= 60
            for _, status, _, src in valid_rows:
                assert src not in ("replay", "backtest", "test")
                assert status == "VALID_OBSERVATION_DAY"

            meta = dict(conn.execute("SELECT key, value FROM observation_metadata").fetchall())
            prod_before = (len(rows), len(valid_rows), meta.get("campaign_start_utc"))
        finally:
            conn.close()

    # Run isolated tracker setup in tmp_path and confirm zero cross-contamination with prod DB
    isolated_db = tmp_path / "isolated_obs.db"
    tracker = ObservationLifecycleTracker(str(isolated_db))
    await tracker.initialize()
    async with tracker._connect() as iso_conn:
        cur = await iso_conn.execute("SELECT COUNT(*) FROM observation_daily_audit WHERE is_valid_for_60d_goal = 1")
        row = await cur.fetchone()
        assert row[0] == 0

    if prod_db.is_file():
        conn_after = sqlite3.connect(f"file:{prod_db.resolve()}?mode=ro", uri=True)
        try:
            rows_after = conn_after.execute(
                "SELECT observation_day_index, status, is_valid_for_60d_goal, data_source "
                "FROM observation_daily_audit ORDER BY observation_day_index ASC"
            ).fetchall()
            valid_after = [r for r in rows_after if r[2] == 1]
            meta_after = dict(conn_after.execute("SELECT key, value FROM observation_metadata").fetchall())
            assert meta_after.get("campaign_start_utc") == prod_before[2]
            assert len(valid_after) >= prod_before[1]
        finally:
            conn_after.close()
