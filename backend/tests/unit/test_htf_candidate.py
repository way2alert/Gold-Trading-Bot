"""
Unit Tests for Sub-Phase 7.5 Higher-Timeframe Strategy Candidate.
Project: XAUUSD AI TRADER v2.1
Mode: STRICTLY RESEARCH / ISOLATED SIMULATION ONLY
"""
import pytest
from datetime import datetime, timezone
from backend.core.types import CandleTimeframe, FeedStatus
from backend.indicators.schemas import IndicatorSnapshot
from backend.strategy.schemas import SignalDirection
from backend.strategy.htf_schemas import (
    HTFStrategyConfig,
    HTFStrategyVariant,
    HTFSessionFilterMode,
    HTFEvaluationResult
)
from backend.strategy.htf_candidate import HTFRulesEngine
from backend.strategy.deterministic import DeterministicRuleEngine


def make_sample_snapshot(
    timeframe: CandleTimeframe,
    close: float = 2050.0,
    ema_20: float = 2045.0,
    ema_50: float = 2040.0,
    ema_200: float = 2030.0,
    rsi_14: float = 55.0,
    macd_line: float = 1.2,
    macd_signal: float = 0.8,
    macd_hist: float = 0.4,
    atr_14: float = 5.0,
    adx_14: float = 25.0
) -> IndicatorSnapshot:
    return IndicatorSnapshot(
        timestamp_utc=datetime(2024, 6, 1, 14, 0, tzinfo=timezone.utc),
        symbol="XAUUSD",
        timeframe=timeframe,
        close=close,
        ema_20=ema_20,
        ema_50=ema_50,
        ema_200=ema_200,
        rsi_14=rsi_14,
        macd_line=macd_line,
        macd_signal=macd_signal,
        macd_hist=macd_hist,
        atr_14=atr_14,
        adx_14=adx_14
    )


class TestHTFStrategyCandidate:

    def test_buy_signal_evaluation_m15_h1(self):
        """Tests that clean bullish alignment on M15 + H1 produces BUY signal."""
        cfg = HTFStrategyConfig(
            variant=HTFStrategyVariant.CANDIDATE_B_M15_H1,
            signal_timeframe=CandleTimeframe.M15,
            confirmation_timeframe=CandleTimeframe.H1,
            session_mode=HTFSessionFilterMode.ALL_SESSIONS
        )

        snap_h1 = make_sample_snapshot(CandleTimeframe.H1, close=2050.0, ema_200=2030.0) # Macro Bull
        snap_m15 = make_sample_snapshot(CandleTimeframe.M15, close=2050.0, ema_20=2045.0, ema_50=2040.0, atr_14=6.0) # Signal Bull

        ts = datetime(2024, 6, 1, 14, 0, tzinfo=timezone.utc)
        res = HTFRulesEngine.evaluate(
            snap_macro=snap_h1,
            snap_signal=snap_m15,
            current_time_utc=ts,
            config=cfg,
            feed_status=FeedStatus.ONLINE,
            signal_bid=2049.80,
            signal_ask=2050.15,
            signal_spread_usd=0.35
        )

        assert res.candidate_direction == SignalDirection.BUY
        assert res.suggested_sl_price == round(2049.80 - 1.5 * 6.0, 2) # 2040.80
        assert res.suggested_tp_price == round(2049.80 + 3.0 * 6.0, 2) # 2067.80

    def test_sell_signal_convention_b_stop_anchoring(self):
        """Tests that clean bearish alignment produces SELL signal with Convention B stop on Ask."""
        cfg = HTFStrategyConfig(
            variant=HTFStrategyVariant.CANDIDATE_B_M15_H1,
            signal_timeframe=CandleTimeframe.M15,
            confirmation_timeframe=CandleTimeframe.H1,
            session_mode=HTFSessionFilterMode.ALL_SESSIONS
        )

        snap_h1 = make_sample_snapshot(CandleTimeframe.H1, close=2010.0, ema_200=2030.0) # Macro Bear
        snap_m15 = make_sample_snapshot(
            CandleTimeframe.M15,
            close=2010.0,
            ema_20=2015.0,
            ema_50=2020.0,
            rsi_14=42.0,
            macd_line=-1.2,
            macd_signal=-0.8,
            macd_hist=-0.4,
            atr_14=5.5
        )

        ts = datetime(2024, 6, 1, 14, 0, tzinfo=timezone.utc)
        res = HTFRulesEngine.evaluate(
            snap_macro=snap_h1,
            snap_signal=snap_m15,
            current_time_utc=ts,
            config=cfg,
            feed_status=FeedStatus.ONLINE,
            signal_bid=2009.65,
            signal_ask=2010.00,
            signal_spread_usd=0.35
        )

        assert res.candidate_direction == SignalDirection.SELL
        # Convention B: SELL SL must be anchored to ASK
        assert res.suggested_sl_price == round(2010.00 + 1.5 * 5.5, 2) # 2018.25
        # TP anchored to BID
        assert res.suggested_tp_price == round(2009.65 - 3.0 * 5.5, 2) # 1993.15

    def test_session_filter_lockout(self):
        """Tests that trades outside the designated session are strictly rejected."""
        cfg_london = HTFStrategyConfig(
            session_mode=HTFSessionFilterMode.LONDON # 07:00 - 16:00 UTC
        )
        snap_h1 = make_sample_snapshot(CandleTimeframe.H1, close=2050.0, ema_200=2030.0)
        snap_m15 = make_sample_snapshot(CandleTimeframe.M15, close=2050.0, ema_20=2045.0, ema_50=2040.0)

        # 04:00 UTC is outside London
        ts_early = datetime(2024, 6, 1, 4, 0, tzinfo=timezone.utc)
        res_early = HTFRulesEngine.evaluate(
            snap_macro=snap_h1,
            snap_signal=snap_m15,
            current_time_utc=ts_early,
            config=cfg_london,
            feed_status=FeedStatus.ONLINE,
            signal_bid=2050.0,
            signal_ask=2050.30
        )
        assert res_early.candidate_direction == SignalDirection.NO_TRADE
        assert any("Session filter lockout" in r for r in res_early.rejection_reasons)

        # 10:00 UTC is inside London
        ts_london = datetime(2024, 6, 1, 10, 0, tzinfo=timezone.utc)
        res_london = HTFRulesEngine.evaluate(
            snap_macro=snap_h1,
            snap_signal=snap_m15,
            current_time_utc=ts_london,
            config=cfg_london,
            feed_status=FeedStatus.ONLINE,
            signal_bid=2050.0,
            signal_ask=2050.30
        )
        assert res_london.candidate_direction == SignalDirection.BUY

    def test_isolation_from_production_phase3_strategy(self):
        """Verifies that HTF candidate does NOT affect or modify the frozen Phase 3 deterministic engine."""
        # Baseline engine uses M5 as signal
        assert DeterministicRuleEngine is not HTFRulesEngine
        # Baseline rules require H1, M15, M5
        res_phase3 = DeterministicRuleEngine.evaluate(
            snap_h1=None,
            snap_m15=None,
            snap_m5=None
        )
        assert res_phase3.candidate_direction == SignalDirection.NO_TRADE
        assert "Multi-Timeframe Data Presence" in [r.rule_name for r in res_phase3.rule_outcomes]
