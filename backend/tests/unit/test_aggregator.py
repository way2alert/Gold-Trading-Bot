import pytest
from datetime import datetime, timezone, timedelta
from backend.core.types import Candle, CandleTimeframe
from backend.market_data.aggregator import CandleAggregator, CandleClosedEvent, GapDetectedEvent
from backend.core.events import event_bus


@pytest.mark.asyncio
async def test_candle_aggregator_utc_boundaries():
    """Verify UTC boundary alignment for M5, M15, and H1."""
    ts = datetime(2026, 11, 23, 14, 23, 45, tzinfo=timezone.utc)
    
    m5_b = CandleAggregator.get_candle_boundary(ts, CandleTimeframe.M5)
    assert m5_b == datetime(2026, 11, 23, 14, 20, 0, tzinfo=timezone.utc)

    m15_b = CandleAggregator.get_candle_boundary(ts, CandleTimeframe.M15)
    assert m15_b == datetime(2026, 11, 23, 14, 15, 0, tzinfo=timezone.utc)

    h1_b = CandleAggregator.get_candle_boundary(ts, CandleTimeframe.H1)
    assert h1_b == datetime(2026, 11, 23, 14, 0, 0, tzinfo=timezone.utc)


@pytest.mark.asyncio
async def test_m1_to_m5_aggregation():
    """Verify 5 sequential M1 candles aggregate into exactly 1 completed M5 candle."""
    aggregator = CandleAggregator(symbol="XAUUSD")
    base_time = datetime(2026, 11, 23, 10, 0, 0, tzinfo=timezone.utc)

    m1_candles = [
        Candle(symbol="XAUUSD", timeframe=CandleTimeframe.M1, timestamp_utc=base_time + timedelta(minutes=0),
               open=2650.0, high=2652.0, low=2649.0, close=2651.0, volume=10.0),
        Candle(symbol="XAUUSD", timeframe=CandleTimeframe.M1, timestamp_utc=base_time + timedelta(minutes=1),
               open=2651.0, high=2654.0, low=2650.5, close=2653.0, volume=15.0),
        Candle(symbol="XAUUSD", timeframe=CandleTimeframe.M1, timestamp_utc=base_time + timedelta(minutes=2),
               open=2653.0, high=2653.5, low=2648.0, close=2649.0, volume=20.0),
        Candle(symbol="XAUUSD", timeframe=CandleTimeframe.M1, timestamp_utc=base_time + timedelta(minutes=3),
               open=2649.0, high=2650.0, low=2647.5, close=2648.5, volume=12.0),
        Candle(symbol="XAUUSD", timeframe=CandleTimeframe.M1, timestamp_utc=base_time + timedelta(minutes=4),
               open=2648.5, high=2652.5, low=2648.0, close=2652.0, volume=18.0),
    ]

    captured_candles: list[Candle] = []
    for m1 in m1_candles:
        completed = await aggregator.process_m1_candle(m1)
        captured_candles.extend(completed)

    # We expect 5 M1 candles plus 1 M5 candle
    m5_candles = [c for c in captured_candles if c.timeframe == CandleTimeframe.M5]
    assert len(m5_candles) == 1

    m5 = m5_candles[0]
    assert m5.timestamp_utc == base_time
    assert m5.open == 2650.0       # First M1 open
    assert m5.high == 2654.0       # Max high across all 5 M1s
    assert m5.low == 2647.5        # Min low across all 5 M1s
    assert m5.close == 2652.0      # Last M1 close
    assert m5.volume == 75.0       # Sum of all volumes (10+15+20+12+18)


@pytest.mark.asyncio
async def test_duplicate_and_out_of_order_m1_rejected():
    """Verify that duplicate and out-of-order M1 candles are ignored."""
    aggregator = CandleAggregator(symbol="XAUUSD")
    base_time = datetime(2026, 11, 23, 10, 0, 0, tzinfo=timezone.utc)

    c1 = Candle(symbol="XAUUSD", timeframe=CandleTimeframe.M1, timestamp_utc=base_time,
                open=2650.0, high=2651.0, low=2649.0, close=2650.5, volume=10.0)
    c2_duplicate = Candle(symbol="XAUUSD", timeframe=CandleTimeframe.M1, timestamp_utc=base_time,
                          open=2650.0, high=2652.0, low=2648.0, close=2651.0, volume=15.0)
    c3_older = Candle(symbol="XAUUSD", timeframe=CandleTimeframe.M1, timestamp_utc=base_time - timedelta(minutes=1),
                      open=2649.0, high=2650.0, low=2648.0, close=2649.5, volume=8.0)

    res1 = await aggregator.process_m1_candle(c1)
    assert len(res1) == 1

    res2 = await aggregator.process_m1_candle(c2_duplicate)
    assert len(res2) == 0  # Ignored

    res3 = await aggregator.process_m1_candle(c3_older)
    assert len(res3) == 0  # Ignored


@pytest.mark.asyncio
async def test_gap_detection_does_not_create_misleading_candles():
    """Verify that when a data gap occurs, partial candles are safely aborted and not stitched across gap."""
    aggregator = CandleAggregator(symbol="XAUUSD")
    base_time = datetime(2026, 11, 23, 10, 0, 0, tzinfo=timezone.utc)

    # M1 at 10:00
    c1 = Candle(symbol="XAUUSD", timeframe=CandleTimeframe.M1, timestamp_utc=base_time,
                open=2650.0, high=2651.0, low=2649.0, close=2650.5, volume=10.0)
    await aggregator.process_m1_candle(c1)

    # 30-minute market data gap (e.g. market closure or disconnection)
    gap_time = base_time + timedelta(minutes=30)
    c_after_gap = Candle(symbol="XAUUSD", timeframe=CandleTimeframe.M1, timestamp_utc=gap_time,
                         open=2660.0, high=2662.0, low=2659.0, close=2661.0, volume=25.0)

    gaps_detected: list[GapDetectedEvent] = []
    async def on_gap(event: GapDetectedEvent):
        gaps_detected.append(event)
    event_bus.subscribe(GapDetectedEvent, on_gap)

    completed = await aggregator.process_m1_candle(c_after_gap)

    # Should detect the gap
    assert len(gaps_detected) == 1
    assert gaps_detected[0].gap_duration_seconds == 29 * 60.0  # (30m - 1m) * 60s

    # Should NOT have produced an M5 or H1 candle that merged 10:00 and 10:30 prices
    m5_candles = [c for c in completed if c.timeframe == CandleTimeframe.M5]
    assert len(m5_candles) == 0
    event_bus.unsubscribe(GapDetectedEvent, on_gap)


@pytest.mark.asyncio
async def test_seed_active_partials_heals_mid_hour_restart_without_gap_stitching():
    """Verify mid-hour startup seeding enables the current hour H1 candle to close on time."""
    agg = CandleAggregator(symbol="XAUUSD")
    h1_start = datetime(2026, 12, 7, 6, 0, 0, tzinfo=timezone.utc)
    # Historical M1 backfill covers 06:00..06:03 before daemon starts at 06:03:52
    historical = [
        Candle(
            symbol="XAUUSD",
            timeframe=CandleTimeframe.M1,
            timestamp_utc=h1_start + timedelta(minutes=m),
            open=3760.0 + m,
            high=3761.0 + m,
            low=3759.0 + m,
            close=3760.5 + m,
            volume=10.0,
            is_closed=True,
        )
        for m in range(4)
    ]
    seeded = agg.seed_active_partials(historical, now_utc=h1_start + timedelta(minutes=4, seconds=10))
    assert seeded["h1_seeded"] == 4
    assert seeded["m15_seeded"] == 4

    # Live stream continues 06:04..06:59 -> H1 bar 06:00 MUST close at 06:59
    closed_all: list[Candle] = []
    for m in range(4, 60):
        res = await agg.process_m1_candle(
            Candle(
                symbol="XAUUSD",
                timeframe=CandleTimeframe.M1,
                timestamp_utc=h1_start + timedelta(minutes=m),
                open=3760.0 + m,
                high=3761.0 + m,
                low=3759.0 + m,
                close=3760.5 + m,
                volume=10.0,
                is_closed=True,
            )
        )
        closed_all.extend(res)

    h1_bars = [c for c in closed_all if c.timeframe == CandleTimeframe.H1]
    assert len(h1_bars) == 1
    assert h1_bars[0].timestamp_utc == h1_start
    assert h1_bars[0].open == 3760.0
    assert h1_bars[0].close == 3760.5 + 59
    assert h1_bars[0].volume == pytest.approx(600.0)

