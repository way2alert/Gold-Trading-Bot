from collections import deque
from typing import Optional
import numpy as np
from backend.core.types import Candle, CandleTimeframe


class CandleRingBuffer:
    """
    Fixed-capacity circular buffer storing completed OHLCV bars per timeframe.
    Provides fast, zero-copy contiguous NumPy array extractions for vectorized
    technical indicators.
    """
    def __init__(self, capacity: int = 500):
        self.capacity = capacity
        self._buffers: dict[CandleTimeframe, deque[Candle]] = {
            CandleTimeframe.M1: deque(maxlen=capacity),
            CandleTimeframe.M5: deque(maxlen=capacity),
            CandleTimeframe.M15: deque(maxlen=capacity),
            CandleTimeframe.H1: deque(maxlen=capacity),
            CandleTimeframe.H4: deque(maxlen=capacity),
            CandleTimeframe.D1: deque(maxlen=capacity),
        }

    def add_candle(self, candle: Candle) -> None:
        """Adds a completed candle to the appropriate timeframe buffer."""
        if not candle.is_closed:
            raise ValueError("Only completed/closed candles may be added to ring buffer.")
        buf = self._buffers[candle.timeframe]
        
        # Check against duplicate timestamps
        if buf and buf[-1].timestamp_utc == candle.timestamp_utc:
            buf[-1] = candle  # Replace if identical timestamp
        else:
            buf.append(candle)

    def get_candles(self, timeframe: CandleTimeframe) -> list[Candle]:
        """Returns ordered list of candles in the buffer."""
        return list(self._buffers[timeframe])

    def count(self, timeframe: CandleTimeframe) -> int:
        """Returns the number of stored candles for a timeframe."""
        return len(self._buffers[timeframe])

    def is_warmed_up(self, timeframe: CandleTimeframe, min_candles: int = 200) -> bool:
        """Checks if enough candles have accumulated for stable indicator calculation."""
        return len(self._buffers[timeframe]) >= min_candles

    def get_numpy(self, timeframe: CandleTimeframe) -> dict[str, np.ndarray]:
        """
        Extracts contiguous NumPy arrays for mathematical indicator computation:
        'open', 'high', 'low', 'close', 'volume', 'timestamps'
        """
        candles = self._buffers[timeframe]
        n = len(candles)
        if n == 0:
            empty = np.array([], dtype=np.float64)
            return {
                "open": empty,
                "high": empty,
                "low": empty,
                "close": empty,
                "volume": empty,
                "timestamps": np.array([])
            }

        opens = np.empty(n, dtype=np.float64)
        highs = np.empty(n, dtype=np.float64)
        lows = np.empty(n, dtype=np.float64)
        closes = np.empty(n, dtype=np.float64)
        volumes = np.empty(n, dtype=np.float64)
        timestamps = np.empty(n, dtype="datetime64[s]")

        for i, c in enumerate(candles):
            opens[i] = c.open
            highs[i] = c.high
            lows[i] = c.low
            closes[i] = c.close
            volumes[i] = c.volume
            timestamps[i] = np.datetime64(c.timestamp_utc.replace(tzinfo=None), "s")

        return {
            "open": opens,
            "high": highs,
            "low": lows,
            "close": closes,
            "volume": volumes,
            "timestamps": timestamps
        }
