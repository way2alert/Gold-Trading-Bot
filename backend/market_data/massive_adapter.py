"""
Sub-Phase 7.5: Massive (Polygon.io) Forex Market Data Ingestion Adapter.
Project: XAUUSD AI TRADER v2.1
Mode: STRICT PAPER / SIMULATION ONLY

Provides real-time WebSocket connectivity for XAU/USD Best Bid/Offer (BBO) quotes
and REST historical M1 aggregates via Massive (formerly Polygon.io).

CRITICAL INTEGRITY & SAFETY INVARIANTS:
1. STRICT ZERO-FABRICATION:
   Separate BID ('b') and ASK ('a') must be explicitly supplied by Massive.
   NEVER synthesize, estimate, or derive BID/ASK from midpoint, close, or fixed spread assumptions.
2. FAIL-CLOSED ENFORCEMENT:
   If BID/ASK are missing, non-positive, or inverted (ask < bid), feed transitions immediately to DEGRADED.
3. PROTOCOL INTEGRITY:
   - WebSocket URL: wss://socket.massive.com/forex
   - WebSocket Channel: C.XAU-USD (distinct from REST ticker C:XAUUSD)
   - Event: 'C', Symbol: 'p', Bid: 'b', Ask: 'a', Timestamp: 't' (Unix ms), Exchange: 'x'
4. OPERATIONAL READINESS GATE:
   A successful WebSocket connection or auth acknowledgement ALONE does NOT mark the feed ONLINE.
   The feed transitions to ONLINE only upon receipt and validation of the first genuine XAU/USD BID/ASK quote.
5. CONTROLLED BACKOFF:
   Network disconnects and errors use exponential backoff (1.0s -> 2.0s -> 4.0s ... 60.0s cap).
6. CREDENTIAL CONFIDENTIALITY:
   API keys are loaded securely from environment settings and are never logged, formatted, or exposed.
"""
import json
import math
import asyncio
from typing import Callable, Coroutine, Any, Optional
from datetime import datetime, timezone
import httpx
import websockets

from backend.config.settings import settings
from backend.core.types import FeedStatus, PriceQuote, Candle, CandleTimeframe
from backend.core.logger import logger
from backend.market_data.base import IMarketDataProvider


class MassiveApiError(Exception):
    """Raised when Massive returns an authentication error, rate limit, or protocol violation."""
    pass


class MassiveForexAdapter(IMarketDataProvider):
    """
    Production-quality market data adapter for Massive (Polygon.io) Forex WebSocket & REST API.
    
    Adheres strictly to the official Massive Forex specification:
    - WebSocket cluster: wss://socket.massive.com/forex
    - WebSocket ticker: C.XAU-USD (REST: C:XAUUSD)
    - Event: 'C', Symbol: 'p', Bid: 'b', Ask: 'a', Timestamp: 't' (Unix ms)
    """
    def __init__(
        self,
        api_key: str = settings.MASSIVE_API_KEY,
        ws_url: str = settings.MASSIVE_WS_URL,
        rest_url: str = settings.MASSIVE_REST_URL,
        symbol_pair: str = "XAU-USD",
        max_allowed_spread_points: float = settings.MAX_ALLOWED_SPREAD_POINTS,
        max_feed_latency_ms: int = settings.MAX_FEED_LATENCY_MS,
    ):
        self.api_key = api_key
        self.ws_url = ws_url.rstrip("/")
        self.rest_url = rest_url.rstrip("/")
        self.symbol_pair = symbol_pair
        self.ws_channel = f"C.{self.symbol_pair}"
        self.rest_symbol = "C:XAUUSD"
        self.max_allowed_spread_points = max_allowed_spread_points
        self.max_feed_latency_ms = max_feed_latency_ms

        # Feed State
        self._feed_status: FeedStatus = FeedStatus.DISCONNECTED
        self._quote_callbacks: list[Callable[[PriceQuote], Coroutine[Any, Any, None]]] = []
        self._last_successful_quote_time_utc: Optional[datetime] = None
        self._last_quote: Optional[PriceQuote] = None
        self._last_quote_signature: Optional[tuple[float, float, int]] = None
        self._duplicate_count: int = 0
        self._clock_skew_quotes_count: int = 0

        # Async Tasks & Synchronization
        self._ws_task: Optional[asyncio.Task] = None
        self._ws_connection: Optional[Any] = None
        self._http_client: Optional[httpx.AsyncClient] = None
        self._stop_event = asyncio.Event()
        self._auth_completed = asyncio.Event()
        self._sub_completed = asyncio.Event()
        self._auth_failed: bool = False
        self._sub_failed: bool = False

    def __repr__(self) -> str:
        key_masked = "CONFIGURED" if self.api_key else "NOT_CONFIGURED"
        return (
            f"<MassiveForexAdapter(pair={self.symbol_pair}, "
            f"api_key={key_masked}, status={self._feed_status.value})>"
        )

    @property
    def last_successful_quote_time_utc(self) -> Optional[datetime]:
        return self._last_successful_quote_time_utc

    @property
    def duplicate_count(self) -> int:
        return self._duplicate_count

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
                logger.error(f"Error in MassiveForexAdapter quote callback: {exc}", exc_info=True)

    def parse_quote_event(
        self,
        event: dict[str, Any],
        now_utc: Optional[datetime] = None
    ) -> Optional[PriceQuote]:
        """
        Parses and validates a single Massive Forex quote event.
        
        Strict Invariants:
        1. ev == 'C' (Forex quote event).
        2. Pair symbol must normalize to 'XAUUSD'.
        3. Explicit non-null, positive finite 'b' (Bid) and 'a' (Ask).
        4. Rejects inverted spread (ask < bid).
        5. Valid Unix millisecond timestamp 't'.
        6. Zero synthetic spread or midpoint estimation.
        """
        if event.get("ev") != "C":
            return None

        raw_pair = event.get("p", "")
        norm_pair = str(raw_pair).replace("-", "").replace("/", "").replace("C.", "").strip().upper()
        if norm_pair != "XAUUSD":
            return None

        raw_bid = event.get("b")
        raw_ask = event.get("a")

        if raw_bid is None or raw_ask is None:
            logger.warning(f"Massive quote missing 'b' or 'a': {event}")
            self._feed_status = FeedStatus.DEGRADED
            return None

        try:
            bid = float(raw_bid)
            ask = float(raw_ask)
        except (ValueError, TypeError):
            logger.warning(f"Massive quote non-numeric price: b={raw_bid}, a={raw_ask}")
            self._feed_status = FeedStatus.DEGRADED
            return None

        # Price sanity & non-inverted spread
        if bid <= 0.0 or ask <= 0.0:
            logger.warning(f"Massive quote non-positive price: bid={bid}, ask={ask}")
            self._feed_status = FeedStatus.DEGRADED
            return None

        if ask < bid:
            logger.warning(f"Massive quote inverted spread rejected: bid={bid}, ask={ask}")
            self._feed_status = FeedStatus.DEGRADED
            return None

        raw_t = event.get("t")
        if raw_t is None:
            logger.warning(f"Massive quote missing timestamp 't': {event}")
            self._feed_status = FeedStatus.DEGRADED
            return None

        try:
            t_ms = int(raw_t)
            if t_ms <= 0:
                raise ValueError("Timestamp must be positive")
            provider_ts = datetime.fromtimestamp(t_ms / 1000.0, tz=timezone.utc)
        except (ValueError, OSError, OverflowError, TypeError) as exc:
            logger.warning(f"Massive quote invalid timestamp '{raw_t}': {exc}")
            self._feed_status = FeedStatus.DEGRADED
            return None

        current_time = now_utc if now_utc is not None else datetime.now(timezone.utc)
        lag_ms = round((current_time.timestamp() * 1000.0) - t_ms, 3)

        if lag_ms < -self.max_feed_latency_ms:
            self._clock_skew_quotes_count += 1
            logger.warning(
                f"Massive CLOCK_SKEW quote rejected (offset={lag_ms:.1f}ms < -{self.max_feed_latency_ms}ms)"
            )
            self._feed_status = FeedStatus.DEGRADED
            return None

        # Duplicate quote detection
        sig = (bid, ask, t_ms)
        if self._last_quote_signature == sig:
            self._duplicate_count += 1
            logger.debug(f"Massive duplicate quote received: {sig}")

        self._last_quote_signature = sig

        quote = PriceQuote(
            symbol="XAUUSD",
            bid=bid,
            ask=ask,
            timestamp_utc=current_time,
            provider_timestamp_utc=provider_ts,
            source="massive_ws",
            feed_status=FeedStatus.ONLINE,
            is_stale=False
        )
        return quote

    async def process_ws_message(
        self,
        raw_message: str,
        now_utc: Optional[datetime] = None
    ) -> list[PriceQuote]:
        """
        Parses incoming WebSocket text payload (JSON array of events) and dispatches quotes.
        Returns list of valid parsed PriceQuotes.
        """
        try:
            data = json.loads(raw_message)
        except json.JSONDecodeError as exc:
            logger.warning(f"Massive WebSocket JSON decode error: {exc}")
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

            ev = item.get("ev")

            if ev == "status":
                status = item.get("status")
                message = item.get("message", "")

                if status == "connected":
                    logger.info("Massive WebSocket connected successfully.")
                elif status == "auth_success":
                    logger.info("Massive WebSocket authentication succeeded.")
                    self._auth_completed.set()
                elif status == "auth_failed":
                    logger.error("Massive WebSocket authentication failed. Masked credentials invalid.")
                    self._feed_status = FeedStatus.DISCONNECTED
                    self._auth_failed = True
                    self._auth_completed.set()
                    raise MassiveApiError("Massive authentication failed (auth_failed)")
                elif status == "success" and "subscribed to" in message.lower():
                    logger.info(f"Massive WebSocket subscription confirmed: {message}")
                    self._sub_completed.set()
                elif status == "error":
                    logger.error(f"Massive WebSocket status error: {message}")
                    self._feed_status = FeedStatus.DEGRADED
                    if not self._sub_completed.is_set():
                        self._sub_failed = True
                        self._sub_completed.set()

            elif ev == "C":
                quote = self.parse_quote_event(item, now_utc=now_utc)
                if quote is not None:
                    # OPERATIONAL READINESS GATE:
                    # Feed becomes ONLINE only when the first valid BID/ASK quote arrives!
                    self._feed_status = FeedStatus.ONLINE
                    self._last_quote = quote
                    self._last_successful_quote_time_utc = quote.timestamp_utc
                    parsed_quotes.append(quote)
                    await self.dispatch_quote(quote)

        return parsed_quotes

    async def _run_ws_loop(self) -> None:
        """
        Background WebSocket streaming loop with exponential reconnect backoff.
        """
        backoff_sec = 1.0
        max_backoff_sec = 60.0

        while not self._stop_event.is_set():
            if not self.api_key:
                logger.warning(
                    "MASSIVE_API_KEY is not configured. Live stream remaining DISCONNECTED."
                )
                self._feed_status = FeedStatus.DISCONNECTED
                await asyncio.sleep(5.0)
                continue

            self._auth_completed.clear()
            self._sub_completed.clear()
            self._auth_failed = False
            self._sub_failed = False
            self._feed_status = FeedStatus.DISCONNECTED

            try:
                logger.info(f"Connecting to Massive Forex WebSocket: {self.ws_url}")
                async with websockets.connect(self.ws_url, ping_interval=20, ping_timeout=10) as ws:
                    self._ws_connection = ws

                    # 1. Authenticate
                    auth_payload = {"action": "auth", "params": self.api_key}
                    await ws.send(json.dumps(auth_payload))

                    # Actively consume incoming frames until auth_success is confirmed
                    while not self._auth_completed.is_set():
                        if self._stop_event.is_set():
                            return
                        try:
                            raw_msg = await asyncio.wait_for(ws.recv(), timeout=10.0)
                        except asyncio.TimeoutError:
                            raise MassiveApiError("Timed out waiting for Massive auth_success")
                        await self.process_ws_message(str(raw_msg))
                        if self._auth_failed:
                            raise MassiveApiError("Massive authentication failed (auth_failed)")

                    # 2. Subscribe strictly to C.XAU-USD
                    sub_payload = {"action": "subscribe", "params": self.ws_channel}
                    await ws.send(json.dumps(sub_payload))

                    # Actively consume incoming frames until subscription is confirmed
                    while not self._sub_completed.is_set():
                        if self._stop_event.is_set():
                            return
                        try:
                            raw_msg = await asyncio.wait_for(ws.recv(), timeout=10.0)
                        except asyncio.TimeoutError:
                            raise MassiveApiError(f"Timed out waiting for subscription to {self.ws_channel}")
                        await self.process_ws_message(str(raw_msg))
                        if self._sub_failed:
                            raise MassiveApiError(f"Subscription failed for {self.ws_channel}")

                    logger.info(f"Subscribed to {self.ws_channel}. Awaiting incoming quotes...")

                    # 3. Stream Messages on the same connection
                    async for raw_msg in ws:
                        if self._stop_event.is_set():
                            break
                        quotes = await self.process_ws_message(str(raw_msg))
                        if quotes:
                            # Reset backoff on receiving valid quotes
                            backoff_sec = 1.0

            except asyncio.CancelledError:
                logger.info("Massive WebSocket streaming task cancelled.")
                break
            except MassiveApiError as exc:
                self._feed_status = FeedStatus.DISCONNECTED
                logger.error(f"Massive API Error: {exc}. Retrying in {backoff_sec:.1f}s...")
                await asyncio.sleep(backoff_sec)
                backoff_sec = min(backoff_sec * 2.0, max_backoff_sec)
            except Exception as exc:
                self._feed_status = FeedStatus.DISCONNECTED
                logger.warning(f"Massive connection error: {exc}. Reconnecting in {backoff_sec:.1f}s...")
                await asyncio.sleep(backoff_sec)
                backoff_sec = min(backoff_sec * 2.0, max_backoff_sec)

        self._feed_status = FeedStatus.DISCONNECTED
        logger.info("Massive WebSocket streaming loop terminated.")

    async def connect(self) -> None:
        """
        Initializes the WebSocket connection task.
        Does NOT declare feed ONLINE until the first valid quote arrives.
        """
        self._stop_event.clear()
        if not self._http_client:
            self._http_client = httpx.AsyncClient(timeout=15.0)

        if self._ws_task is None or self._ws_task.done():
            self._ws_task = asyncio.create_task(self._run_ws_loop())

    async def disconnect(self) -> None:
        """
        Gracefully terminates streaming task, closes socket, and resets state.
        """
        self._stop_event.set()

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
        logger.info("MassiveForexAdapter gracefully disconnected.")

    async def fetch_historical_m1(
        self,
        symbol: str = "XAUUSD",
        start_utc: Optional[datetime] = None,
        end_utc: Optional[datetime] = None,
        limit: int = 50000
    ) -> list[Candle]:
        """
        Fetches historical M1 candles via Massive REST aggregates endpoint.
        Format: /v2/aggs/ticker/C:XAUUSD/range/1/minute/{from}/{to}
        """
        if not self.api_key:
            logger.warning("MASSIVE_API_KEY missing; cannot fetch REST historical candles.")
            return []

        created_client = False
        if not self._http_client:
            self._http_client = httpx.AsyncClient(timeout=15.0)
            created_client = True

        # Convert datetimes to millisecond timestamps
        now = datetime.now(timezone.utc)
        start = start_utc or now
        end = end_utc or now
        start_ms = int(start.timestamp() * 1000)
        end_ms = int(end.timestamp() * 1000)

        url: Optional[str] = f"{self.rest_url}/v2/aggs/ticker/{self.rest_symbol}/range/1/minute/{start_ms}/{end_ms}"
        params: Optional[dict[str, Any]] = {
            "adjusted": "true",
            "sort": "asc",
            "limit": min(max(1, int(limit)), 50000),
            "apiKey": self.api_key
        }

        candles: list[Candle] = []
        seen_ts: set[datetime] = set()
        max_pages = 5
        page = 0

        try:
            while url and page < max_pages and len(candles) < limit:
                page += 1
                response = await self._http_client.get(url, params=params)
                if response.status_code == 429:
                    logger.warning("Massive REST rate limit (HTTP 429) during historical M1 backfill.")
                    break
                if response.status_code != 200:
                    logger.error(f"Massive REST error ({response.status_code}) fetching historical M1 candles.")
                    break

                data = response.json()
                results = data.get("results") or []
                for r in results:
                    try:
                        t_val = r.get("t")
                        o = float(r.get("o", 0.0))
                        h = float(r.get("h", 0.0))
                        l = float(r.get("l", 0.0))
                        c = float(r.get("c", 0.0))
                        v = float(r.get("v", 0.0))
                        if (
                            t_val is None
                            or not all(math.isfinite(x) for x in (o, h, l, c, v))
                            or min(o, h, l, c) <= 0.0
                            or h < max(o, c)
                            or l > min(o, c)
                            or l > h
                        ):
                            continue
                        ts_utc = datetime.fromtimestamp(t_val / 1000.0, tz=timezone.utc)
                        if ts_utc in seen_ts:
                            continue
                        seen_ts.add(ts_utc)
                        candles.append(
                            Candle(
                                symbol="XAUUSD",
                                timeframe=CandleTimeframe.M1,
                                timestamp_utc=ts_utc,
                                open=o,
                                high=h,
                                low=l,
                                close=c,
                                volume=max(0.0, v),
                                is_closed=True
                            )
                        )
                    except (TypeError, ValueError):
                        continue

                next_url = data.get("next_url")
                if next_url and isinstance(next_url, str):
                    url = next_url
                    params = {"apiKey": self.api_key} if "apiKey=" not in next_url else None
                else:
                    url = None

            candles.sort(key=lambda bar: bar.timestamp_utc)
            return candles

        except Exception as exc:
            logger.error(f"Failed to fetch Massive historical candles: {type(exc).__name__}")
            return candles
        finally:
            if created_client and self._http_client is not None:
                try:
                    await self._http_client.aclose()
                except Exception:
                    pass
                self._http_client = None
