"""
Hardened MetaTrader 5 Read-Only Live Quote Ingestion Adapter (Stage 2B Promoted).
Project: XAUUSD AI TRADER v2.1
Mode: STRICT PAPER / SIMULATION ONLY

Safety & Integrity Guarantees:
1. Strict Read-Only Surface:
   - Contains zero references to trade execution, order placement, or account-mutation APIs.
2. Fail-Closed 80.0-Point Spread Gate & Isolated Spike Telemetry:
   - Enforces MAX_ALLOWED_SPREAD_POINTS (80.0 pts Decimal) fail-closed.
   - Records avg/min/max/last spread ONLY on accepted quotes (<= 80.0 pts).
   - Tracks rejected wide-spread ticks separately under 'rejected_spread_spikes'.
3. Telemetry Schema Parity:
   - Emits nested 'spread_points', 'latency_ms', and 'processing_latency_ms'
     summaries consumed by PaperSimulationDaemon._record_telemetry_snapshot().
4. EET / EEST DST Transition Handling:
   - Supports deterministic IANA ZoneInfo conversion (e.g. 'Europe/Helsinki')
     with fold resolution plus bounded auto-detected +/-60 min DST step confirmation.
   - Applies per-bar DST-aware UTC conversion inside fetch_historical_m1().
5. Connect-Before-Warmup & Backoff Recovery:
   - Sets REQUIRES_CONNECT_BEFORE_BACKFILL = True so daemon connects IPC while dispatch
     is paused before historical M1 backfill runs, then resumes live tick dispatch.
   - Permanently emits monitoring-only provenance 'MT5_READ_ONLY_TICK_FEED' (never 'live_massive').
"""
import asyncio
import math
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Coroutine, Optional, Protocol, runtime_checkable
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from backend.config.settings import settings
from backend.core.logger import logger
from backend.core.types import (
    Candle,
    CandleTimeframe,
    FeedStatus,
    PriceQuote,
    compute_spread_points_decimal,
)
from backend.market_data.base import IMarketDataProvider


class MT5AdapterError(Exception):
    """Base error for MetaTrader 5 read-only quote ingestion failures."""


class MT5NotInstalledError(MT5AdapterError):
    """Raised when MetaTrader5 Python package is unavailable in the active runtime."""


class MT5ConnectionError(MT5AdapterError):
    """Raised when initializing, authenticating, or querying the MT5 terminal fails."""


@runtime_checkable
class MT5ReadOnlyClient(Protocol):
    """Minimal read-only MetaTrader 5 IPC surface (excludes all execution APIs)."""

    TIMEFRAME_M1: int

    def initialize(self, *args: Any, **kwargs: Any) -> bool: ...
    def shutdown(self) -> Any: ...
    def terminal_info(self) -> Any: ...
    def symbol_select(self, symbol: str, enable: bool = True) -> bool: ...
    def symbol_info(self, symbol: str) -> Any: ...
    def symbol_info_tick(self, symbol: str) -> Any: ...
    def copy_rates_range(
        self, symbol: str, timeframe: int, date_from: datetime, date_to: datetime
    ) -> Any: ...
    def last_error(self) -> Any: ...


def _read_field(obj: Any, name: str, default: Any = None) -> Any:
    """Extracts a field from a dict, numpy.void structured row, or struct/dataclass."""
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(name, default)
    dtype_names = getattr(getattr(obj, "dtype", None), "names", None)
    if dtype_names and name in dtype_names:
        return obj[name]
    return getattr(obj, name, default)


def _as_utc(dt: datetime) -> datetime:
    """Ensures a datetime is timezone-aware in UTC."""
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


class MT5ReadOnlyQuoteAdapter(IMarketDataProvider):
    """
    Hardened read-only MetaTrader 5 market-data adapter for local Windows IPC ingestion.
    Permanently monitoring-only under Option-A provenance policy ('MT5_READ_ONLY_TICK_FEED').
    """

    IS_LIVE_PROVIDER: bool = True
    PROVENANCE_SOURCE: str = "MT5_READ_ONLY_TICK_FEED"
    REQUIRES_CONNECT_BEFORE_BACKFILL: bool = True

    def __init__(
        self,
        symbol: str = "XAUUSD",
        terminal_path: Optional[str] = None,
        client: Optional[MT5ReadOnlyClient] = None,
        server_utc_offset_minutes: Optional[int] = None,
        server_timezone_name: Optional[str] = None,
        auto_detect_utc_offset: bool = True,
        allow_dst_hour_step: bool = True,
        dst_step_confirm_ticks: int = 2,
        auto_calibration_max_residual_ms: int = 1500,
        poll_interval_sec: float = 0.1,
        heartbeat_interval_sec: float = 5.0,
        reconnect_base_delay_sec: float = 0.5,
        reconnect_max_delay_sec: float = 30.0,
        reconnect_backoff_factor: float = 2.0,
        max_consecutive_poll_failures: int = 3,
        max_allowed_spread_points: float = settings.MAX_ALLOWED_SPREAD_POINTS,
        max_feed_latency_ms: int = settings.MAX_FEED_LATENCY_MS,
    ):
        self.symbol = symbol.strip().upper()
        self.terminal_path = terminal_path.strip() if isinstance(terminal_path, str) and terminal_path.strip() else None
        self._injected_client = client
        self._client: Optional[Any] = client

        if server_utc_offset_minutes is not None and not (-720 <= server_utc_offset_minutes <= 840):
            raise ValueError(
                f"server_utc_offset_minutes must be within [-720, +840], got {server_utc_offset_minutes}"
            )
        self._server_tz: Optional[ZoneInfo] = None
        self.server_timezone_name = server_timezone_name.strip() if server_timezone_name else None
        if self.server_timezone_name:
            try:
                self._server_tz = ZoneInfo(self.server_timezone_name)
            except ZoneInfoNotFoundError as exc:
                raise ValueError(f"Unknown server_timezone_name '{self.server_timezone_name}'") from exc

        self._configured_utc_offset_minutes = server_utc_offset_minutes
        self._calibrated_utc_offset_minutes: Optional[int] = server_utc_offset_minutes
        self.auto_detect_utc_offset = auto_detect_utc_offset
        self.allow_dst_hour_step = bool(allow_dst_hour_step and server_utc_offset_minutes is None)
        self.dst_step_confirm_ticks = max(1, int(dst_step_confirm_ticks))
        self.auto_calibration_max_residual_ms = int(auto_calibration_max_residual_ms)

        self.poll_interval_sec = max(0.01, float(poll_interval_sec))
        self.heartbeat_interval_sec = max(0.05, float(heartbeat_interval_sec))
        self.reconnect_base_delay_sec = max(0.01, float(reconnect_base_delay_sec))
        self.reconnect_max_delay_sec = max(self.reconnect_base_delay_sec, float(reconnect_max_delay_sec))
        self.reconnect_backoff_factor = max(1.0, float(reconnect_backoff_factor))
        self.max_consecutive_poll_failures = max(1, int(max_consecutive_poll_failures))
        self.max_allowed_spread_points = float(max_allowed_spread_points)
        self.max_feed_latency_ms = int(max_feed_latency_ms)

        # Connection & lifecycle state
        self._feed_status: FeedStatus = FeedStatus.DISCONNECTED
        self._is_connected: bool = False
        self._terminal_connected: bool = False
        self._symbol_selected: bool = False
        self._dispatch_paused: bool = False
        self._stop_event = asyncio.Event()
        self._poll_task: Optional[asyncio.Task] = None
        self._heartbeat_task: Optional[asyncio.Task] = None
        self._quote_callbacks: list[Callable[[PriceQuote], Coroutine[Any, Any, None]]] = []

        # DST step tracker (used only when server_timezone_name is absent & auto-detect active)
        self._pending_dst_candidate_minutes: Optional[int] = None
        self._pending_dst_confirmations: int = 0

        # Telemetry & integrity metrics
        self._connection_start_utc: Optional[datetime] = None
        self._last_successful_quote_time_utc: Optional[datetime] = None
        self._last_heartbeat_utc: Optional[datetime] = None
        self._last_reconnect_utc: Optional[datetime] = None
        self._last_quote: Optional[PriceQuote] = None
        self._last_tick_signature: Optional[tuple[int, Decimal, Decimal]] = None
        self._last_provider_ts_ms: Optional[int] = None
        self._last_quote_age_ms: Optional[float] = None
        self._last_proc_ms: Optional[float] = None

        # Accepted-quote spread & latency aggregates (strictly <= max_allowed_spread_points)
        self._last_accepted_spread_points: Optional[float] = None
        self._accepted_spread_sum: float = 0.0
        self._accepted_spread_count: int = 0
        self._accepted_spread_min: float = float("inf")
        self._accepted_spread_max: float = 0.0

        self._latency_sum_ms: float = 0.0
        self._latency_count: int = 0
        self._latency_min_ms: float = float("inf")
        self._latency_max_ms: float = float("-inf")

        self._proc_sum_ms: float = 0.0
        self._proc_count: int = 0
        self._proc_min_ms: float = float("inf")
        self._proc_max_ms: float = 0.0

        # Rejected wide-spread spike telemetry (isolated from accepted metrics)
        self._wide_spread_quotes_count: int = 0
        self._rejected_spread_sum: float = 0.0
        self._max_rejected_spread_points: float = 0.0
        self._last_rejected_spread_points: Optional[float] = None

        # Counters & recovery stats
        self._total_ticks_received: int = 0
        self._valid_quotes_count: int = 0
        self._rejected_quotes_count: int = 0
        self._invalid_quotes_count: int = 0
        self._stale_quotes_count: int = 0
        self._clock_skew_quotes_count: int = 0
        self._out_of_order_quotes_count: int = 0
        self._duplicate_quotes_count: int = 0
        self._ipc_unchanged_polls_count: int = 0
        self._startup_cached_ticks_skipped: int = 0
        self._startup_cached_signature: Optional[tuple[int, Decimal, Decimal]] = None
        self._awaiting_first_fresh_tick: bool = False
        self._disconnect_count: int = 0
        self._reconnect_count: int = 0
        self._reconnect_attempts_count: int = 0
        self._reconnect_backoff_delays: list[float] = []
        self._consecutive_failures: int = 0
        self._dst_transitions_count: int = 0

    def __repr__(self) -> str:
        return (
            f"<{type(self).__name__}(symbol={self.symbol}, "
            f"status={self._feed_status.value}, offset_min={self._calibrated_utc_offset_minutes}, "
            f"tz={self.server_timezone_name})>"
        )

    @property
    def last_successful_quote_time_utc(self) -> Optional[datetime]:
        return self._last_successful_quote_time_utc

    @property
    def last_heartbeat_utc(self) -> Optional[datetime]:
        return self._last_heartbeat_utc

    @property
    def calibrated_utc_offset_minutes(self) -> Optional[int]:
        return self._calibrated_utc_offset_minutes

    @property
    def is_heartbeat_active(self) -> bool:
        """True only while IPC session, broker connection, and heartbeat task are live."""
        return bool(
            self._is_connected
            and self._terminal_connected
            and self._heartbeat_task is not None
            and not self._heartbeat_task.done()
            and not self._stop_event.is_set()
        )

    def get_feed_status(self) -> FeedStatus:
        return self._feed_status

    def set_dispatch_paused(self, paused: bool) -> None:
        """Temporarily holds live tick callbacks (e.g., while startup backfill populates buffers)."""
        self._dispatch_paused = bool(paused)

    def get_provenance_metadata(self) -> dict[str, Any]:
        """Returns read-only provenance metadata (permanently distinct from live_massive)."""
        return {
            "adapter_class": type(self).__name__,
            "provider_name": "mt5_readonly",
            "provenance_source": self.PROVENANCE_SOURCE,
            "is_live_provider": bool(self.IS_LIVE_PROVIDER and self._is_connected and self._terminal_connected),
            "connection_mode": "live_mt5_terminal",
            "symbol": self.symbol,
            "authenticated": bool(self._terminal_connected),
            "subscribed": bool(self._symbol_selected),
            "valid_live_quotes_received": self._valid_quotes_count,
        }

    def subscribe_quotes(self, callback: Callable[[PriceQuote], Coroutine[Any, Any, None]]) -> None:
        self._quote_callbacks.append(callback)

    async def dispatch_quote(self, quote: PriceQuote) -> None:
        if self._dispatch_paused:
            return
        for cb in self._quote_callbacks:
            try:
                await cb(quote)
            except Exception as exc:
                logger.error(f"Error in {type(self).__name__} quote callback: {exc}", exc_info=True)

    @staticmethod
    def _load_mt5_module() -> MT5ReadOnlyClient:
        """Lazily imports MetaTrader5 only on live connection attempt."""
        try:
            import MetaTrader5 as mt5  # type: ignore

            return mt5
        except ImportError as exc:
            raise MT5NotInstalledError(
                "MetaTrader5 Python package is not installed in the active environment. "
                "Install MetaTrader5 on Windows before enabling read-only MT5 ingestion."
            ) from exc

    def _initialize_terminal(self, is_reconnect: bool = False) -> None:
        """Initializes MT5 IPC, checks terminal_info().connected, and enables Market Watch symbol."""
        if self._client is None:
            self._client = self._injected_client if self._injected_client is not None else self._load_mt5_module()

        init_kwargs: dict[str, Any] = {}
        if self.terminal_path:
            init_kwargs["path"] = self.terminal_path

        if not bool(self._client.initialize(**init_kwargs)):
            err = self._client.last_error() if hasattr(self._client, "last_error") else "unknown"
            self._terminal_connected = False
            self._symbol_selected = False
            self._feed_status = FeedStatus.DISCONNECTED
            raise MT5ConnectionError(f"MT5 initialize() failed: {err}")

        info = self._client.terminal_info()
        if not info or not bool(_read_field(info, "connected", False)):
            self._terminal_connected = False
            self._symbol_selected = False
            self._feed_status = FeedStatus.DISCONNECTED
            raise MT5ConnectionError("MT5 terminal initialized but not connected to broker quote server.")

        if not bool(self._client.symbol_select(self.symbol, True)):
            self._terminal_connected = True
            self._symbol_selected = False
            self._feed_status = FeedStatus.DISCONNECTED
            raise MT5ConnectionError(f"MT5 failed to select symbol '{self.symbol}' in Market Watch.")

        self._is_connected = True
        self._terminal_connected = True
        self._symbol_selected = True
        self._pending_dst_candidate_minutes = None
        self._pending_dst_confirmations = 0
        self._startup_cached_signature = self._peek_tick_signature()
        self._awaiting_first_fresh_tick = self._startup_cached_signature is not None
        now = datetime.now(timezone.utc)
        if self._connection_start_utc is None:
            self._connection_start_utc = now
        self._last_heartbeat_utc = now
        if is_reconnect:
            self._last_reconnect_utc = now
        self._reconnect_count += 1
        self._consecutive_failures = 0

    def _mark_disconnected(self, reason: str, count_disconnect: bool = True) -> None:
        was_connected = self._terminal_connected
        self._terminal_connected = False
        self._symbol_selected = False
        self._feed_status = FeedStatus.DISCONNECTED
        if count_disconnect and was_connected:
            self._disconnect_count += 1
        logger.warning(f"{type(self).__name__} disconnected: {reason}")

    async def _reconnect_with_backoff(self) -> bool:
        """
        Actively recovers a dropped MT5 terminal or IPC channel using bounded
        exponential backoff, calling shutdown() -> initialize() -> symbol_select().
        """
        attempt = 0
        while not self._stop_event.is_set() and self._is_connected:
            delay = min(
                self.reconnect_max_delay_sec,
                self.reconnect_base_delay_sec * (self.reconnect_backoff_factor ** min(attempt, 10)),
            )
            self._reconnect_attempts_count += 1
            self._reconnect_backoff_delays.append(round(delay, 4))
            attempt += 1

            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=delay)
                return False
            except asyncio.TimeoutError:
                pass

            if self._stop_event.is_set() or not self._is_connected:
                return False

            if self._client is not None:
                try:
                    self._client.shutdown()
                except Exception:
                    pass

            if self._server_tz is None:
                self._calibrated_utc_offset_minutes = self._configured_utc_offset_minutes

            try:
                self._initialize_terminal(is_reconnect=True)
                logger.info(
                    f"{type(self).__name__} recovered IPC session on attempt {attempt} "
                    f"(delay={delay:.2f}s)."
                )
                return True
            except MT5AdapterError as exc:
                self._consecutive_failures += 1
                logger.warning(
                    f"MT5 reconnect attempt {attempt} failed ({type(exc).__name__}: {exc}); "
                    "retrying with exponential backoff."
                )
        return False

    @staticmethod
    def _extract_tick_fields(tick: Any) -> Optional[tuple[int, Decimal, Decimal]]:
        if tick is None:
            return None
        raw_time_msc = _read_field(tick, "time_msc")
        if raw_time_msc in (None, 0):
            raw_time_sec = _read_field(tick, "time")
            if raw_time_sec is None:
                return None
            try:
                raw_ts_ms = int(float(raw_time_sec) * 1000.0)
            except (ValueError, TypeError):
                return None
        else:
            try:
                raw_ts_ms = int(raw_time_msc)
            except (ValueError, TypeError):
                return None
        if raw_ts_ms <= 0:
            return None

        raw_bid = _read_field(tick, "bid")
        raw_ask = _read_field(tick, "ask")
        if raw_bid is None or raw_ask is None:
            return None
        try:
            bid_dec = Decimal(str(raw_bid))
            ask_dec = Decimal(str(raw_ask))
            if not math.isfinite(float(bid_dec)) or not math.isfinite(float(ask_dec)):
                return None
        except (InvalidOperation, ValueError, TypeError):
            return None
        return (raw_ts_ms, bid_dec, ask_dec)

    def _peek_tick_signature(self) -> Optional[tuple[int, Decimal, Decimal]]:
        if self._client is None:
            return None
        try:
            return self._extract_tick_fields(self._client.symbol_info_tick(self.symbol))
        except Exception:
            return None

    def _resolve_server_ms_with_zoneinfo(
        self, raw_server_ms: int, reference_utc_ms: float
    ) -> tuple[float, int]:
        """Converts broker local wall-clock epoch ms to UTC ms using IANA ZoneInfo (DST-aware)."""
        assert self._server_tz is not None
        wall_naive = datetime.fromtimestamp(raw_server_ms / 1000.0, tz=timezone.utc).replace(tzinfo=None)
        cand_0 = wall_naive.replace(tzinfo=self._server_tz, fold=0).astimezone(timezone.utc)
        cand_1 = wall_naive.replace(tzinfo=self._server_tz, fold=1).astimezone(timezone.utc)
        ms_0 = cand_0.timestamp() * 1000.0
        ms_1 = cand_1.timestamp() * 1000.0
        if abs(reference_utc_ms - ms_1) < abs(reference_utc_ms - ms_0):
            chosen_ms = ms_1
        else:
            chosen_ms = ms_0
        offset_min = int(round((raw_server_ms - chosen_ms) / 60_000.0))
        return chosen_ms, offset_min

    def _server_offset_for_utc(self, utc_dt: datetime) -> int:
        """Returns broker server UTC offset in minutes at a specific UTC instant."""
        if self._server_tz is not None:
            off = _as_utc(utc_dt).astimezone(self._server_tz).utcoffset()
            return int(round(off.total_seconds() / 60.0)) if off is not None else 0
        if self._calibrated_utc_offset_minutes is not None:
            return self._calibrated_utc_offset_minutes
        return 0

    def _preview_offset_ms(self, raw_server_ms: int, current_utc_ms: float) -> Optional[int]:
        if self._server_tz is not None:
            _, off_min = self._resolve_server_ms_with_zoneinfo(raw_server_ms, current_utc_ms)
            return off_min * 60_000
        if self._calibrated_utc_offset_minutes is not None:
            return self._calibrated_utc_offset_minutes * 60_000
        if not self.auto_detect_utc_offset:
            return 0
        diff_ms = raw_server_ms - current_utc_ms
        candidate_minutes = int(round(diff_ms / 900_000.0) * 15)
        if not (-720 <= candidate_minutes <= 840):
            return None
        residual_ms = abs(current_utc_ms - (raw_server_ms - candidate_minutes * 60_000))
        if residual_ms > self.auto_calibration_max_residual_ms:
            return None
        return candidate_minutes * 60_000

    def _calibrate_or_resolve_utc_ms(self, raw_server_ms: int, current_utc_ms: float) -> Optional[float]:
        """
        Resolves provider UTC epoch ms cleanly:
        - With ZoneInfo: resolves exact EET/EEST offset per timestamp (handles spring & fall DST).
        - With auto-detect: calibrates once, locks session offset, rejects random skew, and only
          permits an exact +/-60 min DST shift after confirmed consecutive aligned ticks.
        """
        if self._server_tz is not None:
            utc_ms, new_off = self._resolve_server_ms_with_zoneinfo(raw_server_ms, current_utc_ms)
            if self._calibrated_utc_offset_minutes is not None and self._calibrated_utc_offset_minutes != new_off:
                self._dst_transitions_count += 1
                logger.info(
                    f"{type(self).__name__} DST offset transition ({self.server_timezone_name}): "
                    f"{self._calibrated_utc_offset_minutes:+d}m -> {new_off:+d}m"
                )
            self._calibrated_utc_offset_minutes = new_off
            return utc_ms

        if self._calibrated_utc_offset_minutes is None:
            offset_ms = self._preview_offset_ms(raw_server_ms, current_utc_ms)
            if offset_ms is None:
                return None
            self._calibrated_utc_offset_minutes = int(offset_ms // 60_000)
            return raw_server_ms - offset_ms

        locked_min = self._calibrated_utc_offset_minutes
        provider_utc_ms = raw_server_ms - locked_min * 60_000
        lag_ms = current_utc_ms - provider_utc_ms

        if self.allow_dst_hour_step and abs(lag_ms) > self.max_feed_latency_ms:
            matched_step: Optional[int] = None
            for delta_min in (60, -60):
                cand_min = locked_min + delta_min
                if not (-720 <= cand_min <= 840):
                    continue
                cand_residual = abs(current_utc_ms - (raw_server_ms - cand_min * 60_000))
                if cand_residual <= self.auto_calibration_max_residual_ms:
                    matched_step = cand_min
                    break

            if matched_step is not None:
                if self._pending_dst_candidate_minutes == matched_step:
                    self._pending_dst_confirmations += 1
                else:
                    self._pending_dst_candidate_minutes = matched_step
                    self._pending_dst_confirmations = 1

                if self._pending_dst_confirmations >= self.dst_step_confirm_ticks:
                    self._calibrated_utc_offset_minutes = matched_step
                    self._pending_dst_candidate_minutes = None
                    self._pending_dst_confirmations = 0
                    self._dst_transitions_count += 1
                    logger.info(
                        f"{type(self).__name__} confirmed +/-60m DST step: {locked_min:+d}m -> {matched_step:+d}m."
                    )
                    return raw_server_ms - matched_step * 60_000
                return provider_utc_ms
            self._pending_dst_candidate_minutes = None
            self._pending_dst_confirmations = 0
        else:
            self._pending_dst_candidate_minutes = None
            self._pending_dst_confirmations = 0

        return provider_utc_ms

    def _reject_invalid(self) -> None:
        self._total_ticks_received += 1
        self._invalid_quotes_count += 1
        self._rejected_quotes_count += 1
        self._feed_status = FeedStatus.DEGRADED

    def process_tick(
        self,
        tick: Any,
        now_utc: Optional[datetime] = None,
        allow_duplicate: bool = False,
    ) -> Optional[PriceQuote]:
        """
        Validates an MT5 tick and enforces strict fail-closed spread, latency, and monotonicity checks.
        Spread averages/maxima include ONLY accepted quotes (<= max_allowed_spread_points).
        """
        if tick is None:
            return None

        proc_start_mono = time.perf_counter()
        fields = self._extract_tick_fields(tick)
        if fields is None:
            self._reject_invalid()
            return None

        raw_ts_ms, bid_dec, ask_dec = fields
        bid, ask = float(bid_dec), float(ask_dec)

        tick_sig = (raw_ts_ms, bid_dec, ask_dec)
        if not allow_duplicate and self._last_tick_signature == tick_sig:
            self._ipc_unchanged_polls_count += 1
            return None

        current_time = _as_utc(now_utc) if now_utc is not None else datetime.now(timezone.utc)
        current_utc_ms = current_time.timestamp() * 1000.0

        if self._awaiting_first_fresh_tick:
            if tick_sig == self._startup_cached_signature:
                preview_off = self._preview_offset_ms(raw_ts_ms, current_utc_ms)
                stale_cached = preview_off is None or (
                    abs(current_utc_ms - (raw_ts_ms - preview_off)) > self.max_feed_latency_ms
                )
                if stale_cached:
                    self._startup_cached_ticks_skipped += 1
                    self._last_tick_signature = tick_sig
                    self._awaiting_first_fresh_tick = False
                    return None
            self._awaiting_first_fresh_tick = False

        self._total_ticks_received += 1
        self._last_tick_signature = tick_sig

        if bid_dec <= Decimal("0") or ask_dec <= Decimal("0") or ask_dec <= bid_dec:
            self._invalid_quotes_count += 1
            self._rejected_quotes_count += 1
            self._feed_status = FeedStatus.DEGRADED
            return None

        provider_utc_ms = self._calibrate_or_resolve_utc_ms(raw_ts_ms, current_utc_ms)
        if provider_utc_ms is None:
            self._clock_skew_quotes_count += 1
            self._rejected_quotes_count += 1
            self._feed_status = FeedStatus.DEGRADED
            return None

        try:
            provider_ts = datetime.fromtimestamp(provider_utc_ms / 1000.0, tz=timezone.utc)
        except (ValueError, OSError, OverflowError):
            self._invalid_quotes_count += 1
            self._rejected_quotes_count += 1
            self._feed_status = FeedStatus.DEGRADED
            return None

        if self._last_provider_ts_ms is not None and provider_utc_ms < self._last_provider_ts_ms:
            self._out_of_order_quotes_count += 1
            self._rejected_quotes_count += 1
            self._feed_status = FeedStatus.DEGRADED
            return None

        lag_ms = round(current_utc_ms - provider_utc_ms, 3)
        self._last_quote_age_ms = lag_ms

        if lag_ms < -self.max_feed_latency_ms:
            self._clock_skew_quotes_count += 1
            self._rejected_quotes_count += 1
            self._feed_status = FeedStatus.DEGRADED
            return None

        if lag_ms > self.max_feed_latency_ms:
            self._stale_quotes_count += 1
            self._rejected_quotes_count += 1
            self._feed_status = FeedStatus.STALE
            return None

        spread_dec = compute_spread_points_decimal(bid_dec, ask_dec)
        spread_pts = float(spread_dec)
        if spread_dec > Decimal(str(self.max_allowed_spread_points)):
            self._wide_spread_quotes_count += 1
            self._rejected_quotes_count += 1
            self._rejected_spread_sum += spread_pts
            self._last_rejected_spread_points = spread_pts
            if spread_pts > self._max_rejected_spread_points:
                self._max_rejected_spread_points = spread_pts
            self._feed_status = FeedStatus.DEGRADED
            self._last_provider_ts_ms = int(provider_utc_ms)
            self._last_heartbeat_utc = datetime.now(timezone.utc)
            return None

        self._last_provider_ts_ms = int(provider_utc_ms)
        self._valid_quotes_count += 1
        self._feed_status = FeedStatus.ONLINE
        self._last_successful_quote_time_utc = current_time
        self._last_heartbeat_utc = datetime.now(timezone.utc)

        self._last_accepted_spread_points = spread_pts
        self._accepted_spread_sum += spread_pts
        self._accepted_spread_count += 1
        if spread_pts < self._accepted_spread_min:
            self._accepted_spread_min = spread_pts
        if spread_pts > self._accepted_spread_max:
            self._accepted_spread_max = spread_pts

        self._latency_sum_ms += lag_ms
        self._latency_count += 1
        if lag_ms < self._latency_min_ms:
            self._latency_min_ms = lag_ms
        if lag_ms > self._latency_max_ms:
            self._latency_max_ms = lag_ms

        proc_ms = round((time.perf_counter() - proc_start_mono) * 1000.0, 4)
        self._last_proc_ms = proc_ms
        self._proc_sum_ms += proc_ms
        self._proc_count += 1
        if proc_ms < self._proc_min_ms:
            self._proc_min_ms = proc_ms
        if proc_ms > self._proc_max_ms:
            self._proc_max_ms = proc_ms

        quote = PriceQuote(
            symbol=self.symbol,
            bid=bid,
            ask=ask,
            timestamp_utc=current_time,
            provider_timestamp_utc=provider_ts,
            source=self.PROVENANCE_SOURCE,
            feed_status=FeedStatus.ONLINE,
            is_stale=False,
        )
        self._last_quote = quote
        return quote

    async def poll_once(self, now_utc: Optional[datetime] = None) -> Optional[PriceQuote]:
        if not self._is_connected or self._client is None:
            return None
        raw_tick = self._client.symbol_info_tick(self.symbol)
        if raw_tick is None:
            return None
        quote = self.process_tick(raw_tick, now_utc=now_utc)
        if quote is not None:
            await self.dispatch_quote(quote)
        return quote

    def _perform_heartbeat_check(self) -> bool:
        if self._stop_event.is_set() or not self._is_connected or self._client is None:
            return False
        info = self._client.terminal_info()
        if not info or not bool(_read_field(info, "connected", False)):
            self._mark_disconnected("terminal_info().connected is False")
            return False
        self._terminal_connected = True
        self._last_heartbeat_utc = datetime.now(timezone.utc)
        return True

    async def _heartbeat_loop(self) -> None:
        try:
            while not self._stop_event.is_set() and self._is_connected:
                await asyncio.sleep(self.heartbeat_interval_sec)
                if self._stop_event.is_set() or not self._is_connected:
                    break
                try:
                    self._perform_heartbeat_check()
                except Exception as exc:
                    self._mark_disconnected(f"heartbeat error: {type(exc).__name__}")
        except asyncio.CancelledError:
            raise

    async def _run_poll_loop(self) -> None:
        try:
            while not self._stop_event.is_set() and self._is_connected:
                try:
                    if not self._terminal_connected:
                        await self._reconnect_with_backoff()
                        continue

                    await self.poll_once()
                    self._consecutive_failures = 0
                except Exception as exc:
                    self._consecutive_failures += 1
                    logger.warning(
                        f"MT5 tick poll error #{self._consecutive_failures} ({type(exc).__name__}): {exc}"
                    )
                    if self._consecutive_failures >= self.max_consecutive_poll_failures:
                        self._mark_disconnected(
                            f"consecutive poll failures reached {self._consecutive_failures}"
                        )
                        await self._reconnect_with_backoff()
                        continue

                await asyncio.sleep(self.poll_interval_sec)
        except asyncio.CancelledError:
            raise

    async def connect(self) -> None:
        """Connects to MT5 IPC read-only, selects symbol, and starts heartbeat & poll tasks."""
        if self._poll_task and not self._poll_task.done():
            return
        self._stop_event.clear()
        self._initialize_terminal(is_reconnect=False)
        self._heartbeat_task = asyncio.create_task(self._heartbeat_loop())
        self._poll_task = asyncio.create_task(self._run_poll_loop())

    async def disconnect(self) -> None:
        """Cancels poll/heartbeat tasks cleanly and closes MT5 IPC session."""
        self._stop_event.set()
        self._is_connected = False
        self._terminal_connected = False

        for task in (self._poll_task, self._heartbeat_task):
            if task is not None and not task.done():
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
        self._poll_task = None
        self._heartbeat_task = None

        if self._client is not None:
            try:
                self._client.shutdown()
            except Exception:
                pass

        self._symbol_selected = False
        self._startup_cached_signature = None
        self._awaiting_first_fresh_tick = False
        self._calibrated_utc_offset_minutes = self._configured_utc_offset_minutes
        self._feed_status = FeedStatus.DISCONNECTED

    async def fetch_historical_m1(
        self,
        symbol: str = "XAUUSD",
        start_utc: Optional[datetime] = None,
        end_utc: Optional[datetime] = None,
    ) -> list[Candle]:
        """
        Read-only M1 bar fetch via copy_rates_range with per-bar DST-aware UTC conversion.
        """
        if not self._is_connected or self._client is None or not hasattr(self._client, "copy_rates_range"):
            return []

        now_utc = datetime.now(timezone.utc)
        if self._server_tz is None and self._calibrated_utc_offset_minutes is None:
            sig = self._peek_tick_signature()
            if sig is not None:
                self._calibrate_or_resolve_utc_ms(sig[0], now_utc.timestamp() * 1000.0)

        end_ref = _as_utc(end_utc) if end_utc is not None else now_utc
        start_ref = _as_utc(start_utc) if start_utc is not None else (end_ref - timedelta(hours=24))

        start_off = self._server_offset_for_utc(start_ref)
        end_off = self._server_offset_for_utc(end_ref)
        server_start = (start_ref + timedelta(minutes=start_off)).astimezone(timezone.utc)
        server_end = (end_ref + timedelta(minutes=end_off)).astimezone(timezone.utc)
        tf_m1 = getattr(self._client, "TIMEFRAME_M1", 1)

        rates = self._client.copy_rates_range(symbol.upper(), tf_m1, server_start, server_end)
        if rates is None:
            return []

        candles: list[Candle] = []
        prev_ts_ms: Optional[float] = None
        for bar in rates:
            bar_time = _read_field(bar, "time")
            if bar_time is None:
                continue
            bar_ms = int(float(bar_time) * 1000.0)
            if self._server_tz is not None:
                ref_ms = (prev_ts_ms + 60_000.0) if prev_ts_ms is not None else end_ref.timestamp() * 1000.0
                utc_ms, _ = self._resolve_server_ms_with_zoneinfo(bar_ms, ref_ms)
                prev_ts_ms = utc_ms
                ts_utc = datetime.fromtimestamp(utc_ms / 1000.0, tz=timezone.utc)
            else:
                off_min = self._calibrated_utc_offset_minutes or 0
                ts_utc = datetime.fromtimestamp(float(bar_time) - off_min * 60.0, tz=timezone.utc)

            if ts_utc < start_ref or ts_utc > end_ref or (ts_utc + timedelta(minutes=1)) > now_utc:
                continue
            candles.append(
                Candle(
                    symbol=symbol.upper(),
                    timeframe=CandleTimeframe.M1,
                    timestamp_utc=ts_utc,
                    open=float(_read_field(bar, "open", 0.0)),
                    high=float(_read_field(bar, "high", 0.0)),
                    low=float(_read_field(bar, "low", 0.0)),
                    close=float(_read_field(bar, "close", 0.0)),
                    volume=float(_read_field(bar, "tick_volume", 0.0) or _read_field(bar, "real_volume", 0.0)),
                    is_closed=True,
                    tick_count=int(_read_field(bar, "tick_volume", 0) or 0),
                )
            )
        return sorted(candles, key=lambda c: c.timestamp_utc)

    async def fetch_historical_d1(
        self,
        symbol: str = "XAUUSD",
        days: int = 360,
    ) -> list[Candle]:
        """
        Read-only closed D1 bar fetch via copy_rates_range for HTF EMA200 warmup.
        Returns strictly closed UTC days prior to the current UTC date.
        """
        if not self._is_connected or self._client is None or not hasattr(self._client, "copy_rates_range"):
            return []

        now_utc = datetime.now(timezone.utc)
        today_start_utc = now_utc.replace(hour=0, minute=0, second=0, microsecond=0)
        start_ref = today_start_utc - timedelta(days=max(30, int(days)))
        start_off = self._server_offset_for_utc(start_ref)
        end_off = self._server_offset_for_utc(now_utc)
        server_start = (start_ref + timedelta(minutes=start_off)).astimezone(timezone.utc)
        server_end = (now_utc + timedelta(minutes=end_off)).astimezone(timezone.utc)
        tf_d1 = getattr(self._client, "TIMEFRAME_D1", 16408)

        rates = self._client.copy_rates_range(symbol.upper(), tf_d1, server_start, server_end)
        if rates is None:
            return []

        candles: list[Candle] = []
        for bar in rates:
            bar_time = _read_field(bar, "time")
            if bar_time is None:
                continue
            off_min = self._calibrated_utc_offset_minutes or 0
            ts_utc = datetime.fromtimestamp(float(bar_time) - off_min * 60.0, tz=timezone.utc)
            if ts_utc >= today_start_utc:
                continue
            candles.append(
                Candle(
                    symbol=symbol.upper(),
                    timeframe=CandleTimeframe.D1,
                    timestamp_utc=ts_utc,
                    open=float(_read_field(bar, "open", 0.0)),
                    high=float(_read_field(bar, "high", 0.0)),
                    low=float(_read_field(bar, "low", 0.0)),
                    close=float(_read_field(bar, "close", 0.0)),
                    volume=float(_read_field(bar, "tick_volume", 0.0) or _read_field(bar, "real_volume", 0.0)),
                    is_closed=True,
                    tick_count=int(_read_field(bar, "tick_volume", 0) or 0),
                )
            )
        return sorted(candles, key=lambda c: c.timestamp_utc)

    def get_telemetry_summary(self) -> dict[str, Any]:
        """
        Returns telemetry matching PaperSimulationDaemon._record_telemetry_snapshot() schema.
        Spread summaries reflect ACCEPTED quotes only; rejected spikes are reported separately.
        """
        now_utc = datetime.now(timezone.utc)
        uptime_sec = (now_utc - self._connection_start_utc).total_seconds() if self._connection_start_utc else 0.0
        effective_freq = round(self._valid_quotes_count / max(1.0, uptime_sec), 2)

        avg_sp = round(self._accepted_spread_sum / self._accepted_spread_count, 4) if self._accepted_spread_count else 0.0
        min_sp = round(self._accepted_spread_min, 4) if self._accepted_spread_min != float("inf") else 0.0
        max_sp = round(self._accepted_spread_max, 4)

        avg_lat = round(self._latency_sum_ms / self._latency_count, 2) if self._latency_count else 0.0
        min_lat = round(self._latency_min_ms, 2) if self._latency_min_ms != float("inf") else 0.0
        max_lat = round(self._latency_max_ms, 2) if self._latency_count else 0.0

        avg_proc = round(self._proc_sum_ms / self._proc_count, 4) if self._proc_count else 0.0
        min_proc = round(self._proc_min_ms, 4) if self._proc_min_ms != float("inf") else 0.0
        max_proc = round(self._proc_max_ms, 4)

        avg_rej_sp = (
            round(self._rejected_spread_sum / self._wide_spread_quotes_count, 4)
            if self._wide_spread_quotes_count
            else 0.0
        )

        return {
            "uptime_seconds": round(uptime_sec, 1),
            "feed_status": self._feed_status.value,
            "authentication_status": "CONNECTED" if self._terminal_connected else "DISCONNECTED",
            "subscription_status": "SELECTED" if self._symbol_selected else "NOT_SELECTED",
            "server_timezone_name": self.server_timezone_name,
            "server_utc_offset_minutes": self._calibrated_utc_offset_minutes,
            "dst_transitions_count": self._dst_transitions_count,
            "last_valid_quote_timestamp_utc": (
                self._last_successful_quote_time_utc.isoformat()
                if self._last_successful_quote_time_utc
                else None
            ),
            "last_valid_bid": self._last_quote.bid if self._last_quote else None,
            "last_valid_ask": self._last_quote.ask if self._last_quote else None,
            "last_quote_age_ms": self._last_quote_age_ms,
            "last_spread_points": self._last_accepted_spread_points,
            "total_ticks_received": self._total_ticks_received,
            "valid_quotes_count": self._valid_quotes_count,
            "rejected_quotes_count": self._rejected_quotes_count,
            "invalid_quotes_count": self._invalid_quotes_count,
            "stale_quotes_count": self._stale_quotes_count,
            "clock_skew_quotes_count": self._clock_skew_quotes_count,
            "wide_spread_quotes_count": self._wide_spread_quotes_count,
            "out_of_order_quotes_count": self._out_of_order_quotes_count,
            "duplicate_quotes_count": self._duplicate_quotes_count,
            "ipc_unchanged_polls_count": self._ipc_unchanged_polls_count,
            "startup_cached_ticks_skipped": self._startup_cached_ticks_skipped,
            "disconnect_count": self._disconnect_count,
            "reconnect_count": self._reconnect_count,
            "reconnect_attempts_count": self._reconnect_attempts_count,
            "reconnect_backoff_delays_sec": list(self._reconnect_backoff_delays[-10:]),
            "last_reconnect_timestamp_utc": (
                self._last_reconnect_utc.isoformat() if self._last_reconnect_utc else None
            ),
            "consecutive_feed_failures": self._consecutive_failures,
            "last_heartbeat_timestamp_utc": (
                self._last_heartbeat_utc.isoformat() if self._last_heartbeat_utc else None
            ),
            "heartbeat_active": self.is_heartbeat_active,
            "effective_frequency_hz": effective_freq,
            "last_proc_ms": self._last_proc_ms,
            "spread_points": {
                "last": self._last_accepted_spread_points,
                "min": min_sp,
                "max": max_sp,
                "avg": avg_sp,
                "accepted_samples": self._accepted_spread_count,
            },
            "rejected_spread_spikes": {
                "count": self._wide_spread_quotes_count,
                "max_points": round(self._max_rejected_spread_points, 4),
                "avg_points": avg_rej_sp,
                "last_points": self._last_rejected_spread_points,
            },
            "latency_ms": {
                "min": min_lat,
                "max": max_lat,
                "avg": avg_lat,
                "samples": self._latency_count,
            },
            "processing_latency_ms": {
                "last": self._last_proc_ms,
                "min": min_proc,
                "max": max_proc,
                "avg": avg_proc,
            },
        }


MT5ReadOnlyQuoteAdapterV2 = MT5ReadOnlyQuoteAdapter
