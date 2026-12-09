from abc import ABC, abstractmethod
from typing import Optional
from datetime import datetime
from backend.macro.schemas import EconomicEvent, CalendarStatus


class IEconomicCalendarProvider(ABC):
    """
    Abstract interface for macroeconomic calendar feeds.
    Enforces standardized UTC time representations and freshness tracking.
    """
    @abstractmethod
    async def get_events(self, start_utc: datetime, end_utc: datetime) -> list[EconomicEvent]:
        """Fetch scheduled events within the specified UTC interval."""
        pass

    @abstractmethod
    def get_status(self) -> CalendarStatus:
        """Returns current operational status (ONLINE, STALE, OFFLINE)."""
        pass

    @abstractmethod
    def get_last_successful_sync(self) -> Optional[datetime]:
        """Returns the UTC timestamp of the last successful calendar update."""
        pass
