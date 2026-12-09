"""
Zero-Lookahead Point-in-Time Historical Candle Aggregator.
Project: XAUUSD AI TRADER v2.1
Sub-Phase: 7.4 Walk-Forward Validation & Strategy Improvement

Aggregates historical M1 candles into UTC-aligned M5, M15, H1, H4, and D1 candles.
Guarantees that higher-timeframe candles become visible ONLY after their
closing timestamp has elapsed, strictly preventing look-ahead bias.

Completeness & Gap Policy:
1. Scheduled Daily Rollover: 22:00:00 to 22:59:59 UTC (Mon-Fri) is a scheduled closure.
   Constituent minutes during hour 22 are expected closures, NOT missing data.
   An H4 candle for 20:00-23:59 requires exactly 180 active minutes (120 pre-rollover + 60 post-rollover).
   A full D1 candle requires exactly 1,380 active minutes (1,320 pre-rollover + 60 post-rollover).
2. Scheduled Weekend Closure: Friday close (after 21:59 UTC) through Sunday open (22:00/23:00 UTC).
   Candles truncated across the weekend boundary are marked INCOMPLETE_WEEKEND_TRUNCATION and discarded.
3. Active-Session Data Gaps: Any missing M1 minute during active market hours increments missing_minutes
   and marks the bar INCOMPLETE_ACTIVE_GAP. The bar is strictly aborted and NEVER emitted.
4. Dataset Boundaries: Partial bars beginning mid-window at dataset start or cut off at dataset end
   are marked INCOMPLETE_BOUNDARY and strictly discarded.
"""
from typing import Optional, Any
from enum import Enum
from datetime import datetime, timezone, timedelta

from backend.core.types import Candle, CandleTimeframe
from backend.core.logger import logger


class CompletenessStatus(str, Enum):
    COMPLETE = "COMPLETE"
    INCOMPLETE_ACTIVE_GAP = "INCOMPLETE_ACTIVE_GAP"
    INCOMPLETE_BOUNDARY = "INCOMPLETE_BOUNDARY"
    INCOMPLETE_WEEKEND_TRUNCATION = "INCOMPLETE_WEEKEND_TRUNCATION"
    INCOMPLETE_SUNDAY_REOPEN_PARTIAL = "INCOMPLETE_SUNDAY_REOPEN_PARTIAL"
    INCOMPLETE_FRIDAY_CLOSE_PARTIAL = "INCOMPLETE_FRIDAY_CLOSE_PARTIAL"


class HistoricalPartialCandle:
    """Accumulates constituent M1 candles for a specific higher timeframe window with audit tracking."""
    def __init__(
        self,
        symbol: str,
        timeframe: CandleTimeframe,
        start_utc: datetime,
        expected_active_minutes: int
    ):
        self.symbol = symbol
        self.timeframe = timeframe
        self.start_utc = start_utc
        self.expected_active_minutes = expected_active_minutes
        self.open: Optional[float] = None
        self.high: float = float("-inf")
        self.low: float = float("inf")
        self.close: Optional[float] = None
        self.volume: float = 0.0
        self.tick_count: int = 0
        self.m1_count: int = 0
        self.missing_minutes: int = 0
        self.completeness_status: CompletenessStatus = CompletenessStatus.COMPLETE
        self.scheduled_closures_encountered: list[str] = []

    def add_m1(self, candle: Candle) -> None:
        if self.open is None:
            self.open = candle.open
        self.high = max(self.high, candle.high)
        self.low = min(self.low, candle.low)
        self.close = candle.close
        self.volume += candle.volume
        self.tick_count += candle.tick_count
        self.m1_count += 1

    def mark_active_gap(self, count: int = 1) -> None:
        self.missing_minutes += count
        self.completeness_status = CompletenessStatus.INCOMPLETE_ACTIVE_GAP

    def is_valid_complete(self) -> bool:
        return (
            self.completeness_status == CompletenessStatus.COMPLETE
            and self.missing_minutes == 0
            and self.m1_count == self.expected_active_minutes
            and self.open is not None
            and self.close is not None
        )

    def build_closed_candle(self) -> Candle:
        if not self.is_valid_complete():
            raise ValueError(
                f"Cannot build closed candle: Status={self.completeness_status}, "
                f"Received={self.m1_count}/{self.expected_active_minutes}, Missing={self.missing_minutes}"
            )
        return Candle(
            symbol=self.symbol,
            timeframe=self.timeframe,
            timestamp_utc=self.start_utc,
            open=self.open,
            high=self.high,
            low=self.low,
            close=self.close,
            volume=self.volume,
            is_closed=True,
            tick_count=self.tick_count
        )


class HistoricalCandleAggregator:
    """
    Point-in-Time Historical Candle Aggregator with Audit-Grade Gap and Closure Handling.
    
    Guarantees:
    1. Zero Lookahead: An M5 candle for 10:00-10:05 is emitted ONLY upon receipt
       of the completed 10:04 M1 candle.
    2. UTC Boundary Alignment: Partials always anchor to UTC modulo intervals.
    3. Gap & Incomplete Rejection: If any active-session M1 candle is missing during an interval,
       the higher timeframe candle is aborted rather than emitted as a distorted bar.
    4. Scheduled Rollover Awareness: Recognizes 22:00-22:59 UTC daily closure without discarding
       constituent-complete H4 (20:00-23:59) or D1 bars.
    """
    def __init__(self, symbol: str = "XAUUSD"):
        self.symbol = symbol
        self._last_m1_ts: Optional[datetime] = None

        self._current_m5: Optional[HistoricalPartialCandle] = None
        self._current_m15: Optional[HistoricalPartialCandle] = None
        self._current_h1: Optional[HistoricalPartialCandle] = None
        self._current_h4: Optional[HistoricalPartialCandle] = None
        self._current_d1: Optional[HistoricalPartialCandle] = None

        # Telemetry: Completed vs Discarded Bar Counts
        self._completed_counts: dict[CandleTimeframe, int] = {
            CandleTimeframe.M5: 0,
            CandleTimeframe.M15: 0,
            CandleTimeframe.H1: 0,
            CandleTimeframe.H4: 0,
            CandleTimeframe.D1: 0,
        }
        self._discarded_counts: dict[CandleTimeframe, int] = {
            CandleTimeframe.M5: 0,
            CandleTimeframe.M15: 0,
            CandleTimeframe.H1: 0,
            CandleTimeframe.H4: 0,
            CandleTimeframe.D1: 0,
        }
        self._first_bar_ts: dict[CandleTimeframe, Optional[datetime]] = {
            CandleTimeframe.M5: None,
            CandleTimeframe.M15: None,
            CandleTimeframe.H1: None,
            CandleTimeframe.H4: None,
            CandleTimeframe.D1: None,
        }
        self._warmup_milestone_ts: dict[str, Optional[datetime]] = {
            "H1_EMA200_700bars": None,
            "H4_EMA200_200bars": None,
            "H4_EMA200_700bars": None,
            "D1_EMA200_200bars": None,
        }
        self._discard_audit_log: list[dict[str, Any]] = []

    @staticmethod
    def is_scheduled_closure(ts: datetime) -> bool:
        """
        Determines if a UTC timestamp falls within a scheduled market closure:
        1. Daily Rollover Settlement: 22:00:00 to 22:59:59 UTC Monday through Friday.
        2. Weekend Closure: Friday after 21:59:00 UTC through Sunday before 22:00:00 UTC.
        3. All of Saturday (UTC).
        """
        ts_utc = ts.astimezone(timezone.utc)
        weekday = ts_utc.weekday()  # Monday is 0, Sunday is 6
        hour = ts_utc.hour

        # Saturday is closed
        if weekday == 5:
            return True

        # Sunday closed before 22:00 UTC
        if weekday == 6 and hour < 22:
            return True

        # Friday closed after 21:59 UTC
        if weekday == 4 and hour >= 22:
            return True

        # Mon-Thu daily rollover closure during hour 22 UTC
        if weekday in (0, 1, 2, 3) and hour == 22:
            return True

        return False

    @staticmethod
    def get_boundary(ts: datetime, timeframe: CandleTimeframe) -> datetime:
        """Calculates the UTC start boundary for a candle."""
        ts_utc = ts.astimezone(timezone.utc)
        minute = ts_utc.minute
        hour = ts_utc.hour
        if timeframe == CandleTimeframe.M1:
            return ts_utc.replace(minute=minute, second=0, microsecond=0)
        elif timeframe == CandleTimeframe.M5:
            boundary_minute = (minute // 5) * 5
            return ts_utc.replace(minute=boundary_minute, second=0, microsecond=0)
        elif timeframe == CandleTimeframe.M15:
            boundary_minute = (minute // 15) * 15
            return ts_utc.replace(minute=boundary_minute, second=0, microsecond=0)
        elif timeframe == CandleTimeframe.H1:
            return ts_utc.replace(minute=0, second=0, microsecond=0)
        elif timeframe == CandleTimeframe.H4:
            boundary_hour = (hour // 4) * 4
            return ts_utc.replace(hour=boundary_hour, minute=0, second=0, microsecond=0)
        elif timeframe == CandleTimeframe.D1:
            return ts_utc.replace(hour=0, minute=0, second=0, microsecond=0)
        else:
            raise ValueError(f"Unsupported timeframe: {timeframe}")

    def get_expected_active_minutes(self, start_utc: datetime, timeframe: CandleTimeframe) -> int:
        """
        Computes the exact number of active trading minutes scheduled within the candle window in O(1) time.
        Accounts for scheduled rollover (22:00-22:59 UTC Mon-Fri) and weekend closures without fabricating data.
        """
        ts = start_utc.astimezone(timezone.utc)
        weekday = ts.weekday()  # Monday=0, Sunday=6
        hour = ts.hour

        if timeframe == CandleTimeframe.M1:
            return 0 if self.is_scheduled_closure(ts) else 1

        elif timeframe == CandleTimeframe.M5:
            return 0 if self.is_scheduled_closure(ts) else 5

        elif timeframe == CandleTimeframe.M15:
            return 0 if self.is_scheduled_closure(ts) else 15

        elif timeframe == CandleTimeframe.H1:
            # Mon-Thu daily rollover closure during hour 22 UTC
            if weekday in (0, 1, 2, 3) and hour == 22:
                return 0
            if weekday == 4 and hour >= 22:
                return 0
            if weekday == 5 or (weekday == 6 and hour < 22):
                return 0
            return 60

        elif timeframe == CandleTimeframe.H4:
            if weekday in (0, 1, 2, 3):
                # 20:00-23:59 window spans hour 22 rollover (120 min pre + 60 min post = 180 min)
                if hour == 20:
                    return 180
                else:
                    return 240
            elif weekday == 4:
                # Friday: closes at 21:59 UTC
                if hour == 20:
                    return 120
                else:
                    return 240
            elif weekday == 6:
                # Sunday open (22:00 or 23:00)
                return 120 if hour == 20 else 0
            return 0

        elif timeframe == CandleTimeframe.D1:
            if weekday in (0, 1, 2, 3):
                return 1380  # 23 hours * 60 min (skipping hour 22 rollover)
            elif weekday == 4:
                return 1320  # Friday: 22 hours * 60 min (00:00 to 21:59)
            elif weekday == 6:
                return 120   # Sunday evening session (22:00 to 23:59)
            return 0

        else:
            raise ValueError(f"Unsupported timeframe: {timeframe}")

    def process_m1(self, m1: Candle) -> list[Candle]:
        """
        Processes a single M1 candle in chronological order.
        Returns a list of newly completed higher-timeframe candles (if any closed at this step).
        Guarantees zero lookahead and strict rejection of materially incomplete bars.
        """
        if m1.timeframe != CandleTimeframe.M1:
            raise ValueError(f"HistoricalCandleAggregator expects M1 candle, received {m1.timeframe}")

        ts = m1.timestamp_utc.astimezone(timezone.utc)
        completed: list[Candle] = []

        # 1. Chronological sequencing & Gap analysis
        if self._last_m1_ts is not None:
            if ts <= self._last_m1_ts:
                logger.warning(f"Skipping out-of-order or duplicate historical M1 candle at {ts}")
                return []

            delta = (ts - self._last_m1_ts).total_seconds()
            if delta > 60.0:
                # Gap detected between _last_m1_ts and ts
                # Check if all missing minutes are scheduled closures or if active minutes were dropped
                missing_start = self._last_m1_ts + timedelta(minutes=1)
                active_dropped_count = 0
                curr = missing_start
                while curr < ts:
                    if not self.is_scheduled_closure(curr):
                        active_dropped_count += 1
                    curr += timedelta(minutes=1)

                if active_dropped_count > 0:
                    # Active-session data drop: mark all affected partials as INCOMPLETE_ACTIVE_GAP
                    for partial in [self._current_m5, self._current_m15, self._current_h1, self._current_h4, self._current_d1]:
                        if partial is not None:
                            partial.mark_active_gap(active_dropped_count)
                else:
                    # The gap was entirely composed of scheduled market closure (e.g. 22:00 rollover or weekend)
                    closure_desc = f"Scheduled closure from {self._last_m1_ts} to {ts}"
                    for partial in [self._current_h4, self._current_d1]:
                        if partial is not None:
                            partial.scheduled_closures_encountered.append(closure_desc)

        self._last_m1_ts = ts

        # 2. Step each timeframe
        for tf, duration in [
            (CandleTimeframe.M5, 5),
            (CandleTimeframe.M15, 15),
            (CandleTimeframe.H1, 60),
            (CandleTimeframe.H4, 240),
            (CandleTimeframe.D1, 1440),
        ]:
            closed = self._step_timeframe(m1, tf, duration)
            if closed:
                self._record_closed_candle(closed)
                completed.append(closed)

        return completed

    def _get_partial(self, timeframe: CandleTimeframe) -> Optional[HistoricalPartialCandle]:
        if timeframe == CandleTimeframe.M5:
            return self._current_m5
        elif timeframe == CandleTimeframe.M15:
            return self._current_m15
        elif timeframe == CandleTimeframe.H1:
            return self._current_h1
        elif timeframe == CandleTimeframe.H4:
            return self._current_h4
        elif timeframe == CandleTimeframe.D1:
            return self._current_d1
        return None

    def _set_partial(self, timeframe: CandleTimeframe, partial: Optional[HistoricalPartialCandle]) -> None:
        if timeframe == CandleTimeframe.M5:
            self._current_m5 = partial
        elif timeframe == CandleTimeframe.M15:
            self._current_m15 = partial
        elif timeframe == CandleTimeframe.H1:
            self._current_h1 = partial
        elif timeframe == CandleTimeframe.H4:
            self._current_h4 = partial
        elif timeframe == CandleTimeframe.D1:
            self._current_d1 = partial

    def _step_timeframe(
        self,
        m1: Candle,
        timeframe: CandleTimeframe,
        window_minutes: int
    ) -> Optional[Candle]:
        ts_utc = m1.timestamp_utc.astimezone(timezone.utc)
        boundary = self.get_boundary(ts_utc, timeframe)
        current_partial = self._get_partial(timeframe)

        # Case A: No active partial accumulator
        if current_partial is None:
            # Special Case: Sunday market reopening for H4 (market opens at 22:00 UTC inside 20:00 boundary)
            if timeframe == CandleTimeframe.H4 and ts_utc.weekday() == 6 and ts_utc.hour == 22 and ts_utc.minute == 0:
                expected_active = 120
                new_partial = HistoricalPartialCandle(self.symbol, timeframe, boundary, expected_active)
                new_partial.completeness_status = CompletenessStatus.INCOMPLETE_SUNDAY_REOPEN_PARTIAL
                new_partial.add_m1(m1)
                self._set_partial(timeframe, new_partial)
                return None

            # Check if this M1 candle matches the boundary start
            if m1.timestamp_utc == boundary:
                expected_active = self.get_expected_active_minutes(boundary, timeframe)
                if expected_active == 0:
                    # Scheduled closed window
                    return None
                new_partial = HistoricalPartialCandle(self.symbol, timeframe, boundary, expected_active)
                # Friday close partial window: H4 at 20:00 on Friday only has 120 min before weekend
                if timeframe == CandleTimeframe.H4 and ts_utc.weekday() == 4 and ts_utc.hour == 20:
                    new_partial.completeness_status = CompletenessStatus.INCOMPLETE_FRIDAY_CLOSE_PARTIAL

                new_partial.add_m1(m1)
                self._set_partial(timeframe, new_partial)
                # If window is single minute, build immediately
                if new_partial.is_valid_complete():
                    self._set_partial(timeframe, None)
                    return new_partial.build_closed_candle()
            return None

        # Case B: Partial accumulator belongs to an earlier window (boundary rollover happened)
        if current_partial.start_utc != boundary:
            # The prior partial reached the end of its window
            closed_candle = None
            if current_partial.is_valid_complete():
                closed_candle = current_partial.build_closed_candle()
            else:
                self._discarded_counts[timeframe] += 1
                self._discard_audit_log.append({
                    "timeframe": timeframe.value,
                    "start_utc": current_partial.start_utc.isoformat(),
                    "status": current_partial.completeness_status.value,
                    "received": current_partial.m1_count,
                    "expected": current_partial.expected_active_minutes,
                    "missing": current_partial.missing_minutes,
                    "reason": "MATERIAL_INCOMPLETENESS_AT_WINDOW_EXPIRY"
                })

            # Start new partial for current window if on boundary
            if timeframe == CandleTimeframe.H4 and ts_utc.weekday() == 6 and ts_utc.hour == 22 and ts_utc.minute == 0:
                expected_active = 120
                new_partial = HistoricalPartialCandle(self.symbol, timeframe, boundary, expected_active)
                new_partial.completeness_status = CompletenessStatus.INCOMPLETE_SUNDAY_REOPEN_PARTIAL
                new_partial.add_m1(m1)
                self._set_partial(timeframe, new_partial)
            elif m1.timestamp_utc == boundary:
                expected_active = self.get_expected_active_minutes(boundary, timeframe)
                new_partial = HistoricalPartialCandle(self.symbol, timeframe, boundary, expected_active)
                if timeframe == CandleTimeframe.H4 and ts_utc.weekday() == 4 and ts_utc.hour == 20:
                    new_partial.completeness_status = CompletenessStatus.INCOMPLETE_FRIDAY_CLOSE_PARTIAL
                new_partial.add_m1(m1)
                self._set_partial(timeframe, new_partial)
            else:
                self._set_partial(timeframe, None)

            return closed_candle

        # Case C: Partial belongs to current window
        current_partial.add_m1(m1)

        # Check if window is now complete
        # Candle is complete if it has accumulated all expected active minutes
        # AND it is the final minute of the window (e.g. window_end - 1 min)
        window_end = boundary + timedelta(minutes=window_minutes)
        is_at_closing_edge = (m1.timestamp_utc == window_end - timedelta(minutes=1))

        # Special case: for Friday early close or 20:00 rollover where trading ceases before window_end
        # An H4 candle for 20:00-23:59 finishes at 23:59.
        if current_partial.is_valid_complete() and is_at_closing_edge:
            self._set_partial(timeframe, None)
            return current_partial.build_closed_candle()

        return None

    def _record_closed_candle(self, candle: Candle) -> None:
        """Internal telemetry updating completed counts and indicator warmup milestones."""
        tf = candle.timeframe
        self._completed_counts[tf] += 1
        if self._first_bar_ts[tf] is None:
            self._first_bar_ts[tf] = candle.timestamp_utc

        cnt = self._completed_counts[tf]
        # H1 Warmup: 700 bars required for <= 0.1% EMA200 residual seed error
        if tf == CandleTimeframe.H1 and cnt == 700 and self._warmup_milestone_ts["H1_EMA200_700bars"] is None:
            self._warmup_milestone_ts["H1_EMA200_700bars"] = candle.timestamp_utc

        # H4 Warmup: 200 bars minimal, 700 bars robust
        if tf == CandleTimeframe.H4:
            if cnt == 200 and self._warmup_milestone_ts["H4_EMA200_200bars"] is None:
                self._warmup_milestone_ts["H4_EMA200_200bars"] = candle.timestamp_utc
            if cnt == 700 and self._warmup_milestone_ts["H4_EMA200_700bars"] is None:
                self._warmup_milestone_ts["H4_EMA200_700bars"] = candle.timestamp_utc

        # D1 Warmup: 200 bars minimal
        if tf == CandleTimeframe.D1 and cnt == 200 and self._warmup_milestone_ts["D1_EMA200_200bars"] is None:
            self._warmup_milestone_ts["D1_EMA200_200bars"] = candle.timestamp_utc

    def get_completed_count(self, timeframe: CandleTimeframe) -> int:
        """Returns the total number of strictly completed bars emitted for a timeframe."""
        return self._completed_counts.get(timeframe, 0)

    def get_discarded_count(self, timeframe: CandleTimeframe) -> int:
        """Returns the total number of discarded incomplete bars for a timeframe."""
        return self._discarded_counts.get(timeframe, 0)

    def get_first_candle_timestamp(self, timeframe: CandleTimeframe) -> Optional[datetime]:
        """Returns the timestamp of the first completed bar emitted for a timeframe."""
        return self._first_bar_ts.get(timeframe)

    def get_discard_audit_log(self) -> list[dict[str, Any]]:
        """Returns the complete audit log of all discarded incomplete candles."""
        return list(self._discard_audit_log)

    def get_indicator_readiness(self, timeframe: CandleTimeframe, ema_period: int = 200) -> dict[str, Any]:
        """
        Enforces Part C historical data sufficiency and warmup convergence guarantees:
        1. H1 EMA200: Requires >= 700 completed H1 bars to decay initial seed error below 0.1%.
        2. H4 EMA200: Requires >= 200 completed H4 bars minimal, >= 700 bars for 0.1% convergence.
        3. D1 EMA200: INSUFFICIENT DATA IN 2024. A single calendar year has only ~258 trading days;
           D1 EMA200 cannot achieve 700-bar (or even 200-bar until late Q4) convergence without pre-2024 data.
        """
        completed = self.get_completed_count(timeframe)

        if timeframe == CandleTimeframe.H1:
            required = 700  # Truncation remedy: (1 - 2/201)^700 <= 0.09%
            is_ready = completed >= required
            first_valid = self._warmup_milestone_ts.get("H1_EMA200_700bars")
            return {
                "timeframe": "H1",
                "indicator": f"EMA{ema_period}",
                "completed_bars": completed,
                "required_bars": required,
                "is_warmup_sufficient": is_ready,
                "first_valid_timestamp_utc": first_valid.isoformat() if first_valid else None,
                "residual_seed_error_pct": round(((1.0 - 2.0 / (ema_period + 1.0)) ** max(1, completed)) * 100.0, 4),
                "status": "READY" if is_ready else "WARMING_UP",
                "restriction_note": "H1 EMA200 requires at least 700 completed bars to eliminate initial seed truncation error."
            }

        elif timeframe == CandleTimeframe.H4:
            required_min = 200
            required_robust = 700
            is_ready = completed >= required_min
            first_valid = self._warmup_milestone_ts.get("H4_EMA200_200bars")
            first_robust = self._warmup_milestone_ts.get("H4_EMA200_700bars")
            return {
                "timeframe": "H4",
                "indicator": f"EMA{ema_period}",
                "completed_bars": completed,
                "required_bars_minimal": required_min,
                "required_bars_robust": required_robust,
                "is_warmup_sufficient": is_ready,
                "first_valid_timestamp_utc": first_valid.isoformat() if first_valid else None,
                "first_robust_timestamp_utc": first_robust.isoformat() if first_robust else None,
                "residual_seed_error_pct": round(((1.0 - 2.0 / (ema_period + 1.0)) ** max(1, completed)) * 100.0, 4),
                "status": "READY" if is_ready else "WARMING_UP",
                "restriction_note": "H4 EMA200 may be evaluated only after reaching at least 200 completed H4 bars (~34 trading days)."
            }

        elif timeframe == CandleTimeframe.D1:
            # Explicit constraint: D1 EMA200 cannot warm up on 2024-only data
            first_valid = self._warmup_milestone_ts.get("D1_EMA200_200bars")
            return {
                "timeframe": "D1",
                "indicator": f"EMA{ema_period}",
                "completed_bars": completed,
                "required_bars": 700,
                "is_warmup_sufficient": False,
                "first_valid_timestamp_utc": first_valid.isoformat() if first_valid else None,
                "residual_seed_error_pct": round(((1.0 - 2.0 / (ema_period + 1.0)) ** max(1, completed)) * 100.0, 4),
                "status": "INVALID_FOR_2024_ONLY_DATASET",
                "restriction_note": (
                    "CRITICAL RESTRICTION: D1 EMA200 cannot be treated as valid during 2024. "
                    "2024 has only ~258 trading days; achieving 700 completed D1 bars requires ~3 years "
                    "of genuine historical data (2021-2023). Fabricating pre-2024 data is strictly forbidden."
                )
            }

        else:
            return {
                "timeframe": timeframe.value,
                "completed_bars": completed,
                "is_warmup_sufficient": completed >= ema_period,
                "status": "READY" if completed >= ema_period else "WARMING_UP"
            }

