import pytest
import numpy as np
from datetime import datetime, timezone, timedelta

from backend.core.types import Candle, CandleTimeframe
from backend.market_data.buffer import CandleRingBuffer
from backend.indicators.calculator import (
    calculate_ema,
    calculate_rsi,
    calculate_macd,
    calculate_atr,
    calculate_adx,
    IndicatorCalculator
)


def test_ema_calculation():
    """Verify EMA formula recursion: alpha = 2 / (period + 1)."""
    data = np.array([10.0, 11.0, 12.0, 13.0, 14.0, 15.0, 16.0, 17.0, 18.0, 19.0], dtype=np.float64)
    period = 5
    ema = calculate_ema(data, period)

    # First 4 values should be NaN
    assert np.all(np.isnan(ema[:period - 1]))
    # 5th value is SMA of first 5 values: (10+11+12+13+14)/5 = 12.0
    assert np.isclose(ema[period - 1], 12.0)

    # 6th value: alpha = 2/6 = 1/3. EMA = (1/3)*15 + (2/3)*12 = 5 + 8 = 13.0
    assert np.isclose(ema[5], 13.0)


def test_rsi_bounds_and_values():
    """Verify RSI 14 remains bounded [0, 100] and handles extreme trends."""
    # 1. Monotonically increasing price -> RSI should approach 100
    increasing = np.linspace(100, 200, 50, dtype=np.float64)
    rsi_inc = calculate_rsi(increasing, 14)
    assert np.all(np.isnan(rsi_inc[:14]))
    assert rsi_inc[-1] > 95.0

    # 2. Monotonically decreasing price -> RSI should approach 0
    decreasing = np.linspace(200, 100, 50, dtype=np.float64)
    rsi_dec = calculate_rsi(decreasing, 14)
    assert rsi_dec[-1] < 5.0

    # 3. Flat price -> all deltas 0
    flat = np.full(30, 100.0, dtype=np.float64)
    rsi_flat = calculate_rsi(flat, 14)
    assert np.all(np.isnan(rsi_flat[:14]))
    assert np.isclose(rsi_flat[-1], 50.0)


def test_macd_divergence():
    """Verify MACD components: MACD = Fast - Slow, Hist = MACD - Signal."""
    np.random.seed(42)
    # Generate 100 synthetic price steps
    close = 2000.0 + np.cumsum(np.random.randn(100))

    macd_line, signal_line, hist = calculate_macd(close, fast_period=12, slow_period=26, signal_period=9)

    # Valid indices where histogram is non-NaN
    valid_idx = np.where(~np.isnan(hist))[0]
    assert len(valid_idx) > 0

    for idx in valid_idx:
        expected_hist = macd_line[idx] - signal_line[idx]
        assert np.isclose(hist[idx], expected_hist, atol=1e-6)


def test_atr_volatility():
    """Verify ATR 14 calculates True Range and smooths accurately."""
    n = 30
    high = np.full(n, 2660.0)
    low = np.full(n, 2640.0)
    close = np.full(n, 2650.0)
    # Range is constant 20.0
    atr = calculate_atr(high, low, close, 14)

    assert np.all(np.isnan(atr[:13]))
    assert np.isclose(atr[13], 20.0)
    assert np.isclose(atr[-1], 20.0)


def test_adx_trend_detection():
    """Verify ADX detects trending vs non-trending regimes and stays in [0, 100]."""
    n = 60
    # Strong upward trend
    high = np.linspace(100, 220, n) + 2.0
    low = np.linspace(100, 220, n) - 2.0
    close = np.linspace(100, 220, n)

    adx, plus_di, minus_di = calculate_adx(high, low, close, 14)

    # Plus DI should dominate Minus DI in an uptrend
    valid_mask = ~np.isnan(adx)
    assert np.any(valid_mask)
    assert plus_di[-1] > minus_di[-1]
    assert adx[-1] > 25.0  # Strong trend threshold
    assert 0.0 <= adx[-1] <= 100.0


def test_indicator_calculator_snapshot_warmup():
    """Verify IndicatorCalculator produces valid snapshots and flags warm-up state."""
    buffer = CandleRingBuffer(capacity=300)
    base_time = datetime(2026, 11, 23, 8, 0, 0, tzinfo=timezone.utc)

    # Add 50 candles (not enough for 200 EMA warm-up)
    for i in range(50):
        buffer.add_candle(
            Candle(
                symbol="XAUUSD",
                timeframe=CandleTimeframe.M5,
                timestamp_utc=base_time + timedelta(minutes=5 * i),
                open=2650.0 + i * 0.1,
                high=2651.0 + i * 0.1,
                low=2649.0 + i * 0.1,
                close=2650.5 + i * 0.1,
                volume=10.0,
                is_closed=True
            )
        )

    snap = IndicatorCalculator.compute_snapshot(buffer, CandleTimeframe.M5)
    assert snap is not None
    assert snap.is_warmed_up is False
    assert snap.ema_20 is not None
    assert snap.ema_50 is not None
    assert snap.ema_200 is None  # 200 EMA not yet warmed up at 50 bars
    assert snap.rsi_14 is not None
    assert snap.atr_14 is not None

    # Now add up to 210 candles
    for i in range(50, 210):
        buffer.add_candle(
            Candle(
                symbol="XAUUSD",
                timeframe=CandleTimeframe.M5,
                timestamp_utc=base_time + timedelta(minutes=5 * i),
                open=2650.0 + i * 0.1,
                high=2651.0 + i * 0.1,
                low=2649.0 + i * 0.1,
                close=2650.5 + i * 0.1,
                volume=10.0,
                is_closed=True
            )
        )

    snap_warmed = IndicatorCalculator.compute_snapshot(buffer, CandleTimeframe.M5)
    assert snap_warmed is not None
    assert snap_warmed.is_warmed_up is True
    assert snap_warmed.ema_200 is not None
    assert snap_warmed.adx_14 is not None
