from typing import Optional
from datetime import datetime, timezone, timedelta
from pydantic import BaseModel, Field

from backend.core.types import Candle, CandleTimeframe
from backend.core.logger import logger
from backend.core.events import event_bus


class CandleClosedEvent(BaseModel):
    """Dispatched strictly upon complete bar close. Lookahead bias is prevented."""
    candle: Candle


class GapDetectedEvent(BaseModel):
    """Dispatched when a gap in incoming M1 candles is detected."""
    expected_timestamp_utc: datetime
    received_timestamp_utc: datetime
    gap_duration_seconds: float


class PartialCandleBuilder:
    """Internal helper to aggregate M1 candles into a higher-timeframe candle."""
    def __init__(self, symbol: str, timeframe: CandleTimeframe, start_timestamp_utc: datetime):
        self.symbol = symbol
        self.timeframe = timeframe
        self.start_timestamp_utc = start_timestamp_utc
        self.open: Optional[float] = None
        self.high: float = float("-inf")
        self.low: float = float("inf")
        self.close: Optional[float] = None
        self.volume: float = 0.0
        self.tick_count: int = 0
        self.m1_count: int = 0

    def add_m1(self, candle: Candle) -> None:
        if self.open is None:
            self.open = candle.open
        self.high = max(self.high, candle.high)
        self.low = min(self.low, candle.low)
        self.close = candle.close
        self.volume += candle.volume
        self.tick_count += candle.tick_count
        self.m1_count += 1

    def build_closed_candle(self) -> Candle:
        if self.open is None or self.close is None:
            raise ValueError("Cannot build candle from empty partial builder")
        return Candle(
            symbol=self.symbol,
            timeframe=self.timeframe,
            timestamp_utc=self.start_timestamp_utc,
            open=self.open,
            high=self.high,
            low=self.low,
            close=self.close,
            volume=self.volume,
            is_closed=True,
            tick_count=self.tick_count
        )


class CandleAggregator:
    """
    UTC-Aligned Multi-Timeframe Candle Aggregator (M1 -> M5, M15, H1).
    
    Robustness Guarantees:
    1. Boundary Alignment: Strictly aligns to UTC modulo boundaries (e.g. 5m, 15m, 60m).
    2. Anomaly Filtering: Detects and rejects duplicate or out-of-order M1 candles.
    3. Gap Resilience: Never stitches or creates synthetic candles across gaps (e.g. weekend/holidays).
       When a gap is detected, active higher-timeframe partials are safely aborted rather than
       spanning across hours or days of silence.
    4. Zero Lookahead: Only closed, completed bars are broadcast to the system.
    """
    def __init__(self, symbol: str = "XAUUSD"):
        self.symbol = symbol
        self._last_m1_timestamp: Optional[datetime] = None

        self._current_m5: Optional[PartialCandleBuilder] = None
        self._current_m15: Optional[PartialCandleBuilder] = None
        self._current_h1: Optional[PartialCandleBuilder] = None

    @staticmethod
    def get_candle_boundary(ts: datetime, timeframe: CandleTimeframe) -> datetime:
        """
        Calculates the exact UTC start boundary for a candle containing timestamp `ts`.
        """
        ts_utc = ts.astimezone(timezone.utc)
        minute = ts_utc.minute
        if timeframe == CandleTimeframe.M1:
            boundary_minute = minute
        elif timeframe == CandleTimeframe.M5:
            boundary_minute = (minute // 5) * 5
        elif timeframe == CandleTimeframe.M15:
            boundary_minute = (minute // 15) * 15
        elif timeframe == CandleTimeframe.H1:
            boundary_minute = 0
        else:
            raise ValueError(f"Unsupported timeframe: {timeframe}")

        return ts_utc.replace(minute=boundary_minute, second=0, microsecond=0)

    async def process_m1_candle(self, m1_candle: Candle) -> list[Candle]:
        """
        Ingests a completed M1 candle, updates higher-timeframe builders,
        and returns a list of any newly completed higher-timeframe candles.
        """
        if m1_candle.timeframe != CandleTimeframe.M1:
            raise ValueError(f"Aggregator expects M1 candles, received {m1_candle.timeframe}")

        ts = m1_candle.timestamp_utc.astimezone(timezone.utc)
        completed_candles: list[Candle] = [m1_candle]
        await event_bus.publish(CandleClosedEvent(candle=m1_candle))

        # 1. Anomaly & Gap Checking
        if self._last_m1_timestamp is not None:
            # Duplicate / Out-of-order check
            if ts <= self._last_m1_timestamp:
                logger.warning(
                    f"Ignored out-of-order or duplicate M1 candle: ts={ts} <= last={self._last_m1_timestamp}"
                )
                return []

            delta = (ts - self._last_m1_timestamp).total_seconds()
            if delta > 60.0:
                # Gap detected! Do not span partial candles across the gap.
                gap_sec = delta - 60.0
                logger.warning(f"Market data gap detected: {gap_sec}s gap before candle {ts}")
                await event_bus.publish(
                    GapDetectedEvent(
                        expected_timestamp_utc=self._last_m1_timestamp + timedelta(minutes=1),
                        received_timestamp_utc=ts,
                        gap_duration_seconds=gap_sec
                    )
                )
                # Safely discard any pending partial candles spanning the gap
                self._current_m5 = None
                self._current_m15 = None
                self._current_h1 = None

        self._last_m1_timestamp = ts

        # 2. Process M5 aggregation
        m5_closed = await self._update_timeframe(
            m1_candle, CandleTimeframe.M5, 5, self._current_m5
        )
        if m5_closed:
            completed_candles.append(m5_closed)
            self._current_m5 = None

        # 3. Process M15 aggregation
        m15_closed = await self._update_timeframe(
            m1_candle, CandleTimeframe.M15, 15, self._current_m15
        )
        if m15_closed:
            completed_candles.append(m15_closed)
            self._current_m15 = None

        # 4. Process H1 aggregation
        h1_closed = await self._update_timeframe(
            m1_candle, CandleTimeframe.H1, 60, self._current_h1
        )
        if h1_closed:
            completed_candles.append(h1_closed)
            self._current_h1 = None

        return completed_candles

    async def _update_timeframe(
        self,
        m1: Candle,
        timeframe: CandleTimeframe,
        target_minutes: int,
        current_builder: Optional[PartialCandleBuilder]
    ) -> Optional[Candle]:
        boundary = self.get_candle_boundary(m1.timestamp_utc, timeframe)

        if current_builder is None:
            # Check if this M1 candle matches the start boundary
            if m1.timestamp_utc == boundary:
                current_builder = PartialCandleBuilder(self.symbol, timeframe, boundary)
                self._set_builder(timeframe, current_builder)
            else:
                # Arrived mid-candle without seeing start boundary; wait for next clean boundary
                return None

        current_builder.add_m1(m1)

        # Bar closes when the M1 candle is at (target_minutes - 1) offset from boundary
        close_offset_minutes = target_minutes - 1
        expected_close_m1_time = boundary + timedelta(minutes=close_offset_minutes)

        if m1.timestamp_utc == expected_close_m1_time or current_builder.m1_count >= target_minutes:
            closed_candle = current_builder.build_closed_candle()
            await event_bus.publish(CandleClosedEvent(candle=closed_candle))
            return closed_candle

        return None

    def seed_active_partials(
        self,
        recent_closed_m1: list[Candle],
        now_utc: Optional[datetime] = None,
    ) -> dict[str, int]:
        """
        Seeds currently open partial M5/M15/H1 builders from genuine contiguous closed M1
        bars inside the active UTC boundaries so mid-hour restarts never drop the current hour.
        Preserves gap safety: aborts seeding for a timeframe if any M1 minute from boundary is missing.
        """
        ref_now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        now_minute = ref_now.replace(second=0, microsecond=0)
        by_ts: dict[datetime, Candle] = {}
        for c in recent_closed_m1:
            if c.timeframe != CandleTimeframe.M1 or not c.is_closed:
                continue
            ts = c.timestamp_utc.astimezone(timezone.utc) if c.timestamp_utc.tzinfo else c.timestamp_utc.replace(tzinfo=timezone.utc)
            if ts < now_minute:
                by_ts[ts] = c

        if not by_ts:
            return {"m5_seeded": 0, "m15_seeded": 0, "h1_seeded": 0}

        sorted_ts = sorted(by_ts.keys())
        latest_ts = sorted_ts[-1]
        if self._last_m1_timestamp is None or latest_ts > self._last_m1_timestamp:
            self._last_m1_timestamp = latest_ts

        counts = {"m5_seeded": 0, "m15_seeded": 0, "h1_seeded": 0}
        tf_specs = (
            (CandleTimeframe.M5, "m5_seeded"),
            (CandleTimeframe.M15, "m15_seeded"),
            (CandleTimeframe.H1, "h1_seeded"),
        )
        for tf, key in tf_specs:
            boundary = self.get_candle_boundary(ref_now, tf)
            in_win = [by_ts[t] for t in sorted_ts if boundary <= t < now_minute]
            if not in_win or in_win[0].timestamp_utc.astimezone(timezone.utc) != boundary:
                continue
            # Require contiguous 60-second chain up to latest_ts (never stitch across gaps)
            contiguous = True
            for i in range(1, len(in_win)):
                prev_t = in_win[i - 1].timestamp_utc.astimezone(timezone.utc)
                cur_t = in_win[i].timestamp_utc.astimezone(timezone.utc)
                if int((cur_t - prev_t).total_seconds()) != 60:
                    contiguous = False
                    break
            if not contiguous:
                continue
            builder = PartialCandleBuilder(self.symbol, tf, boundary)
            for bar in in_win:
                builder.add_m1(bar)
            self._set_builder(tf, builder)
            counts[key] = len(in_win)

        return counts

    def _set_builder(self, tf: CandleTimeframe, builder: Optional[PartialCandleBuilder]) -> None:
        if tf == CandleTimeframe.M5:
            self._current_m5 = builder
        elif tf == CandleTimeframe.M15:
            self._current_m15 = builder
        elif tf == CandleTimeframe.H1:
            self._current_h1 = builder
