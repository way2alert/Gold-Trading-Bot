"""
Unit & Integration Tests for E4_PLUS_D1_EMA200 Coordinator, D1/H4 Warmup Seeding,
PaperBroker 1R-Breakeven + ATR Trailing Stop, and Daemon Strategy Wiring.
Project: XAUUSD AI TRADER v2.1
"""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from backend.broker.execution_bridge import ExecutionBridge
from backend.broker.paper_broker import PaperBroker
from backend.broker.schemas import OrderIntent
from backend.config.instrument_specs import XAUUSD_SPEC_UNVERIFIED
from backend.core.types import Candle, CandleTimeframe, FeedStatus, PriceQuote
from backend.daemon.paper_runner import PaperSimulationDaemon
from backend.macro.finnhub_adapter import FinnhubCalendarAdapter
from backend.macro.news_filter import EconomicNewsFilter
from backend.market_data.buffer import CandleRingBuffer
from backend.market_data.feed_monitor import FeedMonitor
from backend.market_data.replay_adapter import ReplayMarketDataAdapter
from backend.observation.models import PROVENANCE_LIVE_MASSIVE
from backend.risk.circuit_breaker import PersistentCircuitBreakerManager
from backend.risk.manager import RiskManager
from backend.storage.database import DatabaseManager
from backend.storage.models import ExitReason
from backend.storage.repository import StorageRepository
from backend.strategy.e4_d1_ema200_coordinator import E4D1EMA200SignalCoordinator
from backend.strategy.schemas import SignalDecision, SignalDirection


def _build_uptrend_h1_bars(count: int = 260, start_px: float = 2400.0) -> list[Candle]:
    start_ts = datetime(2026, 10, 1, 0, 0, tzinfo=timezone.utc)
    bars: list[Candle] = []
    px = start_px
    for i in range(count):
        ts = start_ts + timedelta(hours=i)
        # Gentle steady uptrend with small pullbacks and a fresh 20-bar breakout on the final bar
        if i == count - 1:
            op = px
            cl = px + 18.0
            hi = cl + 2.0
            lo = op - 1.0
        elif i >= count - 6:
            # Sideways consolidation below recent high before breakout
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


def _build_uptrend_d1_bars(count: int = 230, start_px: float = 2100.0) -> list[SimpleNamespace]:
    base_day = datetime(2026, 1, 1, tzinfo=timezone.utc)
    bars = []
    for i in range(count):
        d = (base_day + timedelta(days=i)).strftime("%Y-%m-%d")
        cl = start_px + i * 2.0
        bars.append(SimpleNamespace(date_utc=d, high=cl + 5.0, low=cl - 5.0, close=cl))
    return bars


@pytest.mark.asyncio
async def test_e4_coordinator_unpacks_sl_tp_entry_and_trailing_correctly():
    buf = CandleRingBuffer(capacity=1000)
    fm = FeedMonitor()
    coord = E4D1EMA200SignalCoordinator(
        buffer=buf,
        feed_monitor=fm,
        symbol="XAUUSD",
        require_warmup=True,
        min_warmup_bars=200,
    )

    h1_bars = _build_uptrend_h1_bars(260)
    # Ensure final bar falls inside 07-19 UTC session
    final_ts = datetime(2026, 10, 15, 14, 0, tzinfo=timezone.utc)
    h1_bars[-1] = h1_bars[-1].model_copy(update={"timestamp_utc": final_ts})
    for b in h1_bars:
        buf.add_candle(b)

    d1_bars = _build_uptrend_d1_bars(230)
    seeded = coord.seed_htf_history(h1_bars=h1_bars[:-1], d1_bars=d1_bars, now_utc=final_ts + timedelta(hours=1))
    assert seeded["h4_bars"] >= 50
    assert seeded["d1_bars"] >= 200

    # Mock ONLINE quote at final bar close (fresh provider timestamp for FeedMonitor)
    now_live = datetime.now(timezone.utc)
    bid_px = h1_bars[-1].close
    ask_px = round(bid_px + 0.20, 2)
    q = PriceQuote(
        symbol="XAUUSD",
        bid=bid_px,
        ask=ask_px,
        timestamp_utc=now_live,
        provider_timestamp_utc=now_live,
        feed_status=FeedStatus.ONLINE,
        is_stale=False,
        source=PROVENANCE_LIVE_MASSIVE,
    )
    await fm.process_incoming_quote(q)

    decision = await coord.evaluate_on_h1_candle(
        h1_candle=h1_bars[-1],
        current_time_utc=now_live,
    )

    assert decision.final_direction == SignalDirection.BUY
    assert decision.suggested_entry_price == pytest.approx(ask_px)
    assert decision.suggested_sl_price is not None
    assert decision.suggested_tp_price is not None
    # Verify tuple unpacking fix: SL < Entry < TP (previously SL got TP and TP got ATR!)
    assert decision.suggested_sl_price < decision.suggested_entry_price < decision.suggested_tp_price
    assert decision.suggested_tp_price - decision.suggested_entry_price > 50.0  # 20x H1 ATR ceiling
    assert decision.breakeven_trigger_distance is not None and decision.breakeven_trigger_distance > 0.0
    assert decision.trail_distance is not None and decision.trail_distance > 0.0


@pytest.mark.asyncio
async def test_e4_coordinator_reports_missing_d1_warmup_and_blocks_on_offline_news():
    buf = CandleRingBuffer(capacity=1000)
    fm = FeedMonitor()
    news_filter = EconomicNewsFilter(provider=FinnhubCalendarAdapter(api_key=""))
    coord = E4D1EMA200SignalCoordinator(
        buffer=buf,
        feed_monitor=fm,
        symbol="XAUUSD",
        require_warmup=True,
        min_warmup_bars=200,
        news_filter=news_filter,
    )

    h1_bars = _build_uptrend_h1_bars(210)
    for b in h1_bars:
        buf.add_candle(b)

    last_ts = h1_bars[-1].timestamp_utc
    q = PriceQuote(
        symbol="XAUUSD",
        bid=h1_bars[-1].close,
        ask=h1_bars[-1].close + 0.20,
        timestamp_utc=last_ts,
        provider_timestamp_utc=last_ts,
        feed_status=FeedStatus.ONLINE,
        is_stale=False,
        source=PROVENANCE_LIVE_MASSIVE,
    )
    await fm.process_incoming_quote(q)

    decision = await coord.evaluate_on_h1_candle(h1_bars[-1], current_time_utc=last_ts)
    assert decision.final_direction == SignalDirection.NO_TRADE
    assert any(r.startswith("INSUFFICIENT_D1_WARMUP:") for r in decision.rejection_reasons)
    assert any(r.startswith("MACRO_NEWS_BLOCKED:") for r in decision.rejection_reasons)


@pytest.mark.asyncio
async def test_paper_broker_atr_trail_1r_buy_and_sell_with_restart_recovery(tmp_path):
    db_file = str(tmp_path / "e4_trailing_test.db")
    db = DatabaseManager(db_file)
    await db.connect()
    try:
        repo = StorageRepository(db)
        cb = PersistentCircuitBreakerManager(repo)
        spec = XAUUSD_SPEC_UNVERIFIED
        rm = RiskManager(repo, cb, spec)
        pb = PaperBroker(repo, rm, spec)

        t0 = datetime(2026, 10, 15, 14, 0, tzinfo=timezone.utc)
        q_open = PriceQuote(
            symbol="XAUUSD",
            bid=2600.00,
            ask=2600.20,
            timestamp_utc=t0,
            provider_timestamp_utc=t0,
            feed_status=FeedStatus.ONLINE,
            is_stale=False,
            source=PROVENANCE_LIVE_MASSIVE,
        )
        decision = SignalDecision(
            decision_id="dec-trail-buy",
            timestamp_utc=t0,
            symbol="XAUUSD",
            final_direction=SignalDirection.BUY,
            candidate_direction=SignalDirection.BUY,
            feed_status=FeedStatus.ONLINE,
            suggested_entry_price=2600.20,
            suggested_sl_price=2590.20,
            suggested_tp_price=2700.20,
            breakeven_trigger_distance=10.0,
            trail_distance=10.0,
            idempotency_key="idemp-trail-buy",
        )
        bridge = ExecutionBridge(rm, pb)
        res = await bridge.process_signal(decision, q_open, account_equity=10000.0)
        assert res is not None and res.success is True
        pos = pb.active_position
        assert pos is not None
        entry_px = pos.entry_price  # ~2600.25 (Ask + 5pt slippage)
        assert pos.sl_price == pytest.approx(2590.20)

        # Move up +5.0 (< 1R = 10.0): SL must NOT trail yet
        q_mid = PriceQuote(
            symbol="XAUUSD",
            bid=entry_px + 5.0,
            ask=entry_px + 5.2,
            timestamp_utc=t0 + timedelta(minutes=5),
            provider_timestamp_utc=t0 + timedelta(minutes=5),
            feed_status=FeedStatus.ONLINE,
            is_stale=False,
            source=PROVENANCE_LIVE_MASSIVE,
        )
        assert await pb.update_price(q_mid) is None
        assert pb.active_position.sl_price == pytest.approx(2590.20)

        # Move up +15.0 (>= 1R = 10.0): SL ratchets to max(entry, peak - 10.0) = entry + 5.0
        peak_bid = round(entry_px + 15.0, 2)
        q_peak = PriceQuote(
            symbol="XAUUSD",
            bid=peak_bid,
            ask=round(peak_bid + 0.20, 2),
            timestamp_utc=t0 + timedelta(minutes=15),
            provider_timestamp_utc=t0 + timedelta(minutes=15),
            feed_status=FeedStatus.ONLINE,
            is_stale=False,
            source=PROVENANCE_LIVE_MASSIVE,
        )
        assert await pb.update_price(q_peak) is None
        expected_sl = round(peak_bid - 10.0, 2)
        assert pb.active_position.sl_price == pytest.approx(expected_sl)
        assert expected_sl > entry_px

        # Simulate daemon restart: disconnect & reconnect SQLite, recover position
        await db.disconnect()
        db2 = DatabaseManager(db_file)
        await db2.connect()
        try:
            repo2 = StorageRepository(db2)
            cb2 = PersistentCircuitBreakerManager(repo2)
            rm2 = RiskManager(repo2, cb2, spec)
            pb2 = PaperBroker(repo2, rm2, spec)
            recovered = await pb2.recover_state_on_startup()
            assert recovered is not None
            assert recovered.sl_price == pytest.approx(expected_sl)
            assert recovered.trail_distance == pytest.approx(10.0)
            assert recovered.breakeven_trigger_distance == pytest.approx(10.0)

            # Pullback hits trailed SL -> closes profitably!
            q_hit = PriceQuote(
                symbol="XAUUSD",
                bid=expected_sl - 0.10,
                ask=expected_sl + 0.10,
                timestamp_utc=t0 + timedelta(minutes=30),
                provider_timestamp_utc=t0 + timedelta(minutes=30),
                feed_status=FeedStatus.ONLINE,
                is_stale=False,
                source=PROVENANCE_LIVE_MASSIVE,
            )
            close_res = await pb2.update_price(q_hit)
            assert close_res is not None
            assert close_res.exit_reason == ExitReason.STOP_LOSS
            assert close_res.realized_pnl > 0.0
        finally:
            await db2.disconnect()
    finally:
        if db._conn is not None:
            await db.disconnect()


def test_daemon_wires_e4_strategy_flag_and_lookback(tmp_path):
    daemon = PaperSimulationDaemon(
        db_path=str(tmp_path / "e4_daemon.db"),
        provider=ReplayMarketDataAdapter(),
        strategy_name="e4_d1_ema200",
        telemetry_path=str(tmp_path / "tel.json"),
        warmup_cache_path=str(tmp_path / "warmup.json"),
    )
    assert isinstance(daemon.strategy_coordinator, E4D1EMA200SignalCoordinator)
    assert daemon.backfill_lookback_days == 21

    # Verify CLI main() passes --strategy into PaperSimulationDaemon
    import backend.daemon.paper_runner as pr

    captured = {}

    class DummyDaemon:
        def __init__(self, **kwargs):
            captured.update(kwargs)

        async def run_forever(self, duration_sec=0.0):
            return None

    with patch.object(pr, "PaperSimulationDaemon", DummyDaemon), patch(
        "sys.argv", ["paper_runner.py", "--provider", "replay", "--strategy", "e4_d1_ema200"]
    ):
        pr.main()

    assert captured.get("strategy_name") == "e4_d1_ema200"


@pytest.mark.asyncio
async def test_api_endpoints_reflect_e4_strategy_when_active(tmp_path):
    from fastapi.testclient import TestClient
    from backend.api.app import app
    from backend.api.dependencies import SystemStateContainer

    db_file = str(tmp_path / "e4_api.db")
    db = DatabaseManager(db_file)
    await db.connect()
    try:
        repo = StorageRepository(db)
        cb = PersistentCircuitBreakerManager(repo)
        spec = XAUUSD_SPEC_UNVERIFIED
        rm = RiskManager(repo, cb, spec)
        pb = PaperBroker(repo, rm, spec)
        fm = FeedMonitor()
        buf = CandleRingBuffer(capacity=500)
        coord = E4D1EMA200SignalCoordinator(buffer=buf, feed_monitor=fm)
        coord.seed_htf_history(h1_bars=_build_uptrend_h1_bars(260), d1_bars=_build_uptrend_d1_bars(230))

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
        assert st["strategy_name"] == "E4_PLUS_D1_EMA200"
        assert st["confirmation_timeframe"] == "H4+D1"
        assert st["htf_alignment"]["h4_warmed_up"] is True
        assert st["htf_alignment"]["d1_warmed_up"] is True

        cfg = client.get("/api/config/readonly").json()
        assert cfg["active_strategy"] == "E4_PLUS_D1_EMA200"
        assert cfg["e4_d1_ema200_frozen"]["exit_mode"] == "ATR_TRAIL_1R"

        hb = client.get("/api/analytics/historical-baseline").json()
        assert hb["available"] is True
        assert hb["e4_d1_ema200_summary"]["total_trades_17_25"] == 380
    finally:
        app.state.system_container = None
        await db.disconnect()


@pytest.mark.asyncio
async def test_audited_mt5_official_observation_opt_in_keeps_sifting_locked(tmp_path):
    from backend.observation.models import (
        ObservationConfig,
        ObservationDailySummary,
        ObservationDayStatus,
        PROVENANCE_MT5_READ_ONLY_TICK_FEED,
        PROVENANCE_SIFTINGIO_INDICATIVE_SPOT,
    )
    from backend.observation.tracker import (
        ContaminatedObservationDataError,
        ObservationLifecycleTracker,
    )

    cfg = ObservationConfig(allow_mt5_readonly_feed=True)
    assert cfg.allow_sifting_indicative_spot is False
    tracker = ObservationLifecycleTracker(db_path=str(tmp_path / "mt5_optin.db"), config=cfg)
    await tracker.initialize()

    # Exact MT5_READ_ONLY_TICK_FEED counts when explicitly opted in
    ok_day = ObservationDailySummary(
        calendar_date_utc="2026-12-02",
        observation_day_index=1,
        calendar_day_number=1,
        status=ObservationDayStatus.VALID_OBSERVATION_DAY,
        feed_status="ONLINE",
        valid_quotes_count=321493,
        m1_candles_count=1379,
        h1_candles_count=21,
        data_source=PROVENANCE_MT5_READ_ONLY_TICK_FEED,
        is_valid_for_60d_goal=True,
    )
    await tracker.record_daily_summary(ok_day)
    lc = await tracker.get_lifecycle_summary()
    assert lc.valid_observation_days == 1

    # SiftingIO and generic mt5_mock still fail closed
    for bad in (PROVENANCE_SIFTINGIO_INDICATIVE_SPOT, "mt5_mock", "replay"):
        with pytest.raises(ContaminatedObservationDataError):
            await tracker.record_daily_summary(
                ok_day.model_copy(update={"calendar_date_utc": "2026-12-03", "data_source": bad})
            )
