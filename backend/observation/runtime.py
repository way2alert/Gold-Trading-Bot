"""
Runtime Observation Lifecycle Manager (Phases 3A & 3D).
Project: XAUUSD AI TRADER v2.1
Mode: STRICT PAPER / SIMULATION ONLY

Integrates ObservationLifecycleTracker into PaperSimulationDaemon to provide:
- Explicit lifecycle metadata initialization without premature valid-day qualification.
- Accurate provider provenance propagation preserving Option A (live_massive only).
- Intraday quote, candle, signal, trade, spread, drawdown, and system-error accumulation.
- Restart-safe restoration of active UTC day metrics from SQLite.
- Deterministic UTC midnight (00:00 UTC) and Sunday 22:00 UTC session rollover persistence.
- Graceful shutdown and error-state persistence with SQLite busy_timeout protection.
"""
import asyncio
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional

from backend.core.logger import logger
from backend.core.types import CandleTimeframe, FeedStatus, PriceQuote
from backend.observation.models import (
    MONITORING_ONLY_SOURCES,
    OFFICIAL_MASSIVE_ALLOWED_SOURCES,
    ObservationDailySummary,
    ObservationDayStatus,
    PROVENANCE_LIVE_MASSIVE,
    PROVENANCE_SIFTINGIO_INDICATIVE_SPOT,
    PROVENANCE_TWELVEDATA_STREAM,
)
from backend.observation.tracker import ObservationLifecycleTracker

_SUNDAY_REOPEN_QUOTES_RE = re.compile(r"Sunday 22:00 UTC session reopen active \((\d+) post-22:00 UTC quotes\)")


def resolve_provider_provenance(provider: Any) -> str:
    """
    Maps a runtime provider instance to its canonical provenance string verbatim.
    Never upgrades monitoring-only or replay adapters to live_massive.
    """
    if provider is None:
        return "none"
    cls_name = type(provider).__name__
    if cls_name == "MassiveForexAdapter":
        return PROVENANCE_LIVE_MASSIVE
    if cls_name == "SiftingForexAdapter":
        return PROVENANCE_SIFTINGIO_INDICATIVE_SPOT
    if cls_name == "TwelveDataAdapter":
        return PROVENANCE_TWELVEDATA_STREAM
    if cls_name == "ReplayMarketDataAdapter":
        return "replay"
    if cls_name in ("MT5ReadOnlyQuoteAdapter", "MT5ReadOnlyQuoteAdapterV2"):
        return "MT5_READ_ONLY_TICK_FEED"

    declared = str(getattr(provider, "PROVENANCE_SOURCE", "") or "").strip()
    if declared and declared != PROVENANCE_LIVE_MASSIVE:
        return declared
    return "unknown"


@dataclass
class _DailyAccumulator:
    """Mutable intraday metrics for one UTC calendar date."""
    calendar_date_utc: str
    observation_day_index: int
    calendar_day_number: int
    created_at_utc: datetime
    feed_status: str = FeedStatus.DISCONNECTED.value
    valid_quotes_count: int = 0
    m1_candles_count: int = 0
    m15_candles_count: int = 0
    h1_candles_count: int = 0
    signals_generated: int = 0
    accepted_trades: int = 0
    rejected_trades: int = 0
    rejection_reasons: list[str] = field(default_factory=list)
    open_positions_count: int = 0
    closed_positions_count: int = 0
    realized_pnl: float = 0.0
    unrealized_pnl: float = 0.0
    daily_drawdown_usd: float = 0.0
    daily_drawdown_pct: float = 0.0
    spread_sum_points: float = 0.0
    spread_samples_count: int = 0
    max_spread_points: float = 0.0
    total_slippage_cost: float = 0.0
    total_commission: float = 0.0
    circuit_breaker_events_count: int = 0
    system_errors_count: int = 0
    sunday_reopen_active: bool = False
    sunday_reopen_quotes: int = 0
    mixed_provenance: bool = False


class ObservationRuntimeManager:
    """
    Stateful runtime bridge between PaperSimulationDaemon and ObservationLifecycleTracker.
    """

    def __init__(
        self,
        tracker: ObservationLifecycleTracker,
        provider: Any = None,
        data_source: Optional[str] = None,
    ):
        self.tracker = tracker
        self.provider = provider
        self.data_source = data_source or resolve_provider_provenance(provider)
        self._state: Optional[_DailyAccumulator] = None
        self._campaign_start_date_utc: Optional[str] = None
        self._finalized_dates: set[str] = set()
        self._initialized: bool = False
        self._persist_lock = asyncio.Lock()

    @property
    def current_date_utc(self) -> Optional[str]:
        return self._state.calendar_date_utc if self._state else None

    @property
    def finalized_dates(self) -> frozenset[str]:
        return frozenset(self._finalized_dates)

    def get_current_snapshot(self) -> Optional[dict[str, Any]]:
        """Returns read-only view of active intraday observation counters."""
        if self._state is None:
            return None
        s = self._state
        avg_sp = round(s.spread_sum_points / s.spread_samples_count, 2) if s.spread_samples_count > 0 else 0.0
        return {
            "calendar_date_utc": s.calendar_date_utc,
            "observation_day_index": s.observation_day_index,
            "calendar_day_number": s.calendar_day_number,
            "data_source": self.data_source,
            "feed_status": s.feed_status,
            "valid_quotes_count": s.valid_quotes_count,
            "m1_candles_count": s.m1_candles_count,
            "m15_candles_count": s.m15_candles_count,
            "h1_candles_count": s.h1_candles_count,
            "signals_generated": s.signals_generated,
            "accepted_trades": s.accepted_trades,
            "rejected_trades": s.rejected_trades,
            "system_errors_count": s.system_errors_count,
            "avg_spread_points": avg_sp,
            "max_spread_points": round(s.max_spread_points, 2),
            "sunday_reopen_active": s.sunday_reopen_active,
            "sunday_reopen_quotes": s.sunday_reopen_quotes,
            "is_finalized": s.calendar_date_utc in self._finalized_dates,
        }

    async def initialize(
        self,
        now_utc: Optional[datetime] = None,
        feed_status: FeedStatus = FeedStatus.DISCONNECTED,
    ) -> ObservationDailySummary:
        """
        Initializes observation tables/metadata and safely resumes or starts today's UTC record.
        Never marks an active starting day as VALID_OBSERVATION_DAY.
        """
        ref_utc = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        today_str = ref_utc.strftime("%Y-%m-%d")

        await self.tracker.initialize()
        meta = await self.tracker.get_all_metadata()

        start_date_str = meta.get("start_date_utc") or meta.get("initialization_date_utc")
        if not start_date_str:
            start_date_str = today_str
            await self.tracker.set_metadata("initialization_date_utc", today_str)
            await self.tracker.set_metadata("start_date_utc", today_str)
            await self.tracker.set_metadata("initialized_at_utc", ref_utc.isoformat())
            await self.tracker.set_metadata("observation_mode", "STRICT_PAPER_SIMULATION")
            await self.tracker.set_metadata("target_valid_days", str(self.tracker.config.target_valid_days))
            await self.tracker.set_metadata("valid_counter_started", "false")
        else:
            # Verify existing start date parses cleanly; fall back only if unparseable
            try:
                self.tracker.parse_strict_utc_date(start_date_str)
            except ValueError:
                start_date_str = today_str

        self._campaign_start_date_utc = start_date_str
        await self.tracker.set_metadata("feed_provenance", self.data_source)
        await self.tracker.set_metadata("last_runtime_start_utc", ref_utc.isoformat())

        existing_rows = await self.tracker.list_daily_summaries(limit=365)
        for row in existing_rows:
            if (
                row.calendar_date_utc < today_str
                or row.is_valid_for_60d_goal
                or row.status == ObservationDayStatus.VALID_OBSERVATION_DAY
            ):
                self._finalized_dates.add(row.calendar_date_utc)

        await self._start_or_restore_day(ref_utc, feed_status=feed_status, existing_rows=existing_rows)
        self._initialized = True
        return await self.persist_current_day(finalize_eod=False)

    async def _start_or_restore_day(
        self,
        ref_utc: datetime,
        feed_status: FeedStatus = FeedStatus.DISCONNECTED,
        existing_rows: Optional[list[ObservationDailySummary]] = None,
    ) -> None:
        date_str = ref_utc.strftime("%Y-%m-%d")
        existing = await self.tracker.get_daily_summary(date_str)
        if existing is not None:
            if existing.is_valid_for_60d_goal:
                self._finalized_dates.add(date_str)

            sunday_reopen = False
            sunday_quotes = 0
            if existing.notes:
                m = _SUNDAY_REOPEN_QUOTES_RE.search(existing.notes)
                if m:
                    sunday_reopen = True
                    sunday_quotes = int(m.group(1))
                elif "Sunday 22:00 UTC session reopen active" in existing.notes:
                    sunday_reopen = True

            if self.tracker.is_sunday_reopen_window(ref_utc):
                sunday_reopen = True

            mixed = existing.data_source not in ("none", self.data_source)
            self._state = _DailyAccumulator(
                calendar_date_utc=date_str,
                observation_day_index=existing.observation_day_index,
                calendar_day_number=existing.calendar_day_number,
                created_at_utc=existing.created_at_utc,
                feed_status=feed_status.value if feed_status != FeedStatus.DISCONNECTED else existing.feed_status,
                valid_quotes_count=existing.valid_quotes_count,
                m1_candles_count=existing.m1_candles_count,
                m15_candles_count=existing.m15_candles_count,
                h1_candles_count=existing.h1_candles_count,
                signals_generated=existing.signals_generated,
                accepted_trades=existing.accepted_trades,
                rejected_trades=existing.rejected_trades,
                rejection_reasons=list(existing.rejection_reasons),
                open_positions_count=existing.open_positions_count,
                closed_positions_count=existing.closed_positions_count,
                realized_pnl=existing.realized_pnl,
                unrealized_pnl=existing.unrealized_pnl,
                daily_drawdown_usd=existing.daily_drawdown_usd,
                daily_drawdown_pct=existing.daily_drawdown_pct,
                spread_sum_points=existing.avg_spread_points * max(0, existing.valid_quotes_count),
                spread_samples_count=max(0, existing.valid_quotes_count),
                max_spread_points=existing.max_spread_points,
                total_slippage_cost=existing.total_slippage_cost,
                total_commission=existing.total_commission,
                circuit_breaker_events_count=existing.circuit_breaker_events_count,
                system_errors_count=existing.system_errors_count,
                sunday_reopen_active=sunday_reopen,
                sunday_reopen_quotes=sunday_quotes,
                mixed_provenance=mixed,
            )
            return

        rows = existing_rows if existing_rows is not None else await self.tracker.list_daily_summaries(limit=365)
        start_dt = self.tracker.parse_strict_utc_date(self._campaign_start_date_utc or date_str)
        cur_dt = self.tracker.parse_strict_utc_date(date_str)
        cal_day_num = max(1, (cur_dt - start_dt).days + 1)
        next_obs_idx = (max((r.observation_day_index for r in rows), default=0) + 1)

        sunday_reopen = self.tracker.is_sunday_reopen_window(ref_utc)
        self._state = _DailyAccumulator(
            calendar_date_utc=date_str,
            observation_day_index=next_obs_idx,
            calendar_day_number=cal_day_num,
            created_at_utc=ref_utc,
            feed_status=feed_status.value,
            sunday_reopen_active=sunday_reopen,
            sunday_reopen_quotes=0,
        )

    async def handle_time_progression(
        self,
        event_utc: datetime,
        current_feed_status: Optional[FeedStatus] = None,
    ) -> Optional[ObservationDailySummary]:
        """
        Detects UTC midnight rollover (00:00 UTC) and Sunday 22:00 UTC session transitions.
        Finalizes the completed prior UTC day (at most once) and initializes the new UTC day.
        Returns the finalized summary of the rolled-over day if a rollover occurred.
        """
        if not self._initialized or self._state is None:
            return None

        ts_utc = event_utc.astimezone(timezone.utc) if event_utc.tzinfo else event_utc.replace(tzinfo=timezone.utc)
        target_date = ts_utc.strftime("%Y-%m-%d")
        cur_date = self._state.calendar_date_utc

        if target_date < cur_date:
            # Never regress the active UTC day backward on stale/replayed timestamps
            return None

        if target_date > cur_date:
            finalized_prev = await self.persist_current_day(finalize_eod=True)
            next_status = current_feed_status or FeedStatus(self._state.feed_status)
            await self._start_or_restore_day(ts_utc, feed_status=next_status)
            await self.persist_current_day(finalize_eod=False)
            logger.info(
                f"[ObservationRuntime] UTC Day Rollover: {cur_date} -> {target_date} "
                f"(Prev={finalized_prev.status.value}, Valid60d={finalized_prev.is_valid_for_60d_goal})"
            )
            return finalized_prev

        # Same UTC day: check Sunday 22:00 UTC reopen transition
        if ts_utc.weekday() == 6 and self.tracker.is_sunday_reopen_window(ts_utc) and not self._state.sunday_reopen_active:
            self._state.sunday_reopen_active = True
            logger.info(f"[ObservationRuntime] Sunday 22:00 UTC partial session window entered on {cur_date}.")
            await self.persist_current_day(finalize_eod=False)

        return None

    def record_validated_quote(self, quote: PriceQuote) -> None:
        if self._state is None:
            return
        self._state.valid_quotes_count += 1
        sp = float(quote.spread_points)
        self._state.spread_sum_points += sp
        self._state.spread_samples_count += 1
        if sp > self._state.max_spread_points:
            self._state.max_spread_points = sp
        self._state.feed_status = quote.feed_status.value

        ts = quote.timestamp_utc.astimezone(timezone.utc) if quote.timestamp_utc.tzinfo else quote.timestamp_utc.replace(tzinfo=timezone.utc)
        if ts.weekday() == 6 and self.tracker.is_sunday_reopen_window(ts):
            self._state.sunday_reopen_active = True
            self._state.sunday_reopen_quotes += 1

    def record_closed_candle(self, timeframe: CandleTimeframe) -> None:
        if self._state is None:
            return
        if timeframe == CandleTimeframe.M1:
            self._state.m1_candles_count += 1
        elif timeframe == CandleTimeframe.M15:
            self._state.m15_candles_count += 1
        elif timeframe == CandleTimeframe.H1:
            self._state.h1_candles_count += 1

    def record_signal(self, rejection_reasons: Optional[list[str]] = None) -> None:
        if self._state is None:
            return
        self._state.signals_generated += 1
        if rejection_reasons:
            for r in rejection_reasons:
                if r and r not in self._state.rejection_reasons and len(self._state.rejection_reasons) < 50:
                    self._state.rejection_reasons.append(r)

    def record_execution_outcome(
        self,
        accepted: bool,
        message: Optional[str] = None,
        commission: float = 0.0,
        slippage_cost: float = 0.0,
    ) -> None:
        if self._state is None:
            return
        if accepted:
            self._state.accepted_trades += 1
            self._state.open_positions_count = 1
            self._state.total_commission += float(commission)
            self._state.total_slippage_cost += float(slippage_cost)
        else:
            self._state.rejected_trades += 1
            if message and message not in self._state.rejection_reasons and len(self._state.rejection_reasons) < 50:
                self._state.rejection_reasons.append(message)

    def record_trade_closed(self, realized_pnl: float, commission: float = 0.0, slippage_cost: float = 0.0) -> None:
        if self._state is None:
            return
        self._state.closed_positions_count += 1
        self._state.open_positions_count = 0
        self._state.realized_pnl += float(realized_pnl)
        self._state.total_commission += float(commission)
        self._state.total_slippage_cost += float(slippage_cost)

    def sync_broker_daily_snapshot(
        self,
        open_positions_count: int,
        realized_pnl: Optional[float] = None,
        unrealized_pnl: Optional[float] = None,
        daily_drawdown_pct: Optional[float] = None,
        starting_equity: float = 10000.0,
    ) -> None:
        if self._state is None:
            return
        self._state.open_positions_count = open_positions_count
        if realized_pnl is not None:
            self._state.realized_pnl = float(realized_pnl)
        if unrealized_pnl is not None:
            self._state.unrealized_pnl = float(unrealized_pnl)
        if daily_drawdown_pct is not None:
            self._state.daily_drawdown_pct = max(self._state.daily_drawdown_pct, float(daily_drawdown_pct))
            self._state.daily_drawdown_usd = round((self._state.daily_drawdown_pct / 100.0) * starting_equity, 2)

    def record_error(self) -> None:
        if self._state is not None:
            self._state.system_errors_count += 1

    def record_circuit_breaker_event(self) -> None:
        if self._state is not None:
            self._state.circuit_breaker_events_count += 1

    def update_feed_status(self, feed_status: FeedStatus) -> None:
        if self._state is not None:
            self._state.feed_status = feed_status.value

    def build_summary(self, finalize_eod: bool = False) -> ObservationDailySummary:
        if self._state is None:
            raise RuntimeError("ObservationRuntimeManager has not been initialized.")
        s = self._state

        classified = self.tracker.classify_day_status(
            calendar_date_utc=s.calendar_date_utc,
            valid_quotes=s.valid_quotes_count,
            m1_candles=s.m1_candles_count,
            h1_candles=s.h1_candles_count,
            system_errors=s.system_errors_count,
            is_interrupted=not finalize_eod,
            sunday_reopen_active=s.sunday_reopen_active,
        )

        is_official_source = self.data_source in self.tracker._official_allowed_sources()
        spread_ok = s.max_spread_points <= self.tracker.config.max_allowed_spread_points
        feed_ok = s.feed_status == FeedStatus.ONLINE.value

        # Strict qualification gate:
        # 1. Only final EOD evaluation (or explicit rollover) can mark VALID_OBSERVATION_DAY.
        # 2. Only tracker-approved official provenance with clean metrics & ONLINE feed can qualify.
        # 3. Monitoring/replay/mixed provenance stays non-counting forever.
        if (
            finalize_eod
            and classified == ObservationDayStatus.VALID_OBSERVATION_DAY
            and is_official_source
            and not s.mixed_provenance
            and spread_ok
            and feed_ok
        ):
            final_status = ObservationDayStatus.VALID_OBSERVATION_DAY
            is_valid_goal = True
        else:
            is_valid_goal = False
            if classified == ObservationDayStatus.VALID_OBSERVATION_DAY:
                # Downgrade to INCOMPLETE when monitoring-only, replay, intraday, spread/feed fail, or mixed source
                final_status = ObservationDayStatus.INCOMPLETE_OBSERVATION_DAY
            else:
                final_status = classified

        avg_sp = round(s.spread_sum_points / s.spread_samples_count, 2) if s.spread_samples_count > 0 else 0.0
        note = self.tracker.build_utc_session_note(
            calendar_date_utc=s.calendar_date_utc,
            status=final_status,
            data_source=self.data_source,
            sunday_reopen_active=s.sunday_reopen_active,
            sunday_reopen_quotes=s.sunday_reopen_quotes,
        )
        if not finalize_eod and final_status == ObservationDayStatus.INCOMPLETE_OBSERVATION_DAY:
            note = f"{note} | Runtime active/intraday snapshot (not yet finalized)."
        if not spread_ok:
            note = f"{note} | Max spread {s.max_spread_points:.2f} pts exceeded {self.tracker.config.max_allowed_spread_points} pts."
        if s.mixed_provenance:
            note = f"{note} | Mixed intraday provenance detected; excluded from valid day qualification."

        return ObservationDailySummary(
            calendar_date_utc=s.calendar_date_utc,
            observation_day_index=s.observation_day_index,
            calendar_day_number=s.calendar_day_number,
            status=final_status,
            feed_status=s.feed_status,
            valid_quotes_count=s.valid_quotes_count,
            m1_candles_count=s.m1_candles_count,
            m15_candles_count=s.m15_candles_count,
            h1_candles_count=s.h1_candles_count,
            signals_generated=s.signals_generated,
            accepted_trades=s.accepted_trades,
            rejected_trades=s.rejected_trades,
            rejection_reasons=list(s.rejection_reasons),
            open_positions_count=s.open_positions_count,
            closed_positions_count=s.closed_positions_count,
            realized_pnl=round(s.realized_pnl, 2),
            unrealized_pnl=round(s.unrealized_pnl, 2),
            daily_drawdown_usd=round(s.daily_drawdown_usd, 2),
            daily_drawdown_pct=round(s.daily_drawdown_pct, 2),
            avg_spread_points=avg_sp,
            max_spread_points=round(s.max_spread_points, 2),
            total_slippage_cost=round(s.total_slippage_cost, 2),
            total_commission=round(s.total_commission, 2),
            circuit_breaker_events_count=s.circuit_breaker_events_count,
            system_errors_count=s.system_errors_count,
            data_source=self.data_source,
            is_valid_for_60d_goal=is_valid_goal,
            notes=note,
            created_at_utc=s.created_at_utc,
        )

    async def persist_current_day(self, finalize_eod: bool = False) -> ObservationDailySummary:
        """
        Thread/task-safe SQLite audit persistence for the active UTC day.
        Prevents duplicate finalization overwrite of an already-qualified valid day.
        """
        async with self._persist_lock:
            if self._state is None:
                raise RuntimeError("ObservationRuntimeManager has not been initialized.")
            date_str = self._state.calendar_date_utc

            if date_str in self._finalized_dates:
                existing = await self.tracker.get_daily_summary(date_str)
                if existing is not None:
                    return existing

            summary = self.build_summary(finalize_eod=finalize_eod)
            await self.tracker.record_daily_summary(summary)
            if finalize_eod:
                self._finalized_dates.add(date_str)
                if summary.is_valid_for_60d_goal:
                    await self.tracker.set_metadata("valid_counter_started", "true")
            return summary

    async def finalize_day(self) -> ObservationDailySummary:
        """Explicit EOD finalization of the current UTC day."""
        return await self.persist_current_day(finalize_eod=True)
