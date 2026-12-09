from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional
from pydantic import BaseModel, Field

from backend.config.settings import settings
from backend.core.types import (
    FeedStatus,
    PriceQuote,
    UnrealizedPnLState,
    UnrealizedPnLSnapshot
)
from backend.core.logger import logger
from backend.core.events import event_bus


class FeedStatusChangedEvent(BaseModel):
    """Dispatched whenever the data feed health status transitions."""
    previous_status: FeedStatus
    current_status: FeedStatus
    reason: str
    timestamp_utc: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class StaleDataFillLockoutException(PermissionError):
    """
    CRITICAL SAFETY EXCEPTION:
    Raised when an order fill, SL trigger, or TP trigger simulation is attempted
    while market data is stale, degraded, or disconnected.
    """
    pass


class QuoteValidationResult(BaseModel):
    """Explicit structured result returned by FeedMonitor.validate_quote()."""
    quote: PriceQuote
    accepted: bool
    rejection_code: Optional[str] = None
    rejection_reason: Optional[str] = None
    raw_lag_ms: Optional[float] = None
    feed_status: FeedStatus


class FeedMonitor:
    """
    Real-time market data feed health and freshness sentinel.
    
    Invariants:
    1. Distinguishes external spot data from broker executable prices.
    2. Validates provider timestamp lag against local UTC clock (< 3000ms default).
    3. Detects spread anomalies (> 80.0 points = $0.80 on gold).
    4. Guarantees that stale or disconnected prices NEVER simulate order fills.
    5. Flags unrealized P&L as LAST_KNOWN_STALE or UNAVAILABLE during outages.
    """
    def __init__(
        self,
        max_latency_ms: int = settings.MAX_FEED_LATENCY_MS,
        stale_timeout_sec: float = settings.FEED_STALE_TIMEOUT_SEC,
        max_allowed_spread_points: float = settings.MAX_ALLOWED_SPREAD_POINTS,
    ):
        self.max_latency_ms = max_latency_ms
        self.stale_timeout_sec = stale_timeout_sec
        self.max_allowed_spread_points = max_allowed_spread_points

        self._status: FeedStatus = FeedStatus.DISCONNECTED
        self._last_quote: Optional[PriceQuote] = None
        self._last_valid_quote: Optional[PriceQuote] = None
        self._last_received_time_utc: Optional[datetime] = None
        self._last_heartbeat_check_utc: Optional[datetime] = None
        self._last_quote_age_ms: Optional[float] = None
        self._last_rejected_reason: Optional[str] = None
        self._rejected_quotes_count: int = 0
        self._duplicate_quotes_count: int = 0
        self._out_of_order_quotes_count: int = 0
        self._clock_skew_quotes_count: int = 0

    @property
    def status(self) -> FeedStatus:
        return self._status

    @property
    def last_valid_quote(self) -> Optional[PriceQuote]:
        return self._last_valid_quote

    def get_telemetry_snapshot(self) -> dict:
        """Returns sentinel health, validation, and rejection telemetry."""
        return {
            "feed_status": self._status.value,
            "last_valid_quote_timestamp_utc": (
                self._last_valid_quote.provider_timestamp_utc.isoformat()
                if self._last_valid_quote else None
            ),
            "last_valid_bid": self._last_valid_quote.bid if self._last_valid_quote else None,
            "last_valid_ask": self._last_valid_quote.ask if self._last_valid_quote else None,
            "last_quote_age_ms": self._last_quote_age_ms,
            "last_spread_points": (
                self._last_valid_quote.spread_points if self._last_valid_quote else None
            ),
            "rejected_quotes_count": self._rejected_quotes_count,
            "duplicate_quotes_count": self._duplicate_quotes_count,
            "out_of_order_quotes_count": self._out_of_order_quotes_count,
            "clock_skew_quotes_count": self._clock_skew_quotes_count,
            "last_rejected_reason": self._last_rejected_reason,
            "last_heartbeat_timestamp_utc": (
                self._last_heartbeat_check_utc.isoformat()
                if self._last_heartbeat_check_utc else None
            ),
        }

    async def update_status(self, new_status: FeedStatus, reason: str) -> None:
        """Transitions feed status and broadcasts event if changed."""
        if self._status != new_status:
            old_status = self._status
            self._status = new_status
            logger.warning(
                f"Market Data Feed Status changed from {old_status.value} to {new_status.value}. Reason: {reason}"
            )
            await event_bus.publish(
                FeedStatusChangedEvent(
                    previous_status=old_status,
                    current_status=new_status,
                    reason=reason
                )
            )

    async def _reject_quote(
        self,
        quote: PriceQuote,
        target_status: FeedStatus,
        code: str,
        reason: str,
        *,
        is_stale: bool = False,
        raw_lag_ms: Optional[float] = None,
        transition_status: bool = True,
    ) -> QuoteValidationResult:
        """Records structured rejection without refreshing _last_received_time_utc."""
        self._rejected_quotes_count += 1
        self._last_rejected_reason = reason
        quote.is_stale = is_stale
        quote.feed_status = target_status
        if transition_status:
            await self.update_status(target_status, reason)
        return QuoteValidationResult(
            quote=quote,
            accepted=False,
            rejection_code=code,
            rejection_reason=reason,
            raw_lag_ms=raw_lag_ms,
            feed_status=self._status,
        )

    async def validate_quote(
        self,
        quote: PriceQuote,
        now_utc: Optional[datetime] = None,
    ) -> QuoteValidationResult:
        """
        Validates incoming quote freshness, symmetric clock skew, monotonicity,
        deduplication, and spread. Updates _last_received_time_utc only when accepted.
        Returns an explicit structured QuoteValidationResult.
        """
        current_utc = now_utc if now_utc is not None else datetime.now(timezone.utc)
        self._last_quote = quote

        # 0. Check for invalid or inverted prices (Fail-Closed)
        if quote.bid <= 0 or quote.ask <= 0 or quote.ask <= quote.bid:
            return await self._reject_quote(
                quote,
                FeedStatus.DISCONNECTED,
                "INVALID_PRICES",
                f"Invalid or inverted quote prices: bid={quote.bid}, ask={quote.ask}",
            )

        # 1. Raw non-clamped lag vs local UTC clock (positive=past lag, negative=future skew)
        lag_ms = round((current_utc - quote.provider_timestamp_utc).total_seconds() * 1000.0, 3)
        self._last_quote_age_ms = lag_ms

        if lag_ms > self.max_latency_ms:
            return await self._reject_quote(
                quote,
                FeedStatus.STALE,
                "STALE_LAG",
                f"Provider timestamp lag ({int(lag_ms)}ms) exceeded maximum threshold ({self.max_latency_ms}ms)",
                is_stale=True,
                raw_lag_ms=lag_ms,
            )

        if lag_ms < -self.max_latency_ms:
            self._clock_skew_quotes_count += 1
            return await self._reject_quote(
                quote,
                FeedStatus.DEGRADED,
                "CLOCK_SKEW",
                f"CLOCK_SKEW: Provider timestamp ahead of local UTC by {abs(lag_ms):.1f}ms (exceeds -{self.max_latency_ms}ms threshold)",
                is_stale=True,
                raw_lag_ms=lag_ms,
            )

        # 1b. Reject out-of-order provider timestamps
        if (
            self._last_valid_quote is not None
            and quote.provider_timestamp_utc < self._last_valid_quote.provider_timestamp_utc
        ):
            self._out_of_order_quotes_count += 1
            return await self._reject_quote(
                quote,
                FeedStatus.DEGRADED,
                "OUT_OF_ORDER",
                f"Out-of-order provider timestamp rejected: {quote.provider_timestamp_utc.isoformat()} < {self._last_valid_quote.provider_timestamp_utc.isoformat()}",
                is_stale=True,
                raw_lag_ms=lag_ms,
            )

        # 1c. Reject exact duplicate quotes without promoting offline/degraded feeds
        if (
            self._last_valid_quote is not None
            and quote.bid == self._last_valid_quote.bid
            and quote.ask == self._last_valid_quote.ask
            and quote.provider_timestamp_utc == self._last_valid_quote.provider_timestamp_utc
        ):
            self._duplicate_quotes_count += 1
            logger.debug(
                f"Duplicate quote rejected: bid={quote.bid}, ask={quote.ask}, ts={quote.provider_timestamp_utc.isoformat()}"
            )
            return await self._reject_quote(
                quote,
                self._status,
                "DUPLICATE",
                "Duplicate quote rejected",
                is_stale=False,
                raw_lag_ms=lag_ms,
                transition_status=False,
            )

        # 2. Check for abnormal spread anomalies using exact Decimal comparison
        max_spread_dec = Decimal(str(self.max_allowed_spread_points))
        if quote.spread_points_decimal > max_spread_dec:
            return await self._reject_quote(
                quote,
                FeedStatus.DEGRADED,
                "WIDE_SPREAD",
                f"Abnormal spread ({quote.spread_points} pts) exceeded safety limit ({self.max_allowed_spread_points} pts)",
                is_stale=False,
                raw_lag_ms=lag_ms,
            )

        # 3. Passed all integrity checks — ONLY accepted quotes refresh heartbeat & valid cache
        self._last_received_time_utc = current_utc
        quote.is_stale = False
        quote.feed_status = FeedStatus.ONLINE
        self._last_valid_quote = quote
        await self.update_status(FeedStatus.ONLINE, "Healthy market quote received")
        return QuoteValidationResult(
            quote=quote,
            accepted=True,
            raw_lag_ms=lag_ms,
            feed_status=self._status,
        )

    async def process_incoming_quote(
        self,
        quote: PriceQuote,
        now_utc: Optional[datetime] = None,
    ) -> PriceQuote:
        """
        Validates incoming quote freshness, provider timestamp, and spread.
        Returns the annotated PriceQuote.
        """
        result = await self.validate_quote(quote, now_utc=now_utc)
        return result.quote

    async def check_heartbeat(self) -> FeedStatus:
        """
        Periodic watchdog checking for silence / missing incoming ticks.
        Must be called periodically by background task.
        """
        now_utc = datetime.now(timezone.utc)
        self._last_heartbeat_check_utc = now_utc

        if self._last_received_time_utc is None:
            if self._status != FeedStatus.DISCONNECTED:
                await self.update_status(FeedStatus.DISCONNECTED, "No market data received yet")
            return self._status

        silence_sec = (now_utc - self._last_received_time_utc).total_seconds()

        if silence_sec > self.stale_timeout_sec:
            if self._status != FeedStatus.STALE:
                await self.update_status(
                    FeedStatus.STALE,
                    f"Feed silence for {silence_sec:.1f}s exceeded timeout ({self.stale_timeout_sec}s)"
                )
        return self._status

    def can_simulate_fills(self) -> bool:
        """
        Strict safety gate: Fills may ONLY be simulated if feed is ONLINE and not stale.
        """
        return self._status == FeedStatus.ONLINE and (
            self._last_valid_quote is not None and not self._last_valid_quote.is_stale
        )

    def assert_fill_allowed(self) -> None:
        """
        Raises StaleDataFillLockoutException if execution cannot be verified.
        """
        if not self.can_simulate_fills():
            raise StaleDataFillLockoutException(
                f"Execution locked out: Market feed status is {self._status.value}. "
                f"Cannot simulate order fills, SL hits, or TP hits using unverified or stale data."
            )

    def get_unrealized_pnl_snapshot(self, open_position: Optional[dict] = None) -> UnrealizedPnLSnapshot:
        """
        Computes unrealized PnL telemetry with strict provenance to avoid misleading UI during outages.
        """
        if not open_position:
            return UnrealizedPnLSnapshot(
                state=UnrealizedPnLState.ACTIVE,
                unrealized_pnl=0.0,
                last_valid_price=self._last_valid_quote.mid if self._last_valid_quote else None,
                last_valid_timestamp_utc=self._last_valid_quote.timestamp_utc if self._last_valid_quote else None,
                message="No open positions"
            )

        if self._status == FeedStatus.DISCONNECTED:
            return UnrealizedPnLSnapshot(
                state=UnrealizedPnLState.UNAVAILABLE,
                unrealized_pnl=None,
                last_valid_price=self._last_valid_quote.mid if self._last_valid_quote else None,
                last_valid_timestamp_utc=self._last_valid_quote.timestamp_utc if self._last_valid_quote else None,
                message="Feed disconnected. Unrealized P&L is unavailable."
            )

        if self._status in (FeedStatus.STALE, FeedStatus.DEGRADED):
            # Calculate PnL based on last-known valid price, but mark telemetry as stale
            last_price = self._last_valid_quote.mid if self._last_valid_quote else None
            return UnrealizedPnLSnapshot(
                state=UnrealizedPnLState.LAST_KNOWN_STALE,
                unrealized_pnl=open_position.get("estimated_pnl"),
                last_valid_price=last_price,
                last_valid_timestamp_utc=self._last_valid_quote.timestamp_utc if self._last_valid_quote else None,
                message=f"Feed is {self._status.value}. Showing last-known estimate with timestamp."
            )

        return UnrealizedPnLSnapshot(
            state=UnrealizedPnLState.ACTIVE,
            unrealized_pnl=open_position.get("current_pnl", 0.0),
            last_valid_price=self._last_valid_quote.mid if self._last_valid_quote else None,
            last_valid_timestamp_utc=self._last_valid_quote.timestamp_utc if self._last_valid_quote else None,
            message="Active real-time valuation"
        )
