"""
Unit Tests for Zero-Lookahead Historical Candle Aggregator.
Project: XAUUSD AI TRADER v2.1
"""
import pytest
from datetime import datetime, timezone, timedelta

from backend.core.types import Candle, CandleTimeframe
from backend.backtesting.historical_aggregator import HistoricalCandleAggregator


def make_m1(ts: datetime, open_: float = 2650.0, high: float = 2652.0, low: float = 2649.0, close: float = 2651.0) -> Candle:
    return Candle(
        symbol="XAUUSD",
        timeframe=CandleTimeframe.M1,
        timestamp_utc=ts,
        open=open_,
        high=high,
        low=low,
        close=close,
        volume=100.0,
        is_closed=True,
        tick_count=100
    )


def test_m1_to_m5_aggregation_and_zero_lookahead():
    """
    Guarantees: An M5 bar is emitted ONLY upon receipt of the 5th completed M1 candle (e.g. 10:04).
    Zero lookahead: At 10:00, 10:01, 10:02, 10:03, no completed M5 bar is emitted.
    """
    aggregator = HistoricalCandleAggregator()
    start_ts = datetime(2025, 1, 2, 10, 0, 0, tzinfo=timezone.utc)

    # Bars 10:00, 10:01, 10:02, 10:03
    for i in range(4):
        c = make_m1(start_ts + timedelta(minutes=i))
        closed = aggregator.process_m1(c)
        # Should NOT emit any higher-timeframe candle yet
        assert len(closed) == 0, f"Premature emission at bar {i} (lookahead violation!)"

    # Bar 10:04 (5th bar completing the 10:00-10:05 interval)
    c5 = make_m1(start_ts + timedelta(minutes=4), open_=2650.0, high=2655.0, low=2648.0, close=2654.0)
    closed = aggregator.process_m1(c5)

    assert len(closed) == 1
    m5 = closed[0]
    assert m5.timeframe == CandleTimeframe.M5
    assert m5.timestamp_utc == start_ts
    assert m5.high == 2655.0
    assert m5.low == 2648.0
    assert m5.close == 2654.0


def test_gap_in_m1_aborts_higher_timeframe_candle():
    """
    Guarantees: If an M1 bar is missing (gap), the incomplete M5 candle is discarded
    rather than emitted with distorted/misleading metrics.
    """
    aggregator = HistoricalCandleAggregator()
    start_ts = datetime(2025, 1, 2, 10, 0, 0, tzinfo=timezone.utc)

    # Bars at 10:00, 10:01
    aggregator.process_m1(make_m1(start_ts))
    aggregator.process_m1(make_m1(start_ts + timedelta(minutes=1)))

    # GAP: 10:02 is skipped! Next bar arrives at 10:03
    closed = aggregator.process_m1(make_m1(start_ts + timedelta(minutes=3)))
    assert len(closed) == 0

    # 10:04 arrives
    closed = aggregator.process_m1(make_m1(start_ts + timedelta(minutes=4)))
    # Because of the gap at 10:02, the 10:00-10:05 M5 candle had missing data and was safely discarded
    assert len(closed) == 0


def test_m15_aggregation():
    aggregator = HistoricalCandleAggregator()
    start_ts = datetime(2025, 1, 2, 10, 0, 0, tzinfo=timezone.utc)

    emitted_m5 = 0
    emitted_m15 = 0

    for i in range(15):
        c = make_m1(start_ts + timedelta(minutes=i))
        closed = aggregator.process_m1(c)
        for candle in closed:
            if candle.timeframe == CandleTimeframe.M5:
                emitted_m5 += 1
            elif candle.timeframe == CandleTimeframe.M15:
                emitted_m15 += 1

    assert emitted_m5 == 3   # 3 M5 candles (at minutes 4, 9, 14)
    assert emitted_m15 == 1  # 1 M15 candle (at minute 14)
