import pytest
from datetime import datetime, timezone, timedelta
from backend.macro.schemas import (
    ImpactLevel,
    HighImpactUSDEventType,
    CalendarStatus,
    EconomicEvent
)
from backend.macro.mock_adapter import MockEconomicCalendarAdapter
from backend.macro.news_filter import EconomicNewsFilter


def test_high_impact_usd_event_classification():
    """Verify keyword classification of major market-moving USD events."""
    assert EconomicEvent.classify_title("Non-Farm Employment Change", "USD", ImpactLevel.HIGH) == HighImpactUSDEventType.NFP
    assert EconomicEvent.classify_title("Core CPI m/m", "USD", ImpactLevel.HIGH) == HighImpactUSDEventType.CPI
    assert EconomicEvent.classify_title("FOMC Statement & Rate Decision", "USD", ImpactLevel.HIGH) == HighImpactUSDEventType.FOMC
    assert EconomicEvent.classify_title("PPI Final Demand m/m", "USD", ImpactLevel.HIGH) == HighImpactUSDEventType.PPI
    assert EconomicEvent.classify_title("Advance GDP q/q", "USD", ImpactLevel.HIGH) == HighImpactUSDEventType.GDP
    assert EconomicEvent.classify_title("Retail Sales m/m", "USD", ImpactLevel.HIGH) == HighImpactUSDEventType.RETAIL_SALES

    # Non-USD or non-high impact must not classify as high-impact USD
    assert EconomicEvent.classify_title("CPI m/m", "EUR", ImpactLevel.HIGH) is None
    assert EconomicEvent.classify_title("Non-Farm Employment Change", "USD", ImpactLevel.LOW) is None


@pytest.mark.asyncio
async def test_news_blackout_pre_and_post_window():
    """Verify 30-minute pre-event and 30-minute post-event trade blackout."""
    adapter = MockEconomicCalendarAdapter()
    news_filter = EconomicNewsFilter(
        provider=adapter,
        pre_event_blackout_minutes=30,
        post_event_blackout_minutes=30
    )

    event_time = datetime(2026, 11, 23, 13, 30, 0, tzinfo=timezone.utc)
    adapter.add_event(
        event_id="nfp_001",
        title="Non-Farm Payrolls",
        scheduled_time_utc=event_time,
        country="USD",
        impact=ImpactLevel.HIGH
    )
    await news_filter.refresh_calendar(event_time)

    # 1. Exactly 35 minutes before release -> CLEAR
    t_35m_before = event_time - timedelta(minutes=35)
    decision = news_filter.evaluate(t_35m_before)
    assert decision.can_open_new_trade is True
    assert decision.is_in_blackout is False
    assert decision.allow_position_management is True

    # 2. 15 minutes before release -> BLACKOUT
    t_15m_before = event_time - timedelta(minutes=15)
    decision_pre = news_filter.evaluate(t_15m_before)
    assert decision_pre.can_open_new_trade is False
    assert decision_pre.is_in_blackout is True
    assert decision_pre.allow_position_management is True  # Active management preserved!
    assert decision_pre.active_event.event_id == "nfp_001"

    # 3. Exactly at release -> BLACKOUT
    decision_at = news_filter.evaluate(event_time)
    assert decision_at.can_open_new_trade is False
    assert decision_at.is_in_blackout is True

    # 4. 20 minutes after release -> BLACKOUT
    t_20m_after = event_time + timedelta(minutes=20)
    decision_post = news_filter.evaluate(t_20m_after)
    assert decision_post.can_open_new_trade is False
    assert decision_post.is_in_blackout is True

    # 5. 35 minutes after release -> CLEAR
    t_35m_after = event_time + timedelta(minutes=35)
    decision_clear = news_filter.evaluate(t_35m_after)
    assert decision_clear.can_open_new_trade is True
    assert decision_clear.is_in_blackout is False


def test_calendar_outage_asymmetric_fail_closed():
    """
    CRITICAL SAFETY REQUIREMENT:
    Calendar outage blocks NEW trades fail-closed,
    BUT DOES NOT abandon existing positions.
    """
    adapter = MockEconomicCalendarAdapter()
    adapter.set_status(CalendarStatus.OFFLINE)
    news_filter = EconomicNewsFilter(provider=adapter)

    decision = news_filter.evaluate(datetime.now(timezone.utc))

    assert decision.can_open_new_trade is False
    assert decision.allow_position_management is True
    assert decision.calendar_status == CalendarStatus.OFFLINE
    assert "Calendar outage" in decision.reason


def test_stale_calendar_sync_fail_closed():
    """Verify stale calendar data (>24h since last sync) fails closed."""
    adapter = MockEconomicCalendarAdapter()
    now_utc = datetime.now(timezone.utc)
    adapter.set_last_successful_sync(now_utc - timedelta(hours=25))
    news_filter = EconomicNewsFilter(provider=adapter, stale_threshold_hours=24.0)

    decision = news_filter.evaluate(now_utc)

    assert decision.can_open_new_trade is False
    assert decision.allow_position_management is True
    assert decision.calendar_status == CalendarStatus.STALE
    assert "Calendar data stale" in decision.reason


@pytest.mark.asyncio
async def test_finnhub_adapter_country_impact_and_timezone_normalization(monkeypatch):
    """
    Verify Finnhub calendar normalization:
    - country='US' or currency='USD' maps cleanly to canonical 'USD'
    - missing country never defaults blindly to 'USD'
    - string/int impact ('3', 'high', 2, 'low') maps accurately
    - timezone offsets and Z timestamps convert to true UTC (not overwrite via .replace)
    """
    import httpx
    from backend.macro.finnhub_adapter import FinnhubCalendarAdapter

    now_utc = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    nfp_utc = now_utc + timedelta(hours=1)
    nfp_est_str = nfp_utc.astimezone(timezone(timedelta(hours=-5))).isoformat()
    cpi_str = (now_utc + timedelta(hours=3)).strftime("%Y-%m-%d %H:%M:%S")
    missing_utc_str = (now_utc + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    eu_utc_str = (now_utc + timedelta(minutes=45)).strftime("%Y-%m-%dT%H:%M:%SZ")

    payload = {
        "economicCalendar": [
            {
                "id": "ev-us-offset",
                "country": "US",
                "currency": "USD",
                "event": "Non-Farm Payrolls",
                "impact": "high",
                "time": nfp_est_str,  # -05:00 offset must convert cleanly to UTC
            },
            {
                "id": "ev-str-3",
                "country": "US",
                "event": "CPI m/m",
                "impact": "3",
                "time": cpi_str,
            },
            {
                "id": "ev-missing-country",
                "event": "Unknown Local Release",
                "impact": 3,
                "time": missing_utc_str,
            },
            {
                "id": "ev-eu-high",
                "country": "EU",
                "currency": "EUR",
                "event": "ECB Rate Decision",
                "impact": 3,
                "time": eu_utc_str,
            },
        ]
    }

    class FakeResponse:
        status_code = 200
        def json(self):
            return payload

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass
        async def __aenter__(self):
            return self
        async def __aexit__(self, *args):
            return False
        async def get(self, url, params=None):
            return FakeResponse()

    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)

    adapter = FinnhubCalendarAdapter(api_key="dummy-finnhub-secret")
    news_filter = EconomicNewsFilter(provider=adapter)
    events = await news_filter.refresh_calendar(now_utc)

    assert len(events) == 4
    nfp = next(e for e in events if e.event_id == "ev-us-offset")
    assert nfp.country == "USD"
    assert nfp.impact == ImpactLevel.HIGH
    assert nfp.classified_type == HighImpactUSDEventType.NFP
    assert nfp.scheduled_time_utc == nfp_utc

    cpi = next(e for e in events if e.event_id == "ev-str-3")
    assert cpi.country == "USD"
    assert cpi.impact == ImpactLevel.HIGH
    assert cpi.classified_type == HighImpactUSDEventType.CPI

    # Check blackout triggers 15m before converted UTC NFP release
    dec_blackout = news_filter.evaluate(nfp_utc - timedelta(minutes=15))
    assert dec_blackout.can_open_new_trade is False
    assert dec_blackout.is_in_blackout is True
    assert dec_blackout.active_event.event_id == "ev-us-offset"

    # Missing country and EU events do NOT trigger USD blackout
    missing = next(e for e in events if e.event_id == "ev-missing-country")
    assert missing.country == ""
    assert missing.is_high_impact_usd() is False

    dec_at_missing = news_filter.evaluate(now_utc + timedelta(hours=2, minutes=10))
    assert dec_at_missing.can_open_new_trade is True


@pytest.mark.asyncio
async def test_finnhub_rate_limit_exception_redacts_secret_and_fails_closed(monkeypatch, caplog):
    """Verify HTTP 429 and request exceptions set OFFLINE, fail closed, and never leak API token."""
    import httpx
    from backend.macro.finnhub_adapter import FinnhubCalendarAdapter

    secret = "SUPER_SECRET_FINNHUB_TOKEN_XYZ"

    class BoomClient:
        def __init__(self, *args, **kwargs):
            pass
        async def __aenter__(self):
            return self
        async def __aexit__(self, *args):
            return False
        async def get(self, url, params=None):
            raise RuntimeError(f"Request failed for https://finnhub.io/api/v1/calendar/economic?token={secret}")

    monkeypatch.setattr(httpx, "AsyncClient", BoomClient)

    adapter = FinnhubCalendarAdapter(api_key=secret)
    news_filter = EconomicNewsFilter(provider=adapter)
    await news_filter.refresh_calendar(datetime(2026, 12, 4, 12, 0, 0, tzinfo=timezone.utc))

    assert adapter.get_status() == CalendarStatus.OFFLINE
    decision = news_filter.evaluate(datetime(2026, 12, 4, 12, 5, 0, tzinfo=timezone.utc))
    assert decision.can_open_new_trade is False
    assert decision.allow_position_management is True
    assert secret not in caplog.text


@pytest.mark.asyncio
async def test_news_filter_refresh_exception_trips_fail_closed_without_provider_status_change():
    """If provider.get_events raises while get_status still returns ONLINE, filter still fails closed."""
    from backend.macro.base import IEconomicCalendarProvider

    class BuggyProvider(IEconomicCalendarProvider):
        def __init__(self):
            self.fail = True
            self.sync = datetime(2026, 12, 4, 12, 0, 0, tzinfo=timezone.utc)
        def get_status(self) -> CalendarStatus:
            return CalendarStatus.ONLINE
        def get_last_successful_sync(self):
            return self.sync
        async def get_events(self, start_utc, end_utc):
            if self.fail:
                raise ConnectionError("network glitch")
            return []

    provider = BuggyProvider()
    nf = EconomicNewsFilter(provider=provider)
    await nf.refresh_calendar(provider.sync)
    dec_fail = nf.evaluate(provider.sync)
    assert dec_fail.can_open_new_trade is False
    assert dec_fail.calendar_status == CalendarStatus.OFFLINE

    # Recovers once refresh succeeds
    provider.fail = False
    await nf.refresh_calendar(provider.sync)
    dec_ok = nf.evaluate(provider.sync)
    assert dec_ok.can_open_new_trade is True


@pytest.mark.asyncio
async def test_naive_datetime_normalized_strictly_as_utc():
    """Naive datetimes on EconomicEvent and evaluate() are normalized to UTC rather than OS local timezone."""
    adapter = MockEconomicCalendarAdapter()
    naive_event_time = datetime(2026, 12, 4, 13, 30, 0)
    adapter.set_last_successful_sync(naive_event_time.replace(tzinfo=timezone.utc))
    adapter.add_event(
        event_id="ev-naive",
        title="CPI m/m",
        scheduled_time_utc=naive_event_time,
        country="US",
        impact=ImpactLevel.HIGH,
    )
    nf = EconomicNewsFilter(provider=adapter)
    await nf.refresh_calendar(naive_event_time)
    # 13:15 UTC naive must be inside 13:30 UTC +/- 30m window regardless of host timezone
    dec = nf.evaluate(datetime(2026, 12, 4, 13, 15, 0))
    assert dec.can_open_new_trade is False
    assert dec.is_in_blackout is True


@pytest.mark.asyncio
async def test_forexfactory_adapter_usd_impact_timezone_and_cache(monkeypatch):
    """Verify ForexFactory JSON parsing, USD/ISO-offset normalization, and 30m rate-limit cache."""
    import httpx
    from backend.macro.forexfactory_adapter import ForexFactoryCalendarAdapter

    now_utc = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    fomc_utc = now_utc + timedelta(hours=2)
    fomc_est = fomc_utc.astimezone(timezone(timedelta(hours=-5))).isoformat()
    cpi_est = (now_utc + timedelta(hours=4)).astimezone(timezone(timedelta(hours=-5))).isoformat()
    eur_est = fomc_est

    payload = [
        {"title": "Federal Funds Rate", "country": "USD", "date": fomc_est, "impact": "High", "forecast": "4.25%", "previous": "4.00%"},
        {"title": "Core CPI m/m", "country": "USD", "date": cpi_est, "impact": "High", "forecast": "0.2%", "previous": "0.3%"},
        {"title": "Consumer Credit m/m", "country": "USD", "date": cpi_est, "impact": "Low"},
        {"title": "ECB Rate Decision", "country": "EUR", "date": eur_est, "impact": "High"},
    ]
    calls = {"count": 0}

    class FakeResponse:
        status_code = 200
        def json(self):
            return payload

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass
        async def __aenter__(self):
            return self
        async def __aexit__(self, *args):
            return False
        async def get(self, url, params=None):
            calls["count"] += 1
            return FakeResponse()

    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)

    adapter = ForexFactoryCalendarAdapter(min_fetch_interval_sec=1800.0)
    nf = EconomicNewsFilter(provider=adapter)
    events = await nf.refresh_calendar(fomc_utc - timedelta(hours=4))
    assert calls["count"] == 1
    assert adapter.get_status() == CalendarStatus.ONLINE
    assert len(events) == 4
    fomc = next(e for e in events if e.title == "Federal Funds Rate")
    assert fomc.country == "USD"
    assert fomc.impact == ImpactLevel.HIGH
    assert fomc.classified_type == HighImpactUSDEventType.FOMC
    assert fomc.scheduled_time_utc == fomc_utc

    # Inside FOMC blackout (-10m) -> BLOCKED; outside blackout (-60m) -> CLEAR
    assert nf.evaluate(fomc_utc - timedelta(minutes=10)).is_in_blackout is True
    assert nf.evaluate(fomc_utc - timedelta(minutes=10)).can_open_new_trade is False
    assert nf.evaluate(fomc_utc - timedelta(minutes=60)).can_open_new_trade is True

    # Second refresh inside min_fetch_interval_sec uses cached response cleanly (prevents HTTP 429)
    await nf.refresh_calendar(fomc_utc - timedelta(minutes=55))
    assert calls["count"] == 1


@pytest.mark.asyncio
async def test_forexfactory_http_failure_and_auto_fallback_fail_closed(monkeypatch):
    """Verify ForexFactory fails closed on HTTP error and Auto switches from Finnhub 401 -> ForexFactory."""
    import httpx
    from backend.macro.finnhub_adapter import FinnhubCalendarAdapter
    from backend.macro.forexfactory_adapter import (
        AutoEconomicCalendarProvider,
        ForexFactoryCalendarAdapter,
        build_economic_calendar_provider,
    )

    now_utc = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    fomc_utc = now_utc + timedelta(hours=2)
    mode = {"ff_ok": True}

    class FakeResp:
        def __init__(self, code, data):
            self.status_code = code
            self._data = data
        def json(self):
            return self._data

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass
        async def __aenter__(self):
            return self
        async def __aexit__(self, *args):
            return False
        async def get(self, url, params=None):
            if "finnhub.io" in url:
                return FakeResp(401, {"error": "unauthorized"})
            if not mode["ff_ok"]:
                return FakeResp(429, {})
            return FakeResp(200, [
                {"title": "FOMC Statement", "country": "USD", "date": fomc_utc.isoformat(), "impact": "High"}
            ])

    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)

    # 1. Auto falls back cleanly from Finnhub 401 -> ForexFactory ONLINE
    auto = AutoEconomicCalendarProvider(
        finnhub_adapter=FinnhubCalendarAdapter(api_key="expired-key"),
        forexfactory_adapter=ForexFactoryCalendarAdapter(min_fetch_interval_sec=0.0),
    )
    nf = EconomicNewsFilter(provider=auto)
    await nf.refresh_calendar(fomc_utc - timedelta(hours=2))
    assert auto.get_status() == CalendarStatus.ONLINE
    assert nf.evaluate(fomc_utc - timedelta(hours=2)).can_open_new_trade is True
    assert nf.evaluate(fomc_utc - timedelta(minutes=10)).is_in_blackout is True

    # 2. If both Finnhub 401 and ForexFactory fail -> strictly OFFLINE fail-closed
    mode["ff_ok"] = False
    await nf.refresh_calendar(fomc_utc - timedelta(hours=2))
    assert auto.get_status() == CalendarStatus.OFFLINE
    assert nf.evaluate(fomc_utc - timedelta(hours=2)).can_open_new_trade is False
    assert isinstance(build_economic_calendar_provider("forexfactory"), ForexFactoryCalendarAdapter)

