"""
SiftingIO Commodity Market Data Ingestion Adapter.
Project: XAUUSD AI TRADER v2.1
Mode: STRICT PAPER / SIMULATION ONLY

Provides real-time WebSocket connectivity for XAU/USD Commodity quotes
via Sifting.io Commodity WebSocket API (wss://stream.sifting.io/ws/v1).

CRITICAL INTEGRITY & SAFETY INVARIANTS:
1. STRICT ZERO-FABRICATION:
   Separate BID ('b') and ASK ('a') must be explicitly supplied by Sifting.io.
   NEVER synthesize, estimate, or derive BID/ASK from midpoint, last price, or fixed spread assumptions.
2. FAIL-CLOSED ENFORCEMENT:
   If BID/ASK are missing, non-positive, or inverted (ask <= bid), feed transitions immediately to DEGRADED.
3. PROVENANCE MARKING:
   Quotes are strictly marked as 'SIFTINGIO_INDICATIVE_SPOT'.
   This is an aggregated reference spot feed, NOT direct broker executable liquidity.
4. PROTOCOL INTEGRITY:
   - WebSocket URL: wss://stream.sifting.io/ws/v1
   - Subscription: {"op": "subscribe", "product": "com", "symbols": ["XAUUSD"]}
   - Event: 'tick', Symbol: 's', Bid: 'b', Ask: 'a', Timestamp: 't' (Unix ms)
5. OPERATIONAL READINESS GATE:
   Feed transitions to ONLINE only upon receipt and validation of the first genuine XAUUSD BID/ASK quote.
6. CONTROLLED BACKOFF:
   Network disconnects use exponential backoff (1.0s -> 2.0s -> 4.0s ... 60.0s cap).
7. CREDENTIAL CONFIDENTIALITY:
   API keys are loaded securely from environment and are never logged, formatted, or exposed.
"""
import json
import math
import time
import asyncio
from decimal import Decimal, InvalidOperation
from typing import Callable, Coroutine, Any, Optional
from datetime import datetime, timezone
import httpx
import websockets

from backend.config.settings import settings, get_sifting_api_key
from backend.core.types import (
    FeedStatus,
    PriceQuote,
    Candle,
    CandleTimeframe,
    compute_spread_points_decimal,
)
from backend.core.logger import logger
from backend.market_data.base import IMarketDataProvider


class SiftingApiError(Exception):
    """Raised when Sifting.io returns an authentication error, protocol violation, or connection failure."""
    pass


class SiftingForexAdapter(IMarketDataProvider):
    """
    Market data adapter for Sifting.io Commodity WebSocket API (XAUUSD).
    
    Adheres strictly to the validated Sifting.io commodity specification:
    - WebSocket cluster: wss://stream.sifting.io/ws/v1?key=[KEY]
    - Subscription: {"op": "subscribe", "product": "com", "symbols": ["XAUUSD"]}
    - Frame schema: {"f": "tick", "s": "XAUUSD", "b": 3654.52, "a": 3655.01, "t": 1796029392420}
    - Provenance: SIFTINGIO_INDICATIVE_SPOT
    """
    PROVENANCE_SOURCE = "SIFTINGIO_INDICATIVE_SPOT"

    def __init__(
        self,
        api_key: Optional[str] = None,
        ws_url: str = settings.SIFTING_WS_URL,
        rest_url: str = settings.SIFTING_REST_URL,
        symbol: str = "XAUUSD",
        max_allowed_spread_points: float = settings.MAX_ALLOWED_SPREAD_POINTS,
        max_feed_latency_ms: int = settings.MAX_FEED_LATENCY_MS,
        heartbeat_interval_sec: float = 5.0,
        heartbeat_ping_timeout_sec: float = 5.0,
    ):
        if api_key is None:
            try:
                self.api_key = get_sifting_api_key()
            except Exception:
                self.api_key = ""
        else:
            self.api_key = api_key

        self.ws_url = ws_url.rstrip("/")
        self.rest_url = rest_url.rstrip("/")
        self.symbol = symbol.upper()
        self.max_allowed_spread_points = max_allowed_spread_points
        self.max_feed_latency_ms = max_feed_latency_ms
        self.heartbeat_interval_sec = heartbeat_interval_sec
        self.heartbeat_ping_timeout_sec = heartbeat_ping_timeout_sec

        # Feed State
        self._feed_status: FeedStatus = FeedStatus.DISCONNECTED
        self._quote_callbacks: list[Callable[[PriceQuote], Coroutine[Any, Any, None]]] = []
        self._last_successful_quote_time_utc: Optional[datetime] = None
        self._last_quote: Optional[PriceQuote] = None
        self._last_quote_signature: Optional[tuple[float, float, int]] = None
        self._duplicate_count: int = 0
        self._last_bid_size: Optional[float] = None
        self._last_ask_size: Optional[float] = None

        # Operational Reliability Telemetry
        self._connection_start_utc: Optional[datetime] = None
        self._auth_status: str = "NOT_AUTHENTICATED"
        self._sub_status: str = "NOT_SUBSCRIBED"
        self._total_ticks_received: int = 0
        self._valid_quotes_count: int = 0
        self._rejected_quotes_count: int = 0
        self._invalid_quotes_count: int = 0
        self._stale_quotes_count: int = 0
        self._clock_skew_quotes_count: int = 0
        self._wide_spread_quotes_count: int = 0
        self._out_of_order_quotes_count: int = 0
        self._disconnect_count: int = 0
        self._reconnect_count: int = 0
        self._consecutive_failures: int = 0
        self._auth_acks_count: int = 0
        self._sub_acks_count: int = 0
        self._last_quote_monotonic: Optional[float] = None
        self._last_provider_ts_ms: Optional[int] = None
        self._last_quote_age_ms: Optional[float] = None
        self._last_spread_points: Optional[float] = None
        self._last_heartbeat_utc: Optional[datetime] = None
        self._last_quote_was_duplicate: bool = False
        self._last_quote_was_out_of_order: bool = False

        # Distribution accumulators
        self._min_latency_ms: float = float("inf")
        self._max_latency_ms: float = 0.0
        self._sum_latency_ms: float = 0.0

        self._min_proc_ms: float = float("inf")
        self._max_proc_ms: float = 0.0
        self._sum_proc_ms: float = 0.0
        self._proc_count: int = 0
        self._last_proc_ms: Optional[float] = None

        self._min_spread_points: float = float("inf")
        self._max_spread_points: float = 0.0
        self._sum_spread_points: float = 0.0

        self._min_interval_ms: float = float("inf")
        self._max_interval_ms: float = 0.0
        self._sum_interval_ms: float = 0.0
        self._interval_count: int = 0

        self._latency_buckets: dict[str, int] = {
            "<-3000ms": 0, "-3000-0ms": 0, "<25ms": 0, "25-50ms": 0,
            "50-100ms": 0, "100-500ms": 0, "500-3000ms": 0, ">3000ms": 0
        }
        self._spread_buckets: dict[str, int] = {"<30pt": 0, "30-50pt": 0, "50-80pt": 0, ">80pt": 0}
        self._interval_buckets: dict[str, int] = {"<50ms": 0, "50-100ms": 0, "100-250ms": 0, "250-1000ms": 0, ">1000ms": 0}

        # Synchronization & Tasks
        self._ws_task: Optional[asyncio.Task] = None
        self._heartbeat_task: Optional[asyncio.Task] = None
        self._ws_connection: Optional[Any] = None
        self._is_ws_connected: bool = False
        self._http_client: Optional[httpx.AsyncClient] = None
        self._stop_event = asyncio.Event()
        self._auth_completed = asyncio.Event()
        self._sub_completed = asyncio.Event()
        self._auth_failed: bool = False
        self._sub_failed: bool = False

    @property
    def is_heartbeat_active(self) -> bool:
        """True only while a WebSocket connection is open and its heartbeat task is running."""
        return bool(
            self._is_ws_connected
            and self._heartbeat_task is not None
            and not self._heartbeat_task.done()
            and not self._stop_event.is_set()
        )

    def __repr__(self) -> str:
        key_masked = "CONFIGURED" if self.api_key else "NOT_CONFIGURED"
        return (
            f"<SiftingForexAdapter(symbol={self.symbol}, "
            f"api_key={key_masked}, status={self._feed_status.value})>"
        )

    @property
    def last_successful_quote_time_utc(self) -> Optional[datetime]:
        return self._last_successful_quote_time_utc

    @property
    def duplicate_count(self) -> int:
        return self._duplicate_count

    @property
    def last_bid_size(self) -> Optional[float]:
        return self._last_bid_size

    @property
    def last_ask_size(self) -> Optional[float]:
        return self._last_ask_size

    def get_feed_status(self) -> FeedStatus:
        """Returns the current market data feed status."""
        return self._feed_status

    def subscribe_quotes(
        self,
        callback: Callable[[PriceQuote], Coroutine[Any, Any, None]]
    ) -> None:
        """Registers an asynchronous callback for streaming quote delivery."""
        self._quote_callbacks.append(callback)

    async def dispatch_quote(self, quote: PriceQuote) -> None:
        """Dispatches an incoming quote to all registered listeners."""
        for cb in self._quote_callbacks:
            try:
                await cb(quote)
            except Exception as exc:
                logger.error(f"Error in SiftingForexAdapter quote callback: {exc}", exc_info=True)

    def parse_quote_event(
        self,
        event: dict[str, Any],
        now_utc: Optional[datetime] = None
    ) -> Optional[PriceQuote]:
        """
        Parses and validates a single Sifting.io commodity quote event ('tick').
        
        Strict Invariants:
        1. f == 'tick'
        2. Symbol must normalize to 'XAUUSD'.
        3. Explicit non-null, positive finite 'b' (Bid) and 'a' (Ask).
        4. Rejects inverted or zero spread (ask <= bid).
        5. Valid Unix millisecond timestamp 't'.
        6. Zero synthetic spread or midpoint estimation.
        """
        if event.get("f") != "tick":
            return None

        proc_start_mono = time.perf_counter()
        self._total_ticks_received += 1
        self._last_quote_was_duplicate = False
        self._last_quote_was_out_of_order = False

        raw_sym = event.get("s", "")
        norm_sym = str(raw_sym).replace("-", "").replace("/", "").strip().upper()
        if norm_sym != self.symbol:
            self._invalid_quotes_count += 1
            self._rejected_quotes_count += 1
            logger.warning(f"Sifting.io quote rejected for wrong symbol: '{raw_sym}' (expected '{self.symbol}')")
            return None

        raw_bid = event.get("b")
        raw_ask = event.get("a")

        if raw_bid is None or raw_ask is None:
            self._invalid_quotes_count += 1
            self._rejected_quotes_count += 1
            logger.warning(f"Sifting.io quote missing 'b' or 'a': {event}")
            self._feed_status = FeedStatus.DEGRADED
            return None

        try:
            bid_dec = Decimal(str(raw_bid))
            ask_dec = Decimal(str(raw_ask))
            bid = float(bid_dec)
            ask = float(ask_dec)
            if not math.isfinite(bid) or not math.isfinite(ask):
                raise ValueError("Non-finite price")
        except (InvalidOperation, ValueError, TypeError):
            self._invalid_quotes_count += 1
            self._rejected_quotes_count += 1
            logger.warning(f"Sifting.io quote non-numeric price: b={raw_bid}, a={raw_ask}")
            self._feed_status = FeedStatus.DEGRADED
            return None

        # Price sanity & non-inverted spread
        if bid_dec <= Decimal("0") or ask_dec <= Decimal("0"):
            self._invalid_quotes_count += 1
            self._rejected_quotes_count += 1
            logger.warning(f"Sifting.io quote non-positive price: bid={bid}, ask={ask}")
            self._feed_status = FeedStatus.DEGRADED
            return None

        if ask_dec <= bid_dec:
            self._invalid_quotes_count += 1
            self._rejected_quotes_count += 1
            logger.warning(f"Sifting.io quote non-positive spread rejected (ask <= bid): bid={bid}, ask={ask}")
            self._feed_status = FeedStatus.DEGRADED
            return None

        raw_t = event.get("t")
        if raw_t is None:
            self._invalid_quotes_count += 1
            self._rejected_quotes_count += 1
            logger.warning(f"Sifting.io quote missing timestamp 't': {event}")
            self._feed_status = FeedStatus.DEGRADED
            return None

        try:
            t_ms = int(raw_t)
            if t_ms <= 0:
                raise ValueError("Timestamp must be positive")
            # Convert to milliseconds if given in seconds
            if t_ms < 10_000_000_000:
                t_ms *= 1000
            provider_ts = datetime.fromtimestamp(t_ms / 1000.0, tz=timezone.utc)
        except (ValueError, OSError, OverflowError, TypeError) as exc:
            self._invalid_quotes_count += 1
            self._rejected_quotes_count += 1
            logger.warning(f"Sifting.io quote invalid timestamp '{raw_t}': {exc}")
            self._feed_status = FeedStatus.DEGRADED
            return None

        current_time = now_utc if now_utc is not None else datetime.now(timezone.utc)

        # Symmetric freshness & clock-skew check (raw negative latency preserved, never clamped)
        latency_ms = round((current_time.timestamp() * 1000.0) - t_ms, 3)
        self._last_quote_age_ms = latency_ms
        is_stale = latency_ms > self.max_feed_latency_ms
        is_clock_skew = latency_ms < -self.max_feed_latency_ms
        if is_stale:
            self._stale_quotes_count += 1
            logger.warning(f"Sifting.io quote is stale (lag={latency_ms:.1f}ms > {self.max_feed_latency_ms}ms)")
        elif is_clock_skew:
            self._clock_skew_quotes_count += 1
            logger.warning(
                f"Sifting.io CLOCK_SKEW quote rejected (offset={latency_ms:.1f}ms < -{self.max_feed_latency_ms}ms)"
            )

        # Out-of-order timestamp detection
        is_out_of_order = (
            self._last_provider_ts_ms is not None and t_ms < self._last_provider_ts_ms
        )
        if is_out_of_order:
            self._out_of_order_quotes_count += 1
            self._last_quote_was_out_of_order = True
            logger.warning(f"Sifting.io out-of-order quote timestamp: {t_ms} < {self._last_provider_ts_ms}")

        # Spread calculation using exact Decimal arithmetic (points: 1 point = $0.01)
        spread_dec = compute_spread_points_decimal(bid_dec, ask_dec)
        spread_pts = float(spread_dec)
        max_spread_dec = Decimal(str(self.max_allowed_spread_points))
        self._last_spread_points = spread_pts
        is_wide_spread = spread_dec > max_spread_dec
        if is_wide_spread:
            self._wide_spread_quotes_count += 1
            logger.warning(
                f"Sifting.io quote spread anomaly ({spread_pts} pts > {self.max_allowed_spread_points} pts)"
            )

        # Duplicate quote detection
        sig = (bid, ask, t_ms)
        is_duplicate = self._last_quote_signature == sig
        if is_duplicate:
            self._duplicate_count += 1
            self._last_quote_was_duplicate = True
            logger.debug(f"Sifting.io duplicate quote received: {sig}")

        if is_stale or is_clock_skew or is_out_of_order or is_wide_spread or is_duplicate:
            self._rejected_quotes_count += 1
        else:
            self._valid_quotes_count += 1
            self._last_provider_ts_ms = t_ms

        self._last_quote_signature = sig

        # Operational telemetry accumulation
        self._sum_latency_ms += latency_ms
        if latency_ms < self._min_latency_ms:
            self._min_latency_ms = latency_ms
        if latency_ms > self._max_latency_ms:
            self._max_latency_ms = latency_ms

        if latency_ms < -self.max_feed_latency_ms:
            self._latency_buckets["<-3000ms"] += 1
        elif latency_ms < 0:
            self._latency_buckets["-3000-0ms"] += 1
        elif latency_ms < 25:
            self._latency_buckets["<25ms"] += 1
        elif latency_ms < 50:
            self._latency_buckets["25-50ms"] += 1
        elif latency_ms < 100:
            self._latency_buckets["50-100ms"] += 1
        elif latency_ms < 500:
            self._latency_buckets["100-500ms"] += 1
        elif latency_ms <= 3000:
            self._latency_buckets["500-3000ms"] += 1
        else:
            self._latency_buckets[">3000ms"] += 1

        self._sum_spread_points += spread_pts
        if spread_pts < self._min_spread_points:
            self._min_spread_points = spread_pts
        if spread_pts > self._max_spread_points:
            self._max_spread_points = spread_pts

        if spread_pts < 30:
            self._spread_buckets["<30pt"] += 1
        elif spread_pts <= 50:
            self._spread_buckets["30-50pt"] += 1
        elif spread_pts <= 80:
            self._spread_buckets["50-80pt"] += 1
        else:
            self._spread_buckets[">80pt"] += 1

        # Inter-message interval distribution
        now_mono = time.monotonic()
        if self._last_quote_monotonic is not None:
            interval_ms = (now_mono - self._last_quote_monotonic) * 1000.0
            self._interval_count += 1
            self._sum_interval_ms += interval_ms
            if interval_ms < self._min_interval_ms:
                self._min_interval_ms = interval_ms
            if interval_ms > self._max_interval_ms:
                self._max_interval_ms = interval_ms

            if interval_ms < 50:
                self._interval_buckets["<50ms"] += 1
            elif interval_ms <= 100:
                self._interval_buckets["50-100ms"] += 1
            elif interval_ms <= 250:
                self._interval_buckets["100-250ms"] += 1
            elif interval_ms <= 1000:
                self._interval_buckets["250-1000ms"] += 1
            else:
                self._interval_buckets[">1000ms"] += 1

        self._last_quote_monotonic = now_mono

        # Liquidity depth preservation
        if "B" in event:
            try:
                self._last_bid_size = float(event["B"])
            except (ValueError, TypeError):
                pass
        if "A" in event:
            try:
                self._last_ask_size = float(event["A"])
            except (ValueError, TypeError):
                pass

        quote = PriceQuote(
            symbol="XAUUSD",
            bid=bid,
            ask=ask,
            timestamp_utc=current_time,
            provider_timestamp_utc=provider_ts,
            source=self.PROVENANCE_SOURCE,
            feed_status=(
                FeedStatus.STALE if is_stale
                else FeedStatus.DEGRADED if (is_clock_skew or is_wide_spread)
                else FeedStatus.ONLINE
            ),
            is_stale=(is_stale or is_clock_skew)
        )

        proc_ms = (time.perf_counter() - proc_start_mono) * 1000.0
        self._last_proc_ms = round(proc_ms, 4)
        self._sum_proc_ms += proc_ms
        self._proc_count += 1
        if proc_ms < self._min_proc_ms:
            self._min_proc_ms = proc_ms
        if proc_ms > self._max_proc_ms:
            self._max_proc_ms = proc_ms

        return quote

    async def process_ws_message(
        self,
        raw_message: str,
        now_utc: Optional[datetime] = None
    ) -> list[PriceQuote]:
        """
        Parses incoming Sifting.io WebSocket message frames and handles protocol acks.
        """
        try:
            data = json.loads(raw_message)
        except json.JSONDecodeError as exc:
            logger.warning(f"Sifting.io WebSocket JSON decode error: {exc}")
            return []

        if isinstance(data, dict):
            items = [data]
        elif isinstance(data, list):
            items = data
        else:
            return []

        parsed_quotes: list[PriceQuote] = []

        for item in items:
            if not isinstance(item, dict):
                continue

            frame_type = item.get("f")
            op = item.get("op")

            # 1. System & Authentication Ack
            if frame_type == "ack" and op == "auth":
                self._auth_acks_count += 1
                self._auth_status = "AUTHENTICATED"
                self._consecutive_failures = 0
                tier = item.get("tier", "unknown")
                max_conn = item.get("max_conn", 1)
                logger.info(f"Sifting.io WebSocket authentication confirmed (tier: {tier}, max_conn: {max_conn}).")
                self._auth_completed.set()
                continue

            # 2. Subscription Ack
            if frame_type == "ack" and op == "subscribe":
                self._sub_acks_count += 1
                self._sub_status = "SUBSCRIBED"
                self._consecutive_failures = 0
                product = item.get("product")
                symbols = item.get("symbols", [])
                logger.info(f"Sifting.io WebSocket subscription confirmed: product={product}, symbols={symbols}")
                self._sub_completed.set()
                continue

            # 2b. Heartbeat / Ping-Pong Ack
            if frame_type in ("heartbeat", "pong") or op in ("ping", "pong", "heartbeat"):
                self._last_heartbeat_utc = datetime.now(timezone.utc)
                continue

            # 3. Error Ack
            if frame_type == "error":
                err_msg = item.get("message", "Unknown error")
                logger.error(f"Sifting.io WebSocket error frame: {err_msg}")
                self._feed_status = FeedStatus.DEGRADED
                self._consecutive_failures += 1
                if op == "auth":
                    self._auth_failed = True
                    self._auth_status = "AUTH_FAILED"
                    self._auth_completed.set()
                elif op == "subscribe":
                    self._sub_failed = True
                    self._sub_status = "SUB_FAILED"
                    self._sub_completed.set()
                continue

            # 4. Tick Quote Event
            if frame_type == "tick":
                if self._is_ws_connected and not self._stop_event.is_set() and not self._auth_failed:
                    self._last_heartbeat_utc = datetime.now(timezone.utc)
                quote = self.parse_quote_event(item, now_utc=now_utc)
                if quote is not None:
                    # OPERATIONAL READINESS GATE:
                    # Feed becomes ONLINE only when a healthy, monotonic, non-duplicate BID/ASK quote arrives!
                    if quote.feed_status == FeedStatus.DEGRADED:
                        self._feed_status = FeedStatus.DEGRADED
                    elif quote.is_stale:
                        self._feed_status = FeedStatus.STALE
                    elif not self._last_quote_was_duplicate and not self._last_quote_was_out_of_order:
                        self._feed_status = FeedStatus.ONLINE
                        self._consecutive_failures = 0
                        self._last_quote = quote
                        self._last_successful_quote_time_utc = quote.provider_timestamp_utc
                    parsed_quotes.append(quote)
                    await self.dispatch_quote(quote)

        return parsed_quotes

    async def _stop_heartbeat_task(self) -> None:
        """Cancels and cleans up any active WebSocket heartbeat task."""
        task = self._heartbeat_task
        self._heartbeat_task = None
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    def _start_heartbeat_task(self, ws: Any) -> None:
        """Starts a single heartbeat task for the active WebSocket connection."""
        if self._heartbeat_task is not None and not self._heartbeat_task.done():
            self._heartbeat_task.cancel()
        self._heartbeat_task = asyncio.create_task(self._heartbeat_loop(ws))

    async def _perform_heartbeat_check(self, ws: Any) -> bool:
        """
        Verifies transport openness (and WebSocket ping/pong if supported) before
        updating _last_heartbeat_utc. Never updates after disconnect.
        """
        if (
            self._stop_event.is_set()
            or not self._is_ws_connected
            or self._ws_connection is not ws
            or self._auth_failed
        ):
            return False

        ws_state = getattr(ws, "state", None)
        if ws_state is not None and getattr(ws_state, "name", None) not in (None, "OPEN"):
            return False
        if getattr(ws, "closed", False):
            return False

        ping_fn = getattr(ws, "ping", None)
        if callable(ping_fn):
            ping_res = ping_fn()
            if asyncio.iscoroutine(ping_res):
                pong_waiter = await asyncio.wait_for(
                    ping_res, timeout=self.heartbeat_ping_timeout_sec
                )
                if asyncio.isfuture(pong_waiter) or asyncio.iscoroutine(pong_waiter):
                    await asyncio.wait_for(
                        pong_waiter, timeout=self.heartbeat_ping_timeout_sec
                    )

        if (
            self._stop_event.is_set()
            or not self._is_ws_connected
            or self._ws_connection is not ws
            or self._auth_failed
        ):
            return False

        self._last_heartbeat_utc = datetime.now(timezone.utc)
        return True

    async def _heartbeat_loop(self, ws: Any) -> None:
        """Periodic heartbeat monitor active only while WebSocket connection is open."""
        try:
            while (
                not self._stop_event.is_set()
                and self._is_ws_connected
                and self._ws_connection is ws
                and not self._auth_failed
            ):
                await asyncio.sleep(self.heartbeat_interval_sec)
                ok = await self._perform_heartbeat_check(ws)
                if not ok:
                    self._feed_status = FeedStatus.DISCONNECTED
                    break
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning(f"Sifting.io heartbeat check failed ({type(exc).__name__}); closing socket.")
            self._is_ws_connected = False
            self._feed_status = FeedStatus.DISCONNECTED
            close_fn = getattr(ws, "close", None)
            if callable(close_fn):
                try:
                    res = close_fn()
                    if asyncio.iscoroutine(res):
                        await res
                except Exception:
                    pass

    async def _run_ws_loop(self) -> None:
        """
        Background WebSocket streaming loop with controlled exponential reconnect backoff.
        """
        backoff_sec = 1.0
        max_backoff_sec = 60.0

        while not self._stop_event.is_set():
            if not self.api_key:
                logger.warning("SIFTING_API_KEY is not configured. Live stream remaining DISCONNECTED.")
                self._feed_status = FeedStatus.DISCONNECTED
                await asyncio.sleep(5.0)
                continue

            self._auth_completed.clear()
            self._sub_completed.clear()
            self._auth_failed = False
            self._sub_failed = False
            self._auth_status = "NOT_AUTHENTICATED"
            self._sub_status = "NOT_SUBSCRIBED"
            self._feed_status = FeedStatus.DISCONNECTED

            # Connect with key in query string (NEVER log the raw key)
            ws_endpoint = f"{self.ws_url}?key={self.api_key}"

            try:
                logger.info(f"Connecting to Sifting.io Commodity WebSocket: {self.ws_url} (credentials masked)")
                async with websockets.connect(
                    ws_endpoint,
                    ping_interval=20,
                    ping_timeout=10,
                    open_timeout=10
                ) as ws:
                    self._ws_connection = ws
                    self._is_ws_connected = True
                    if not self._connection_start_utc:
                        self._connection_start_utc = datetime.now(timezone.utc)
                    self._reconnect_count += 1
                    self._last_heartbeat_utc = datetime.now(timezone.utc)
                    await self._stop_heartbeat_task()
                    self._start_heartbeat_task(ws)
                    backoff_sec = 1.0  # Reset backoff on successful TCP/TLS handshake

                    try:
                        # 1. Send subscription strictly for commodities XAUUSD
                        sub_payload = {
                            "op": "subscribe",
                            "product": "com",
                            "symbols": [self.symbol]
                        }
                        await ws.send(json.dumps(sub_payload))

                        # 2. Continuous frame processing loop
                        async for raw_msg in ws:
                            if self._stop_event.is_set():
                                break
                            await self.process_ws_message(str(raw_msg))
                            if self._auth_failed:
                                logger.error("Sifting.io WebSocket authentication failed. Stopping streaming loop.")
                                self._feed_status = FeedStatus.DISCONNECTED
                                break
                    finally:
                        self._is_ws_connected = False
                        self._ws_connection = None
                        await self._stop_heartbeat_task()

                    if self._auth_failed:
                        break

            except websockets.exceptions.ConnectionClosed as exc:
                self._disconnect_count += 1
                self._consecutive_failures += 1
                reason_clean = str(exc.reason).lower() if exc.reason else ""
                if "auth failed" in reason_clean or "auth required" in reason_clean or exc.code == 4001:
                    logger.error(f"Sifting.io WebSocket authentication rejected (code={exc.code}). Streaming stopped.")
                    self._feed_status = FeedStatus.DISCONNECTED
                    self._auth_failed = True
                    self._auth_status = "AUTH_FAILED"
                    break
                logger.warning(f"Sifting.io WebSocket disconnected (code={exc.code}). Backoff: {backoff_sec:.1f}s.")
            except asyncio.CancelledError:
                break
            except Exception as exc:
                self._disconnect_count += 1
                self._consecutive_failures += 1
                # Never include raw key or full exception string if it might reflect the query param
                err_type = type(exc).__name__
                logger.warning(f"Sifting.io WebSocket network error ({err_type}). Backoff: {backoff_sec:.1f}s.")

            if not self._stop_event.is_set():
                await asyncio.sleep(backoff_sec)
                backoff_sec = min(backoff_sec * 2.0, max_backoff_sec)

        self._feed_status = FeedStatus.DISCONNECTED
        logger.info("Sifting.io WebSocket streaming loop terminated.")

    async def connect(self) -> None:
        """
        Establishes background WebSocket streaming task.
        Prevents duplicate concurrent connections.
        """
        if self._ws_task and not self._ws_task.done():
            logger.warning("SiftingForexAdapter: WebSocket connection is already active. Duplicate connection prevented.")
            return

        if not self.api_key:
            logger.warning("SiftingForexAdapter: SIFTING_API_KEY is not configured. Starting in DISCONNECTED mode.")
            self._feed_status = FeedStatus.DISCONNECTED
            return

        self._stop_event.clear()
        self._ws_task = asyncio.create_task(self._run_ws_loop())
        logger.info("SiftingForexAdapter: WebSocket streaming task initiated.")

    async def disconnect(self) -> None:
        """
        Gracefully terminates streaming task, heartbeat task, closes socket, and resets state.
        """
        self._stop_event.set()
        self._is_ws_connected = False

        await self._stop_heartbeat_task()

        if self._ws_task and not self._ws_task.done():
            self._ws_task.cancel()
            try:
                await self._ws_task
            except asyncio.CancelledError:
                pass
            self._ws_task = None

        if self._ws_connection:
            try:
                await self._ws_connection.close()
            except Exception:
                pass
            self._ws_connection = None

        if self._http_client:
            await self._http_client.aclose()
            self._http_client = None

        self._feed_status = FeedStatus.DISCONNECTED
        logger.info("SiftingForexAdapter gracefully disconnected.")

    async def fetch_historical_m1(
        self,
        symbol: str = "XAUUSD",
        start_utc: Optional[datetime] = None,
        end_utc: Optional[datetime] = None,
        limit: int = 5000
    ) -> list[Candle]:
        """
        Historical candles placeholder for Sifting.io.
        Paper trading is driven in real-time by streaming tick aggregation.
        """
        return []

    def get_telemetry_summary(self) -> dict[str, Any]:
        """
        Returns structured operational reliability telemetry for monitoring and audit.
        """
        now_utc = datetime.now(timezone.utc)
        uptime_sec = (now_utc - self._connection_start_utc).total_seconds() if self._connection_start_utc else 0.0

        denom = max(1, self._total_ticks_received - self._invalid_quotes_count)
        avg_latency = round(self._sum_latency_ms / denom, 2)
        avg_spread = round(self._sum_spread_points / denom, 2)
        avg_interval = round(self._sum_interval_ms / max(1, self._interval_count), 2)
        avg_proc = round(self._sum_proc_ms / max(1, self._proc_count), 4)
        effective_freq = round(self._valid_quotes_count / max(1.0, uptime_sec), 2)

        return {
            "uptime_seconds": round(uptime_sec, 1),
            "feed_status": self._feed_status.value,
            "authentication_status": self._auth_status,
            "subscription_status": self._sub_status,
            "auth_acks": self._auth_acks_count,
            "sub_acks": self._sub_acks_count,
            "last_valid_quote_timestamp_utc": (
                self._last_successful_quote_time_utc.isoformat()
                if self._last_successful_quote_time_utc else None
            ),
            "last_valid_bid": self._last_quote.bid if self._last_quote else None,
            "last_valid_ask": self._last_quote.ask if self._last_quote else None,
            "last_quote_age_ms": self._last_quote_age_ms,
            "last_spread_points": self._last_spread_points,
            "total_ticks_received": self._total_ticks_received,
            "valid_quotes_count": self._valid_quotes_count,
            "rejected_quotes_count": self._rejected_quotes_count,
            "invalid_quotes_count": self._invalid_quotes_count,
            "stale_quotes_count": self._stale_quotes_count,
            "clock_skew_quotes_count": self._clock_skew_quotes_count,
            "wide_spread_quotes_count": self._wide_spread_quotes_count,
            "out_of_order_quotes_count": self._out_of_order_quotes_count,
            "duplicate_quotes_count": self._duplicate_count,
            "disconnect_count": self._disconnect_count,
            "reconnect_count": self._reconnect_count,
            "consecutive_feed_failures": self._consecutive_failures,
            "last_heartbeat_timestamp_utc": (
                self._last_heartbeat_utc.isoformat() if self._last_heartbeat_utc else None
            ),
            "heartbeat_active": self.is_heartbeat_active,
            "effective_frequency_hz": effective_freq,
            "processing_latency_ms": {
                "last": self._last_proc_ms,
                "min": round(self._min_proc_ms, 4) if self._min_proc_ms != float("inf") else 0.0,
                "max": round(self._max_proc_ms, 4),
                "avg": avg_proc,
            },
            "latency_ms": {
                "min": round(self._min_latency_ms, 2) if self._min_latency_ms != float("inf") else 0.0,
                "max": round(self._max_latency_ms, 2),
                "avg": avg_latency,
                "distribution": dict(self._latency_buckets)
            },
            "spread_points": {
                "min": round(self._min_spread_points, 1) if self._min_spread_points != float("inf") else 0.0,
                "max": round(self._max_spread_points, 1),
                "avg": avg_spread,
                "distribution": dict(self._spread_buckets)
            },
            "interval_ms": {
                "min": round(self._min_interval_ms, 1) if self._min_interval_ms != float("inf") else 0.0,
                "max": round(self._max_interval_ms, 1),
                "avg": avg_interval,
                "distribution": dict(self._interval_buckets)
            }
        }
