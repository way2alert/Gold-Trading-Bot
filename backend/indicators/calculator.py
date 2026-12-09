from typing import Optional
from datetime import datetime
import numpy as np

from backend.core.types import CandleTimeframe
from backend.indicators.schemas import IndicatorSnapshot
from backend.market_data.buffer import CandleRingBuffer


def calculate_ema(data: np.ndarray, period: int) -> np.ndarray:
    """
    Vectorized Exponential Moving Average (EMA).
    Multiplier: alpha = 2 / (period + 1).
    Initial seed: Simple Moving Average of first `period` bars.
    """
    n = len(data)
    ema = np.full(n, np.nan, dtype=np.float64)
    if n < period:
        return ema

    alpha = 2.0 / (period + 1.0)
    # Seed with initial SMA
    ema[period - 1] = np.mean(data[:period])
    for i in range(period, n):
        ema[i] = alpha * data[i] + (1.0 - alpha) * ema[i - 1]
    return ema


def calculate_wilder_smoothing(data: np.ndarray, period: int) -> np.ndarray:
    """
    Wilder's Smoothing (Modified Moving Average, alpha = 1 / period).
    Used in RSI, ATR, and ADX calculations.
    Initial seed: Sum of the first `period` elements.
    """
    n = len(data)
    smoothed = np.full(n, np.nan, dtype=np.float64)
    if n < period:
        return smoothed

    # Initial seed: simple sum or mean
    smoothed[period - 1] = np.mean(data[:period])
    alpha = 1.0 / period
    for i in range(period, n):
        smoothed[i] = alpha * data[i] + (1.0 - alpha) * smoothed[i - 1]
    return smoothed


def calculate_rsi(close: np.ndarray, period: int = 14) -> np.ndarray:
    """
    Relative Strength Index (RSI 14) with Wilder's Smoothing.
    """
    n = len(close)
    rsi = np.full(n, np.nan, dtype=np.float64)
    if n <= period:
        return rsi

    delta = np.diff(close)
    gains = np.where(delta > 0, delta, 0.0)
    losses = np.where(delta < 0, -delta, 0.0)

    # Wilder's smoothing over gains and losses
    avg_gain = np.full(len(delta), np.nan, dtype=np.float64)
    avg_loss = np.full(len(delta), np.nan, dtype=np.float64)

    avg_gain[period - 1] = np.mean(gains[:period])
    avg_loss[period - 1] = np.mean(losses[:period])

    for i in range(period, len(delta)):
        avg_gain[i] = (avg_gain[i - 1] * (period - 1) + gains[i]) / period
        avg_loss[i] = (avg_loss[i - 1] * (period - 1) + losses[i]) / period

    for i in range(period - 1, len(delta)):
        ag = avg_gain[i]
        al = avg_loss[i]
        if al == 0.0:
            rsi[i + 1] = 100.0 if ag > 0 else 50.0
        else:
            rs = ag / al
            rsi[i + 1] = 100.0 - (100.0 / (1.0 + rs))

    return rsi


def calculate_macd(
    close: np.ndarray,
    fast_period: int = 12,
    slow_period: int = 26,
    signal_period: int = 9
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """
    MACD (12, 26, 9):
    MACD Line = Fast EMA(12) - Slow EMA(26)
    Signal Line = EMA(9) of MACD Line
    Histogram = MACD Line - Signal Line
    """
    n = len(close)
    macd_line = np.full(n, np.nan, dtype=np.float64)
    signal_line = np.full(n, np.nan, dtype=np.float64)
    histogram = np.full(n, np.nan, dtype=np.float64)

    if n < slow_period:
        return macd_line, signal_line, histogram

    fast_ema = calculate_ema(close, fast_period)
    slow_ema = calculate_ema(close, slow_period)

    valid_mask = ~np.isnan(fast_ema) & ~np.isnan(slow_ema)
    macd_line[valid_mask] = fast_ema[valid_mask] - slow_ema[valid_mask]

    # Calculate EMA 9 of MACD line
    valid_indices = np.where(valid_mask)[0]
    if len(valid_indices) >= signal_period:
        macd_valid = macd_line[valid_indices]
        sig_valid = calculate_ema(macd_valid, signal_period)
        signal_line[valid_indices] = sig_valid

        hist_mask = ~np.isnan(macd_line) & ~np.isnan(signal_line)
        histogram[hist_mask] = macd_line[hist_mask] - signal_line[hist_mask]

    return macd_line, signal_line, histogram


def calculate_atr(
    high: np.ndarray,
    low: np.ndarray,
    close: np.ndarray,
    period: int = 14
) -> np.ndarray:
    """
    Average True Range (ATR 14) with Wilder's Smoothing.
    True Range = max(High - Low, |High - PrevClose|, |Low - PrevClose|)
    """
    n = len(close)
    atr = np.full(n, np.nan, dtype=np.float64)
    if n < period:
        return atr

    tr = np.empty(n, dtype=np.float64)
    tr[0] = high[0] - low[0]
    for i in range(1, n):
        hl = high[i] - low[i]
        hpc = abs(high[i] - close[i - 1])
        lpc = abs(low[i] - close[i - 1])
        tr[i] = max(hl, hpc, lpc)

    # Wilder's smoothing
    atr[period - 1] = np.mean(tr[:period])
    for i in range(period, n):
        atr[i] = (atr[i - 1] * (period - 1) + tr[i]) / period

    return atr


def calculate_adx(
    high: np.ndarray,
    low: np.ndarray,
    close: np.ndarray,
    period: int = 14
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """
    Average Directional Index (ADX 14) with Wilder's Smoothing.
    Returns: (ADX, Plus_DI, Minus_DI)
    """
    n = len(close)
    adx = np.full(n, np.nan, dtype=np.float64)
    plus_di = np.full(n, np.nan, dtype=np.float64)
    minus_di = np.full(n, np.nan, dtype=np.float64)

    # Minimum warm-up: 2 * period bars
    if n < 2 * period:
        return adx, plus_di, minus_di

    # 1. Directional Movements and True Range
    plus_dm = np.zeros(n, dtype=np.float64)
    minus_dm = np.zeros(n, dtype=np.float64)
    tr = np.empty(n, dtype=np.float64)
    tr[0] = high[0] - low[0]

    for i in range(1, n):
        up_move = high[i] - high[i - 1]
        down_move = low[i - 1] - low[i]

        if up_move > down_move and up_move > 0:
            plus_dm[i] = up_move
        if down_move > up_move and down_move > 0:
            minus_dm[i] = down_move

        hl = high[i] - low[i]
        hpc = abs(high[i] - close[i - 1])
        lpc = abs(low[i] - close[i - 1])
        tr[i] = max(hl, hpc, lpc)

    # 2. Wilder's smoothed +DM, -DM, and TR
    smooth_pdm = np.full(n, np.nan, dtype=np.float64)
    smooth_mdm = np.full(n, np.nan, dtype=np.float64)
    smooth_tr = np.full(n, np.nan, dtype=np.float64)

    smooth_pdm[period] = np.sum(plus_dm[1:period + 1])
    smooth_mdm[period] = np.sum(minus_dm[1:period + 1])
    smooth_tr[period] = np.sum(tr[1:period + 1])

    for i in range(period + 1, n):
        smooth_pdm[i] = smooth_pdm[i - 1] - (smooth_pdm[i - 1] / period) + plus_dm[i]
        smooth_mdm[i] = smooth_mdm[i - 1] - (smooth_mdm[i - 1] / period) + minus_dm[i]
        smooth_tr[i] = smooth_tr[i - 1] - (smooth_tr[i - 1] / period) + tr[i]

    # 3. Calculate +DI and -DI
    dx = np.full(n, np.nan, dtype=np.float64)
    for i in range(period, n):
        if smooth_tr[i] > 0:
            p_di = 100.0 * (smooth_pdm[i] / smooth_tr[i])
            m_di = 100.0 * (smooth_mdm[i] / smooth_tr[i])
            plus_di[i] = p_di
            minus_di[i] = m_di
            di_sum = p_di + m_di
            if di_sum > 0:
                dx[i] = 100.0 * (abs(p_di - m_di) / di_sum)

    # 4. Smooth DX to get ADX
    adx_start = 2 * period - 1
    if n > adx_start:
        valid_dx_slice = dx[period:adx_start + 1]
        if not np.any(np.isnan(valid_dx_slice)):
            adx[adx_start] = np.mean(valid_dx_slice)
            for i in range(adx_start + 1, n):
                if not np.isnan(dx[i]):
                    adx[i] = (adx[i - 1] * (period - 1) + dx[i]) / period

    return adx, plus_di, minus_di


class IndicatorCalculator:
    """
    Unified indicator computing engine. Takes completed candles from CandleRingBuffer
    and produces fully validated IndicatorSnapshot models.
    """
    _snapshot_cache: dict[tuple[str, CandleTimeframe, datetime], IndicatorSnapshot] = {}

    @classmethod
    def clear_cache(cls) -> None:
        """Clears the in-memory indicator snapshot cache."""
        cls._snapshot_cache.clear()

    @classmethod
    def compute_snapshot(
        cls,
        buffer: CandleRingBuffer,
        timeframe: CandleTimeframe,
        symbol: str = "XAUUSD"
    ) -> Optional[IndicatorSnapshot]:
        """
        Computes all Phase 1 indicators on the latest completed candle.
        Returns None if buffer is completely empty.
        Uses in-memory cache keyed by (symbol, timeframe, timestamp) for high-speed replay.
        """
        candles = buffer.get_candles(timeframe)
        if not candles:
            return None

        latest_candle = candles[-1]
        cache_key = (symbol, timeframe, latest_candle.timestamp_utc)
        if cache_key in cls._snapshot_cache:
            return cls._snapshot_cache[cache_key]

        arrays = buffer.get_numpy(timeframe)
        close = arrays["close"]
        high = arrays["high"]
        low = arrays["low"]
        n = len(close)

        # 1. EMAs
        ema_20_arr = calculate_ema(close, 20)
        ema_50_arr = calculate_ema(close, 50)
        ema_200_arr = calculate_ema(close, 200)

        # 2. RSI 14
        rsi_14_arr = calculate_rsi(close, 14)

        # 3. MACD (12, 26, 9)
        macd_line_arr, macd_sig_arr, macd_hist_arr = calculate_macd(close, 12, 26, 9)

        # 4. ATR 14
        atr_14_arr = calculate_atr(high, low, close, 14)

        # 5. ADX 14
        adx_14_arr, plus_di_arr, minus_di_arr = calculate_adx(high, low, close, 14)

        def to_opt_float(val: float) -> Optional[float]:
            return None if np.isnan(val) else round(float(val), 5)

        res = IndicatorSnapshot(
            symbol=symbol,
            timeframe=timeframe,
            timestamp_utc=latest_candle.timestamp_utc,
            close=latest_candle.close,
            ema_20=to_opt_float(ema_20_arr[-1]),
            ema_50=to_opt_float(ema_50_arr[-1]),
            ema_200=to_opt_float(ema_200_arr[-1]),
            rsi_14=to_opt_float(rsi_14_arr[-1]),
            macd_line=to_opt_float(macd_line_arr[-1]),
            macd_signal=to_opt_float(macd_sig_arr[-1]),
            macd_hist=to_opt_float(macd_hist_arr[-1]),
            atr_14=to_opt_float(atr_14_arr[-1]),
            adx_14=to_opt_float(adx_14_arr[-1]),
            plus_di_14=to_opt_float(plus_di_arr[-1]),
            minus_di_14=to_opt_float(minus_di_arr[-1]),
            candle_count=n,
            is_warmed_up=buffer.is_warmed_up(timeframe, min_candles=200)
        )
        cls._snapshot_cache[cache_key] = res
        return res
