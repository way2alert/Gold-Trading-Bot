"""
Phase B2 Integration Tests: Market Snapshot, Candles & Candidate C Strategy Signal APIs.
Project: XAUUSD AI TRADER v2.1
Mode: STRICT PAPER / SIMULATION ONLY
"""
import pytest
from datetime import datetime, timezone, timedelta
from fastapi.testclient import TestClient

from backend.api.app import app
from backend.api.dependencies import SystemStateContainer
from backend.config.instrument_specs import XAUUSD_SPEC_UNVERIFIED
from backend.core.types import FeedStatus, PriceQuote, Candle, CandleTimeframe
from backend.storage.database import DatabaseManager
from backend.storage.repository import StorageRepository
from backend.risk.circuit_breaker import PersistentCircuitBreakerManager
from backend.risk.manager import RiskManager
from backend.broker.paper_broker import PaperBroker
from backend.market_data.feed_monitor import FeedMonitor
from backend.market_data.buffer import CandleRingBuffer
from backend.strategy.candidate_c_coordinator import CandidateCSignalCoordinator, CANDIDATE_C_FROZEN_CONFIG


@pytest.fixture
async def market_test_env(tmp_path, monkeypatch):
    db_file = str(tmp_path / "test_b2_market.db")
    db = DatabaseManager(db_file)
    await db.connect()
    repo = StorageRepository(db)
    cb = PersistentCircuitBreakerManager(repo)
    spec = XAUUSD_SPEC_UNVERIFIED
    rm = RiskManager(repo, cb, spec)
    broker = PaperBroker(repo, rm, spec)
    fm = FeedMonitor()
    buf = CandleRingBuffer(capacity=500)
    coord = CandidateCSignalCoordinator(buffer=buf, feed_monitor=fm, htf_config=CANDIDATE_C_FROZEN_CONFIG)

    datasets_dir = tmp_path / "empty_hist"
    datasets_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HISTORICAL_DATASETS_DIR", str(datasets_dir))

    app.state.system_container = SystemStateContainer(
        db, repo, cb, rm, broker, spec,
        feed_monitor=fm,
        candle_buffer=buf,
        strategy_coordinator=coord,
        db_path=db_file,
        provider_name="sifting",
    )
    yield fm, buf, coord, repo
    await db.disconnect()
    app.state.system_container = None


@pytest.mark.asyncio
async def test_market_snapshot_disconnected_never_fabricates_prices(market_test_env):
    """When no quote has arrived, snapshot reports DISCONNECTED and null prices."""
    client = TestClient(app)
    res = client.get("/api/market/snapshot")
    assert res.status_code == 200
    data = res.json()
    assert data["data_available"] is False
    assert data["feed_status"] == "DISCONNECTED"
    assert data["bid"] is None
    assert data["ask"] is None
    assert data["spread_points"] is None


@pytest.mark.asyncio
async def test_market_snapshot_preserves_negative_raw_latency(market_test_env):
    """Preserves negative raw quote age / latency values without clamping to zero."""
    fm, _, _, _ = market_test_env
    future_provider_ts = datetime.now(timezone.utc) + timedelta(milliseconds=42)
    q = PriceQuote(
        symbol="XAUUSD",
        bid=2680.10,
        ask=2680.55,
        timestamp_utc=datetime.now(timezone.utc),
        provider_timestamp_utc=future_provider_ts,
        source="SIFTINGIO_INDICATIVE_SPOT",
    )
    await fm.process_incoming_quote(q)

    client = TestClient(app)
    res = client.get("/api/market/snapshot")
    assert res.status_code == 200
    data = res.json()
    assert data["data_available"] is True
    assert data["feed_status"] == "ONLINE"
    assert data["bid"] == 2680.10
    assert data["ask"] == 2680.55
    assert data["provenance"] == "SIFTINGIO_INDICATIVE_SPOT"
    assert data["ingest_latency_ms"] < 0
    assert data["quote_age_ms"] < 0


@pytest.mark.asyncio
async def test_candles_and_strategy_status_no_gemini_and_no_fabrication(market_test_env):
    """Verifies live buffer candles and Candidate C strategy status output."""
    fm, buf, _, _ = market_test_env
    base_ts = datetime(2026, 12, 1, 8, 0, tzinfo=timezone.utc)
    for i in range(5):
        buf.add_candle(
            Candle(
                symbol="XAUUSD",
                timeframe=CandleTimeframe.H1,
                timestamp_utc=base_ts + timedelta(hours=i),
                open=2680.0 + i,
                high=2682.0 + i,
                low=2679.0 + i,
                close=2681.0 + i,
                volume=100.0,
                is_closed=True,
            )
        )

    client = TestClient(app)
    res_candles = client.get("/api/market/candles?timeframe=H1&source=live")
    assert res_candles.status_code == 200
    cdata = res_candles.json()
    assert cdata["data_available"] is True
    assert cdata["data_source"] == "LIVE_BUFFER"
    assert cdata["count"] == 5

    # Missing live M5 candles must report unavailable, not fabricated bars
    res_m5 = client.get("/api/market/candles?timeframe=M5&source=live")
    assert res_m5.status_code == 200
    assert res_m5.json()["data_available"] is False
    assert res_m5.json()["candles"] == []

    # Candidate C strategy status
    res_strat = client.get("/api/strategy/status")
    assert res_strat.status_code == 200
    sdata = res_strat.json()
    assert sdata["strategy_name"] == "Candidate C"
    assert "Zero LLM" in sdata["ai_intervention"]
    assert sdata["h1_trigger"]["bars_in_buffer"] == 5
    assert sdata["h1_trigger"]["warmup_required"] == 200
