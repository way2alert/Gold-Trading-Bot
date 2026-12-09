from typing import Optional
from datetime import datetime, timezone
from backend.macro.base import IEconomicCalendarProvider
from backend.macro.schemas import EconomicEvent, CalendarStatus, ImpactLevel


class MockEconomicCalendarAdapter(IEconomicCalendarProvider):
    """
    Deterministic mock calendar provider for offline testing and unit tests.
    Allows exact simulation of blackout windows, stale feeds, and outages.
    """
    def __init__(self):
        self._events: list[EconomicEvent] = []
        self._status: CalendarStatus = CalendarStatus.ONLINE
        self._last_sync: Optional[datetime] = datetime.now(timezone.utc)

    def set_events(self, events: list[EconomicEvent]) -> None:
        self._events = events

    def add_event(
        self,
        event_id: str,
        title: str,
        scheduled_time_utc: datetime,
        country: str = "USD",
        impact: ImpactLevel = ImpactLevel.HIGH
    ) -> EconomicEvent:
        classified = EconomicEvent.classify_title(title, country, impact)
        event = EconomicEvent(
            event_id=event_id,
            title=title,
            country=country,
            impact=impact,
            scheduled_time_utc=scheduled_time_utc,
            classified_type=classified
        )
        self._events.append(event)
        return event

    def set_status(self, status: CalendarStatus) -> None:
        self._status = status

    def set_last_successful_sync(self, dt: Optional[datetime]) -> None:
        self._last_sync = dt

    async def get_events(self, start_utc: datetime, end_utc: datetime) -> list[EconomicEvent]:
        if self._status == CalendarStatus.OFFLINE:
            raise ConnectionError("Mock economic calendar is simulated as OFFLINE.")
        
        filtered = [
            e for e in self._events
            if start_utc <= e.scheduled_time_utc <= end_utc
        ]
        return filtered

    def get_status(self) -> CalendarStatus:
        return self._status

    def get_last_successful_sync(self) -> Optional[datetime]:
        return self._last_sync
