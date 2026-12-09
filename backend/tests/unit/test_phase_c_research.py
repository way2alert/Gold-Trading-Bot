"""
Unit tests for Phase C multi-year strategy hardening, promoted C2_E4_TRAIL_25X wiring,
and API/runtime integration (strictly offline, zero 2026 leakage in research).
Project: XAUUSD AI TRADER v2.1
"""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from backend.backtesting.research_candidate_d import assert_year_allowed_for_research
from backend.backtesting.research_phase_c import build_phase_c_register
from backend.config.instrument_specs import XAUUSD_SPEC_UNVERIFIED
from backend.core.types import Candle, CandleTimeframe, FeedStatus, PriceQuote
from backend.daemon.paper_runner import PaperSimulationDaemon
from backend.market_data.buffer import CandleRingBuffer
from backend.market_data.feed_monitor import FeedMonitor
from backend.market_data.replay_adapter import ReplayMarketDataAdapter
from backend.observation.models import PROVENANCE_LIVE_MASSIVE
from backend.risk.circuit_breaker import PersistentCircuitBreakerManager
from backend.risk.manager import RiskManager
from backend.broker.paper_broker import PaperBroker
from backend.storage.database import DatabaseManager
from backend.storage.repository import StorageRepository
from backend.strategy.e4_d1_ema200_coordinator import (
    E4D1EMA200SignalCoordinator,
    FROZEN_C2_E4_TRAIL_25X_SPEC,
    FROZEN_E4_D1_EMA200_SPEC,
    resolve_e4_family_spec,
)
from backend.strategy.schemas import SignalDirection


def _uptrend_h1_bars(count: int = 260, start_px: float = 2400.0) -> list[Candle]:
    start_ts = datetime(2026, 10, 1, 0, 0, tzinfo=timezone.utc)
    bars: list[Candle] = []
    px = start_px
    for i in range(count):
        ts = start_ts + timedelta(hours=i)
        if i == count - 1:
            op = px
            cl = px + 18.0
            hi = cl + 2.0
            lo = op - 1.0
        elif i >= count - 6:
            op = px
            cl = px - 0.5
            hi = px + 1.0
            lo = px - 2.0
        else:
            op = px
            cl = px + 0.8
            hi = cl + 1.5
            lo = op - 1.0
            px = cl
        bars.append(
            Candle(
                symbol="XAUUSD",
                timeframe=CandleTimeframe.H1,
                timestamp_utc=ts,
                open=round(op, 2),
                high=round(hi, 2),
                low=round(lo, 2),
                close=round(cl, 2),
                volume=100.0,
                is_closed=True,
            )
        )
    return bars


def _uptrend_d1_bars(count: int = 230, start_px: float = 2100.0) -> list[SimpleNamespace]:
    base_day = datetime(2026, 1, 1, tzinfo=timezone.utc)
    return [
        SimpleNamespace(
            date_utc=(base_day + timedelta(days=i)).strftime("%Y-%m-%d"),
            high=start_px + i * 2.0 + 5.0,
            low=start_px + i * 2.0 - 5.0,
            close=start_px + i * 2.0,
        )
        for i in range(count)
    ]


def test_phase_c_register_and_2026_anti_leakage():
    specs = build_phase_c_register()
    assert len(specs) == 6
    assert specs[0].variant_id == "C0_E4_PLUS_D1_EMA200_BASE"
    c2 = next(s for s in specs if s.variant_id == "C2_E4_TRAIL_25X")
    assert c2.trail_atr_mult == pytest.approx(2.5)
    assert c2.sl_atr_mult == pytest.approx(2.0)
    with pytest.raises(ValueError, match="2026 OOS is strictly sealed"):
        assert_year_allowed_for_research(2026)


def test_resolve_e4_family_spec_and_daemon_c2_wiring(tmp_path):
    assert FROZEN_E4_D1_EMA200_SPEC.trail_atr_mult == pytest.approx(2.0)
    assert FROZEN_C2_E4_TRAIL_25X_SPEC.trail_atr_mult == pytest.approx(2.5)
    assert resolve_e4_family_spec("e4_d1_ema200") is FROZEN_E4_D1_EMA200_SPEC
    assert resolve_e4_family_spec("c2_e4_trail_25x") is FROZEN_C2_E4_TRAIL_25X_SPEC
    assert resolve_e4_family_spec("candidate_c") is None

    daemon = PaperSimulationDaemon(
        db_path=str(tmp_path / "c2_daemon.db"),
        provider=ReplayMarketDataAdapter(),
        strategy_name="c2_e4_trail_25x",
        telemetry_path=str(tmp_path / "tel.json"),
        warmup_cache_path=str(tmp_path / "warmup.json"),
    )
    assert isinstance(daemon.strategy_coordinator, E4D1EMA200SignalCoordinator)
    assert daemon.strategy_coordinator.spec.variant_id == "C2_E4_TRAIL_25X"
    assert daemon.strategy_coordinator.spec.trail_atr_mult == pytest.approx(2.5)
    assert daemon.backfill_lookback_days == 21

    import backend.daemon.paper_runner as pr

    captured = {}

    class DummyDaemon:
        def __init__(self, **kwargs):
            captured.update(kwargs)

        async def run_forever(self, duration_sec=0.0):
            return None

    with patch.object(pr, "PaperSimulationDaemon", DummyDaemon), patch(
        "sys.argv", ["paper_runner.py", "--provider", "replay", "--strategy", "c2_e4_trail_25x"]
    ):
        pr.main()

    assert captured.get("strategy_name") == "c2_e4_trail_25x"


@pytest.mark.asyncio
async def test_c2_coordinator_emits_25x_trail_and_api_endpoints(tmp_path):
    from fastapi.testclient import TestClient
    from backend.api.app import app
    from backend.api.dependencies import SystemStateContainer

    buf = CandleRingBuffer(capacity=1000)
    fm = FeedMonitor()
    coord = E4D1EMA200SignalCoordinator(
        buffer=buf,
        feed_monitor=fm,
        symbol="XAUUSD",
        require_warmup=True,
        min_warmup_bars=200,
        spec=FROZEN_C2_E4_TRAIL_25X_SPEC,
    )

    h1_bars = _uptrend_h1_bars(260)
    final_ts = datetime(2026, 10, 15, 14, 0, tzinfo=timezone.utc)
    h1_bars[-1] = h1_bars[-1].model_copy(update={"timestamp_utc": final_ts})
    for b in h1_bars:
        buf.add_candle(b)

    coord.seed_htf_history(h1_bars=h1_bars[:-1], d1_bars=_uptrend_d1_bars(230), now_utc=final_ts + timedelta(hours=1))

    now_live = datetime.now(timezone.utc)
    bid_px = h1_bars[-1].close
    q = PriceQuote(
        symbol="XAUUSD",
        bid=bid_px,
        ask=round(bid_px + 0.20, 2),
        timestamp_utc=now_live,
        provider_timestamp_utc=now_live,
        feed_status=FeedStatus.ONLINE,
        is_stale=False,
        source=PROVENANCE_LIVE_MASSIVE,
    )
    await fm.process_incoming_quote(q)

    decision = await coord.evaluate_on_h1_candle(h1_candle=h1_bars[-1], current_time_utc=now_live)
    assert decision.final_direction == SignalDirection.BUY
    assert decision.atr_14_m5 is not None
    assert decision.breakeven_trigger_distance == pytest.approx(round(2.0 * decision.atr_14_m5, 2))
    assert decision.trail_distance == pytest.approx(round(2.5 * decision.atr_14_m5, 2))

    db_file = str(tmp_path / "c2_api.db")
    db = DatabaseManager(db_file)
    await db.connect()
    try:
        repo = StorageRepository(db)
        cb = PersistentCircuitBreakerManager(repo)
        spec = XAUUSD_SPEC_UNVERIFIED
        rm = RiskManager(repo, cb, spec)
        pb = PaperBroker(repo, rm, spec)
        app.state.system_container = SystemStateContainer(
            db,
            repo,
            cb,
            rm,
            pb,
            spec,
            feed_monitor=fm,
            candle_buffer=buf,
            strategy_coordinator=coord,
            db_path=db_file,
            provider_name="mt5_readonly",
        )
        client = TestClient(app)

        st = client.get("/api/strategy/status").json()
        assert st["strategy_name"] == "C2_E4_TRAIL_25X"
        assert st["strategy_variant"] == "C2_E4_TRAIL_25X"
        assert "2.5x H1 ATR Trail" in st["execution_convention"]

        cfg = client.get("/api/config/readonly").json()
        assert cfg["active_strategy"] == "C2_E4_TRAIL_25X"
        assert cfg["runtime"]["market_data_provider"] == "mt5_readonly"
        assert cfg["e4_d1_ema200_frozen"]["variant"] == "C2_E4_TRAIL_25X"
        assert cfg["e4_d1_ema200_frozen"]["trail_atr_mult"] == pytest.approx(2.5)

        hb = client.get("/api/analytics/historical-baseline").json()
        assert hb["available"] is True
        assert hb["phase_c_winner_summary"]["variant_id"] == "C2_E4_TRAIL_25X"
        assert hb["phase_c_winner_summary"]["multiple_testing"]["dsr_significant_5pct"] is True

        # Verify /api/observation/summary counts MT5_READ_ONLY_TICK_FEED when active
        from backend.observation.models import (
            ObservationConfig,
            ObservationDailySummary,
            ObservationDayStatus,
            PROVENANCE_MT5_READ_ONLY_TICK_FEED,
        )
        from backend.observation.tracker import ObservationLifecycleTracker

        obs_tr = ObservationLifecycleTracker(
            db_path=db_file,
            config=ObservationConfig(allow_mt5_readonly_feed=True),
        )
        await obs_tr.initialize()
        await obs_tr.record_daily_summary(
            ObservationDailySummary(
                calendar_date_utc="2026-12-07",
                observation_day_index=1,
                calendar_day_number=1,
                status=ObservationDayStatus.VALID_OBSERVATION_DAY,
                feed_status="ONLINE",
                valid_quotes_count=120000,
                m1_candles_count=1300,
                h1_candles_count=22,
                data_source=PROVENANCE_MT5_READ_ONLY_TICK_FEED,
                is_valid_for_60d_goal=True,
            )
        )
        obs_api = client.get("/api/observation/summary").json()
        assert obs_api["lifecycle"]["valid_observation_days"] == 1
        assert obs_api["lifecycle"]["calendar_days_elapsed"] == 1
        assert "MT5_READ_ONLY_TICK_FEED" in obs_api["policy_note"]

        health_api = client.get("/api/system/health").json()
        assert health_api["observation_status"]["latest_day_index"] == 1
        assert health_api["observation_status"]["latest_status"] == "VALID_OBSERVATION_DAY"

        # Verify H4 aggregates richly from H1 buffer (260 H1 bars -> >=50 completed H4 bars)
        h4_res = client.get("/api/market/candles?timeframe=H4&source=live&limit=150").json()
        assert h4_res["data_available"] is True
        assert h4_res["data_source"] == "LIVE_BUFFER"
        assert h4_res["count"] >= 50

        # Add contiguous M1 bars and verify M5 chart reconstructs cleanly from M1 buffer
        m1_start = datetime(2026, 10, 15, 10, 0, tzinfo=timezone.utc)
        for m in range(30):
            buf.add_candle(
                Candle(
                    symbol="XAUUSD",
                    timeframe=CandleTimeframe.M1,
                    timestamp_utc=m1_start + timedelta(minutes=m),
                    open=2600.0 + m * 0.1,
                    high=2600.5 + m * 0.1,
                    low=2599.5 + m * 0.1,
                    close=2600.2 + m * 0.1,
                    volume=10.0,
                    is_closed=True,
                )
            )
        m5_res = client.get("/api/market/candles?timeframe=M5&source=live&limit=150").json()
        assert m5_res["data_available"] is True
        assert m5_res["count"] >= 5
    finally:
        app.state.system_container = None
        await db.disconnect()
