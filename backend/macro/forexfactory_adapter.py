"""
Free Official Economic Calendar Provider via FairEconomy / ForexFactory JSON feed
plus fail-closed Auto-Fallback router.
Project: XAUUSD AI TRADER v2.1
"""
from __future__ import annotations

from datetime import datetime, timezone
import time
from typing import Any, Optional

import httpx

from backend.core.logger import logger
from backend.macro.base import IEconomicCalendarProvider
from backend.macro.finnhub_adapter import FinnhubCalendarAdapter
from backend.macro.schemas import (
    CalendarStatus,
    EconomicEvent,
    ImpactLevel,
    is_usd_country_or_currency,
    normalize_utc_datetime,
)

FOREXFACTORY_THISWEEK_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"


def _parse_forexfactory_impact(raw_impact: Any) -> ImpactLevel:
    norm = str(raw_impact or "").strip().lower()
    if norm in {"high", "3"}:
        return ImpactLevel.HIGH
    if norm in {"medium", "med", "2"}:
        return ImpactLevel.MEDIUM
    if norm in {"low", "1"}:
        return ImpactLevel.LOW
    return ImpactLevel.NONE


def _parse_forexfactory_time(raw_date: Any) -> Optional[datetime]:
    if not isinstance(raw_date, str):
        return None
    s = raw_date.strip()
    if not s:
        return None
    if s.endswith("Z"):
        s = f"{s[:-1]}+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    return normalize_utc_datetime(dt)


def _normalize_forexfactory_country(raw_country: Any) -> str:
    raw = str(raw_country or "").strip().upper()
    if is_usd_country_or_currency(raw):
        return "USD"
    return raw


class ForexFactoryCalendarAdapter(IEconomicCalendarProvider):
    """
    Free, keyless live Economic Calendar adapter backed by FairEconomy/ForexFactory
    weekly JSON (`ff_calendar_thisweek.json`).

    Guarantees:
    - Converts ISO-8601 offset timestamps strictly to UTC.
    - Maps only verified USD/US high-impact items via EconomicEvent.classify_title().
    - Caches successful weekly payloads for `min_fetch_interval_sec` (default 30 min)
      to prevent HTTP 429 throttling while keeping `_last_sync` accurate.
    - Fails closed (`CalendarStatus.OFFLINE`) on HTTP non-200, malformed payloads,
      or network exceptions.
    """

    def __init__(
        self,
        feed_url: str = FOREXFACTORY_THISWEEK_URL,
        min_fetch_interval_sec: float = 1800.0,
    ) -> None:
        self.feed_url = feed_url.strip()
        self.min_fetch_interval_sec = max(0.0, float(min_fetch_interval_sec))
        self._status: CalendarStatus = CalendarStatus.OFFLINE
        self._last_sync: Optional[datetime] = None
        self._last_fetch_monotonic: Optional[float] = None
        self._cached_events: list[EconomicEvent] = []

    def get_status(self) -> CalendarStatus:
        return self._status

    def get_last_successful_sync(self) -> Optional[datetime]:
        return self._last_sync

    async def get_events(self, start_utc: datetime, end_utc: datetime) -> list[EconomicEvent]:
        _ = normalize_utc_datetime(start_utc), normalize_utc_datetime(end_utc)
        now_mono = time.monotonic()

        if (
            self.min_fetch_interval_sec > 0.0
            and self._status == CalendarStatus.ONLINE
            and self._last_sync is not None
            and self._last_fetch_monotonic is not None
            and (now_mono - self._last_fetch_monotonic) < self.min_fetch_interval_sec
        ):
            return self._cached_events

        headers = {"User-Agent": "XAUUSD-AI-Trader-PaperRuntime/2.1"}
        try:
            async with httpx.AsyncClient(timeout=10.0, follow_redirects=True, headers=headers) as client:
                response = await client.get(self.feed_url)
                if response.status_code != 200:
                    self._status = CalendarStatus.OFFLINE
                    logger.error(f"ForexFactory calendar fetch failed with HTTP {response.status_code}")
                    return self._cached_events

                data = response.json()
                if not isinstance(data, list):
                    self._status = CalendarStatus.OFFLINE
                    logger.error("ForexFactory calendar fetch returned invalid payload (expected JSON list).")
                    return self._cached_events

                events: list[EconomicEvent] = []
                for item in data:
                    if not isinstance(item, dict):
                        continue
                    ev_time = _parse_forexfactory_time(item.get("date"))
                    if ev_time is None:
                        continue

                    impact = _parse_forexfactory_impact(item.get("impact"))
                    country = _normalize_forexfactory_country(item.get("country"))
                    title = str(item.get("title") or "Economic Event").strip() or "Economic Event"
                    classified = EconomicEvent.classify_title(title, country, impact)

                    forecast_raw = item.get("forecast")
                    previous_raw = item.get("previous")
                    actual_raw = item.get("actual")

                    events.append(
                        EconomicEvent(
                            event_id=f"ff_{ev_time.isoformat()}_{country}_{title}",
                            title=title,
                            country=country,
                            impact=impact,
                            scheduled_time_utc=ev_time,
                            actual=str(actual_raw).strip() if actual_raw not in (None, "") else None,
                            forecast=str(forecast_raw).strip() if forecast_raw not in (None, "") else None,
                            previous=str(previous_raw).strip() if previous_raw not in (None, "") else None,
                            classified_type=classified,
                        )
                    )

                self._cached_events = events
                self._last_sync = datetime.now(timezone.utc)
                self._last_fetch_monotonic = time.monotonic()
                self._status = CalendarStatus.ONLINE
                logger.info(
                    f"[NewsFilter] Synced ForexFactory free calendar cleanly: {len(events)} total events "
                    f"({sum(1 for e in events if e.is_high_impact_usd())} high-impact USD)."
                )
                return events
        except Exception as exc:
            self._status = CalendarStatus.OFFLINE
            logger.error(f"Exception during ForexFactory calendar fetch ({type(exc).__name__})")
            return self._cached_events


class AutoEconomicCalendarProvider(IEconomicCalendarProvider):
    """
    Resilient multi-provider calendar wrapper:
    Tries Finnhub first when an API key is configured; falls back cleanly to the free
    ForexFactory feed on missing/401/offline Finnhub while remaining strictly fail-closed
    if all providers are offline.
    """

    def __init__(
        self,
        finnhub_api_key: str = "",
        finnhub_adapter: Optional[FinnhubCalendarAdapter] = None,
        forexfactory_adapter: Optional[ForexFactoryCalendarAdapter] = None,
    ) -> None:
        self.finnhub = finnhub_adapter or FinnhubCalendarAdapter(api_key=finnhub_api_key)
        self.forexfactory = forexfactory_adapter or ForexFactoryCalendarAdapter()
        self._active: IEconomicCalendarProvider = (
            self.finnhub if (finnhub_api_key or "").strip() else self.forexfactory
        )

    def get_status(self) -> CalendarStatus:
        return self._active.get_status()

    def get_last_successful_sync(self) -> Optional[datetime]:
        return self._active.get_last_successful_sync()

    async def get_events(self, start_utc: datetime, end_utc: datetime) -> list[EconomicEvent]:
        if (getattr(self.finnhub, "api_key", "") or "").strip():
            events = await self.finnhub.get_events(start_utc, end_utc)
            if self.finnhub.get_status() == CalendarStatus.ONLINE:
                self._active = self.finnhub
                return events

        events = await self.forexfactory.get_events(start_utc, end_utc)
        self._active = self.forexfactory
        return events


def build_economic_calendar_provider(
    provider_name: Optional[str] = None,
    finnhub_api_key: Optional[str] = None,
) -> IEconomicCalendarProvider:
    """Builds the configured live macroeconomic calendar provider."""
    from backend.config.settings import get_finnhub_api_key, get_news_calendar_provider

    key = get_finnhub_api_key() if finnhub_api_key is None else (finnhub_api_key or "").strip()
    norm = (provider_name or get_news_calendar_provider() or "finnhub").strip().lower()
    if norm in {"forexfactory", "ff", "free"}:
        return ForexFactoryCalendarAdapter()
    if norm == "auto":
        return AutoEconomicCalendarProvider(finnhub_api_key=key)
    return FinnhubCalendarAdapter(api_key=key)
