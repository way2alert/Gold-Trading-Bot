import pytest
from datetime import datetime, timezone, timedelta
from backend.core.types import Candle, CandleTimeframe, FeedStatus
from backend.market_data.buffer import CandleRingBuffer
from backend.market_data.feed_monitor import FeedMonitor
from backend.macro.mock_adapter import MockEconomicCalendarAdapter
from backend.macro.news_filter import EconomicNewsFilter
from backend.macro.schemas import ImpactLevel
from backend.strategy.schemas import (
    SignalDirection,
    AIVerdictStatus,
    MarketRegime
)
from backend.strategy.ai_filter import GeminiAIFilter
from backend.strategy.engine import SignalEngineCoordinator
from backend.tests.unit.test_gemini_ai_filter import MockGeminiClient


def populate_buffer_with_bullish_candles(buffer: CandleRingBuffer, base_time: datetime):
    """Fills buffer with enough candles to warm up EMA200 across H1, M15, M5 in a healthy uptrend."""
    # H1: 210 candles from 2500 to 2680
    for i in range(210):
        c = 2500.0 + (i * 0.85)
        buffer.add_candle(Candle(
            symbol="XAUUSD", timeframe=CandleTimeframe.H1,
            timestamp_utc=base_time + timedelta(hours=i),
            open=c - 1.0, high=c + 2.0, low=c - 2.0, close=c, volume=100.0, is_closed=True
        ))
    # M15: 210 candles from 2600 to 2680
    for i in range(210):
        c = 2600.0 + (i * 0.35)
        buffer.add_candle(Candle(
            symbol="XAUUSD", timeframe=CandleTimeframe.M15,
            timestamp_utc=base_time + timedelta(minutes=15 * i),
            open=c - 0.5, high=c + 1.5, low=c - 1.0, close=c, volume=50.0, is_closed=True
        ))
    # M5: 210 candles in balanced uptrend with pullbacks to avoid RSI 100 exhaustion
    closes = []
    price = 2630.0
    for i in range(210):
        cycle = [0.55, -0.32, 0.50, -0.25]
        step = cycle[i % 4]
        if i >= 208:
            step += 0.15
        price += step
        closes.append(price)

    for i, c in enumerate(closes):
        buffer.add_candle(Candle(
            symbol="XAUUSD", timeframe=CandleTimeframe.M5,
            timestamp_utc=base_time + timedelta(minutes=5 * i),
            open=c - 0.2, high=c + 0.8, low=c - 0.4, close=c, volume=25.0, is_closed=True
        ))


@pytest.mark.asyncio
async def test_coordinator_end_to_end_confirmed_buy():
    """Verify complete end-to-end flow: Deterministic BUY -> Gemini Confirm -> Actionable BUY Signal."""
    buffer = CandleRingBuffer(capacity=300)
    base_time = datetime(2026, 11, 23, 0, 0, 0, tzinfo=timezone.utc)
    populate_buffer_with_bullish_candles(buffer, base_time)

    feed_monitor = FeedMonitor()
    feed_monitor._status = FeedStatus.ONLINE

    calendar = MockEconomicCalendarAdapter()
    news_filter = EconomicNewsFilter(provider=calendar)

    mock_ai = MockGeminiClient(
        verdict="CONFIRM",
        market_regime=MarketRegime.TRENDING_BULLISH,
        structural_alignment_ok=True,
        qualitative_notes="Clean multi-timeframe alignment."
    )
    ai_filter = GeminiAIFilter(mock_client=mock_ai)

    coordinator = SignalEngineCoordinator(
        buffer=buffer,
        feed_monitor=feed_monitor,
        news_filter=news_filter,
        ai_filter=ai_filter
    )

    decision = await coordinator.evaluate_latest_bars()

    assert decision.candidate_direction == SignalDirection.BUY
    assert decision.ai_verdict.status == AIVerdictStatus.CONFIRMED
    assert decision.final_direction == SignalDirection.BUY
    assert decision.is_actionable_signal is True
    assert decision.suggested_entry_price is not None
    assert decision.suggested_sl_price is not None
    assert decision.suggested_tp_price is not None


@pytest.mark.asyncio
async def test_coordinator_gemini_veto_reverts_to_no_trade():
    """Verify that Gemini AI veto reverts a deterministic BUY candidate to NO_TRADE."""
    buffer = CandleRingBuffer(capacity=300)
    base_time = datetime(2026, 11, 23, 0, 0, 0, tzinfo=timezone.utc)
    populate_buffer_with_bullish_candles(buffer, base_time)

    feed_monitor = FeedMonitor()
    feed_monitor._status = FeedStatus.ONLINE

    calendar = MockEconomicCalendarAdapter()
    news_filter = EconomicNewsFilter(provider=calendar)

    mock_ai = MockGeminiClient(
        verdict="REJECT",
        market_regime=MarketRegime.HIGH_VOLATILITY_ANOMALY,
        structural_alignment_ok=False,
        rejection_reasons=["Impending order-block liquidity grab detected."]
    )
    ai_filter = GeminiAIFilter(mock_client=mock_ai)

    coordinator = SignalEngineCoordinator(
        buffer=buffer,
        feed_monitor=feed_monitor,
        news_filter=news_filter,
        ai_filter=ai_filter
    )

    decision = await coordinator.evaluate_latest_bars()

    assert decision.candidate_direction == SignalDirection.BUY
    assert decision.ai_verdict.status == AIVerdictStatus.REJECTED
    # Final direction must be suppressed to NO_TRADE!
    assert decision.final_direction == SignalDirection.NO_TRADE
    assert decision.is_actionable_signal is False
    assert any("Impending order-block" in r for r in decision.rejection_reasons)


@pytest.mark.asyncio
async def test_coordinator_duplicate_signal_prevention():
    """Verify that multiple evaluations on the same completed M5 candle are deduplicated."""
    buffer = CandleRingBuffer(capacity=300)
    base_time = datetime(2026, 11, 23, 0, 0, 0, tzinfo=timezone.utc)
    populate_buffer_with_bullish_candles(buffer, base_time)

    feed_monitor = FeedMonitor()
    feed_monitor._status = FeedStatus.ONLINE
    calendar = MockEconomicCalendarAdapter()
    news_filter = EconomicNewsFilter(provider=calendar)
    ai_filter = GeminiAIFilter(mock_client=MockGeminiClient())

    coordinator = SignalEngineCoordinator(
        buffer=buffer,
        feed_monitor=feed_monitor,
        news_filter=news_filter,
        ai_filter=ai_filter
    )

    # First evaluation generates signal
    d1 = await coordinator.evaluate_latest_bars()
    assert d1.candidate_direction == SignalDirection.BUY
    assert d1.final_direction == SignalDirection.BUY

    # Second evaluation on the same M5 bar must be blocked by deduplication
    d2 = await coordinator.evaluate_latest_bars()
    assert d2.final_direction == SignalDirection.NO_TRADE
    assert any("Duplicate evaluation prevented" in r for r in d2.rejection_reasons)


@pytest.mark.asyncio
async def test_coordinator_news_blackout_overrides_bullish_setup():
    """Verify that an active macroeconomic blackout halts signal before sending to Gemini."""
    buffer = CandleRingBuffer(capacity=300)
    base_time = datetime(2026, 11, 23, 0, 0, 0, tzinfo=timezone.utc)
    populate_buffer_with_bullish_candles(buffer, base_time)

    feed_monitor = FeedMonitor()
    feed_monitor._status = FeedStatus.ONLINE

    # Inject NFP event scheduled 10 minutes from now
    now_utc = datetime(2026, 11, 23, 17, 25, 0, tzinfo=timezone.utc)
    calendar = MockEconomicCalendarAdapter()
    calendar.add_event(
        event_id="nfp_test",
        title="Non-Farm Payrolls",
        scheduled_time_utc=now_utc + timedelta(minutes=10),
        country="USD",
        impact=ImpactLevel.HIGH
    )
    news_filter = EconomicNewsFilter(provider=calendar)
    await news_filter.refresh_calendar(now_utc)

    ai_filter = GeminiAIFilter(mock_client=MockGeminiClient())

    coordinator = SignalEngineCoordinator(
        buffer=buffer,
        feed_monitor=feed_monitor,
        news_filter=news_filter,
        ai_filter=ai_filter
    )

    decision = await coordinator.evaluate_latest_bars(current_time_utc=now_utc)

    # Must be blocked by news filter
    assert decision.candidate_direction == SignalDirection.NO_TRADE
    assert decision.final_direction == SignalDirection.NO_TRADE
    assert decision.ai_verdict.status == AIVerdictStatus.SKIPPED
    assert any("Macroeconomic filter lockout" in r for r in decision.rejection_reasons)
