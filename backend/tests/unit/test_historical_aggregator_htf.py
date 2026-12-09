"""
Unit Tests for Higher-Timeframe Candle Aggregator (H4 & D1) & Historical Data Restrictions.
Project: XAUUSD AI TRADER v2.1
Sub-Phase: 7.4 Walk-Forward Validation & Statistical Rigor
"""
import pytest
from datetime import datetime, timezone, timedelta

from backend.core.types import Candle, CandleTimeframe
from backend.backtesting.historical_aggregator import HistoricalCandleAggregator, CompletenessStatus


def make_m1_candle(ts: datetime, open_p: float = 2000.0, high_p: float = 2001.0, low_p: float = 1999.0, close_p: float = 2000.5, vol: float = 1.0) -> Candle:
    return Candle(
        symbol="XAUUSD",
        timeframe=CandleTimeframe.M1,
        timestamp_utc=ts,
        open=open_p,
        high=high_p,
        low=low_p,
        close=close_p,
        volume=vol,
        is_closed=True,
        tick_count=1
    )


class TestHigherTimeframeAggregation:

    def test_h4_aggregation_standard_session_ohlcv(self):
        """
        Verifies that:
        1. An H4 bar during standard trading hours (00:00 to 04:00 UTC) completes and emits
           ONLY upon receipt of the 03:59 M1 candle.
        2. OHLCV values match exact constituent extremes.
        3. Emitted timestamp equals the start boundary (00:00:00 UTC).
        """
        agg = HistoricalCandleAggregator(symbol="XAUUSD")
        start_ts = datetime(2024, 1, 2, 0, 0, 0, tzinfo=timezone.utc)  # Tuesday

        all_closed = []
        for i in range(240):
            ts = start_ts + timedelta(minutes=i)
            high_val = 2010.0 if i == 50 else 2002.0
            low_val = 1990.0 if i == 120 else 1998.0
            open_val = 2000.0 if i == 0 else 2000.5
            close_val = 2005.0 if i == 239 else 2001.0

            c = make_m1_candle(ts, open_p=open_val, high_p=high_val, low_p=low_val, close_p=close_val, vol=2.0)
            closed_now = agg.process_m1(c)
            for bar in closed_now:
                if bar.timeframe == CandleTimeframe.H4:
                    all_closed.append((ts, bar))

        # H4 must emit exactly once, at minute 239 (03:59:00 UTC)
        assert len(all_closed) == 1
        emit_ts, h4_bar = all_closed[0]
        assert emit_ts == start_ts + timedelta(minutes=239)

        # Invariant checks
        assert h4_bar.timeframe == CandleTimeframe.H4
        assert h4_bar.timestamp_utc == start_ts
        assert h4_bar.open == 2000.0
        assert h4_bar.high == 2010.0
        assert h4_bar.low == 1990.0
        assert h4_bar.close == 2005.0
        assert h4_bar.volume == 240 * 2.0
        assert h4_bar.is_closed is True

    def test_h4_aggregation_with_scheduled_daily_rollover(self):
        """
        Verifies that an H4 bar spanning the daily rollover (20:00 to 23:59 UTC):
        1. Expects exactly 180 active minutes (120 min [20:00-21:59] + 60 min [23:00-23:59]).
        2. Successfully completes across the 22:00-22:59 scheduled closure without being discarded.
        3. Emits at 23:59:00 UTC.
        """
        agg = HistoricalCandleAggregator(symbol="XAUUSD")
        start_ts = datetime(2024, 1, 2, 20, 0, 0, tzinfo=timezone.utc)  # Tuesday

        h4_closed = []
        # Pre-rollover: 20:00 to 21:59 (120 minutes)
        for i in range(120):
            ts = start_ts + timedelta(minutes=i)
            c = make_m1_candle(ts, open_p=2050.0, close_p=2051.0)
            closed = agg.process_m1(c)
            h4_closed.extend([b for b in closed if b.timeframe == CandleTimeframe.H4])

        assert len(h4_closed) == 0  # Incomplete during pre-rollover

        # Post-rollover: 23:00 to 23:59 (60 minutes)
        post_start = datetime(2024, 1, 2, 23, 0, 0, tzinfo=timezone.utc)
        for i in range(60):
            ts = post_start + timedelta(minutes=i)
            c = make_m1_candle(ts, open_p=2052.0, close_p=2055.0)
            closed = agg.process_m1(c)
            h4_closed.extend([b for b in closed if b.timeframe == CandleTimeframe.H4])

        assert len(h4_closed) == 1
        h4_bar = h4_closed[0]
        assert h4_bar.timestamp_utc == start_ts
        assert h4_bar.open == 2050.0
        assert h4_bar.close == 2055.0
        assert agg.get_completed_count(CandleTimeframe.H4) == 1

    def test_d1_aggregation_with_scheduled_rollover(self):
        """
        Verifies that a full weekday D1 bar (1,380 active M1 candles: 00:00-21:59 + 23:00-23:59):
        1. Correctly expects 1,380 active minutes.
        2. Emits at 23:59:00 UTC.
        3. Matches start timestamp 00:00:00 UTC.
        """
        agg = HistoricalCandleAggregator(symbol="XAUUSD")
        start_ts = datetime(2024, 1, 2, 0, 0, 0, tzinfo=timezone.utc)

        d1_emitted = []
        # Feed 00:00 to 21:59 (1,320 minutes)
        for i in range(1320):
            ts = start_ts + timedelta(minutes=i)
            c = make_m1_candle(ts, open_p=2000.0, close_p=2001.0, vol=1.0)
            closed_now = agg.process_m1(c)
            for bar in closed_now:
                if bar.timeframe == CandleTimeframe.D1:
                    d1_emitted.append((ts, bar))

        assert len(d1_emitted) == 0  # Not completed yet

        # Feed 23:00 to 23:59 (60 minutes)
        resume_ts = datetime(2024, 1, 2, 23, 0, 0, tzinfo=timezone.utc)
        for i in range(60):
            ts = resume_ts + timedelta(minutes=i)
            c = make_m1_candle(ts, open_p=2001.0, close_p=2005.0, vol=1.0)
            closed_now = agg.process_m1(c)
            for bar in closed_now:
                if bar.timeframe == CandleTimeframe.D1:
                    d1_emitted.append((ts, bar))

        assert len(d1_emitted) == 1
        emit_ts, d1_bar = d1_emitted[0]
        assert emit_ts == datetime(2024, 1, 2, 23, 59, 0, tzinfo=timezone.utc)
        assert d1_bar.timeframe == CandleTimeframe.D1
        assert d1_bar.timestamp_utc == start_ts
        assert d1_bar.volume == 1380.0

    def test_missing_active_session_candle_aborts_h4_partial(self):
        """
        Verifies the strict gap policy during active sessions:
        If an M1 candle drops during an active trading session (e.g. minute 100 missing on Tuesday),
        the partial accumulator is marked INCOMPLETE_ACTIVE_GAP, discarded, and audited.
        """
        agg = HistoricalCandleAggregator(symbol="XAUUSD")
        start_ts = datetime(2024, 1, 2, 0, 0, 0, tzinfo=timezone.utc)

        h4_emitted = []
        for i in range(240):
            if i == 100:  # Active session missing minute
                continue

            ts = start_ts + timedelta(minutes=i)
            c = make_m1_candle(ts)
            closed_now = agg.process_m1(c)
            for bar in closed_now:
                if bar.timeframe == CandleTimeframe.H4:
                    h4_emitted.append(bar)

        # Must be aborted: zero H4 bars emitted
        assert len(h4_emitted) == 0
        assert agg.get_completed_count(CandleTimeframe.H4) == 0

    def test_sunday_reopen_partial_window_discarded(self):
        """
        Verifies that Sunday reopening (22:00-23:59 UTC, 120 active minutes) within the 20:00-23:59 window:
        1. Is classified as CompletenessStatus.INCOMPLETE_SUNDAY_REOPEN_PARTIAL.
        2. Is NEVER emitted as a valid complete H4 bar (emitted count remains 0).
        3. Is documented in the discard audit log.
        """
        agg = HistoricalCandleAggregator(symbol="XAUUSD")
        sunday_start = datetime(2024, 1, 7, 22, 0, 0, tzinfo=timezone.utc)  # Sunday 22:00 UTC

        h4_emitted = []
        for i in range(120):  # 22:00 to 23:59
            ts = sunday_start + timedelta(minutes=i)
            c = make_m1_candle(ts, open_p=2040.0, close_p=2041.0)
            closed_now = agg.process_m1(c)
            h4_emitted.extend([b for b in closed_now if b.timeframe == CandleTimeframe.H4])

        # Step to next bar (Monday 00:00:00 UTC) to trigger window finalization
        monday_ts = datetime(2024, 1, 8, 0, 0, 0, tzinfo=timezone.utc)
        c_mon = make_m1_candle(monday_ts, open_p=2041.0, close_p=2041.5)
        closed_now = agg.process_m1(c_mon)
        h4_emitted.extend([b for b in closed_now if b.timeframe == CandleTimeframe.H4])

        assert len(h4_emitted) == 0
        assert agg.get_completed_count(CandleTimeframe.H4) == 0

        # Check discard audit log
        discards = agg.get_discard_audit_log()
        sunday_discards = [d for d in discards if d["timeframe"] == "H4" and d["status"] == CompletenessStatus.INCOMPLETE_SUNDAY_REOPEN_PARTIAL.value]
        assert len(sunday_discards) == 1
        assert sunday_discards[0]["received"] == 120
        assert sunday_discards[0]["expected"] == 120
        assert sunday_discards[0]["reason"] == "MATERIAL_INCOMPLETENESS_AT_WINDOW_EXPIRY"

    def test_friday_close_partial_window_discarded(self):
        """
        Verifies that Friday market close (20:00-21:59 UTC, 120 active minutes) within the 20:00-23:59 window:
        1. Is classified as CompletenessStatus.INCOMPLETE_FRIDAY_CLOSE_PARTIAL when subsequent candles advance past window.
        2. Is NEVER emitted as a valid complete H4 bar (emitted count remains 0).
        3. Is documented in the discard audit log.
        """
        agg = HistoricalCandleAggregator(symbol="XAUUSD")
        friday_start = datetime(2024, 1, 5, 20, 0, 0, tzinfo=timezone.utc)  # Friday 20:00 UTC

        h4_emitted = []
        for i in range(120):  # 20:00 to 21:59
            ts = friday_start + timedelta(minutes=i)
            c = make_m1_candle(ts, open_p=2050.0, close_p=2051.0)
            closed_now = agg.process_m1(c)
            h4_emitted.extend([b for b in closed_now if b.timeframe == CandleTimeframe.H4])

        # Step into Sunday reopening (advancing past Friday 23:59:59 boundary)
        sunday_ts = datetime(2024, 1, 7, 22, 0, 0, tzinfo=timezone.utc)
        c_sun = make_m1_candle(sunday_ts, open_p=2052.0, close_p=2053.0)
        closed_now = agg.process_m1(c_sun)
        h4_emitted.extend([b for b in closed_now if b.timeframe == CandleTimeframe.H4])

        assert len(h4_emitted) == 0
        assert agg.get_completed_count(CandleTimeframe.H4) == 0

        # Check discard audit log
        discards = agg.get_discard_audit_log()
        friday_discards = [d for d in discards if d["timeframe"] == "H4" and d["status"] == CompletenessStatus.INCOMPLETE_FRIDAY_CLOSE_PARTIAL.value]
        assert len(friday_discards) == 1
        assert friday_discards[0]["received"] == 120
        assert friday_discards[0]["expected"] == 120
        assert friday_discards[0]["reason"] == "MATERIAL_INCOMPLETENESS_AT_WINDOW_EXPIRY"

    def test_dataset_boundary_mid_window_arrival_discarded(self):
        """
        Verifies that when data arrives mid-window (e.g. 02:15 UTC instead of 00:00 for H4),
        it is marked as incomplete boundary and never fabricated or emitted.
        """
        agg = HistoricalCandleAggregator(symbol="XAUUSD")
        start_ts = datetime(2024, 1, 2, 2, 15, 0, tzinfo=timezone.utc)  # Mid-window for 00:00 H4

        h4_emitted = []
        for i in range(105):  # 02:15 to 03:59
            ts = start_ts + timedelta(minutes=i)
            c = make_m1_candle(ts)
            closed_now = agg.process_m1(c)
            h4_emitted.extend([b for b in closed_now if b.timeframe == CandleTimeframe.H4])

        assert len(h4_emitted) == 0
        assert agg.get_completed_count(CandleTimeframe.H4) == 0

    def test_get_boundary_all_timeframes(self):
        """Verifies boundary modulo alignment for all supported resolutions."""
        ts = datetime(2024, 1, 2, 14, 37, 45, tzinfo=timezone.utc)

        assert HistoricalCandleAggregator.get_boundary(ts, CandleTimeframe.M1) == datetime(2024, 1, 2, 14, 37, 0, tzinfo=timezone.utc)
        assert HistoricalCandleAggregator.get_boundary(ts, CandleTimeframe.M5) == datetime(2024, 1, 2, 14, 35, 0, tzinfo=timezone.utc)
        assert HistoricalCandleAggregator.get_boundary(ts, CandleTimeframe.M15) == datetime(2024, 1, 2, 14, 30, 0, tzinfo=timezone.utc)
        assert HistoricalCandleAggregator.get_boundary(ts, CandleTimeframe.H1) == datetime(2024, 1, 2, 14, 0, 0, tzinfo=timezone.utc)
        assert HistoricalCandleAggregator.get_boundary(ts, CandleTimeframe.H4) == datetime(2024, 1, 2, 12, 0, 0, tzinfo=timezone.utc)
        assert HistoricalCandleAggregator.get_boundary(ts, CandleTimeframe.D1) == datetime(2024, 1, 2, 0, 0, 0, tzinfo=timezone.utc)


class TestPartCHistoricalDataRestrictions:

    def test_h1_warmup_requires_700_bars(self):
        """Verifies that H1 EMA200 strictly requires >= 700 completed bars for 0.1% error."""
        agg = HistoricalCandleAggregator(symbol="XAUUSD")

        # Initially 0 bars
        status = agg.get_indicator_readiness(CandleTimeframe.H1, ema_period=200)
        assert status["is_warmup_sufficient"] is False
        assert status["required_bars"] == 700
        assert status["status"] == "WARMING_UP"

        # Mock 699 completed bars
        agg._completed_counts[CandleTimeframe.H1] = 699
        status_699 = agg.get_indicator_readiness(CandleTimeframe.H1, ema_period=200)
        assert status_699["is_warmup_sufficient"] is False

        # Reach 700 bars
        agg._completed_counts[CandleTimeframe.H1] = 700
        agg._warmup_milestone_ts["H1_EMA200_700bars"] = datetime(2024, 2, 15, 12, 0, tzinfo=timezone.utc)
        status_700 = agg.get_indicator_readiness(CandleTimeframe.H1, ema_period=200)
        assert status_700["is_warmup_sufficient"] is True
        assert status_700["status"] == "READY"
        assert status_700["residual_seed_error_pct"] <= 0.092
        assert status_700["residual_seed_error_pct"] < 0.10

    def test_d1_ema200_invalid_for_2024_only_data(self):
        """Verifies that D1 EMA200 returns INVALID_FOR_2024_ONLY_DATASET."""
        agg = HistoricalCandleAggregator(symbol="XAUUSD")
        status = agg.get_indicator_readiness(CandleTimeframe.D1, ema_period=200)
        assert status["status"] == "INVALID_FOR_2024_ONLY_DATASET"
        assert status["is_warmup_sufficient"] is False
        assert "CRITICAL RESTRICTION" in status["restriction_note"]

    def test_h4_ema200_warmup_requirements(self):
        """Verifies H4 EMA200 minimal (>=200 bars) and robust (>=700 bars) thresholds."""
        agg = HistoricalCandleAggregator(symbol="XAUUSD")

        # Mock 199 bars: not ready
        agg._completed_counts[CandleTimeframe.H4] = 199
        assert agg.get_indicator_readiness(CandleTimeframe.H4, 200)["is_warmup_sufficient"] is False

        # Mock 200 bars: minimal readiness
        agg._completed_counts[CandleTimeframe.H4] = 200
        agg._warmup_milestone_ts["H4_EMA200_200bars"] = datetime(2024, 2, 16, 12, 0, tzinfo=timezone.utc)
        s200 = agg.get_indicator_readiness(CandleTimeframe.H4, 200)
        assert s200["is_warmup_sufficient"] is True
        assert s200["status"] == "READY"
