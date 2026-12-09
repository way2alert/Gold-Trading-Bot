from enum import Enum
from typing import Optional
from datetime import datetime, timezone
import re
from pydantic import BaseModel, Field, field_validator


_USD_ALIASES = frozenset({"USD", "US", "UNITED STATES", "USA"})


def normalize_utc_datetime(dt: datetime) -> datetime:
    """Normalizes naive datetimes as UTC and converts aware datetimes to UTC."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def is_usd_country_or_currency(country: Optional[str]) -> bool:
    """Returns True if a country/currency identifier represents United States / USD."""
    return (country or "").strip().upper() in _USD_ALIASES


class ImpactLevel(str, Enum):
    """Economic event expected market impact."""
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"
    NONE = "NONE"


class HighImpactUSDEventType(str, Enum):
    """
    Standardized classification of critical USD macro indicators that cause
    extreme volatility, slippage, and spread expansion on XAUUSD.
    """
    NFP = "NFP"                    # Non-Farm Payrolls & Unemployment Rate
    CPI = "CPI"                    # Consumer Price Index / Core CPI
    FOMC = "FOMC"                  # Federal Funds Rate, Statement & Press Conf
    PPI = "PPI"                    # Producer Price Index
    GDP = "GDP"                    # Gross Domestic Product (Advance/Final)
    RETAIL_SALES = "RETAIL_SALES"  # Retail Sales / Core Retail Sales
    OTHER_HIGH_IMPACT_USD = "OTHER_HIGH_IMPACT_USD"


class CalendarStatus(str, Enum):
    """Operational status of the macroeconomic calendar feed."""
    ONLINE = "ONLINE"
    STALE = "STALE"
    OFFLINE = "OFFLINE"


class EconomicEvent(BaseModel):
    """Normalized macroeconomic calendar event strictly aligned to UTC."""
    event_id: str = Field(..., description="Unique event identifier")
    title: str = Field(..., description="Headline of the economic event")
    country: str = Field(default="USD", description="Currency/Country (must be USD for gold impact)")
    impact: ImpactLevel = Field(..., description="Impact rating")
    scheduled_time_utc: datetime = Field(..., description="Scheduled release time in UTC")
    actual: Optional[str] = None
    forecast: Optional[str] = None
    previous: Optional[str] = None
    classified_type: Optional[HighImpactUSDEventType] = None

    @field_validator("scheduled_time_utc")
    @classmethod
    def _ensure_utc(cls, value: datetime) -> datetime:
        return normalize_utc_datetime(value)

    @classmethod
    def classify_title(cls, title: str, country: str, impact: ImpactLevel) -> Optional[HighImpactUSDEventType]:
        """Classifies high-impact USD economic events by analyzing title keywords."""
        if not is_usd_country_or_currency(country) or impact != ImpactLevel.HIGH:
            return None

        t = title.lower()
        if any(k in t for k in ["non-farm", "nonfarm", "nfp", "unemployment rate"]):
            return HighImpactUSDEventType.NFP
        if "cpi" in t or "consumer price" in t or "inflation" in t:
            return HighImpactUSDEventType.CPI
        if any(k in t for k in ["fomc", "fed interest", "rate decision", "federal funds rate"]):
            return HighImpactUSDEventType.FOMC
        if "ppi" in t or "producer price" in t:
            return HighImpactUSDEventType.PPI
        if "gdp" in t or "gross domestic" in t:
            return HighImpactUSDEventType.GDP
        if "retail sales" in t:
            return HighImpactUSDEventType.RETAIL_SALES
        return HighImpactUSDEventType.OTHER_HIGH_IMPACT_USD

    def is_high_impact_usd(self) -> bool:
        """Returns True if this is a high-impact USD release affecting gold."""
        return is_usd_country_or_currency(self.country) and self.impact == ImpactLevel.HIGH


class NewsFilterDecision(BaseModel):
    """
    Structured outcome of the Macroeconomic News Filter.
    
    SAFETY INVARIANT:
    If the calendar feed is offline or stale, can_open_new_trade is strictly False,
    but allow_position_management remains True to protect open paper positions
    using fresh market data.
    """
    can_open_new_trade: bool = Field(..., description="True if no blackout or outage inhibits new entry")
    allow_position_management: bool = Field(
        default=True,
        description="Always True. Position management (SL/TP) must NEVER be abandoned due to calendar outage"
    )
    is_in_blackout: bool = Field(default=False, description="True if within the pre/post news window")
    active_event: Optional[EconomicEvent] = Field(default=None, description="Event causing the current blackout")
    reason: str = Field(..., description="Human-readable explanation of the decision")
    time_to_event_seconds: Optional[float] = Field(default=None, description="Seconds until or since event release")
    calendar_status: CalendarStatus = Field(..., description="Current status of the calendar provider")
