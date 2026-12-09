from typing import Any, Optional
from datetime import datetime, timezone
import httpx
from backend.macro.base import IEconomicCalendarProvider
from backend.macro.schemas import (
    EconomicEvent,
    CalendarStatus,
    ImpactLevel,
    is_usd_country_or_currency,
    normalize_utc_datetime,
)
from backend.core.logger import logger


def _parse_finnhub_event_time(raw_time: Any) -> Optional[datetime]:
    """Parses Finnhub event timestamps (naive UTC strings, ISO offsets, Z, or epoch) to UTC."""
    if raw_time is None:
        return None
    if isinstance(raw_time, (int, float)):
        return datetime.fromtimestamp(float(raw_time), tz=timezone.utc)
    if not isinstance(raw_time, str):
        return None

    time_str = raw_time.strip()
    if not time_str:
        return None
    if time_str.endswith("Z"):
        time_str = f"{time_str[:-1]}+00:00"
    try:
        parsed = datetime.fromisoformat(time_str)
    except ValueError:
        return None
    return normalize_utc_datetime(parsed)


def _parse_finnhub_impact(raw_impact: Any) -> ImpactLevel:
    """Normalizes Finnhub integer or string impact ratings to ImpactLevel."""
    if isinstance(raw_impact, str):
        norm = raw_impact.strip().lower()
        if norm in {"3", "high"}:
            return ImpactLevel.HIGH
        if norm in {"2", "medium", "med"}:
            return ImpactLevel.MEDIUM
        if norm in {"1", "low"}:
            return ImpactLevel.LOW
        return ImpactLevel.NONE
    if raw_impact == 3:
        return ImpactLevel.HIGH
    if raw_impact == 2:
        return ImpactLevel.MEDIUM
    if raw_impact == 1:
        return ImpactLevel.LOW
    return ImpactLevel.NONE


def _normalize_finnhub_country(item: dict[str, Any]) -> str:
    """Maps Finnhub country/currency metadata to canonical country codes without defaulting empty to USD."""
    raw_country = str(item.get("country") or "").strip().upper()
    raw_currency = str(item.get("currency") or "").strip().upper()
    if raw_currency == "USD" or is_usd_country_or_currency(raw_country):
        return "USD"
    return raw_country or raw_currency


class FinnhubCalendarAdapter(IEconomicCalendarProvider):
    """
    Live Economic Calendar adapter using Finnhub Economic Calendar API.
    
    API REQUIREMENTS:
    - Requires a free or paid API key from Finnhub (https://finnhub.io).
    - Rate limit: 60 API calls/minute on free plan.
    - Configured via environment variable FINNHUB_API_KEY.
    """
    def __init__(self, api_key: str = "", base_url: str = "https://finnhub.io/api/v1"):
        self.api_key = (api_key or "").strip()
        self.base_url = base_url.rstrip("/")
        self._status: CalendarStatus = CalendarStatus.ONLINE if self.api_key else CalendarStatus.OFFLINE
        self._last_sync: Optional[datetime] = None
        self._cached_events: list[EconomicEvent] = []

    def get_status(self) -> CalendarStatus:
        return self._status

    def get_last_successful_sync(self) -> Optional[datetime]:
        return self._last_sync

    async def get_events(self, start_utc: datetime, end_utc: datetime) -> list[EconomicEvent]:
        if not self.api_key:
            self._status = CalendarStatus.OFFLINE
            logger.warning("Finnhub API key not configured. Calendar status set to OFFLINE.")
            return []

        start_utc_norm = normalize_utc_datetime(start_utc)
        end_utc_norm = normalize_utc_datetime(end_utc)
        url = f"{self.base_url}/calendar/economic"
        params = {
            "from": start_utc_norm.strftime("%Y-%m-%d"),
            "to": end_utc_norm.strftime("%Y-%m-%d"),
            "token": self.api_key,
        }

        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.get(url, params=params)
                if response.status_code != 200:
                    self._status = CalendarStatus.OFFLINE
                    logger.error(f"Finnhub calendar fetch failed with HTTP {response.status_code}")
                    return self._cached_events

                data = response.json()
                if not isinstance(data, dict) or not isinstance(data.get("economicCalendar"), list):
                    self._status = CalendarStatus.OFFLINE
                    logger.error("Finnhub calendar fetch returned invalid payload structure.")
                    return self._cached_events

                raw_events = data["economicCalendar"]
                events: list[EconomicEvent] = []

                for item in raw_events:
                    if not isinstance(item, dict):
                        continue
                    event_time = _parse_finnhub_event_time(item.get("time"))
                    if event_time is None:
                        continue

                    impact = _parse_finnhub_impact(item.get("impact"))
                    country = _normalize_finnhub_country(item)
                    title = str(item.get("event") or "Economic Event")
                    classified = EconomicEvent.classify_title(title, country, impact)

                    event = EconomicEvent(
                        event_id=str(item.get("id", f"{item.get('time')}_{title}")),
                        title=title,
                        country=country,
                        impact=impact,
                        scheduled_time_utc=event_time,
                        actual=str(item.get("actual")) if item.get("actual") is not None else None,
                        forecast=str(item.get("estimate")) if item.get("estimate") is not None else None,
                        previous=str(item.get("prev")) if item.get("prev") is not None else None,
                        classified_type=classified,
                    )
                    events.append(event)

                self._cached_events = events
                self._last_sync = datetime.now(timezone.utc)
                self._status = CalendarStatus.ONLINE
                return events

        except Exception as exc:
            self._status = CalendarStatus.OFFLINE
            logger.error(f"Exception during Finnhub calendar fetch ({type(exc).__name__})")
            return self._cached_events
