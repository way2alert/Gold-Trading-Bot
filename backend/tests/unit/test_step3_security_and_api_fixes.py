"""
Unit tests verifying Step 3 security, config, API, and package export fixes.
Project: XAUUSD AI TRADER v2.1
Mode: STRICT PAPER / SIMULATION ONLY
"""
from datetime import datetime, timezone
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend.api.app import app
from backend.api.dependencies import (
    DEFAULT_DEV_API_KEY,
    SystemStateContainer,
    get_expected_api_key,
)
from backend.broker.paper_broker import PaperBroker
from backend.config.instrument_specs import XAUUSD_SPEC_UNVERIFIED
from backend.core.types import PriceQuote
from backend.market_data.feed_monitor import FeedMonitor
from backend.observation.models import (
    ObservationDailySummary,
    ObservationDayStatus,
    PROVENANCE_LIVE_MASSIVE,
    PROVENANCE_SIFTINGIO_INDICATIVE_SPOT,
)
from backend.observation.tracker import ObservationLifecycleTracker
from backend.risk.circuit_breaker import PersistentCircuitBreakerManager
from backend.risk.manager import RiskManager
from backend.storage.database import DatabaseManager
from backend.storage.repository import StorageRepository


def test_market_data_all_exports_importable():
    """Verifies every symbol listed in backend.market_data.__all__ resolves cleanly."""
    import backend.market_data as md

    for name in md.__all__:
        assert hasattr(md, name), f"Missing exported symbol: {name}"


def test_get_expected_api_key_fails_closed_outside_pytest(monkeypatch):
    """Verifies non-pytest runtime requires DASHBOARD_API_KEY instead of dev fallback."""
    monkeypatch.setattr("backend.api.dependencies.sync_windows_user_env", lambda: None)
    monkeypatch.delenv("DASHBOARD_API_KEY", raising=False)
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)

    with pytest.raises(HTTPException) as exc_info:
        get_expected_api_key()
    assert exc_info.value.status_code == 503

    monkeypatch.setenv("PYTEST_CURRENT_TEST", "active")
    assert get_expected_api_key() == DEFAULT_DEV_API_KEY

    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setenv("DASHBOARD_API_KEY", "custom-strong-secret-key")
    assert get_expected_api_key() == "custom-strong-secret-key"


@pytest.mark.asyncio
async def test_health_day1_status_config_and_indicative_spot(tmp_path, monkeypatch):
    """Verifies day1_status ordering, GEMINI_API_KEY/NOT_CONFIGURED, and is_indicative_spot."""
    db_file = str(tmp_path / "step3_api_fixes.db")
    db = DatabaseManager(db_file)
    await db.connect()
    try:
        repo = StorageRepository(db)
        cb = PersistentCircuitBreakerManager(repo)
        spec = XAUUSD_SPEC_UNVERIFIED
        rm = RiskManager(repo, cb, spec)
        pb = PaperBroker(repo, rm, spec)
        fm = FeedMonitor()

        tracker = ObservationLifecycleTracker(db_path=db.db_path)
        await tracker.initialize()
        await tracker.record_daily_summary(
            ObservationDailySummary(
                calendar_date_utc="2026-12-01",
                observation_day_index=1,
                calendar_day_number=1,
                status=ObservationDayStatus.VALID_OBSERVATION_DAY,
                feed_status="ONLINE",
                valid_quotes_count=6000,
                m1_candles_count=1300,
                h1_candles_count=22,
                data_source=PROVENANCE_LIVE_MASSIVE,
                is_valid_for_60d_goal=True,
            )
        )
        # Alphabetically 'FEED_UNAVAILABLE_DAY' < 'VALID_OBSERVATION_DAY', so MIN(status) was wrong
        await tracker.record_daily_summary(
            ObservationDailySummary(
                calendar_date_utc="2026-12-02",
                observation_day_index=2,
                calendar_day_number=2,
                status=ObservationDayStatus.FEED_UNAVAILABLE_DAY,
                feed_status="DISCONNECTED",
                data_source=PROVENANCE_LIVE_MASSIVE,
                is_valid_for_60d_goal=False,
            )
        )

        app.state.system_container = SystemStateContainer(
            db,
            repo,
            cb,
            rm,
            pb,
            spec,
            feed_monitor=fm,
            db_path=db_file,
            provider_name="massive",
        )
        client = TestClient(app)

        health = client.get("/api/system/health").json()
        assert health["observation_status"]["day1_status"] == "VALID_OBSERVATION_DAY"
        import sys
        if sys.platform == "win32":
            assert isinstance(health["resource_usage"]["memory_mb"], float)
            assert health["resource_usage"]["memory_mb"] > 0.0

        monkeypatch.setattr("backend.api.routes.analytics.sync_windows_user_env", lambda: None)
        monkeypatch.delenv("DASHBOARD_API_KEY", raising=False)
        monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key")
        cfg = client.get("/api/config/readonly").json()
        assert cfg["credentials_status"]["GEMINI_API_KEY"] == "CONFIGURED"
        assert cfg["credentials_status"]["DASHBOARD_API_KEY"] == "NOT_CONFIGURED"

        now = datetime.now(timezone.utc)
        await fm.process_incoming_quote(
            PriceQuote(
                symbol="XAUUSD",
                bid=2680.10,
                ask=2680.40,
                timestamp_utc=now,
                provider_timestamp_utc=now,
                source=PROVENANCE_LIVE_MASSIVE,
            )
        )
        snap_massive = client.get("/api/market/snapshot").json()
        assert snap_massive["is_indicative_spot"] is False

        await fm.process_incoming_quote(
            PriceQuote(
                symbol="XAUUSD",
                bid=2680.15,
                ask=2680.50,
                timestamp_utc=now,
                provider_timestamp_utc=now,
                source=PROVENANCE_SIFTINGIO_INDICATIVE_SPOT,
            )
        )
        snap_sifting = client.get("/api/market/snapshot").json()
        assert snap_sifting["is_indicative_spot"] is True
    finally:
        app.state.system_container = None
        await db.disconnect()


@pytest.mark.asyncio
async def test_multiday_equity_compounding_and_exit_slippage_cost(tmp_path):
    """Verifies daily_metrics starting_equity chains across UTC days and close_res reports slippage_cost."""
    from backend.broker.schemas import OrderIntent
    from backend.core.types import FeedStatus
    from backend.strategy.schemas import SignalDecision, SignalDirection

    db_file = str(tmp_path / "compounding_slippage.db")
    db = DatabaseManager(db_file)
    await db.connect()
    try:
        repo = StorageRepository(db)
        cb = PersistentCircuitBreakerManager(repo)
        spec = XAUUSD_SPEC_UNVERIFIED
        rm = RiskManager(repo, cb, spec)
        pb = PaperBroker(repo, rm, spec)

        day1 = await repo.get_or_create_daily_metrics("2026-12-01", starting_equity=10000.0)
        assert day1.starting_equity == 10000.0
        day1.realized_pnl = 250.50
        await repo.save_daily_metrics(day1)

        day2 = await repo.get_or_create_daily_metrics("2026-12-02", starting_equity=10000.0)
        assert day2.starting_equity == 10250.50

        now = datetime.now(timezone.utc)
        q_open = PriceQuote(
            symbol="XAUUSD",
            bid=2680.00,
            ask=2680.30,
            timestamp_utc=now,
            provider_timestamp_utc=now,
            feed_status=FeedStatus.ONLINE,
            is_stale=False,
            source=PROVENANCE_LIVE_MASSIVE,
        )
        decision = SignalDecision(
            decision_id="dec-slip-1",
            timestamp_utc=now,
            symbol="XAUUSD",
            final_direction=SignalDirection.BUY,
            candidate_direction=SignalDirection.BUY,
            feed_status=FeedStatus.ONLINE,
            idempotency_key="idemp-slip-1",
        )
        intent = OrderIntent(
            signal_decision=decision,
            direction="BUY",
            approved_lots=0.10,
            entry_price=2680.35,
            sl_price=2675.00,
            tp_price=2690.00,
            idempotency_key="idemp-slip-1",
        )
        open_res = await pb.open_position(intent, q_open)
        assert open_res.success is True

        q_sl = PriceQuote(
            symbol="XAUUSD",
            bid=2674.90,
            ask=2675.20,
            timestamp_utc=now,
            provider_timestamp_utc=now,
            feed_status=FeedStatus.ONLINE,
            is_stale=False,
            source=PROVENANCE_LIVE_MASSIVE,
        )
        close_res = await pb.update_price(q_sl)
        assert close_res is not None
        assert close_res.slippage_cost > 0.0
    finally:
        await db.disconnect()
