"""
Phase B4 Integration Tests: Account Summary, Analytics, Risk, System Health, Logs & Config APIs.
Project: XAUUSD AI TRADER v2.1
Mode: STRICT PAPER / SIMULATION ONLY
"""
import pytest
from datetime import datetime, timezone, timedelta
from fastapi.testclient import TestClient

from backend.api.app import app
from backend.api.dependencies import SystemStateContainer
from backend.config.instrument_specs import XAUUSD_SPEC_UNVERIFIED
from backend.core.logger import logger
from backend.core.types import PriceQuote
from backend.storage.database import DatabaseManager
from backend.storage.repository import StorageRepository
from backend.storage.models import PaperPositionRecord, PositionStatus, ExitReason
from backend.risk.circuit_breaker import PersistentCircuitBreakerManager
from backend.risk.manager import RiskManager
from backend.broker.paper_broker import PaperBroker
from backend.market_data.feed_monitor import FeedMonitor


@pytest.fixture
async def analytics_test_env(tmp_path):
    db_file = str(tmp_path / "test_b4_analytics.db")
    db = DatabaseManager(db_file)
    await db.connect()
    repo = StorageRepository(db)
    cb = PersistentCircuitBreakerManager(repo)
    spec = XAUUSD_SPEC_UNVERIFIED
    rm = RiskManager(repo, cb, spec)
    pb = PaperBroker(repo, rm, spec)
    fm = FeedMonitor()

    # Create 2 closed trades (+120.0, -40.0)
    t0 = datetime.now(timezone.utc) - timedelta(hours=3)
    for idx, (pnl, reason) in enumerate([(120.0, ExitReason.TAKE_PROFIT), (-40.0, ExitReason.STOP_LOSS)]):
        rec = PaperPositionRecord(
            position_id=f"pos-b4-{idx}",
            symbol="XAUUSD",
            direction="BUY" if idx == 0 else "SELL",
            lots=0.10,
            entry_price=2680.0,
            sl_price=2670.0 if idx == 0 else 2690.0,
            tp_price=2700.0 if idx == 0 else 2660.0,
            spread_at_open_points=30.0,
            slippage_at_open_points=5.0,
            commission=0.50,
            status=PositionStatus.OPEN,
            opened_at_utc=t0 + timedelta(minutes=idx * 30),
            idempotency_key=f"idemp-b4-{idx}",
        )
        await repo.create_paper_position(rec)
        await repo.close_paper_position(
            position_id=rec.position_id,
            exit_price=2692.0 if pnl > 0 else 2684.0,
            exit_reason=reason,
            realized_pnl=pnl,
            closed_at_utc=t0 + timedelta(minutes=idx * 30 + 15),
        )

    app.state.system_container = SystemStateContainer(
        db, repo, cb, rm, pb, spec,
        feed_monitor=fm,
        db_path=db_file,
        provider_name="sifting",
    )
    yield db, fm
    await db.disconnect()
    app.state.system_container = None


@pytest.mark.asyncio
async def test_account_summary_and_paper_analytics(analytics_test_env):
    client = TestClient(app)

    res_acc = client.get("/api/account/summary")
    assert res_acc.status_code == 200
    acc = res_acc.json()
    assert acc["balance"] == 10080.0
    assert acc["realized_pnl"] == 80.0
    assert acc["closed_trades"] == 2
    assert acc["win_rate_pct"] == 50.0

    res_paper = client.get("/api/analytics/paper")
    assert res_paper.status_code == 200
    pa = res_paper.json()
    assert pa["data_category"] == "LIVE_PAPER_SIMULATION"
    assert pa["is_historical_backtest"] is False
    assert pa["report"]["profit_factor"] == 3.0
    assert len(pa["equity_curve"]) == 3

    res_hist = client.get("/api/analytics/historical-baseline")
    assert res_hist.status_code == 200
    hb = res_hist.json()
    assert hb["data_category"] == "HISTORICAL_BACKTEST_2024_2025"
    assert hb["is_historical_backtest"] is True


@pytest.mark.asyncio
async def test_risk_health_logs_and_masked_config(analytics_test_env, monkeypatch):
    monkeypatch.setenv("SIFTING_API_KEY", "secret-key-must-never-leak-987654")
    logger.warning("Sample log containing secret-key-must-never-leak-987654")

    client = TestClient(app)

    res_risk = client.get("/api/risk/status")
    assert res_risk.status_code == 200
    r = res_risk.json()
    assert r["read_only"] is True
    assert r["frozen_rules"]["max_risk_per_trade_pct"] == 0.5
    assert r["frozen_rules"]["max_daily_loss_pct"] == 1.5
    assert r["frozen_rules"]["max_daily_trades"] == 3

    res_health = client.get("/api/system/health")
    assert res_health.status_code == 200
    h = res_health.json()
    assert h["database_health"] == "CONNECTED"
    assert h["feed_status"] == "DISCONNECTED"

    res_logs = client.get("/api/logs/application?limit=10")
    assert res_logs.status_code == 200
    logs_str = str(res_logs.json())
    assert "secret-key-must-never-leak-987654" not in logs_str

    res_cfg = client.get("/api/config/readonly")
    assert res_cfg.status_code == 200
    cfg = res_cfg.json()
    assert cfg["credentials_status"]["SIFTING_API_KEY"] == "CONFIGURED"
    assert "secret-key-must-never-leak-987654" not in str(cfg)
    assert cfg["candidate_c_frozen"]["ai_intervention"] == "DISABLED"


@pytest.mark.asyncio
async def test_observation_summary_and_decision_report_endpoints(analytics_test_env):
    """
    Verifies GET /api/observation/summary and GET /api/analytics/decision-report
    against real SQLite observation_daily_audit and paper_positions records.
    """
    from backend.observation.models import (
        ObservationDailySummary,
        ObservationDayStatus,
        PROVENANCE_LIVE_MASSIVE,
        PROVENANCE_SIFTINGIO_INDICATIVE_SPOT,
    )
    from backend.observation.tracker import ObservationLifecycleTracker

    db, _ = analytics_test_env
    client = TestClient(app)

    # 1. Before observation tables exist: returns clean read-only defaults without mutating DB
    res_empty_obs = client.get("/api/observation/summary")
    assert res_empty_obs.status_code == 200
    empty_obs = res_empty_obs.json()
    assert empty_obs["read_only"] is True
    assert empty_obs["lifecycle"]["valid_observation_days"] == 0
    assert empty_obs["daily_records"] == []

    # 2. Populate observation_daily_audit with 1 valid live_massive day + 1 monitoring-only Sifting day
    tracker = ObservationLifecycleTracker(db_path=db.db_path)
    await tracker.initialize()
    await tracker.set_metadata("observation_mode", "STRICT_PAPER_SIMULATION")
    await tracker.record_daily_summary(
        ObservationDailySummary(
            calendar_date_utc="2026-12-01",
            observation_day_index=1,
            calendar_day_number=1,
            status=ObservationDayStatus.VALID_OBSERVATION_DAY,
            feed_status="ONLINE",
            valid_quotes_count=8500,
            m1_candles_count=1350,
            m15_candles_count=90,
            h1_candles_count=22,
            signals_generated=4,
            accepted_trades=2,
            realized_pnl=80.0,
            data_source=PROVENANCE_LIVE_MASSIVE,
            is_valid_for_60d_goal=True,
            notes="Official Massive observation day",
        )
    )
    await tracker.record_daily_summary(
        ObservationDailySummary(
            calendar_date_utc="2026-12-02",
            observation_day_index=2,
            calendar_day_number=2,
            status=ObservationDayStatus.INCOMPLETE_OBSERVATION_DAY,
            feed_status="ONLINE",
            valid_quotes_count=6000,
            m1_candles_count=1250,
            h1_candles_count=21,
            data_source=PROVENANCE_SIFTINGIO_INDICATIVE_SPOT,
            is_valid_for_60d_goal=False,
            notes="Monitoring only",
        )
    )

    res_obs = client.get("/api/observation/summary")
    assert res_obs.status_code == 200
    obs = res_obs.json()
    assert obs["lifecycle"]["valid_observation_days"] == 1
    assert obs["lifecycle"]["total_accepted_trades"] == 2
    assert obs["total_records"] == 2
    assert obs["metadata"]["observation_mode"] == "STRICT_PAPER_SIMULATION"

    # 3. Decision report matches StatisticalEvaluator + 6-gate StrategyDecisionFramework
    res_dec = client.get("/api/analytics/decision-report")
    assert res_dec.status_code == 200
    dec = res_dec.json()
    assert dec["read_only"] is True
    assert dec["performance_summary"]["closed_trades"] == 2
    assert dec["performance_summary"]["net_pnl"] == 80.0
    assert dec["statistical_evaluation"]["sample_size"] == 2
    assert dec["statistical_evaluation"]["sample_size_classification"] == "INSUFFICIENT"
    assert len(dec["statistical_evaluation"]["sensitivity_scenarios"]) == 3
    dr = dec["decision_report"]
    assert dr["is_live_trading_prohibited"] is True
    assert len(dr["gates"]) == 6
    assert dr["outcome"] in ("CONDITIONAL_GO", "NO_GO")
    gate_ids = {g["gate_id"] for g in dr["gates"]}
    assert gate_ids == {
        "GATE_1_DURATION",
        "GATE_2_SAMPLE_SIZE",
        "GATE_3_NET_EXPECTANCY",
        "GATE_4_RISK_PRESERVATION",
        "GATE_5_COST_RESILIENCE",
        "GATE_6_OPERATIONAL_INTEGRITY",
    }


@pytest.mark.asyncio
async def test_observation_today_progress_projection_and_cli_monitor(analytics_test_env):
    """
    Verifies enriched today_progress, ETA projection, isolated external telemetry merge,
    and scripts/check_60d_status.py read-only report rendering.
    """
    import json
    from pathlib import Path
    from backend.observation.models import (
        ObservationDailySummary,
        ObservationDayStatus,
        PROVENANCE_LIVE_MASSIVE,
    )
    from backend.observation.tracker import ObservationLifecycleTracker
    from scripts.check_60d_status import collect_60d_status, render_report

    db, _ = analytics_test_env
    client = TestClient(app)

    tracker = ObservationLifecycleTracker(db_path=db.db_path)
    await tracker.initialize()
    await tracker.set_metadata("start_date_utc", "2026-12-01")
    await tracker.set_metadata("feed_provenance", PROVENANCE_LIVE_MASSIVE)
    await tracker.record_daily_summary(
        ObservationDailySummary(
            calendar_date_utc="2026-12-09",
            observation_day_index=2,
            calendar_day_number=2,
            status=ObservationDayStatus.INCOMPLETE_OBSERVATION_DAY,
            feed_status="ONLINE",
            valid_quotes_count=6500,
            m1_candles_count=600,
            m15_candles_count=40,
            h1_candles_count=10,
            avg_spread_points=14.8,
            max_spread_points=42.0,
            rejection_reasons=["C2_E4_TRAIL_25X_NO_SETUP"],
            data_source=PROVENANCE_LIVE_MASSIVE,
            is_valid_for_60d_goal=False,
        )
    )

    tel_path = Path(db.db_path).resolve().parent / "sifting_24h_telemetry.json"
    tel_path.write_text(
        json.dumps({
            "snapshot_timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "daemon_status": "RUNNING",
            "elapsed_seconds": 120.5,
            "m1_candles_accumulated": 650,
            "feed_monitor_telemetry": {
                "feed_status": "ONLINE",
                "last_valid_bid": 3765.10,
                "last_valid_ask": 3765.24,
                "last_spread_points": 14.0,
                "last_quote_age_ms": 110.2,
            },
            "observation_runtime": {
                "calendar_date_utc": "2026-12-09",
                "observation_day_index": 2,
                "feed_status": "ONLINE",
                "valid_quotes_count": 7200,
                "m1_candles_count": 650,
                "h1_candles_count": 11,
                "signals_generated": 11,
                "accepted_trades": 0,
                "system_errors_count": 0,
            },
        }),
        encoding="utf-8",
    )

    obs = client.get("/api/observation/summary").json()
    tp = obs["today_progress"]
    assert tp["valid_quotes"]["count"] == 7200
    assert tp["valid_quotes"]["met"] is True
    assert tp["m1_candles"]["count"] == 650
    assert tp["m1_candles"]["met"] is False
    assert tp["h1_candles"]["count"] == 11
    assert tp["avg_spread_points"] == 14.8
    assert tp["rejection_reasons"] == ["C2_E4_TRAIL_25X_NO_SETUP"]

    proj = obs["campaign_projection"]
    assert proj["remaining_valid_days"] == 60
    assert proj["estimated_completion_date_utc"] is not None
    assert proj["external_daemon"]["heartbeat_healthy"] is True
    assert proj["external_daemon"]["last_spread_points"] == 14.0

    cli_data = collect_60d_status(Path(db.db_path))
    cli_txt = render_report(cli_data)
    assert "60-DAY OBSERVATION CAMPAIGN MONITOR" in cli_txt
    assert "7,200 / 5,000" in cli_txt
    assert "C2_E4_TRAIL_25X_NO_SETUP" in cli_txt
