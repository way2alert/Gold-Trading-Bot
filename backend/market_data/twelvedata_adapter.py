"""
Sub-Phase 7.5: Twelve Data Market Ingestion Adapter.
Project: XAUUSD AI TRADER v2.1
Mode: STRICT PAPER / SIMULATION ONLY

Provides REST and WebSocket connectivity for XAU/USD market data.

CRITICAL INTEGRITY & SAFETY INVARIANTS:
1. STRICT ZERO-FABRICATION:
   Separate BID and ASK must be explicitly supplied by TwelveData.
   NEVER synthesize, estimate, or derive BID/ASK from close, high/low, mid, or fixed spread assumptions.
2. FAIL-CLOSED ENFORCEMENT:
   If BID/ASK are missing, invalid, or spread is negative, feed transitions immediately to DEGRADED/DISCONNECTED.
3. CONTROLLED BACKOFF:
   Rate limits (HTTP 429) and network failures use exponential backoff (15s -> 30s -> 60s cap).
4. CREDENTIAL CONFIDENTIALITY:
   API keys are loaded securely from environment and are never logged, formatted, or exposed.
"""
import json
import asyncio
from typing import Callable, Coroutine, Any, Optional
from datetime import datetime, timezone
import httpx
import websockets

from backend.config.settings import settings
from backend.core.types import FeedStatus, PriceQuote, Candle, CandleTimeframe
from backend.core.logger import logger
from backend.market_data.base import IMarketDataProvider


class TwelveDataApiError(Exception):
    """Raised when TwelveData returns an API error or rate limit rejection."""
    pass


class TwelveDataAdapter(IMarketDataProvider):
    """
    Adapter for Twelve Data API and WebSocket (XAU/USD).
    
    Integrity Constraints:
    1. Checks API limits (e.g. 8 credits/min on free tier) and status responses.
    2. Enforces UTC timestamp normalization.
    3. NEVER fabricates or synthesizes prices if API is unavailable or quota is exceeded.
    4. Distinguishes TwelveData indicative gold spot from broker executable prices.
    5. Controlled Exponential Backoff: Protects against runaway API calls on errors/rate limits.
    6. Credential Safety: Never logs, displays, or exposes raw API keys.
    """
    def __init__(
        self,
        api_key: str = settings.TWELVEDATA_API_KEY,
        base_url: str = settings.TWELVEDATA_BASE_URL,
        ws_url: str = settings.TWELVEDATA_WS_URL,
    ):
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.ws_url = ws_url.rstrip("/")
        self.symbol_mapping = "XAU/USD"
        self._feed_status: FeedStatus = FeedStatus.DISCONNECTED
        self._quote_callbacks: list[Callable[[PriceQuote], Coroutine[Any, Any, None]]] = []
        self._client: Optional[httpx.AsyncClient] = None
        self._last_successful_quote_time_utc: Optional[datetime] = None
        
        # Async Tasks
        self._polling_task: Optional[asyncio.Task] = None
        self._ws_task: Optional[asyncio.Task] = None
        self._ws_connection: Optional[Any] = None

    def __repr__(self) -> str:
        key_masked = "CONFIGURED" if self.api_key else "NOT_CONFIGURED"
        return f"<TwelveDataAdapter(symbol={self.symbol_mapping}, api_key={key_masked}, status={self._feed_status.value})>"

    @property
    def last_successful_quote_time_utc(self) -> Optional[datetime]:
        return self._last_successful_quote_time_utc

    async def connect(self) -> None:
        """Initializes HTTP client and verifies API entitlement/reachability."""
        self._client = httpx.AsyncClient(timeout=10.0)
        if not self.api_key:
            logger.warning(
                "TwelveData API key is not configured. TwelveData live stream will remain in OFFLINE/DISCONNECTED mode."
            )
            self._feed_status = FeedStatus.DISCONNECTED
            return

        try:
            # Probe API entitlement and current price
            url = f"{self.base_url}/price"
            params = {"symbol": self.symbol_mapping, "apikey": self.api_key}
            response = await self._client.get(url, params=params)
            data = response.json()

            if response.status_code == 429 or data.get("code") == 429:
                self._feed_status = FeedStatus.DEGRADED
                raise TwelveDataApiError("TwelveData rate limit exceeded (429).")
            if data.get("status") == "error":
                self._feed_status = FeedStatus.DISCONNECTED
                raise TwelveDataApiError(f"TwelveData error: {data.get('message')}")

            self._feed_status = FeedStatus.ONLINE
            logger.info("TwelveData market adapter connected and verified.")
        except Exception as exc:
            self._feed_status = FeedStatus.DISCONNECTED
            logger.error(f"TwelveData connection failed: {exc}")
            raise

    async def disconnect(self) -> None:
        """Stops streaming/polling tasks, closes connections, and sets DISCONNECTED."""
        if self._polling_task and not self._polling_task.done():
            self._polling_task.cancel()
            try:
                await self._polling_task
            except asyncio.CancelledError:
                pass
            self._polling_task = None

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

        if self._client:
            await self._client.aclose()
            self._client = None
            
        self._feed_status = FeedStatus.DISCONNECTED
        logger.info("TwelveData adapter disconnected.")

    def get_feed_status(self) -> FeedStatus:
        return self._feed_status

    def subscribe_quotes(
        self,
        callback: Callable[[PriceQuote], Coroutine[Any, Any, None]]
    ) -> None:
        self._quote_callbacks.append(callback)

    async def dispatch_quote(self, quote: PriceQuote) -> None:
        for cb in self._quote_callbacks:
            await cb(quote)

    async def fetch_live_quote(self) -> Optional[PriceQuote]:
        """
        Fetches live BID/ASK quote from TwelveData REST quote endpoint.
        
        FAIL-CLOSED REQUIREMENT:
        Requires explicit, separate, non-null BID and ASK values from provider.
        If missing or invalid, marks feed DEGRADED and returns None.
        Never synthesizes or estimates spread.
        """
        if not self._client:
            self._client = httpx.AsyncClient(timeout=10.0)

        if not self.api_key:
            self._feed_status = FeedStatus.DISCONNECTED
            return None

        url = f"{self.base_url}/quote"
        params = {"symbol": self.symbol_mapping, "apikey": self.api_key}

        try:
            response = await self._client.get(url, params=params)
            data = response.json()

            if response.status_code == 429 or data.get("code") == 429:
                self._feed_status = FeedStatus.DEGRADED
                logger.warning("TwelveData API rate limit reached (HTTP 429). Feed degraded.")
                return None

            if data.get("status") == "error":
                self._feed_status = FeedStatus.DISCONNECTED
                logger.error(f"TwelveData API error: {data.get('message')}")
                return None

            # STRICT INTEGRITY RULE: Separate BID and ASK must be explicitly supplied by provider.
            raw_bid = data.get("bid")
            raw_ask = data.get("ask")

            if raw_bid is None or raw_ask is None:
                self._feed_status = FeedStatus.DEGRADED
                logger.warning(
                    "TwelveData quote missing explicit separate 'bid' or 'ask' fields. "
                    "Fabricating or estimating spread is strictly prohibited. Feed marked DEGRADED (fail-closed)."
                )
                return None

            try:
                bid = float(raw_bid)
                ask = float(raw_ask)
            except (ValueError, TypeError):
                self._feed_status = FeedStatus.DEGRADED
                logger.warning(f"Failed to parse numeric Bid/Ask from TwelveData: raw_bid={raw_bid}, raw_ask={raw_ask}")
                return None

            if bid <= 0 or ask <= 0 or ask < bid:
                self._feed_status = FeedStatus.DEGRADED
                logger.warning(f"Invalid Bid/Ask received from TwelveData: Bid={bid}, Ask={ask}. Feed marked DEGRADED.")
                return None

            # Parse provider timestamp
            ts_val = data.get("timestamp")
            if ts_val:
                provider_ts = datetime.fromtimestamp(ts_val, tz=timezone.utc)
            elif data.get("datetime"):
                provider_ts = datetime.fromisoformat(data["datetime"]).replace(tzinfo=timezone.utc)
            else:
                provider_ts = datetime.now(timezone.utc)

            now_utc = datetime.now(timezone.utc)
            self._last_successful_quote_time_utc = now_utc
            self._feed_status = FeedStatus.ONLINE

            quote = PriceQuote(
                symbol="XAUUSD",
                bid=round(bid, 2),
                ask=round(ask, 2),
                timestamp_utc=now_utc,
                provider_timestamp_utc=provider_ts,
                source="twelvedata_rest",
                feed_status=FeedStatus.ONLINE
            )
            return quote
        except Exception as exc:
            self._feed_status = FeedStatus.DISCONNECTED
            logger.error(f"TwelveData quote fetch network error: {exc}")
            return None

    def start_polling(self, interval_sec: float = 15.0) -> None:
        """Starts background quote polling with exponential backoff."""
        if self._polling_task is None or self._polling_task.done():
            self._polling_task = asyncio.create_task(self.poll_quotes_loop(interval_sec))

    async def poll_quotes_loop(self, interval_sec: float = 15.0) -> None:
        """Autonomous polling loop with controlled exponential backoff on errors."""
        backoff_sec = interval_sec
        max_backoff_sec = 60.0

        while True:
            try:
                quote = await self.fetch_live_quote()
                if quote is not None:
                    backoff_sec = interval_sec
                    await self.dispatch_quote(quote)
                else:
                    backoff_sec = min(backoff_sec * 2.0, max_backoff_sec)
                    logger.warning(f"TwelveData backoff active: waiting {backoff_sec:.1f}s.")
            except asyncio.CancelledError:
                break
            except Exception as exc:
                backoff_sec = min(backoff_sec * 2.0, max_backoff_sec)
                logger.error(f"Error in TwelveData poll loop: {exc}. Backing off {backoff_sec:.1f}s.")

            await asyncio.sleep(backoff_sec)

    def start_websocket_stream(self) -> None:
        """Starts WebSocket real-time price stream with automatic reconnection."""
        if self._ws_task is None or self._ws_task.done():
            self._ws_task = asyncio.create_task(self.websocket_stream_loop())

    async def websocket_stream_loop(self) -> None:
        """
        Connects to TwelveData real-time price WebSocket endpoint, subscribes to XAU/USD,
        and streams genuine BID/ASK price events.
        """
        if not self.api_key:
            self._feed_status = FeedStatus.DISCONNECTED
            logger.warning("TwelveData WebSocket: API key not configured. Streaming inactive.")
            return

        ws_endpoint = f"{self.ws_url}?apikey={self.api_key}"
        backoff_sec = 2.0
        max_backoff_sec = 60.0

        while True:
            try:
                logger.info(f"Connecting to TwelveData WebSocket for {self.symbol_mapping}...")
                async with websockets.connect(ws_endpoint, ping_interval=20, ping_timeout=10) as ws:
                    self._ws_connection = ws
                    backoff_sec = 2.0  # Reset backoff on successful handshake

                    # Send subscription request
                    sub_msg = {
                        "action": "subscribe",
                        "params": {"symbols": self.symbol_mapping}
                    }
                    await ws.send(json.dumps(sub_msg))
                    logger.info(f"TwelveData WebSocket: Sent subscription for {self.symbol_mapping}.")

                    async for raw_msg in ws:
                        data = json.loads(raw_msg)
                        event = data.get("event")

                        if event == "subscribe-status":
                            status = data.get("status")
                            if status == "ok":
                                self._feed_status = FeedStatus.ONLINE
                                logger.info(f"TwelveData WebSocket: Subscription confirmed for {self.symbol_mapping}.")
                            else:
                                self._feed_status = FeedStatus.DEGRADED
                                logger.warning(f"TwelveData WebSocket: Subscription rejected: {data.get('message')}")

                        elif event == "price":
                            # Parse price event
                            raw_bid = data.get("bid")
                            raw_ask = data.get("ask")
                            
                            if raw_bid is None or raw_ask is None:
                                self._feed_status = FeedStatus.DEGRADED
                                logger.warning(
                                    f"TwelveData WebSocket event missing 'bid' or 'ask' fields: {data}. "
                                    f"Feed marked DEGRADED."
                                )
                                continue

                            try:
                                bid = float(raw_bid)
                                ask = float(raw_ask)
                            except (ValueError, TypeError):
                                self._feed_status = FeedStatus.DEGRADED
                                continue

                            if bid <= 0 or ask <= 0 or ask < bid:
                                self._feed_status = FeedStatus.DEGRADED
                                continue

                            ts_val = data.get("timestamp")
                            provider_ts = datetime.fromtimestamp(ts_val, tz=timezone.utc) if ts_val else datetime.now(timezone.utc)
                            now_utc = datetime.now(timezone.utc)
                            self._last_successful_quote_time_utc = now_utc
                            self._feed_status = FeedStatus.ONLINE

                            quote = PriceQuote(
                                symbol="XAUUSD",
                                bid=round(bid, 2),
                                ask=round(ask, 2),
                                timestamp_utc=now_utc,
                                provider_timestamp_utc=provider_ts,
                                source="twelvedata_ws",
                                feed_status=FeedStatus.ONLINE
                            )
                            await self.dispatch_quote(quote)

                        elif event == "heartbeat":
                            logger.debug("TwelveData WebSocket: heartbeat received.")

            except asyncio.CancelledError:
                break
            except Exception as exc:
                self._feed_status = FeedStatus.DISCONNECTED
                logger.error(f"TwelveData WebSocket connection error: {exc}. Reconnecting in {backoff_sec:.1f}s...")
                await asyncio.sleep(backoff_sec)
                backoff_sec = min(backoff_sec * 2.0, max_backoff_sec)

    async def fetch_historical_m1(
        self,
        symbol: str = "XAUUSD",
        start_utc: Optional[datetime] = None,
        end_utc: Optional[datetime] = None,
        output_size: int = 500
    ) -> list[Candle]:
        """
        Fetches historical M1 candles from TwelveData time_series endpoint.
        Never fabricates missing candles.
        """
        if not self._client:
            self._client = httpx.AsyncClient(timeout=15.0)

        url = f"{self.base_url}/time_series"
        params = {
            "symbol": self.symbol_mapping,
            "interval": "1min",
            "outputsize": min(output_size, 5000),
            "apikey": self.api_key,
            "timezone": "UTC"
        }
        if start_utc:
            params["start_date"] = start_utc.strftime("%Y-%m-%d %H:%M:%S")
        if end_utc:
            params["end_date"] = end_utc.strftime("%Y-%m-%d %H:%M:%S")

        response = await self._client.get(url, params=params)
        data = response.json()

        if data.get("status") == "error":
            raise TwelveDataApiError(f"TwelveData time_series failed: {data.get('message')}")

        raw_values = data.get("values", [])
        candles: list[Candle] = []

        # TwelveData returns newest first; reverse to chronological order
        for item in reversed(raw_values):
            ts = datetime.fromisoformat(item["datetime"]).replace(tzinfo=timezone.utc)
            candles.append(
                Candle(
                    symbol=symbol,
                    timeframe=CandleTimeframe.M1,
                    timestamp_utc=ts,
                    open=float(item["open"]),
                    high=float(item["high"]),
                    low=float(item["low"]),
                    close=float(item["close"]),
                    volume=float(item.get("volume", 0.0)),
                    is_closed=True,
                    tick_count=0
                )
            )
        return candles
