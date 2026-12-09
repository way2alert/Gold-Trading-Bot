import pytest
from datetime import datetime, timezone
from backend.core.types import FeedStatus, CandleTimeframe
from backend.indicators.schemas import IndicatorSnapshot
from backend.macro.schemas import NewsFilterDecision, CalendarStatus
from backend.strategy.schemas import SignalDirection
from backend.strategy.deterministic import DeterministicRuleEngine


def make_snapshot(
    timeframe: CandleTimeframe,
    close: float,
    ema_20: float = 2650.0,
    ema_50: float = 2640.0,
    ema_200: float = 2600.0,
    rsi_14: float = 55.0,
    macd_line: float = 1.5,
    macd_signal: float = 1.0,
    macd_hist: float = 0.5,
    atr_14: float = 4.0,
    adx_14: float = 28.0,
) -> IndicatorSnapshot:
    """Helper to create test indicator snapshots."""
    return IndicatorSnapshot(
        symbol="XAUUSD",
        timeframe=timeframe,
        timestamp_utc=datetime(2026, 11, 23, 14, 0, 0, tzinfo=timezone.utc),
        close=close,
        ema_20=ema_20,
        ema_50=ema_50,
        ema_200=ema_200,
        rsi_14=rsi_14,
        macd_line=macd_line,
        macd_signal=macd_signal,
        macd_hist=macd_hist,
        atr_14=atr_14,
        adx_14=adx_14,
        candle_count=210,
        is_warmed_up=True
    )


def test_deterministic_buy_setup_all_pass():
    """Verify clean multi-timeframe BUY candidate when all rules pass."""
    h1 = make_snapshot(CandleTimeframe.H1, close=2680.0, ema_200=2620.0)      # H1 Bullish
    m15 = make_snapshot(CandleTimeframe.M15, close=2675.0, ema_200=2640.0)    # M15 Bullish
    m5 = make_snapshot(                                                        # M5 Bullish
        CandleTimeframe.M5,
        close=2670.0,
        ema_20=2668.0,
        ema_50=2660.0,
        rsi_14=58.0,
        macd_line=1.2,
        macd_signal=0.8,
        macd_hist=0.4,
        atr_14=3.5,
        adx_14=26.5
    )

    result = DeterministicRuleEngine.evaluate(h1, m15, m5, FeedStatus.ONLINE)

    assert result.candidate_direction == SignalDirection.BUY
    assert len(result.rejection_reasons) == 0
    assert result.suggested_entry_price == 2670.0
    # SL = 2670.0 - 1.5 * 3.5 = 2670 - 5.25 = 2664.75
    assert result.suggested_sl_price == 2664.75
    # TP = 2670.0 + 3.0 * 3.5 = 2670 + 10.5 = 2680.50
    assert result.suggested_tp_price == 2680.50


def test_deterministic_sell_setup_all_pass():
    """Verify clean multi-timeframe SELL candidate when all rules pass."""
    h1 = make_snapshot(CandleTimeframe.H1, close=2600.0, ema_200=2650.0)      # H1 Bearish
    m15 = make_snapshot(CandleTimeframe.M15, close=2610.0, ema_200=2640.0)    # M15 Bearish
    m5 = make_snapshot(                                                        # M5 Bearish
        CandleTimeframe.M5,
        close=2615.0,
        ema_20=2620.0,
        ema_50=2630.0,  # EMA20 < EMA50
        rsi_14=42.0,    # In [32, 55]
        macd_line=-1.2,
        macd_signal=-0.8,
        macd_hist=-0.4, # Hist < 0
        atr_14=4.0,
        adx_14=30.0
    )

    result = DeterministicRuleEngine.evaluate(h1, m15, m5, FeedStatus.ONLINE)

    assert result.candidate_direction == SignalDirection.SELL
    assert len(result.rejection_reasons) == 0
    assert result.suggested_entry_price == 2615.0
    # SL = 2615.0 + 1.5 * 4.0 = 2621.0
    assert result.suggested_sl_price == 2621.0
    # TP = 2615.0 - 3.0 * 4.0 = 2603.0
    assert result.suggested_tp_price == 2603.0


def test_conflicting_timeframes_rejects_candidate():
    """Verify that when H1 is bearish but M5 is bullish, candidate is NO_TRADE."""
    h1 = make_snapshot(CandleTimeframe.H1, close=2610.0, ema_200=2650.0)      # H1 Bearish!
    m15 = make_snapshot(CandleTimeframe.M15, close=2675.0, ema_200=2640.0)    # M15 Bullish
    m5 = make_snapshot(                                                        # M5 Bullish
        CandleTimeframe.M5,
        close=2670.0,
        ema_20=2668.0,
        ema_50=2660.0,
        rsi_14=58.0,
        macd_line=1.2,
        macd_signal=0.8,
        macd_hist=0.4,
        adx_14=26.5
    )

    result = DeterministicRuleEngine.evaluate(h1, m15, m5, FeedStatus.ONLINE)

    assert result.candidate_direction == SignalDirection.NO_TRADE
    assert any("H1 Close is below EMA200" in r for r in result.rejection_reasons)


def test_choppy_market_adx_rejection():
    """Verify that ADX < 22 rejects trade due to market chop."""
    h1 = make_snapshot(CandleTimeframe.H1, close=2680.0, ema_200=2620.0)
    m15 = make_snapshot(CandleTimeframe.M15, close=2675.0, ema_200=2640.0)
    m5 = make_snapshot(
        CandleTimeframe.M5,
        close=2670.0,
        adx_14=18.5  # Choppy market!
    )

    result = DeterministicRuleEngine.evaluate(h1, m15, m5, FeedStatus.ONLINE)

    assert result.candidate_direction == SignalDirection.NO_TRADE
    assert any("Market Choppy" in r for r in result.rejection_reasons)


def test_rsi_exhaustion_rejection():
    """Verify that extreme RSI (e.g. 75 in an uptrend) rejects candidate due to overbought exhaustion."""
    h1 = make_snapshot(CandleTimeframe.H1, close=2680.0, ema_200=2620.0)
    m15 = make_snapshot(CandleTimeframe.M15, close=2675.0, ema_200=2640.0)
    m5 = make_snapshot(
        CandleTimeframe.M5,
        close=2670.0,
        rsi_14=76.0  # Overbought exhaustion!
    )

    result = DeterministicRuleEngine.evaluate(h1, m15, m5, FeedStatus.ONLINE)

    assert result.candidate_direction == SignalDirection.NO_TRADE
    assert any("outside bullish range" in r for r in result.rejection_reasons)


def test_unwarmed_indicators_rejection():
    """Verify that missing indicators (e.g. H1 EMA200 not warmed up) returns NO_TRADE."""
    h1 = make_snapshot(CandleTimeframe.H1, close=2680.0)
    h1.ema_200 = None  # Not yet warmed up!
    m15 = make_snapshot(CandleTimeframe.M15, close=2675.0)
    m5 = make_snapshot(CandleTimeframe.M5, close=2670.0)

    result = DeterministicRuleEngine.evaluate(h1, m15, m5, FeedStatus.ONLINE)

    assert result.candidate_direction == SignalDirection.NO_TRADE
    assert any("H1 EMA200" in r for r in result.rejection_reasons)


def test_feed_offline_or_stale_precondition_rejection():
    """Verify that if feed is STALE or DEGRADED, evaluation immediately returns NO_TRADE."""
    h1 = make_snapshot(CandleTimeframe.H1, close=2680.0)
    m15 = make_snapshot(CandleTimeframe.M15, close=2675.0)
    m5 = make_snapshot(CandleTimeframe.M5, close=2670.0)

    result = DeterministicRuleEngine.evaluate(h1, m15, m5, feed_status=FeedStatus.STALE)

    assert result.candidate_direction == SignalDirection.NO_TRADE
    assert any("Market feed status is STALE" in r for r in result.rejection_reasons)


def test_news_blackout_precondition_rejection():
    """Verify that active macroeconomic news blackout halts signal evaluation."""
    h1 = make_snapshot(CandleTimeframe.H1, close=2680.0)
    m15 = make_snapshot(CandleTimeframe.M15, close=2675.0)
    m5 = make_snapshot(CandleTimeframe.M5, close=2670.0)

    news_decision = NewsFilterDecision(
        can_open_new_trade=False,
        allow_position_management=True,
        is_in_blackout=True,
        reason="NFP Release Blackout Active",
        calendar_status=CalendarStatus.ONLINE
    )

    result = DeterministicRuleEngine.evaluate(h1, m15, m5, FeedStatus.ONLINE, news_decision=news_decision)

    assert result.candidate_direction == SignalDirection.NO_TRADE
    assert any("Macroeconomic filter lockout" in r for r in result.rejection_reasons)
