import pytest
from datetime import datetime, timezone, timedelta

from backend.config.instrument_specs import XAUUSD_SPEC_UNVERIFIED
from backend.core.types import FeedStatus, PriceQuote, Candle, CandleTimeframe
from backend.macro.schemas import ImpactLevel, CalendarStatus, NewsFilterDecision
from backend.macro.mock_adapter import MockEconomicCalendarAdapter
from backend.macro.finnhub_adapter import FinnhubCalendarAdapter
from backend.macro.news_filter import EconomicNewsFilter
from backend.market_data.buffer import CandleRingBuffer
from backend.market_data.feed_monitor import FeedMonitor
from backend.market_data.replay_adapter import ReplayMarketDataAdapter
from backend.indicators.schemas import IndicatorSnapshot
from backend.strategy.schemas import SignalDirection, SignalDecision
from backend.strategy.htf_candidate import HTFRulesEngine
from backend.strategy.candidate_c_coordinator import CandidateCSignalCoordinator, CANDIDATE_C_FROZEN_CONFIG
from backend.broker.execution_bridge import ExecutionBridge
from backend.broker.paper_broker import PaperBroker
from backend.risk.circuit_breaker import PersistentCircuitBreakerManager
from backend.risk.manager import RiskManager
from backend.storage.database import DatabaseManager
from backend.storage.repository import StorageRepository
from backend.storage.models import ExitReason
from backend.daemon.paper_runner import PaperSimulationDaemon


def _populate_bullish_candidate_c_history(buffer: CandleRingBuffer, end_h1_time: datetime, bars: int = 220) -> Candle:
    """Builds steady uptrend H1 + M15 candles producing a valid Candidate C BUY setup."""
    start_h1 = end_h1_time - timedelta(hours=bars - 1)
    last_h1 = None
    price = 2500.0
    for i in range(bars):
        price += 0.90
        ts = start_h1 + timedelta(hours=i)
        c = Candle(
            symbol="XAUUSD",
            timeframe=CandleTimeframe.H1,
            timestamp_utc=ts,
            open=price - 0.6,
            high=price + 1.5,
            low=price - 1.5,
            close=price,
            volume=100.0,
            is_closed=True,
        )
        buffer.add_candle(c)
        last_h1 = c

    start_m15 = end_h1_time - timedelta(hours=bars - 1)
    total_m15 = bars * 4
    m15_price = 2500.0
    for i in range(total_m15):
        m15_price += 0.225
        buffer.add_candle(
            Candle(
                symbol="XAUUSD",
                timeframe=CandleTimeframe.M15,
                timestamp_utc=start_m15 + timedelta(minutes=15 * i),
                open=m15_price - 0.3,
                high=m15_price + 0.8,
                low=m15_price - 0.8,
                close=m15_price,
                volume=25.0,
                is_closed=True,
            )
        )
    return last_h1


def _make_bullish_snapshots(ts: datetime) -> tuple[IndicatorSnapshot, IndicatorSnapshot]:
    m15 = IndicatorSnapshot(
        symbol="XAUUSD",
        timeframe=CandleTimeframe.M15,
        timestamp_utc=ts,
        close=2700.0,
        ema_20=2698.0,
        ema_50=2692.0,
        ema_200=2680.0,
        rsi_14=56.0,
        macd_line=1.2,
        macd_signal=0.8,
        macd_hist=0.4,
        atr_14=3.0,
        adx_14=28.0,
    )
    h1 = IndicatorSnapshot(
        symbol="XAUUSD",
        timeframe=CandleTimeframe.H1,
        timestamp_utc=ts,
        close=2700.0,
        ema_20=2695.0,
        ema_50=2688.0,
        ema_200=2650.0,
        rsi_14=58.0,
        macd_line=2.1,
        macd_signal=1.5,
        macd_hist=0.6,
        atr_14=6.0,
        adx_14=30.0,
    )
    return m15, h1


def test_htf_rules_engine_blocks_when_news_decision_disallows_trade():
    ts = datetime(2026, 12, 4, 13, 30, 0, tzinfo=timezone.utc)
    m15, h1 = _make_bullish_snapshots(ts)

    # Clear news -> BUY
    clear_news = NewsFilterDecision(
        can_open_new_trade=True,
        allow_position_management=True,
        is_in_blackout=False,
        reason="Clear",
        calendar_status=CalendarStatus.ONLINE,
    )
    res_clear = HTFRulesEngine.evaluate(
        snap_macro=m15,
        snap_signal=h1,
        current_time_utc=ts,
        config=CANDIDATE_C_FROZEN_CONFIG,
        feed_status=FeedStatus.ONLINE,
        signal_bid=2700.0,
        signal_ask=2700.30,
        signal_spread_usd=0.30,
        news_decision=clear_news,
    )
    assert res_clear.candidate_direction == SignalDirection.BUY

    # Blackout -> NO_TRADE even with identical bullish snapshots
    blocked_news = NewsFilterDecision(
        can_open_new_trade=False,
        allow_position_management=True,
        is_in_blackout=True,
        reason="High-impact USD blackout: NFP",
        calendar_status=CalendarStatus.ONLINE,
    )
    res_blocked = HTFRulesEngine.evaluate(
        snap_macro=m15,
        snap_signal=h1,
        current_time_utc=ts,
        config=CANDIDATE_C_FROZEN_CONFIG,
        feed_status=FeedStatus.ONLINE,
        signal_bid=2700.0,
        signal_ask=2700.30,
        signal_spread_usd=0.30,
        news_decision=blocked_news,
    )
    assert res_blocked.candidate_direction == SignalDirection.NO_TRADE
    assert any(r.rule_name == "Macroeconomic News Blackout" and not r.passed for r in res_blocked.rule_outcomes)


@pytest.mark.asyncio
async def test_candidate_c_coordinator_defaults_fail_closed_and_blocks_blackout(monkeypatch):
    monkeypatch.delenv("FINNHUB_API_KEY", raising=False)
    from backend.config.settings import settings
    monkeypatch.setattr(settings, "FINNHUB_API_KEY", "", raising=False)

    now_utc = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    buf = CandleRingBuffer(capacity=1000)
    last_h1 = _populate_bullish_candidate_c_history(buf, now_utc)
    fm = FeedMonitor()
    await fm.process_incoming_quote(
        PriceQuote(
            symbol="XAUUSD",
            bid=2698.0,
            ask=2698.25,
            timestamp_utc=datetime.now(timezone.utc),
            provider_timestamp_utc=datetime.now(timezone.utc),
            source="test",
            feed_status=FeedStatus.ONLINE,
        )
    )

    # 1. Default coordinator without Finnhub key -> fails closed (OFFLINE)
    default_coord = CandidateCSignalCoordinator(
        buffer=buf,
        feed_monitor=fm,
        htf_config=CANDIDATE_C_FROZEN_CONFIG,
    )
    assert isinstance(default_coord.news_filter.provider, FinnhubCalendarAdapter)
    dec_default = await default_coord.evaluate_on_h1_candle(last_h1, current_time_utc=now_utc)
    assert dec_default.final_direction == SignalDirection.NO_TRADE
    assert dec_default.news_filter_decision is not None
    assert dec_default.news_filter_decision.can_open_new_trade is False
    assert dec_default.news_filter_decision.calendar_status == CalendarStatus.OFFLINE

    # 2. Online calendar during NFP blackout -> NO_TRADE
    nfp_time = now_utc + timedelta(minutes=30)
    cal = MockEconomicCalendarAdapter()
    cal.set_last_successful_sync(now_utc)
    cal.add_event(
        event_id="nfp-1",
        title="Non-Farm Payrolls",
        scheduled_time_utc=nfp_time,
        country="USD",
        impact=ImpactLevel.HIGH,
    )
    nf = EconomicNewsFilter(provider=cal, pre_event_blackout_minutes=30, post_event_blackout_minutes=30)
    await nf.refresh_calendar(now_utc)

    coord = CandidateCSignalCoordinator(
        buffer=buf,
        feed_monitor=fm,
        htf_config=CANDIDATE_C_FROZEN_CONFIG,
        news_filter=nf,
    )
    # Evaluation 20m before NFP -> blocked
    t_blackout = nfp_time - timedelta(minutes=20)
    dec_blackout = await coord.evaluate_on_h1_candle(last_h1, current_time_utc=t_blackout)
    assert dec_blackout.final_direction == SignalDirection.NO_TRADE
    assert dec_blackout.news_filter_decision is not None
    assert dec_blackout.news_filter_decision.is_in_blackout is True

    # 3. Evaluation outside blackout (1 hour before NFP) -> permits strategy evaluation cleanly
    t_clear = nfp_time - timedelta(minutes=60)
    dec_clear = await coord.evaluate_on_h1_candle(last_h1, current_time_utc=t_clear, force_recheck=True)
    assert dec_clear.news_filter_decision is not None
    assert dec_clear.news_filter_decision.can_open_new_trade is True


@pytest.mark.asyncio
async def test_execution_bridge_cannot_be_bypassed_by_forged_decision(tmp_path):
    """
    Even if an alternate caller hands ExecutionBridge a forged actionable SignalDecision
    (with news_filter_decision=None), ExecutionBridge still evaluates self.news_filter fail-closed.
    """
    db = DatabaseManager(str(tmp_path / "bridge_test.db"))
    await db.connect()
    try:
        repo = StorageRepository(db)
        cb = PersistentCircuitBreakerManager(repo)
        await cb.recover_on_boot()
        rm = RiskManager(repo, cb, XAUUSD_SPEC_UNVERIFIED)
        pb = PaperBroker(repo, rm, XAUUSD_SPEC_UNVERIFIED)

        cal = MockEconomicCalendarAdapter()
        cal.set_status(CalendarStatus.OFFLINE)
        nf = EconomicNewsFilter(provider=cal)
        bridge = ExecutionBridge(rm, pb, news_filter=nf)

        now = datetime.now(timezone.utc)
        forged_decision = SignalDecision(
            decision_id="forged-1",
            timestamp_utc=now,
            symbol="XAUUSD",
            final_direction=SignalDirection.BUY,
            candidate_direction=SignalDirection.BUY,
            feed_status=FeedStatus.ONLINE,
            suggested_entry_price=2680.25,
            suggested_sl_price=2665.0,
            suggested_tp_price=2710.0,
            news_filter_decision=None,
            idempotency_key="idemp-forged-1",
        )
        quote = PriceQuote(
            symbol="XAUUSD",
            bid=2680.0,
            ask=2680.25,
            timestamp_utc=now,
            provider_timestamp_utc=now,
            source="test",
            feed_status=FeedStatus.ONLINE,
        )

        res = await bridge.process_signal(forged_decision, quote, 10000.0)
        assert res is not None
        assert res.success is False
        assert "news filter" in res.message.lower()
        assert pb.active_position is None
    finally:
        await db.disconnect()


@pytest.mark.asyncio
async def test_paper_daemon_blocks_new_entry_on_outage_but_manages_open_sl_tp(tmp_path):
    """
    End-to-end daemon test verifying asymmetric fail-closed safety:
    1. Open a paper position when calendar is ONLINE & clear.
    2. Calendar goes OFFLINE -> new signal is blocked fail-closed.
    3. Incoming market tick hitting TP STILL closes the existing open position cleanly.
    """
    test_db = str(tmp_path / "daemon_news.db")
    telemetry_file = str(tmp_path / "daemon_news_telemetry.json")
    cal = MockEconomicCalendarAdapter()
    nf = EconomicNewsFilter(provider=cal)
    provider = ReplayMarketDataAdapter(symbol="XAUUSD")

    daemon = PaperSimulationDaemon(
        db_path=test_db,
        provider=provider,
        require_warmup=False,
        telemetry_path=telemetry_file,
        news_filter=nf,
    )
    await daemon.start()
    try:
        assert daemon.strategy_coordinator.news_filter is daemon.news_filter
        assert daemon.execution_bridge.news_filter is daemon.news_filter

        now = datetime.now(timezone.utc)
        open_decision = SignalDecision(
            decision_id="open-1",
            timestamp_utc=now,
            symbol="XAUUSD",
            final_direction=SignalDirection.BUY,
            candidate_direction=SignalDirection.BUY,
            feed_status=FeedStatus.ONLINE,
            suggested_entry_price=2680.25,
            suggested_sl_price=2665.0,
            suggested_tp_price=2710.0,
            idempotency_key="idemp-open-1",
        )
        open_quote = PriceQuote(
            symbol="XAUUSD",
            bid=2680.0,
            ask=2680.25,
            timestamp_utc=now,
            provider_timestamp_utc=now,
            source="replay",
            feed_status=FeedStatus.ONLINE,
        )
        res_open = await daemon.execution_bridge.process_signal(open_decision, open_quote, 10000.0)
        assert res_open.success is True
        pos_id = res_open.position.position_id

        # Simulate sudden Finnhub outage
        cal.set_status(CalendarStatus.OFFLINE)

        # Any new entry attempt fails closed
        second_decision = SignalDecision(
            decision_id="blocked-2",
            timestamp_utc=now + timedelta(minutes=1),
            symbol="XAUUSD",
            final_direction=SignalDirection.BUY,
            candidate_direction=SignalDirection.BUY,
            feed_status=FeedStatus.ONLINE,
            suggested_entry_price=2685.25,
            suggested_sl_price=2670.0,
            suggested_tp_price=2715.0,
            idempotency_key="idemp-blocked-2",
        )
        res_blocked = await daemon.execution_bridge.process_signal(second_decision, open_quote, 10000.0)
        assert res_blocked is not None
        assert res_blocked.success is False
        assert "news filter" in res_blocked.message.lower()

        # Existing position TP management MUST still succeed during calendar outage
        tp_now = datetime.now(timezone.utc)
        tp_quote = PriceQuote(
            symbol="XAUUSD",
            bid=2710.5,
            ask=2710.75,
            timestamp_utc=tp_now,
            provider_timestamp_utc=tp_now,
            source="replay",
            feed_status=FeedStatus.ONLINE,
        )
        await daemon.on_price_quote(tp_quote)
        assert daemon.paper_broker.active_position is None
        closed_records = await daemon.repo.get_all_positions()
        assert len(closed_records) == 1
        assert closed_records[0].position_id == pos_id
        assert closed_records[0].exit_reason == ExitReason.TAKE_PROFIT
    finally:
        if daemon.is_running:
            await daemon.stop()
