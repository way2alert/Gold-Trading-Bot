"""
Sub-Phase 7.5: Paper Simulation Autonomous Runtime Daemon.
Project: XAUUSD AI TRADER v2.1
Mode: STRICT PAPER / SIMULATION ONLY

Provides the unified background orchestration connecting:
Market Data -> FeedSentinel -> CandleAggregator -> EventBus -> Candidate C -> RiskManager -> ExecutionBridge -> PaperBroker -> SQLite.

SAFETY GUARANTEES:
1. STRICT PAPER SIMULATION ONLY - No live broker connections, orders, or credentials.
2. Complete Fail-Closed Protection - Stale, disconnected, or degraded feeds immediately halt trading.
3. Frozen Candidate C Rules - H1 signal trigger, M15 confirmation, H1 ATR sizing, Convention B SL.
4. Concurrency & Idempotency - Atomic locks protect fills, restarts recover open positions.
"""
import sys
import os
import json
import math
import signal
import asyncio
import argparse
import tempfile
from collections import deque
from typing import Optional, Any, Union
from datetime import datetime, timedelta, timezone
from pathlib import Path

from backend.config.settings import (
    settings,
    SUPPORTED_MARKET_DATA_PROVIDERS,
    ProviderResolution,
    get_mt5_server_timezone,
    get_mt5_symbol,
    get_mt5_terminal_path,
    get_provider_credential,
    resolve_market_data_provider,
)
from backend.config.instrument_specs import InstrumentSpec, XAUUSD_SPEC_UNVERIFIED
from backend.config.simulation_assumptions import SimulationAssumptionsConfig, DEFAULT_SIMULATION_ASSUMPTIONS
from backend.core.types import FeedStatus, PriceQuote, Candle, CandleTimeframe
from backend.core.logger import logger
from backend.core.events import event_bus
from backend.storage.database import DatabaseManager
from backend.storage.repository import StorageRepository
from backend.risk.circuit_breaker import PersistentCircuitBreakerManager
from backend.risk.manager import RiskManager
from backend.broker.paper_broker import PaperBroker
from backend.broker.execution_bridge import ExecutionBridge, recover_system_state
from backend.daemon.lock import DaemonProcessLock, DuplicateDaemonRunningError
from backend.market_data.base import IMarketDataProvider
from backend.market_data.buffer import CandleRingBuffer
from backend.market_data.feed_monitor import FeedMonitor, FeedStatusChangedEvent
from backend.market_data.aggregator import CandleAggregator, CandleClosedEvent
from backend.market_data.quote_aggregator import QuoteToCandleAggregator
from backend.backtesting.historical_aggregator import HistoricalCandleAggregator
from backend.market_data.twelvedata_adapter import TwelveDataAdapter
from backend.market_data.replay_adapter import ReplayMarketDataAdapter
from backend.market_data.massive_adapter import MassiveForexAdapter
from backend.market_data.sifting_adapter import SiftingForexAdapter
from backend.market_data.mt5_adapter import MT5ReadOnlyQuoteAdapter
from backend.strategy.candidate_c_coordinator import CandidateCSignalCoordinator, CANDIDATE_C_FROZEN_CONFIG
from backend.strategy.e4_d1_ema200_coordinator import (
    E4D1EMA200SignalCoordinator,
    load_d1_bars_from_local_csvs,
    resolve_e4_family_spec,
)
from backend.strategy.engine import SignalGeneratedEvent
from backend.strategy.schemas import SignalDirection
from backend.macro.forexfactory_adapter import build_economic_calendar_provider
from backend.macro.news_filter import EconomicNewsFilter
from backend.macro.schemas import CalendarStatus
from backend.indicators.calculator import IndicatorCalculator
from backend.telemetry.broadcaster import telemetry_broadcaster
from backend.observation.tracker import ObservationLifecycleTracker
from backend.observation.runtime import ObservationRuntimeManager, resolve_provider_provenance
from backend.market_data.warmup_cache import (
    WarmupCacheManager,
    WarmupRestoreResult,
    resolve_warmup_cache_path,
)
from backend.telemetry.events import (
    PriceTickEvent,
    CandleClosedEvent as TelemetryCandleClosedEvent,
    IndicatorUpdateEvent,
    SignalEvaluatedEvent,
    PositionUpdateEvent,
    TradeClosedEvent,
    SystemAlertEvent,
)


DEFAULT_PAPER_DB_PATH = "data/paper_trading.db"
DEFAULT_TELEMETRY_SNAPSHOT_PATH = "data/sifting_24h_telemetry.json"


def resolve_telemetry_path(
    telemetry_path: Optional[Union[str, Path]],
    db_path: str,
) -> Path:
    """
    Resolves the telemetry snapshot output path.

    Preserves `data/sifting_24h_telemetry.json` in normal production runs while
    guaranteeing pytest runs never overwrite production telemetry artifacts.
    """
    if telemetry_path is not None and str(telemetry_path).strip():
        return Path(telemetry_path)

    env_path = os.getenv("PAPER_TELEMETRY_PATH", "").strip()
    if env_path:
        return Path(env_path)

    if os.getenv("PYTEST_CURRENT_TEST"):
        if db_path and db_path != ":memory:":
            return Path(db_path).with_name("test_sifting_24h_telemetry.json")
        return Path(tempfile.gettempdir()) / "pytest_sifting_24h_telemetry.json"

    return Path(DEFAULT_TELEMETRY_SNAPSHOT_PATH)


class PaperSimulationDaemon:
    """
    Autonomous runtime orchestrator for 60-day paper simulation observation.
    
    Wires market data ingestion, candle aggregation, Candidate C strategy evaluation,
    Phase 4 risk controls, and simulated execution into a unified event-driven pipeline.
    """
    def __init__(
        self,
        db_path: str = DEFAULT_PAPER_DB_PATH,
        provider: Optional[IMarketDataProvider] = None,
        spec: InstrumentSpec = XAUUSD_SPEC_UNVERIFIED,
        assumptions: SimulationAssumptionsConfig = DEFAULT_SIMULATION_ASSUMPTIONS,
        symbol: str = "XAUUSD",
        require_warmup: bool = True,
        min_warmup_bars: Optional[int] = None,
        db: Optional[DatabaseManager] = None,
        repo: Optional[StorageRepository] = None,
        circuit_breakers: Optional[PersistentCircuitBreakerManager] = None,
        risk_manager: Optional[RiskManager] = None,
        paper_broker: Optional[PaperBroker] = None,
        buffer: Optional[CandleRingBuffer] = None,
        feed_monitor: Optional[FeedMonitor] = None,
        candle_aggregator: Optional[CandleAggregator] = None,
        strategy_coordinator: Optional[Any] = None,
        strategy_name: str = "candidate_c",
        news_filter: Optional[EconomicNewsFilter] = None,
        telemetry_path: Optional[Union[str, Path]] = None,
        observation_tracker: Optional[ObservationLifecycleTracker] = None,
        watchdog_interval_sec: float = 5.0,
        news_refresh_interval_sec: float = 900.0,
        warmup_cache_path: Optional[Union[str, Path]] = None,
        max_warmup_cache_age_sec: float = 72.0 * 3600.0,
        auto_backfill_warmup: bool = True,
        backfill_lookback_days: int = 14,
        allow_mt5_official_observation: Optional[bool] = None,
        initial_equity: Optional[float] = None,
    ):
        self.db_path = db_path
        self.telemetry_path = resolve_telemetry_path(telemetry_path, db_path)
        self.symbol = symbol
        self.spec = spec
        self.assumptions = assumptions
        self.require_warmup = require_warmup
        self.min_warmup_bars = min_warmup_bars or CANDIDATE_C_FROZEN_CONFIG.min_h1_warmup_bars

        # Storage & Persistence (reusable when hosted inside unified API launcher)
        self.lock = DaemonProcessLock(self.db_path)
        self.db = db or DatabaseManager(self.db_path)
        self.repo = repo or StorageRepository(self.db)
        self.circuit_breakers = circuit_breakers or PersistentCircuitBreakerManager(self.repo)

        # Macroeconomic News Filter (shared across Candidate C & ExecutionBridge; fail-closed)
        if news_filter is not None:
            self.news_filter = news_filter
        elif strategy_coordinator is not None and getattr(strategy_coordinator, "news_filter", None) is not None:
            self.news_filter = strategy_coordinator.news_filter
        else:
            self.news_filter = EconomicNewsFilter(
                provider=build_economic_calendar_provider()
            )
        self.news_refresh_interval_sec = max(1.0, float(news_refresh_interval_sec))
        self._last_news_refresh_utc: Optional[datetime] = None

        # Risk & Execution
        resolved_initial_equity = float(
            initial_equity
            if initial_equity is not None
            else (risk_manager.initial_equity if risk_manager is not None else settings.INITIAL_PAPER_EQUITY)
        )
        self._initial_equity = resolved_initial_equity
        self.risk_manager = risk_manager or RiskManager(
            self.repo,
            self.circuit_breakers,
            self.spec,
            initial_equity=resolved_initial_equity,
        )
        self.paper_broker = paper_broker or PaperBroker(
            self.repo,
            self.risk_manager,
            self.spec,
            self.assumptions,
            initial_equity=resolved_initial_equity,
        )
        self.execution_bridge = ExecutionBridge(
            self.risk_manager,
            self.paper_broker,
            news_filter=self.news_filter,
        )

        # Market Data & Telemetry
        self.buffer = buffer or CandleRingBuffer(capacity=1000)
        self.feed_monitor = feed_monitor or FeedMonitor()
        self.candle_aggregator = candle_aggregator or CandleAggregator(symbol=self.symbol)
        self.quote_aggregator = QuoteToCandleAggregator(self.candle_aggregator, symbol=self.symbol)
        
        # Provider
        self.provider = provider or TwelveDataAdapter()

        # Observation Runtime Lifecycle
        if allow_mt5_official_observation is None:
            if "ALLOW_MT5_OFFICIAL_OBSERVATION" in os.environ:
                allow_mt5_official_observation = os.environ["ALLOW_MT5_OFFICIAL_OBSERVATION"].strip().lower() in (
                    "1", "true", "yes"
                )
            else:
                from backend.config.settings import settings as _app_settings
                allow_mt5_official_observation = bool(
                    getattr(_app_settings, "ALLOW_MT5_OFFICIAL_OBSERVATION", False)
                )
        if observation_tracker is not None:
            self.observation_tracker = observation_tracker
        else:
            from backend.observation.models import ObservationConfig
            obs_cfg = ObservationConfig(allow_mt5_readonly_feed=bool(allow_mt5_official_observation))
            self.observation_tracker = ObservationLifecycleTracker(db_path=self.db_path, config=obs_cfg)
        self.observation_runtime = ObservationRuntimeManager(
            tracker=self.observation_tracker,
            provider=self.provider,
        )

        # Isolated H1/M15 Warmup Sidecar Cache (Phase 3E)
        self.warmup_cache = WarmupCacheManager(
            cache_path=resolve_warmup_cache_path(warmup_cache_path, self.db_path),
            expected_provenance=resolve_provider_provenance(self.provider),
            symbol=self.symbol,
            max_cache_age_sec=max_warmup_cache_age_sec,
        )
        self.last_warmup_restore: Optional[WarmupRestoreResult] = None
        self.strategy_name = (strategy_name or "candidate_c").lower()
        e4_spec = resolve_e4_family_spec(self.strategy_name)
        effective_lookback = int(backfill_lookback_days)
        if e4_spec is not None and effective_lookback == 14:
            effective_lookback = 21
        self.auto_backfill_warmup: bool = bool(auto_backfill_warmup)
        self.backfill_lookback_days: int = max(1, effective_lookback)
        self.last_backfill_result: Optional[dict[str, Any]] = None

        # Strategy Engine (Candidate C, E4_PLUS_D1_EMA200, or C2_E4_TRAIL_25X)
        if strategy_coordinator is not None:
            self.strategy_coordinator = strategy_coordinator
        elif e4_spec is not None:
            self.strategy_coordinator = E4D1EMA200SignalCoordinator(
                buffer=self.buffer,
                feed_monitor=self.feed_monitor,
                symbol=self.symbol,
                require_warmup=require_warmup,
                min_warmup_bars=self.min_warmup_bars,
                news_filter=self.news_filter,
                spec=e4_spec,
            )
        else:
            self.strategy_coordinator = CandidateCSignalCoordinator(
            buffer=self.buffer,
            feed_monitor=self.feed_monitor,
            htf_config=CANDIDATE_C_FROZEN_CONFIG,
            symbol=self.symbol,
            require_warmup=self.require_warmup,
            min_warmup_bars=self.min_warmup_bars,
            news_filter=self.news_filter,
        )

        # Runtime State
        self._is_running = False
        self.watchdog_interval_sec = max(0.02, float(watchdog_interval_sec))
        self._stop_event = asyncio.Event()
        self._start_time_utc: Optional[datetime] = None
        self._heartbeat_task: Optional[asyncio.Task] = None
        self._total_m1_candles: int = 0
        self._last_error: Optional[str] = None
        self._last_error_time_utc: Optional[datetime] = None

    def get_warmup_status(self) -> dict[str, Any]:
        """Returns current H1/M15 warmup continuity status."""
        h1_cnt = self.buffer.count(CandleTimeframe.H1)
        m15_cnt = self.buffer.count(CandleTimeframe.M15)
        min_h1 = self.min_warmup_bars
        min_m15 = 200
        return {
            "require_warmup": self.require_warmup,
            "h1_bars": h1_cnt,
            "min_h1_bars": min_h1,
            "h1_warmed_up": self.buffer.is_warmed_up(CandleTimeframe.H1, min_h1),
            "m15_bars": m15_cnt,
            "min_m15_bars": min_m15,
            "m15_warmed_up": self.buffer.is_warmed_up(CandleTimeframe.M15, min_m15),
            "last_restore_reason": self.last_warmup_restore.reason if self.last_warmup_restore else None,
            "backfill": self.last_backfill_result,
        }

    def _merge_closed_candles_into_buffer(self, timeframe: CandleTimeframe, new_candles: list[Candle]) -> int:
        """
        Merges closed historical candles into the ring buffer in strict chronological order,
        deduplicating by UTC timestamp without fabricating or emitting live events.
        """
        if not new_candles:
            return 0
        existing = self.buffer.get_candles(timeframe)
        by_ts: dict[datetime, Candle] = {}
        for c in existing:
            ts = c.timestamp_utc.astimezone(timezone.utc) if c.timestamp_utc.tzinfo else c.timestamp_utc.replace(tzinfo=timezone.utc)
            by_ts[ts] = c
        added = 0
        for c in new_candles:
            if not c.is_closed or c.timeframe != timeframe:
                continue
            ts = c.timestamp_utc.astimezone(timezone.utc) if c.timestamp_utc.tzinfo else c.timestamp_utc.replace(tzinfo=timezone.utc)
            if ts not in by_ts:
                by_ts[ts] = c.model_copy(update={"timestamp_utc": ts})
                added += 1
        ordered = [by_ts[k] for k in sorted(by_ts.keys())]
        self.buffer._buffers[timeframe] = deque(ordered[-self.buffer.capacity :], maxlen=self.buffer.capacity)
        return added

    @staticmethod
    def _is_unmocked_network_fetch(provider: Any, fetch_fn: Any) -> bool:
        """Returns True when provider is a live HTTP adapter whose fetch method is not test-patched."""
        if not isinstance(provider, (MassiveForexAdapter, TwelveDataAdapter)):
            return False
        raw_class_method = getattr(type(provider), "fetch_historical_m1", None)
        bound_func = getattr(fetch_fn, "__func__", None)
        return bound_func is raw_class_method

    async def _backfill_warmup_if_needed(self, now_utc: Optional[datetime] = None) -> dict[str, Any]:
        """
        Performs cold-start historical M1 backfill when warmup H1/M15 history is insufficient.
        Reconstructs strictly closed zero-lookahead M15/H1 candles without fabricating data
        or counting historical bars as live observation telemetry.
        """
        ref_now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        h1_needed = not self.buffer.is_warmed_up(CandleTimeframe.H1, self.min_warmup_bars)
        m15_needed = not self.buffer.is_warmed_up(CandleTimeframe.M15, 200)
        m5_needed = not self.buffer.is_warmed_up(CandleTimeframe.M5, 150)

        existing_h1 = self.buffer.get_candles(CandleTimeframe.H1)
        existing_m1 = self.buffer.get_candles(CandleTimeframe.M1)
        cur_h1_boundary = ref_now.replace(minute=0, second=0, microsecond=0)
        last_h1_ts = existing_h1[-1].timestamp_utc.astimezone(timezone.utc) if existing_h1 else None
        last_m1_ts = existing_m1[-1].timestamp_utc.astimezone(timezone.utc) if existing_m1 else None
        needs_recent_catchup = (
            (last_h1_ts is not None and last_h1_ts < (cur_h1_boundary - timedelta(hours=1)))
            or (last_m1_ts is None or last_m1_ts < (ref_now.replace(second=0, microsecond=0) - timedelta(minutes=2)))
        )

        if not self.auto_backfill_warmup or not self.require_warmup:
            res = {"attempted": False, "status": "DISABLED", "m1_fetched": 0, "m5_added": 0, "m15_added": 0, "h1_added": 0}
            self.last_backfill_result = res
            return res

        fetch_fn = getattr(self.provider, "fetch_historical_m1", None)
        if fetch_fn is None:
            res = {"attempted": False, "status": "UNSUPPORTED_PROVIDER", "m1_fetched": 0, "m5_added": 0, "m15_added": 0, "h1_added": 0}
            self.last_backfill_result = res
            return res

        # Avoid unmocked live outbound HTTP calls inside offline unit tests
        if (
            os.getenv("PYTEST_CURRENT_TEST")
            and self._is_unmocked_network_fetch(self.provider, fetch_fn)
        ):
            res = {"attempted": False, "status": "SKIPPED_OFFLINE_TEST", "m1_fetched": 0, "m5_added": 0, "m15_added": 0, "h1_added": 0}
            self.last_backfill_result = res
            return res

        if not h1_needed and not m15_needed and not m5_needed and not needs_recent_catchup:
            res = {"attempted": False, "status": "ALREADY_WARMED_UP", "m1_fetched": 0, "m5_added": 0, "m15_added": 0, "h1_added": 0}
            self.last_backfill_result = res
            return res

        if h1_needed or m15_needed:
            start_utc = ref_now - timedelta(days=self.backfill_lookback_days)
        elif m5_needed:
            start_utc = ref_now - timedelta(days=min(self.backfill_lookback_days, 3))
        else:
            # Incremental restart catchup for missed recent bars + current hour M1 seed
            anchor = min(
                x for x in (last_h1_ts, ref_now - timedelta(hours=4)) if x is not None
            )
            start_utc = max(ref_now - timedelta(days=2), anchor - timedelta(hours=1))
        try:
            raw_m1 = await fetch_fn(symbol=self.symbol, start_utc=start_utc, end_utc=ref_now)
        except Exception as exc:
            logger.warning(f"[WarmupBackfill] Provider historical M1 fetch failed safely: {type(exc).__name__}: {exc}")
            res = {
                "attempted": True,
                "status": "FETCH_ERROR",
                "m1_fetched": 0,
                "m5_added": 0,
                "m15_added": 0,
                "h1_added": 0,
                "error": str(exc),
            }
            self.last_backfill_result = res
            return res

        if not raw_m1:
            logger.info("[WarmupBackfill] No historical M1 bars returned by provider; remaining in warmup-gating mode.")
            res = {"attempted": True, "status": "EMPTY_RESPONSE", "m1_fetched": 0, "m5_added": 0, "m15_added": 0, "h1_added": 0}
            self.last_backfill_result = res
            return res

        # Validate & deduplicate chronological M1 bars strictly without fabrication
        valid_m1_by_ts: dict[datetime, Candle] = {}
        for bar in raw_m1:
            if not isinstance(bar, Candle) or bar.timeframe != CandleTimeframe.M1 or not bar.is_closed:
                continue
            prices = (bar.open, bar.high, bar.low, bar.close)
            if any(not math.isfinite(p) or p <= 0.0 for p in prices):
                continue
            if bar.high < max(bar.open, bar.close) or bar.low > min(bar.open, bar.close) or bar.low > bar.high:
                continue
            ts = bar.timestamp_utc.astimezone(timezone.utc) if bar.timestamp_utc.tzinfo else bar.timestamp_utc.replace(tzinfo=timezone.utc)
            if ts > ref_now:
                continue
            valid_m1_by_ts[ts] = bar.model_copy(update={"timestamp_utc": ts, "symbol": self.symbol})

        ordered_m1 = [valid_m1_by_ts[k] for k in sorted(valid_m1_by_ts.keys())]
        if not ordered_m1:
            res = {"attempted": True, "status": "NO_VALID_M1", "m1_fetched": 0, "m5_added": 0, "m15_added": 0, "h1_added": 0}
            self.last_backfill_result = res
            return res

        agg = HistoricalCandleAggregator(symbol=self.symbol)
        reconstructed_m5: list[Candle] = []
        reconstructed_m15: list[Candle] = []
        reconstructed_h1: list[Candle] = []
        for m1 in ordered_m1:
            for closed in agg.process_m1(m1):
                if closed.timeframe == CandleTimeframe.M5:
                    reconstructed_m5.append(closed)
                elif closed.timeframe == CandleTimeframe.M15:
                    reconstructed_m15.append(closed)
                elif closed.timeframe == CandleTimeframe.H1:
                    reconstructed_h1.append(closed)

        m5_added = self._merge_closed_candles_into_buffer(CandleTimeframe.M5, reconstructed_m5)
        m15_added = self._merge_closed_candles_into_buffer(CandleTimeframe.M15, reconstructed_m15)
        h1_added = self._merge_closed_candles_into_buffer(CandleTimeframe.H1, reconstructed_h1)
        self._merge_closed_candles_into_buffer(CandleTimeframe.M1, ordered_m1)

        if hasattr(self.candle_aggregator, "seed_active_partials"):
            seeded_partials = self.candle_aggregator.seed_active_partials(ordered_m1, now_utc=ref_now)
        else:
            seeded_partials = {}

        if (m15_added > 0 or h1_added > 0) and resolve_provider_provenance(self.provider) != "none":
            try:
                self.warmup_cache.save_from_buffer(self.buffer, now_utc=ref_now)
            except Exception as exc:
                logger.warning(f"[WarmupBackfill] Failed saving backfilled warmup cache: {exc}")

        warmed = self.buffer.is_warmed_up(CandleTimeframe.H1, self.min_warmup_bars)
        status_label = "WARMED_UP" if warmed else "PARTIAL_HISTORY"
        logger.info(
            f"[WarmupBackfill] Status={status_label} | M1={len(ordered_m1)} | "
            f"+M5={m5_added} (total={self.buffer.count(CandleTimeframe.M5)}) | "
            f"+M15={m15_added} (total={self.buffer.count(CandleTimeframe.M15)}) | "
            f"+H1={h1_added} (total={self.buffer.count(CandleTimeframe.H1)}/{self.min_warmup_bars}) | "
            f"SeededPartials={seeded_partials}"
        )
        res = {
            "attempted": True,
            "status": status_label,
            "m1_fetched": len(ordered_m1),
            "m5_added": m5_added,
            "m15_added": m15_added,
            "h1_added": h1_added,
            "seeded_partials": seeded_partials,
        }
        self.last_backfill_result = res
        return res

    async def _seed_e4_htf_warmup_if_needed(self, now_utc: Optional[datetime] = None) -> Optional[dict[str, int]]:
        """Seeds historical H4 and D1 bars into E4D1EMA200SignalCoordinator when active."""
        if not isinstance(self.strategy_coordinator, E4D1EMA200SignalCoordinator):
            return None
        ref_now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        d1_bars: list[Any] = []
        fetch_d1 = getattr(self.provider, "fetch_historical_d1", None)
        if fetch_d1 is not None and not os.getenv("PYTEST_CURRENT_TEST"):
            try:
                d1_bars = await fetch_d1(symbol=self.symbol, days=360)
            except Exception as exc:
                logger.warning(f"[E4Warmup] Provider historical D1 fetch failed: {exc}")
        if len(d1_bars) < 200 and not os.getenv("PYTEST_CURRENT_TEST"):
            try:
                local_d1 = load_d1_bars_from_local_csvs(
                    before_date_utc=ref_now.strftime("%Y-%m-%d"),
                    max_days=260,
                )
                if len(local_d1) > len(d1_bars):
                    d1_bars = local_d1
            except Exception as exc:
                logger.warning(f"[E4Warmup] Local D1 CSV warmup load failed: {exc}")
        seeded = self.strategy_coordinator.seed_htf_history(
            h1_bars=self.buffer.get_candles(CandleTimeframe.H1),
            d1_bars=d1_bars,
            now_utc=ref_now,
        )
        logger.info(f"[E4Warmup] Seeded HTF history: H4={seeded['h4_bars']}, D1={seeded['d1_bars']}")
        return seeded

    @property
    def is_running(self) -> bool:
        return self._is_running

    async def get_current_equity(self) -> float:
        """Computes current compounded account equity from RiskManager / persisted daily_metrics."""
        return await self.risk_manager.get_current_equity()

    async def _broadcast_safe(self, event: Any) -> None:
        """Broadcasts telemetry event without interrupting the trading pipeline."""
        try:
            await telemetry_broadcaster.broadcast(event)
        except Exception as exc:
            logger.debug(f"Telemetry broadcast skipped: {exc}")

    async def on_price_quote(self, quote: PriceQuote) -> None:
        """
        Main quote ingestion callback invoked by market data adapter.
        """
        # 1. Sentinel Freshness & Integrity Validation (structured explicit result)
        validation = await self.feed_monitor.validate_quote(quote)
        validated_quote = validation.quote
        self.observation_runtime.update_feed_status(validation.feed_status)

        is_replay_lag_only = (
            not validation.accepted
            and isinstance(self.provider, ReplayMarketDataAdapter)
            and validated_quote.source == "replay"
            and validation.rejection_code == "STALE_LAG"
        )
        should_aggregate = validation.accepted or is_replay_lag_only

        if should_aggregate:
            await self.observation_runtime.handle_time_progression(
                validated_quote.timestamp_utc,
                current_feed_status=self.feed_monitor.status,
            )

        # Preserve raw non-clamped latency in milliseconds
        raw_latency_ms = round(
            (validated_quote.timestamp_utc.timestamp() - validated_quote.provider_timestamp_utc.timestamp()) * 1000.0,
            2
        )

        await self._broadcast_safe(
            PriceTickEvent(
                bid=validated_quote.bid,
                ask=validated_quote.ask,
                spread_points=validated_quote.spread_points,
                feed_latency_ms=raw_latency_ms,
                feed_status=validated_quote.feed_status.value,
                source=validated_quote.source,
                provider_timestamp_utc=validated_quote.provider_timestamp_utc,
            )
        )

        if not should_aggregate:
            return

        # 2. Update Paper Broker Position & Observation Quote Metrics
        if validated_quote.feed_status == FeedStatus.ONLINE and not validated_quote.is_stale:
            self.observation_runtime.record_validated_quote(validated_quote)
            try:
                close_res = await self.paper_broker.update_price(validated_quote)
                if close_res is not None:
                    self.observation_runtime.record_trade_closed(
                        realized_pnl=close_res.realized_pnl,
                        commission=close_res.commission,
                        slippage_cost=close_res.slippage_cost,
                    )
                    await self._broadcast_safe(
                        TradeClosedEvent(
                            trade_id=close_res.position_id,
                            direction=close_res.direction,
                            entry_price=close_res.entry_price,
                            exit_price=close_res.exit_price,
                            lots=close_res.lots,
                            gross_pnl=close_res.gross_pnl,
                            total_friction=round(close_res.commission + abs(close_res.swap), 2),
                            net_pnl=close_res.realized_pnl,
                            exit_reason=close_res.exit_reason.value,
                            holding_duration_minutes=0.0,
                        )
                    )
                    await self._broadcast_safe(PositionUpdateEvent(has_open_position=False))
            except Exception as exc:
                self._last_error = str(exc)
                self._last_error_time_utc = datetime.now(timezone.utc)
                self.observation_runtime.record_error()
                logger.error(f"PaperBroker price update error: {exc}", exc_info=True)

        # 3. Accumulate validated quote into M1 candles and roll forward
        try:
            await self.quote_aggregator.process_quote(validated_quote)
        except Exception as exc:
            self._last_error = str(exc)
            self._last_error_time_utc = datetime.now(timezone.utc)
            self.observation_runtime.record_error()
            logger.error(f"QuoteToCandleAggregator processing error: {exc}", exc_info=True)

    async def on_candle_closed(self, event: CandleClosedEvent) -> None:
        """
        Event handler triggered whenever any candle (M1, M5, M15, H1) closes.
        """
        candle = event.candle
        self.buffer.add_candle(candle)
        self.observation_runtime.record_closed_candle(candle.timeframe)

        if candle.timeframe == CandleTimeframe.M1:
            self._total_m1_candles += 1

        await self._broadcast_safe(
            TelemetryCandleClosedEvent(
                timeframe=candle.timeframe.value,
                candle_timestamp_utc=candle.timestamp_utc,
                open=candle.open,
                high=candle.high,
                low=candle.low,
                close=candle.close,
                volume=candle.volume,
            )
        )

        # Broadcast indicator updates & update warmup continuity sidecar on H1 / M15 closes
        if candle.timeframe in (CandleTimeframe.M15, CandleTimeframe.H1):
            try:
                self.warmup_cache.save_from_buffer(self.buffer)
            except Exception as exc:
                logger.warning(f"[WarmupCache] Failed updating warmup cache: {exc}")
            snap = IndicatorCalculator.compute_snapshot(self.buffer, candle.timeframe, self.symbol)
            if snap:
                await self._broadcast_safe(
                    IndicatorUpdateEvent(
                        timeframe=candle.timeframe.value,
                        ema_20=snap.ema_20,
                        ema_50=snap.ema_50,
                        ema_200=snap.ema_200,
                        rsi_14=snap.rsi_14,
                        macd_line=snap.macd_line,
                        macd_signal=snap.macd_signal,
                        macd_hist=snap.macd_hist,
                        atr_14=snap.atr_14,
                        adx_14=snap.adx_14,
                        is_warmed_up=self.buffer.is_warmed_up(
                            candle.timeframe,
                            CANDIDATE_C_FROZEN_CONFIG.min_h1_warmup_bars if candle.timeframe == CandleTimeframe.H1 else 200
                        ),
                    )
                )

        # Strategy evaluates strictly on completed H1 candles
        if candle.timeframe == CandleTimeframe.H1:
            e4_spec = resolve_e4_family_spec(self.strategy_name)
            strat_label = e4_spec.variant_id if e4_spec is not None else "Candidate C"
            logger.info(f"H1 Candle Closed at {candle.timestamp_utc}. Triggering {strat_label} evaluation...")
            try:
                await self.strategy_coordinator.evaluate_on_h1_candle(candle)
            except Exception as exc:
                self._last_error = str(exc)
                self._last_error_time_utc = datetime.now(timezone.utc)
                self.observation_runtime.record_error()
                logger.error(f"{strat_label} evaluation error on H1 candle {candle.timestamp_utc}: {exc}", exc_info=True)

    async def on_signal_generated(self, event: SignalGeneratedEvent) -> None:
        """
        Event handler triggered whenever Candidate C signal evaluation finishes.
        """
        decision = event.decision
        self.observation_runtime.record_signal(decision.rejection_reasons)
        try:
            await self.repo.save_signal_decision(decision)
        except Exception as exc:
            self._last_error = str(exc)
            self._last_error_time_utc = datetime.now(timezone.utc)
            self.observation_runtime.record_error()
            logger.error(f"Failed to persist signal decision {decision.decision_id}: {exc}")

        await self._broadcast_safe(
            SignalEvaluatedEvent(
                candidate_direction=decision.candidate_direction.value,
                deterministic_passed=(decision.final_direction != SignalDirection.NO_TRADE),
                rejection_reasons=decision.rejection_reasons,
                suggested_entry=decision.suggested_entry_price,
                suggested_sl=decision.suggested_sl_price,
                suggested_tp=decision.suggested_tp_price,
            )
        )

        if not decision.is_actionable_signal or decision.final_direction == SignalDirection.NO_TRADE:
            logger.debug(f"Signal is non-actionable ({decision.final_direction.value}). ExecutionBridge bypassed.")
            return

        latest_quote = self.feed_monitor.last_valid_quote
        if latest_quote is None or latest_quote.feed_status != FeedStatus.ONLINE or latest_quote.is_stale:
            logger.warning(
                f"Actionable signal {decision.final_direction.value} blocked: "
                f"Latest market quote is not ONLINE or is stale."
            )
            self.observation_runtime.record_execution_outcome(
                accepted=False,
                message="Actionable signal blocked: feed not ONLINE or stale.",
            )
            return

        current_equity = await self.get_current_equity()
        logger.info(
            f"Forwarding {decision.final_direction.value} signal to ExecutionBridge "
            f"(Account Equity: ${current_equity:.2f})..."
        )
        try:
            result = await self.execution_bridge.process_signal(
                decision=decision,
                current_quote=latest_quote,
                account_equity=current_equity
            )
            if result and result.success:
                logger.info(f"ORDER EXECUTION SUCCESS: {result.message}")
                if result.position:
                    p = result.position
                    entry_slip_pts = float(
                        result.slippage_applied_points
                        if result.slippage_applied_points is not None
                        else p.slippage_at_open_points
                    )
                    entry_slip_cost = round(entry_slip_pts * self.spec.tick_value * p.lots, 4)
                    self.observation_runtime.record_execution_outcome(
                        accepted=True,
                        commission=p.commission,
                        slippage_cost=entry_slip_cost,
                    )
                    await self._broadcast_safe(
                        PositionUpdateEvent(
                            has_open_position=True,
                            position_id=p.position_id,
                            direction=p.direction,
                            lots=p.lots,
                            entry_price=p.entry_price,
                            current_price=latest_quote.bid if p.direction == "BUY" else latest_quote.ask,
                            sl_price=p.sl_price,
                            tp_price=p.tp_price,
                        )
                    )
                else:
                    self.observation_runtime.record_execution_outcome(accepted=True)
            elif result:
                logger.warning(f"ORDER EXECUTION REJECTED: {result.message}")
                self.observation_runtime.record_execution_outcome(
                    accepted=False,
                    message=result.message,
                )
        except Exception as exc:
            self._last_error = str(exc)
            self._last_error_time_utc = datetime.now(timezone.utc)
            self.observation_runtime.record_error()
            logger.error(f"ExecutionBridge error processing signal {decision.decision_id}: {exc}", exc_info=True)

    async def on_feed_status_changed(self, event: FeedStatusChangedEvent) -> None:
        """Logs feed status transitions and broadcasts system alert telemetry."""
        self.observation_runtime.update_feed_status(event.current_status)
        logger.warning(
            f"FEED STATUS EVENT: {event.previous_status.value} -> {event.current_status.value}. Reason: {event.reason}"
        )
        severity = "INFO" if event.current_status == FeedStatus.ONLINE else "WARNING"
        await self._broadcast_safe(
            SystemAlertEvent(
                severity=severity,
                component="FeedMonitor",
                message=f"Feed status {event.previous_status.value} -> {event.current_status.value}: {event.reason}",
            )
        )

    async def start(self) -> None:
        """
        Initializes database, recovers state, registers event subscribers,
        and connects market data ingestion.
        """
        if self._is_running:
            logger.warning("[PaperDaemon] start() ignored: daemon already running.")
            return

        logger.info("=== STARTING PAPER SIMULATION RUNTIME DAEMON ===")
        logger.info(f"Database path: {self.db_path}")
        e4_spec = resolve_e4_family_spec(getattr(self, "strategy_name", "candidate_c"))
        if e4_spec is not None:
            logger.info(
                f"Strategy: {e4_spec.variant_id} (H4 Trend + H1 Donchian Reclaim + D1 EMA200, "
                f"{e4_spec.trail_atr_mult}x ATR Trail, 07-19 UTC)"
            )
        else:
            logger.info(f"Strategy: Candidate C (H1 Trigger, M15 Confirmation, H1 ATR Sizing)")
        logger.info(f"Execution Mode: {PaperBroker.LABEL}")

        # 0. Acquire exclusive daemon process lock
        self.lock.acquire()

        try:
            # 1. Initialize SQLite storage and perform restart recovery
            recovery_summary = await recover_system_state(self.db, self.circuit_breakers, self.paper_broker)
            logger.info(f"System State Recovery Complete: {recovery_summary}")

            # 1b. Initialize observation lifecycle tracker and resume today's runtime counters
            self._start_time_utc = datetime.now(timezone.utc)
            self._stop_event.clear()
            await self.observation_runtime.initialize(
                now_utc=self._start_time_utc,
                feed_status=self.feed_monitor.status,
            )

            # 1c. Validate and restore isolated H1/M15 warmup continuity cache if trusted & fresh
            self.last_warmup_restore = self.warmup_cache.restore_into_buffer(
                self.buffer,
                now_utc=self._start_time_utc,
            )
            if self.last_warmup_restore.restored:
                logger.info(
                    f"[WarmupCache] Restored H1={self.last_warmup_restore.h1_restored}, "
                    f"M15={self.last_warmup_restore.m15_restored} closed candles ({self.last_warmup_restore.provenance_source})."
                )

            requires_connect_first = bool(getattr(self.provider, "REQUIRES_CONNECT_BEFORE_BACKFILL", False))

            if requires_connect_first:
                # 1d. Initial macroeconomic calendar sync (fail-closed if OFFLINE/unconfigured)
                await self._refresh_news_calendar(now_utc=self._start_time_utc)

                # 2. Register EventBus subscriptions
                event_bus.subscribe(CandleClosedEvent, self.on_candle_closed)
                event_bus.subscribe(SignalGeneratedEvent, self.on_signal_generated)
                event_bus.subscribe(FeedStatusChangedEvent, self.on_feed_status_changed)

                # 3. Connect IPC provider with tick dispatch paused before historical M1 backfill
                self.provider.subscribe_quotes(self.on_price_quote)
                if hasattr(self.provider, "set_dispatch_paused"):
                    self.provider.set_dispatch_paused(True)
                await self.provider.connect()
                await self._backfill_warmup_if_needed(now_utc=self._start_time_utc)
                await self._seed_e4_htf_warmup_if_needed(now_utc=self._start_time_utc)
                if hasattr(self.provider, "set_dispatch_paused"):
                    self.provider.set_dispatch_paused(False)
                if hasattr(self.provider, "start_polling") and self.provider.get_feed_status() == FeedStatus.ONLINE:
                    self.provider.start_polling()
            else:
                # 1d. Cold-start historical M1 backfill (only when warmup bars are still insufficient)
                await self._backfill_warmup_if_needed(now_utc=self._start_time_utc)
                await self._seed_e4_htf_warmup_if_needed(now_utc=self._start_time_utc)

                # 1e. Initial macroeconomic calendar sync (fail-closed if OFFLINE/unconfigured)
                await self._refresh_news_calendar(now_utc=self._start_time_utc)

                # 2. Register EventBus subscriptions
                event_bus.subscribe(CandleClosedEvent, self.on_candle_closed)
                event_bus.subscribe(SignalGeneratedEvent, self.on_signal_generated)
                event_bus.subscribe(FeedStatusChangedEvent, self.on_feed_status_changed)

                # 3. Connect Market Data Adapter
                self.provider.subscribe_quotes(self.on_price_quote)
                await self.provider.connect()
                if hasattr(self.provider, "start_polling") and self.provider.get_feed_status() == FeedStatus.ONLINE:
                    self.provider.start_polling()

            self._is_running = True
            if self._heartbeat_task is None or self._heartbeat_task.done():
                self._heartbeat_task = asyncio.create_task(self._run_heartbeat())
            logger.info("=== PAPER SIMULATION RUNTIME DAEMON FULLY OPERATIONAL ===")
        except Exception:
            if hasattr(self.provider, "set_dispatch_paused"):
                try:
                    self.provider.set_dispatch_paused(False)
                except Exception:
                    pass
            try:
                await self.provider.disconnect()
            except Exception:
                pass
            event_bus.unsubscribe(CandleClosedEvent, self.on_candle_closed)
            event_bus.unsubscribe(SignalGeneratedEvent, self.on_signal_generated)
            event_bus.unsubscribe(FeedStatusChangedEvent, self.on_feed_status_changed)
            try:
                await self.db.disconnect()
            except Exception:
                pass
            try:
                self.lock.release()
            except Exception:
                pass
            raise

    async def _sync_observation_snapshot(self, finalize_eod: bool = False) -> None:
        """Synchronizes PaperBroker/Risk metrics and persists the observation daily audit."""
        try:
            date_str = self.observation_runtime.current_date_utc or datetime.now(timezone.utc).strftime("%Y-%m-%d")
            open_pos = self.paper_broker.active_position
            open_cnt = 1 if open_pos else 0
            unrealized = 0.0
            if open_pos is not None:
                pnl_snap = self.feed_monitor.get_unrealized_pnl_snapshot(
                    {
                        "direction": open_pos.direction,
                        "entry_price": open_pos.entry_price,
                        "lots": open_pos.lots,
                        "commission": open_pos.commission,
                        "swap": open_pos.swap,
                        "tick_size": self.spec.tick_size,
                        "tick_value": self.spec.tick_value,
                    }
                )
                unrealized = float(pnl_snap.unrealized_pnl or 0.0)
            daily_metrics = await self.repo.get_or_create_daily_metrics(date_str, starting_equity=self._initial_equity)
            self.observation_runtime.sync_broker_daily_snapshot(
                open_positions_count=open_cnt,
                realized_pnl=daily_metrics.realized_pnl,
                unrealized_pnl=unrealized,
                daily_drawdown_pct=daily_metrics.peak_drawdown_pct,
                starting_equity=daily_metrics.starting_equity,
            )
            await self.observation_runtime.persist_current_day(finalize_eod=finalize_eod)
        except Exception as exc:
            logger.error(f"[PaperDaemon] Failed syncing observation snapshot: {exc}")

    def _record_telemetry_snapshot(self, is_final: bool = False, shutdown_reason: Optional[str] = None) -> dict[str, Any]:
        """Collects, logs, and persists structured operational telemetry snapshot."""
        now_utc = datetime.now(timezone.utc)
        elapsed_sec = (now_utc - self._start_time_utc).total_seconds() if self._start_time_utc else 0.0

        adapter_telemetry = {}
        if hasattr(self.provider, "get_telemetry_summary"):
            try:
                adapter_telemetry = self.provider.get_telemetry_summary()
            except Exception as exc:
                logger.error(f"Error reading adapter telemetry: {exc}")

        active_position = None
        if hasattr(self.paper_broker, "active_position") and self.paper_broker.active_position:
            pos = self.paper_broker.active_position
            active_position = {
                "position_id": pos.position_id,
                "direction": pos.direction,
                "lots": pos.lots,
                "entry_price": pos.entry_price,
                "sl_price": pos.sl_price,
                "tp_price": pos.tp_price
            }

        snapshot = {
            "snapshot_timestamp_utc": now_utc.isoformat(),
            "start_time_utc": self._start_time_utc.isoformat() if self._start_time_utc else None,
            "elapsed_seconds": round(elapsed_sec, 1),
            "daemon_status": "COMPLETED" if is_final else "RUNNING",
            "shutdown_reason": shutdown_reason,
            "m1_candles_accumulated": self._total_m1_candles,
            "active_paper_position": active_position,
            "feed_monitor_telemetry": self.feed_monitor.get_telemetry_snapshot(),
            "observation_runtime": self.observation_runtime.get_current_snapshot(),
            "provider_telemetry": adapter_telemetry,
        }
        if isinstance(adapter_telemetry.get("rejected_spread_spikes"), dict):
            snapshot["rejected_spread_spikes"] = adapter_telemetry["rejected_spread_spikes"]

        # Persist snapshot to JSON
        try:
            telemetry_path = self.telemetry_path
            telemetry_path.parent.mkdir(parents=True, exist_ok=True)
            with open(telemetry_path, "w", encoding="utf-8") as f:
                json.dump(snapshot, f, indent=2)
        except Exception as exc:
            logger.error(f"Error persisting telemetry snapshot to JSON: {exc}")

        # Log heartbeat summary
        if adapter_telemetry:
            v_cnt = adapter_telemetry.get("valid_quotes_count", 0)
            freq = adapter_telemetry.get("effective_frequency_hz", 0.0)
            stale = adapter_telemetry.get("stale_quotes_count", 0)
            lat = adapter_telemetry.get("latency_ms", {})
            spr = adapter_telemetry.get("spread_points", {})
            rej_sp = adapter_telemetry.get("rejected_spread_spikes", {})
            st = adapter_telemetry.get("feed_status", "UNKNOWN")
            prefix = "FINAL 24H RELIABILITY TELEMETRY" if is_final else "TELEMETRY HEARTBEAT"
            rej_info = (
                f" | RejectedSpikes={rej_sp.get('count', 0)} (max {rej_sp.get('max_points', 0.0):.1f}pts)"
                if isinstance(rej_sp, dict) and rej_sp.get("count", 0) > 0
                else ""
            )
            logger.info(
                f"{prefix}: Elapsed={int(elapsed_sec)}s | Quotes={v_cnt} ({freq:.1f}/s) | "
                f"Stale={stale} | Latency={lat.get('avg', 0.0):.1f}ms (max {lat.get('max', 0.0):.1f}ms) | "
                f"Spread={spr.get('avg', 0.0):.1f}pts{rej_info} | M1={self._total_m1_candles} | Status={st}"
            )

        return snapshot

    async def _refresh_news_calendar(self, now_utc: Optional[datetime] = None) -> None:
        """Refreshes the macroeconomic news calendar safely and logs fail-closed status."""
        ts = now_utc or datetime.now(timezone.utc)
        self._last_news_refresh_utc = ts
        try:
            await self.news_filter.refresh_calendar(current_time_utc=ts)
            cal_status = self.news_filter.provider.get_status()
            if cal_status != CalendarStatus.ONLINE:
                logger.warning(
                    f"[NewsFilter] Calendar status is {cal_status.value}. "
                    "New entries are blocked fail-closed (SL/TP management active)."
                )
        except Exception as exc:
            logger.error(f"[NewsFilter] Calendar refresh failed ({type(exc).__name__}); blocking new entries fail-closed.")

    async def _run_heartbeat(self) -> None:
        """Periodic feed silence watchdog (5s default) and telemetry/observation snapshot persistence (60s)."""
        watchdog_interval = self.watchdog_interval_sec
        snapshot_every_ticks = max(1, round(60.0 / watchdog_interval))
        ticks = 0
        while not self._stop_event.is_set() and self._is_running:
            try:
                await asyncio.sleep(watchdog_interval)
                if not self._is_running or self._stop_event.is_set():
                    break
                hb_status = await self.feed_monitor.check_heartbeat()
                self.observation_runtime.update_feed_status(hb_status)
                now_utc = datetime.now(timezone.utc)
                await self.observation_runtime.handle_time_progression(
                    now_utc,
                    current_feed_status=hb_status,
                )
                if (
                    self._last_news_refresh_utc is None
                    or (now_utc - self._last_news_refresh_utc).total_seconds() >= self.news_refresh_interval_sec
                ):
                    await self._refresh_news_calendar(now_utc=now_utc)
                ticks += 1
                if ticks % snapshot_every_ticks == 0:
                    self._record_telemetry_snapshot(is_final=False)
                    await self._sync_observation_snapshot(finalize_eod=False)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                self._last_error = str(exc)
                self._last_error_time_utc = datetime.now(timezone.utc)
                self.observation_runtime.record_error()
                logger.error(f"Error in watchdog heartbeat: {exc}")

    async def stop(self) -> None:
        """
        Gracefully terminates market data feed, flushes aggregators,
        unregisters subscribers, and safely disconnects database.
        """
        logger.info("=== INITIATING GRACEFUL PAPER DAEMON SHUTDOWN ===")
        self._is_running = False

        # 0. Cancel periodic heartbeat task
        if self._heartbeat_task and not self._heartbeat_task.done():
            self._heartbeat_task.cancel()
            try:
                await self._heartbeat_task
            except asyncio.CancelledError:
                pass
            self._heartbeat_task = None

        # 1. Record final telemetry snapshot
        self._record_telemetry_snapshot(is_final=True)

        # 2. Disconnect Market Data Provider
        try:
            await self.provider.disconnect()
        except Exception as exc:
            logger.error(f"Error disconnecting market data provider: {exc}")

        # 3. Flush any pending partial M1 bars
        try:
            flushed = await self.quote_aggregator.flush()
            if flushed:
                logger.info(f"Flushed {len(flushed)} pending candles on shutdown.")
        except Exception as exc:
            self.observation_runtime.record_error()
            logger.error(f"Error flushing quote aggregator: {exc}")

        # 3b. Persist daily observation audit & H1/M15 warmup cache before closing DB
        try:
            self.warmup_cache.save_from_buffer(self.buffer)
        except Exception as exc:
            logger.warning(f"[WarmupCache] Failed saving warmup cache on shutdown: {exc}")
        await self._sync_observation_snapshot(finalize_eod=False)

        # 4. Unsubscribe EventBus handlers
        event_bus.unsubscribe(CandleClosedEvent, self.on_candle_closed)
        event_bus.unsubscribe(SignalGeneratedEvent, self.on_signal_generated)
        event_bus.unsubscribe(FeedStatusChangedEvent, self.on_feed_status_changed)

        # 5. Safely disconnect SQLite database
        try:
            await self.db.disconnect()
        except Exception as exc:
            logger.error(f"Error disconnecting database: {exc}")

        # 6. Release process lock
        try:
            self.lock.release()
        except Exception as exc:
            logger.error(f"Error releasing process lock: {exc}")

        self._stop_event.set()
        logger.info("=== PAPER SIMULATION RUNTIME DAEMON SHUTDOWN COMPLETE ===")

    async def run_forever(self, duration_sec: Optional[float] = None) -> None:
        """Runs the daemon until a shutdown signal is received or optional duration expires."""
        await self.start()
        try:
            if duration_sec and duration_sec > 0:
                logger.info(f"Running daemon with scheduled duration: {duration_sec}s")
                await asyncio.wait_for(self._stop_event.wait(), timeout=duration_sec)
            else:
                await self._stop_event.wait()
        except asyncio.TimeoutError:
            logger.info(f"Scheduled duration of {duration_sec}s completed.")
        except (asyncio.CancelledError, KeyboardInterrupt):
            pass
        finally:
            if self._is_running:
                await self.stop()


def setup_signal_handlers(daemon: PaperSimulationDaemon, loop: asyncio.AbstractEventLoop) -> None:
    """Attaches OS signal handlers for graceful shutdown."""
    def _handle_signal():
        logger.info("Received termination signal. Shutting down daemon...")
        asyncio.create_task(daemon.stop())

    if sys.platform != "win32":
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(sig, _handle_signal)


def resolve_daemon_provider_adapter(
    cli_provider: Optional[str] = None,
) -> tuple[ProviderResolution, IMarketDataProvider]:
    """
    Resolves and constructs the daemon market data adapter using the unified resolver.
    Fails closed when required live provider credentials are absent.
    """
    resolution = resolve_market_data_provider(cli_provider=cli_provider, allow_none=False)
    if resolution.provider_name != "replay" and not resolution.has_credentials:
        raise ValueError(
            f"Fail-closed startup aborted for provider '{resolution.provider_name}': {resolution.diagnostic}"
        )

    if resolution.provider_name == "massive":
        adapter: IMarketDataProvider = MassiveForexAdapter(api_key=get_provider_credential("massive"))
    elif resolution.provider_name == "sifting":
        adapter = SiftingForexAdapter(api_key=get_provider_credential("sifting"))
    elif resolution.provider_name == "twelvedata":
        adapter = TwelveDataAdapter(api_key=get_provider_credential("twelvedata"))
    elif resolution.provider_name == "mt5_readonly":
        adapter = MT5ReadOnlyQuoteAdapter(
            symbol=get_mt5_symbol(),
            terminal_path=get_mt5_terminal_path(),
            server_timezone_name=get_mt5_server_timezone(),
        )
    else:
        adapter = ReplayMarketDataAdapter()
    return resolution, adapter


def main():
    """CLI entry point for running the paper simulation daemon."""
    parser = argparse.ArgumentParser(description="XAUUSD AI TRADER v2.1 — Paper Simulation Runtime Daemon")
    parser.add_argument("--db-path", default=DEFAULT_PAPER_DB_PATH, help="Path to SQLite database")
    parser.add_argument("--telemetry-path", default=DEFAULT_TELEMETRY_SNAPSHOT_PATH, help="Path to telemetry snapshot JSON")
    parser.add_argument(
        "--provider",
        choices=list(SUPPORTED_MARKET_DATA_PROVIDERS),
        default=None,
        help="Market data adapter (overrides MARKET_DATA_PROVIDER env/settings)",
    )
    parser.add_argument("--no-warmup", action="store_true", help="Disable H1 warmup requirement for testing")
    parser.add_argument("--duration", type=float, default=0.0, help="Run duration in seconds (0 = run indefinitely)")
    parser.add_argument(
        "--strategy",
        choices=["candidate_c", "e4_d1_ema200", "c2_e4_trail_25x"],
        default="candidate_c",
        help="Strategy coordinator (default: candidate_c; promoted Phase C winner: c2_e4_trail_25x)",
    )
    parser.add_argument(
        "--allow-mt5-official",
        action="store_true",
        help="Allow audited MT5_READ_ONLY_TICK_FEED provenance for official 60-day counting (SiftingIO remains locked)",
    )
    args = parser.parse_args()

    try:
        resolution, adapter = resolve_daemon_provider_adapter(cli_provider=args.provider)
    except ValueError as exc:
        logger.error(str(exc))
        sys.exit(2)

    logger.info(
        f"[PaperDaemon] Provider resolved via {resolution.selection_source}: "
        f"{resolution.provider_name} (provenance={resolution.provenance_source})"
    )

    daemon = PaperSimulationDaemon(
        db_path=args.db_path,
        provider=adapter,
        require_warmup=not args.no_warmup,
        telemetry_path=args.telemetry_path,
        strategy_name=args.strategy,
        allow_mt5_official_observation=True if args.allow_mt5_official else None,
    )

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    setup_signal_handlers(daemon, loop)

    try:
        loop.run_until_complete(daemon.run_forever(duration_sec=args.duration))
    except KeyboardInterrupt:
        logger.info("KeyboardInterrupt received.")
    finally:
        loop.close()


if __name__ == "__main__":
    main()
