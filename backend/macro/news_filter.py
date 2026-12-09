from datetime import datetime, timezone, timedelta
from typing import Optional
from backend.macro.base import IEconomicCalendarProvider
from backend.macro.schemas import (
    EconomicEvent,
    CalendarStatus,
    NewsFilterDecision,
    ImpactLevel,
    normalize_utc_datetime,
)
from backend.core.logger import logger


class EconomicNewsFilter:
    """
    Macroeconomic News Filter & Blackout Guardian.
    
    Guarantees:
    1. Tracks USD High-Impact Events (NFP, CPI, FOMC, PPI, GDP, Retail Sales).
    2. Enforces configurable pre-event and post-event blackout windows (default 30 mins).
    3. Asymmetric Fail-Closed Policy:
       - On calendar outage or stale data: BLOCKS NEW ENTRIES (can_open_new_trade=False).
       - NEVER abandons existing open paper positions: allow_position_management remains True,
         allowing protective SL/TP execution on fresh market quotes.
    4. Timezone normalized strictly to UTC.
    """
    def __init__(
        self,
        provider: IEconomicCalendarProvider,
        pre_event_blackout_minutes: int = 30,
        post_event_blackout_minutes: int = 30,
        stale_threshold_hours: float = 24.0,
    ):
        self.provider = provider
        self.pre_event_blackout = timedelta(minutes=pre_event_blackout_minutes)
        self.post_event_blackout = timedelta(minutes=post_event_blackout_minutes)
        self.stale_threshold = timedelta(hours=stale_threshold_hours)
        self._cached_events: list[EconomicEvent] = []
        self._last_refresh_failed: bool = False

    async def refresh_calendar(self, current_time_utc: Optional[datetime] = None) -> list[EconomicEvent]:
        """Refreshes the upcoming 48-hour event window from the provider."""
        now_utc = normalize_utc_datetime(current_time_utc or datetime.now(timezone.utc))
        start_utc = now_utc - timedelta(hours=2)
        end_utc = now_utc + timedelta(hours=48)
        try:
            events = await self.provider.get_events(start_utc, end_utc)
            self._cached_events = events
            self._last_refresh_failed = (self.provider.get_status() == CalendarStatus.OFFLINE)
            return events
        except Exception as exc:
            self._last_refresh_failed = True
            logger.error(f"Failed to refresh economic calendar ({type(exc).__name__})")
            return self._cached_events

    def evaluate(self, current_time_utc: Optional[datetime] = None) -> NewsFilterDecision:
        """
        Evaluates whether new trades may be opened given macro economic calendar conditions.
        Always returns allow_position_management=True.
        """
        now_utc = normalize_utc_datetime(current_time_utc or datetime.now(timezone.utc))
        status = self.provider.get_status()

        # 1. Fail-closed on provider OFFLINE or failed refresh
        if status == CalendarStatus.OFFLINE or self._last_refresh_failed:
            return NewsFilterDecision(
                can_open_new_trade=False,
                allow_position_management=True,
                is_in_blackout=False,
                active_event=None,
                reason="Calendar outage: Economic calendar provider is OFFLINE. New trades blocked fail-closed.",
                calendar_status=CalendarStatus.OFFLINE
            )

        # 2. Fail-closed on stale calendar synchronization
        last_sync = self.provider.get_last_successful_sync()
        if last_sync is None or (now_utc - normalize_utc_datetime(last_sync)) > self.stale_threshold:
            return NewsFilterDecision(
                can_open_new_trade=False,
                allow_position_management=True,
                is_in_blackout=False,
                active_event=None,
                reason="Calendar data stale: Last successful calendar sync is older than safety threshold. New trades blocked fail-closed.",
                calendar_status=CalendarStatus.STALE
            )

        # 3. Check for active blackout windows among high-impact USD events
        for event in self._cached_events:
            if not event.is_high_impact_usd():
                continue

            event_time = normalize_utc_datetime(event.scheduled_time_utc)
            blackout_start = event_time - self.pre_event_blackout
            blackout_end = event_time + self.post_event_blackout

            if blackout_start <= now_utc <= blackout_end:
                delta_sec = (event_time - now_utc).total_seconds()
                event_name = event.classified_type.value if event.classified_type else event.title
                
                if delta_sec >= 0:
                    timing_msg = f"{int(delta_sec // 60)}m {int(delta_sec % 60)}s BEFORE release"
                else:
                    timing_msg = f"{int(abs(delta_sec) // 60)}m {int(abs(delta_sec) % 60)}s AFTER release"

                return NewsFilterDecision(
                    can_open_new_trade=False,
                    allow_position_management=True,
                    is_in_blackout=True,
                    active_event=event,
                    reason=f"High-impact USD blackout: [{event_name}] scheduled at {event_time.strftime('%H:%M:%S')} UTC ({timing_msg}).",
                    time_to_event_seconds=delta_sec,
                    calendar_status=CalendarStatus.ONLINE
                )

        # 4. Clean macro window - new entries permitted
        return NewsFilterDecision(
            can_open_new_trade=True,
            allow_position_management=True,
            is_in_blackout=False,
            active_event=None,
            reason="Macro window clear: No high-impact USD events within blackout window.",
            time_to_event_seconds=None,
            calendar_status=CalendarStatus.ONLINE
        )
