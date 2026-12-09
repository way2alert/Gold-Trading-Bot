"""
60-Day Paper Observation Lifecycle & Daily Monitoring Tracker.
Project: XAUUSD AI TRADER v2.1
Mode: STRICT PAPER / SIMULATION ONLY

Manages observation progress, data-quality criteria, daily audit reports,
and strict data isolation to prevent backtest/replay contamination.
"""
import aiosqlite
from contextlib import asynccontextmanager
from typing import AsyncIterator, Optional, List, Dict, Any
from datetime import date, datetime, timezone, timedelta
from pathlib import Path

from backend.core.logger import logger
from backend.storage.database import DatabaseManager
from backend.observation.models import (
    ObservationDayStatus,
    ObservationLifecycleStatus,
    ObservationConfig,
    ObservationDailySummary,
    ObservationLifecycleSummary,
    PROVENANCE_LIVE_MASSIVE,
    PROVENANCE_MT5_READ_ONLY_TICK_FEED,
    PROVENANCE_SIFTINGIO_INDICATIVE_SPOT,
    PROVENANCE_TWELVEDATA_STREAM,
    OFFICIAL_MASSIVE_ALLOWED_SOURCES,
    OFFICIAL_LIVE_ALLOWED_SOURCES,
    MONITORING_ONLY_SOURCES,
    DISALLOWED_OBSERVATION_SOURCES,
)

SQLITE_BUSY_TIMEOUT_MS = 5000

# Recognized CME/LBMA Bullion Holidays (2024-2027)
KNOWN_BULLION_HOLIDAYS = {
    "2024-01-01", "2024-03-29", "2024-12-25",
    "2025-01-01", "2025-04-18", "2025-12-25",
    "2026-01-01", "2026-04-03", "2026-12-25",
    "2027-01-01", "2027-03-26", "2027-12-25",
}

INIT_OBSERVATION_SCHEMA = """
CREATE TABLE IF NOT EXISTS observation_metadata (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS observation_daily_audit (
    calendar_date_utc TEXT PRIMARY KEY,
    observation_day_index INTEGER NOT NULL,
    calendar_day_number INTEGER NOT NULL,
    status TEXT NOT NULL,
    feed_status TEXT NOT NULL,
    valid_quotes_count INTEGER NOT NULL DEFAULT 0,
    m1_candles_count INTEGER NOT NULL DEFAULT 0,
    m15_candles_count INTEGER NOT NULL DEFAULT 0,
    h1_candles_count INTEGER NOT NULL DEFAULT 0,
    signals_generated INTEGER NOT NULL DEFAULT 0,
    accepted_trades INTEGER NOT NULL DEFAULT 0,
    rejected_trades INTEGER NOT NULL DEFAULT 0,
    rejection_reasons_json TEXT NOT NULL DEFAULT '[]',
    open_positions_count INTEGER NOT NULL DEFAULT 0,
    closed_positions_count INTEGER NOT NULL DEFAULT 0,
    realized_pnl REAL NOT NULL DEFAULT 0.0,
    unrealized_pnl REAL NOT NULL DEFAULT 0.0,
    daily_drawdown_usd REAL NOT NULL DEFAULT 0.0,
    daily_drawdown_pct REAL NOT NULL DEFAULT 0.0,
    avg_spread_points REAL NOT NULL DEFAULT 0.0,
    max_spread_points REAL NOT NULL DEFAULT 0.0,
    total_slippage_cost REAL NOT NULL DEFAULT 0.0,
    total_commission REAL NOT NULL DEFAULT 0.0,
    circuit_breaker_events_count INTEGER NOT NULL DEFAULT 0,
    system_errors_count INTEGER NOT NULL DEFAULT 0,
    data_source TEXT NOT NULL,
    is_valid_for_60d_goal INTEGER NOT NULL DEFAULT 0,
    notes TEXT,
    created_at_utc TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_obs_status ON observation_daily_audit (status);
"""


class ContaminatedObservationDataError(ValueError):
    """Raised when replay or backtest data attempts to contaminate live observation records."""
    pass


class ObservationLifecycleTracker:
    """
    Orchestrates the 60-calendar-day paper observation campaign.
    
    Hard Rules:
    1. A day is ONLY marked VALID_OBSERVATION_DAY if data quality meets minimum quote and candle counts.
    2. Weekends (Saturday, Sunday pre-22:00 UTC) and holidays are classified as MARKET_CLOSED_DAY.
    3. Feed outages or system failures do not count toward the 60-day goal.
    4. Missing data is NEVER interpreted as zero loss or successful performance.
    5. Replay/synthetic data is strictly quarantined from live observation telemetry.
    """
    def __init__(self, db_path: str, config: Optional[ObservationConfig] = None):
        self.db_path = db_path
        self.config = config or ObservationConfig()
        self._db: Optional[DatabaseManager] = None

    @asynccontextmanager
    async def _connect(self) -> AsyncIterator[aiosqlite.Connection]:
        """Opens an observation SQLite connection with PRAGMA busy_timeout = 5000 before work."""
        conn = await aiosqlite.connect(self.db_path, timeout=SQLITE_BUSY_TIMEOUT_MS / 1000.0)
        try:
            await conn.execute(f"PRAGMA busy_timeout = {SQLITE_BUSY_TIMEOUT_MS};")
            yield conn
        except Exception:
            if conn.in_transaction:
                await conn.rollback()
            raise
        finally:
            await conn.close()

    async def initialize(self) -> None:
        """Applies observation schema to SQLite database."""
        async with self._connect() as conn:
            await conn.executescript(INIT_OBSERVATION_SCHEMA)
            await conn.commit()
        logger.info(f"Initialized 60-day observation framework in '{self.db_path}'.")

    async def set_metadata(self, key: str, value: str) -> None:
        """Stores a key-value pair in observation_metadata."""
        now_utc = datetime.now(timezone.utc).isoformat()
        async with self._connect() as conn:
            await conn.execute(
                """
                INSERT INTO observation_metadata (key, value, updated_at_utc)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value = excluded.value,
                    updated_at_utc = excluded.updated_at_utc
                """,
                (key, value, now_utc)
            )
            await conn.commit()

    async def get_metadata(self, key: str) -> Optional[str]:
        """Retrieves a metadata value by key."""
        async with self._connect() as conn:
            async with conn.execute(
                "SELECT value FROM observation_metadata WHERE key = ?", (key,)
            ) as cursor:
                row = await cursor.fetchone()
                return row[0] if row else None

    async def get_all_metadata(self) -> Dict[str, str]:
        """Retrieves all key-value pairs from observation_metadata safely."""
        async with self._connect() as conn:
            async with conn.execute("SELECT key, value FROM observation_metadata") as cursor:
                rows = await cursor.fetchall()
                return {str(r[0]): str(r[1]) for r in rows}

    @staticmethod
    def _row_to_daily_summary(row: aiosqlite.Row) -> ObservationDailySummary:
        """Converts a SQLite observation_daily_audit row into an ObservationDailySummary."""
        import json
        reasons_raw = row["rejection_reasons_json"] or "[]"
        try:
            reasons = json.loads(reasons_raw)
            if not isinstance(reasons, list):
                reasons = []
        except Exception:
            reasons = []

        created_raw = row["created_at_utc"]
        try:
            created_dt = datetime.fromisoformat(created_raw)
            if created_dt.tzinfo is None:
                created_dt = created_dt.replace(tzinfo=timezone.utc)
        except Exception:
            created_dt = datetime.now(timezone.utc)

        return ObservationDailySummary(
            calendar_date_utc=str(row["calendar_date_utc"]),
            observation_day_index=int(row["observation_day_index"]),
            calendar_day_number=int(row["calendar_day_number"]),
            status=ObservationDayStatus(str(row["status"])),
            feed_status=str(row["feed_status"]),
            valid_quotes_count=int(row["valid_quotes_count"]),
            m1_candles_count=int(row["m1_candles_count"]),
            m15_candles_count=int(row["m15_candles_count"]),
            h1_candles_count=int(row["h1_candles_count"]),
            signals_generated=int(row["signals_generated"]),
            accepted_trades=int(row["accepted_trades"]),
            rejected_trades=int(row["rejected_trades"]),
            rejection_reasons=[str(x) for x in reasons],
            open_positions_count=int(row["open_positions_count"]),
            closed_positions_count=int(row["closed_positions_count"]),
            realized_pnl=float(row["realized_pnl"]),
            unrealized_pnl=float(row["unrealized_pnl"]),
            daily_drawdown_usd=float(row["daily_drawdown_usd"]),
            daily_drawdown_pct=float(row["daily_drawdown_pct"]),
            avg_spread_points=float(row["avg_spread_points"]),
            max_spread_points=float(row["max_spread_points"]),
            total_slippage_cost=float(row["total_slippage_cost"]),
            total_commission=float(row["total_commission"]),
            circuit_breaker_events_count=int(row["circuit_breaker_events_count"]),
            system_errors_count=int(row["system_errors_count"]),
            data_source=str(row["data_source"]),
            is_valid_for_60d_goal=bool(row["is_valid_for_60d_goal"]),
            notes=row["notes"],
            created_at_utc=created_dt,
        )

    async def get_daily_summary(self, calendar_date_utc: str) -> Optional[ObservationDailySummary]:
        """Retrieves a persisted daily audit record by strict UTC calendar date."""
        self.parse_strict_utc_date(calendar_date_utc)
        async with self._connect() as conn:
            conn.row_factory = aiosqlite.Row
            async with conn.execute(
                "SELECT * FROM observation_daily_audit WHERE calendar_date_utc = ?",
                (calendar_date_utc,),
            ) as cursor:
                row = await cursor.fetchone()
                return self._row_to_daily_summary(row) if row is not None else None

    async def list_daily_summaries(self, limit: int = 90) -> list[ObservationDailySummary]:
        """Retrieves recorded daily audit rows ordered by most recent UTC date first."""
        safe_limit = max(1, min(int(limit), 365))
        async with self._connect() as conn:
            conn.row_factory = aiosqlite.Row
            async with conn.execute(
                "SELECT * FROM observation_daily_audit ORDER BY calendar_date_utc DESC LIMIT ?",
                (safe_limit,),
            ) as cursor:
                rows = await cursor.fetchall()
                return [self._row_to_daily_summary(r) for r in rows]

    @classmethod
    def parse_strict_utc_date(cls, date_str: str) -> date:
        """
        Strictly parses a canonical YYYY-MM-DD UTC calendar date string.
        Rejects non-strings, malformed formats, and impossible calendar dates.
        """
        if not isinstance(date_str, str) or len(date_str) != 10:
            raise ValueError(
                f"Invalid UTC calendar date '{date_str}': expected strict YYYY-MM-DD format."
            )
        try:
            parsed = date.fromisoformat(date_str)
        except ValueError as exc:
            raise ValueError(
                f"Invalid UTC calendar date '{date_str}': not a valid calendar date."
            ) from exc
        if parsed.isoformat() != date_str:
            raise ValueError(
                f"Invalid UTC calendar date '{date_str}': expected canonical YYYY-MM-DD format."
            )
        return parsed

    @classmethod
    def is_sunday_reopen_window(cls, timestamp_utc: datetime) -> bool:
        """Returns True if timestamp_utc falls in the Sunday >= 22:00 UTC session reopen window."""
        ts = timestamp_utc.astimezone(timezone.utc) if timestamp_utc.tzinfo else timestamp_utc.replace(tzinfo=timezone.utc)
        return ts.weekday() == 6 and ts.hour >= 22

    @classmethod
    def is_market_closed(
        cls,
        date_str: str,
        timestamp_utc: Optional[datetime] = None,
    ) -> tuple[bool, str]:
        """
        Checks if a given UTC calendar date (YYYY-MM-DD) or UTC timestamp falls
        within scheduled market closure (Saturday, Sunday pre-22:00 UTC, or bullion holiday).
        Raises ValueError for malformed or impossible calendar dates.
        """
        dt = cls.parse_strict_utc_date(date_str)

        weekday = dt.weekday()  # Monday = 0, Sunday = 6
        if weekday == 5:  # Saturday
            return True, "Saturday weekend closure"
        if date_str in KNOWN_BULLION_HOLIDAYS:
            return True, f"Bullion market holiday ({date_str})"
        if weekday == 6:  # Sunday
            if timestamp_utc is not None and cls.is_sunday_reopen_window(timestamp_utc):
                return False, "Sunday session reopened (22:00-23:59 UTC partial session)"
            return True, "Sunday pre-open closure (opens 22:00 UTC)"

        return False, "Market scheduled open"

    @classmethod
    def build_utc_session_note(
        cls,
        calendar_date_utc: str,
        status: ObservationDayStatus,
        data_source: str,
        sunday_reopen_active: bool = False,
        sunday_reopen_quotes: int = 0,
    ) -> str:
        """Builds deterministic audit note documenting UTC attribution and Sunday 22:00 UTC reopen."""
        dt = cls.parse_strict_utc_date(calendar_date_utc)
        parts: list[str] = [f"UTC Day {calendar_date_utc} [{status.value}]"]
        if dt.weekday() == 6:
            if sunday_reopen_active:
                parts.append(
                    f"Sunday 22:00 UTC session reopen active ({sunday_reopen_quotes} post-22:00 UTC quotes); "
                    f"partial Sunday session never qualifies as VALID_OBSERVATION_DAY."
                )
            else:
                parts.append("Sunday pre-22:00 UTC closure window (market scheduled to reopen 22:00 UTC).")

        if data_source == PROVENANCE_SIFTINGIO_INDICATIVE_SPOT:
            parts.append(
                "Source SIFTINGIO_INDICATIVE_SPOT: feed reliability monitoring only; excluded from official 60-day counter."
            )
        return " | ".join(parts)

    def classify_day_status(
        self,
        calendar_date_utc: str,
        valid_quotes: int,
        m1_candles: int,
        h1_candles: int,
        system_errors: int,
        is_interrupted: bool = False,
        sunday_reopen_active: bool = False,
    ) -> ObservationDayStatus:
        """
        Applies rigorous deterministic data-quality classification to a UTC daily record.
        Never lowers daily thresholds and never classifies a partial Sunday session as valid.
        Raises ValueError for malformed calendar dates.
        """
        dt = self.parse_strict_utc_date(calendar_date_utc)
        is_closed, _reason = self.is_market_closed(calendar_date_utc)
        weekday = dt.weekday()

        if weekday == 6:
            if system_errors > 0 and sunday_reopen_active:
                return ObservationDayStatus.SYSTEM_FAILURE_DAY
            if sunday_reopen_active:
                # Partial Sunday 22:00-23:59 UTC session: track as incomplete (max ~2h, never valid day)
                return ObservationDayStatus.INCOMPLETE_OBSERVATION_DAY
            return ObservationDayStatus.MARKET_CLOSED_DAY

        if is_closed:
            return ObservationDayStatus.MARKET_CLOSED_DAY

        if system_errors > 0:
            return ObservationDayStatus.SYSTEM_FAILURE_DAY

        if valid_quotes < 100:
            return ObservationDayStatus.FEED_UNAVAILABLE_DAY

        if (
            is_interrupted
            or valid_quotes < self.config.min_valid_quotes_per_day
            or m1_candles < self.config.min_m1_candles_per_day
            or h1_candles < self.config.min_h1_candles_per_day
        ):
            return ObservationDayStatus.INCOMPLETE_OBSERVATION_DAY

        return ObservationDayStatus.VALID_OBSERVATION_DAY

    def _official_allowed_sources(self) -> frozenset[str]:
        """Returns the strict positive allowlist permitted for official 60d counting."""
        if getattr(self.config, "allow_mt5_readonly_feed", False):
            return frozenset({PROVENANCE_LIVE_MASSIVE, PROVENANCE_MT5_READ_ONLY_TICK_FEED})
        return OFFICIAL_MASSIVE_ALLOWED_SOURCES

    def validate_observation_provenance(self, summary: ObservationDailySummary) -> None:
        """
        Enforces strict calendar date format, positive official provenance allowlist,
        threshold consistency, and approved official counter policy:

        - SIFTINGIO_INDICATIVE_SPOT is permitted ONLY for non-counting feed reliability monitoring.
        - SIFTINGIO_INDICATIVE_SPOT and MT5 feeds MUST NEVER increment the official 60-day counter.
        - Preserve provenance verbatim (never relabel SiftingIO as live_massive).
        - is_valid_for_60d_goal cannot contradict day status or quality thresholds.
        - Reject malformed dates, replay, historical, simulated, synthetic, none, empty, and unknown provenance.
        """
        try:
            self.parse_strict_utc_date(summary.calendar_date_utc)
        except ValueError as exc:
            raise ContaminatedObservationDataError(str(exc)) from exc

        src = (summary.data_source or "").strip()
        src_lower = src.lower()

        # Bi-directional invariant: valid counter flag and VALID_OBSERVATION_DAY status must agree
        if summary.is_valid_for_60d_goal and summary.status != ObservationDayStatus.VALID_OBSERVATION_DAY:
            raise ContaminatedObservationDataError(
                f"Invalid observation status '{summary.status.value}' cannot count toward 60-day goal "
                f"(Date: {summary.calendar_date_utc})."
            )
        if summary.status == ObservationDayStatus.VALID_OBSERVATION_DAY and not summary.is_valid_for_60d_goal:
            raise ContaminatedObservationDataError(
                f"Contradictory daily record: status is VALID_OBSERVATION_DAY while "
                f"is_valid_for_60d_goal=False (Date: {summary.calendar_date_utc})."
            )

        claims_valid_day = summary.is_valid_for_60d_goal or (
            summary.status == ObservationDayStatus.VALID_OBSERVATION_DAY
        )
        if not claims_valid_day:
            return

        # Approved permanent policy: SIFTINGIO_INDICATIVE_SPOT is monitoring-only and NEVER counts toward 60 days
        if src in MONITORING_ONLY_SOURCES or src == PROVENANCE_SIFTINGIO_INDICATIVE_SPOT:
            raise ContaminatedObservationDataError(
                "Approved policy violation: 'SIFTINGIO_INDICATIVE_SPOT' is permitted ONLY for feed "
                "reliability monitoring and MUST NEVER increment the official 60-day valid observation counter."
            )

        mt5_explicitly_allowed = (
            getattr(self.config, "allow_mt5_readonly_feed", False)
            and src == PROVENANCE_MT5_READ_ONLY_TICK_FEED
        )
        if ("mt5" in src_lower and not mt5_explicitly_allowed) or src_lower in DISALLOWED_OBSERVATION_SOURCES:
            raise ContaminatedObservationDataError(
                f"Contamination attempt: Non-official data source '{summary.data_source}' "
                f"cannot claim VALID_OBSERVATION_DAY or count toward the 60-day goal "
                f"(Date: {summary.calendar_date_utc})."
            )

        # Positive allowlist check (fails closed for any unapproved or unknown provenance)
        allowed_official = self._official_allowed_sources()
        if src not in allowed_official:
            raise ContaminatedObservationDataError(
                f"Contamination attempt: Provenance '{summary.data_source}' is not in official "
                f"allowlist {sorted(allowed_official)} (Date: {summary.calendar_date_utc})."
            )

        # Threshold & market-open safeguard: prevent invalid day metrics from falsely claiming VALID_OBSERVATION_DAY
        is_closed, closed_reason = self.is_market_closed(summary.calendar_date_utc)
        if is_closed:
            raise ContaminatedObservationDataError(
                f"Closed market calendar day '{summary.calendar_date_utc}' ({closed_reason}) "
                f"cannot count as VALID_OBSERVATION_DAY."
            )
        if (
            summary.system_errors_count > 0
            or summary.valid_quotes_count < self.config.min_valid_quotes_per_day
            or summary.m1_candles_count < self.config.min_m1_candles_per_day
            or summary.h1_candles_count < self.config.min_h1_candles_per_day
        ):
            raise ContaminatedObservationDataError(
                f"Daily thresholds not met for VALID_OBSERVATION_DAY on {summary.calendar_date_utc} "
                f"(quotes={summary.valid_quotes_count}/{self.config.min_valid_quotes_per_day}, "
                f"m1={summary.m1_candles_count}/{self.config.min_m1_candles_per_day}, "
                f"h1={summary.h1_candles_count}/{self.config.min_h1_candles_per_day}, "
                f"errors={summary.system_errors_count})."
            )

    async def record_daily_summary(self, summary: ObservationDailySummary) -> None:
        """
        Validates data provenance and records a daily monitoring entry.
        On conflict for calendar_date_utc, updates all mutable daily metrics while
        preserving immutable day identifiers and original created_at_utc timestamp.
        """
        # Strict provenance quarantine & official counter policy enforcement
        self.validate_observation_provenance(summary)

        import json
        async with self._connect() as conn:
            await conn.execute(
                """
                INSERT INTO observation_daily_audit (
                    calendar_date_utc, observation_day_index, calendar_day_number,
                    status, feed_status, valid_quotes_count, m1_candles_count,
                    m15_candles_count, h1_candles_count, signals_generated,
                    accepted_trades, rejected_trades, rejection_reasons_json,
                    open_positions_count, closed_positions_count, realized_pnl,
                    unrealized_pnl, daily_drawdown_usd, daily_drawdown_pct,
                    avg_spread_points, max_spread_points, total_slippage_cost,
                    total_commission, circuit_breaker_events_count, system_errors_count,
                    data_source, is_valid_for_60d_goal, notes, created_at_utc
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(calendar_date_utc) DO UPDATE SET
                    status = excluded.status,
                    feed_status = excluded.feed_status,
                    valid_quotes_count = excluded.valid_quotes_count,
                    m1_candles_count = excluded.m1_candles_count,
                    m15_candles_count = excluded.m15_candles_count,
                    h1_candles_count = excluded.h1_candles_count,
                    signals_generated = excluded.signals_generated,
                    accepted_trades = excluded.accepted_trades,
                    rejected_trades = excluded.rejected_trades,
                    rejection_reasons_json = excluded.rejection_reasons_json,
                    open_positions_count = excluded.open_positions_count,
                    closed_positions_count = excluded.closed_positions_count,
                    realized_pnl = excluded.realized_pnl,
                    unrealized_pnl = excluded.unrealized_pnl,
                    daily_drawdown_usd = excluded.daily_drawdown_usd,
                    daily_drawdown_pct = excluded.daily_drawdown_pct,
                    avg_spread_points = excluded.avg_spread_points,
                    max_spread_points = excluded.max_spread_points,
                    total_slippage_cost = excluded.total_slippage_cost,
                    total_commission = excluded.total_commission,
                    circuit_breaker_events_count = excluded.circuit_breaker_events_count,
                    system_errors_count = excluded.system_errors_count,
                    data_source = excluded.data_source,
                    is_valid_for_60d_goal = excluded.is_valid_for_60d_goal,
                    notes = excluded.notes
                """,
                (
                    summary.calendar_date_utc, summary.observation_day_index, summary.calendar_day_number,
                    summary.status.value, summary.feed_status, summary.valid_quotes_count,
                    summary.m1_candles_count, summary.m15_candles_count, summary.h1_candles_count,
                    summary.signals_generated, summary.accepted_trades, summary.rejected_trades,
                    json.dumps(summary.rejection_reasons), summary.open_positions_count,
                    summary.closed_positions_count, summary.realized_pnl, summary.unrealized_pnl,
                    summary.daily_drawdown_usd, summary.daily_drawdown_pct, summary.avg_spread_points,
                    summary.max_spread_points, summary.total_slippage_cost, summary.total_commission,
                    summary.circuit_breaker_events_count, summary.system_errors_count,
                    summary.data_source, 1 if summary.is_valid_for_60d_goal else 0, summary.notes,
                    summary.created_at_utc.isoformat()
                )
            )
            await conn.commit()
            logger.info(
                f"[ObservationTracker] Daily summary recorded for {summary.calendar_date_utc}: "
                f"Status={summary.status.value}, Valid={summary.is_valid_for_60d_goal}."
            )

    async def get_lifecycle_summary(self) -> ObservationLifecycleSummary:
        """
        Calculates aggregate observation progress and completion readiness
        using a strict positive official provenance allowlist.
        Monitoring-only rows (e.g. SIFTINGIO_INDICATIVE_SPOT) and non-official
        sources are excluded from all official lifecycle metrics.
        """
        async with self._connect() as conn:
            conn.row_factory = aiosqlite.Row
            async with conn.execute(
                "SELECT status, data_source, is_valid_for_60d_goal, accepted_trades, realized_pnl FROM observation_daily_audit"
            ) as cursor:
                rows = await cursor.fetchall()

        allowed_official = self._official_allowed_sources()
        non_feed_outage_statuses = (
            ObservationDayStatus.MARKET_CLOSED_DAY.value,
            ObservationDayStatus.FEED_UNAVAILABLE_DAY.value,
            ObservationDayStatus.SYSTEM_FAILURE_DAY.value,
        )

        valid_days = 0
        calendar_days = 0
        market_closed = 0
        feed_unavail = 0
        incomplete = 0
        system_failure = 0
        total_trades = 0
        total_pnl = 0.0

        for r in rows:
            src = (r["data_source"] or "").strip()
            status = r["status"]
            is_official = src in allowed_official
            is_campaign_non_feed = (src == "none" and status in non_feed_outage_statuses)

            if not is_official and not is_campaign_non_feed:
                continue

            calendar_days += 1
            if status == ObservationDayStatus.MARKET_CLOSED_DAY.value:
                market_closed += 1
            elif status == ObservationDayStatus.FEED_UNAVAILABLE_DAY.value:
                feed_unavail += 1
            elif status == ObservationDayStatus.SYSTEM_FAILURE_DAY.value:
                system_failure += 1
            elif status == ObservationDayStatus.INCOMPLETE_OBSERVATION_DAY.value and is_official:
                incomplete += 1

            if (
                is_official
                and r["is_valid_for_60d_goal"]
                and status == ObservationDayStatus.VALID_OBSERVATION_DAY.value
            ):
                valid_days += 1

            if is_official:
                total_trades += int(r["accepted_trades"])
                total_pnl += float(r["realized_pnl"])

        remaining = max(0, self.config.target_valid_days - valid_days)
        progress = round((valid_days / self.config.target_valid_days) * 100.0, 2)

        if valid_days >= self.config.target_valid_days:
            lifecycle_status = ObservationLifecycleStatus.COMPLETED
            is_ready = True
        elif valid_days > 0:
            lifecycle_status = ObservationLifecycleStatus.IN_PROGRESS
            is_ready = False
        else:
            lifecycle_status = ObservationLifecycleStatus.PREPARATION_ONLY
            is_ready = False

        return ObservationLifecycleSummary(
            lifecycle_status=lifecycle_status,
            target_valid_days=self.config.target_valid_days,
            valid_observation_days=valid_days,
            calendar_days_elapsed=calendar_days,
            market_closed_days=market_closed,
            feed_unavailable_days=feed_unavail,
            incomplete_days=incomplete,
            system_failure_days=system_failure,
            remaining_valid_days=remaining,
            progress_percentage=progress,
            total_accepted_trades=total_trades,
            total_realized_pnl=round(total_pnl, 2),
            is_ready_for_evaluation=is_ready
        )

    def format_daily_markdown(self, summary: ObservationDailySummary) -> str:
        """Formats the mandatory 14 monitoring dimensions into structured Markdown."""
        source_desc = summary.data_source
        if summary.data_source == PROVENANCE_SIFTINGIO_INDICATIVE_SPOT:
            source_desc = f"{summary.data_source} (Indicative Spot Reference — Not Broker-Executable)"

        return (
            f"### DAILY OBSERVATION REPORT — DAY {summary.observation_day_index} ({summary.calendar_date_utc})\n"
            f"- **Status Classification:** `{summary.status.value}` (Counts Toward 60-Day Goal: `{'YES' if summary.is_valid_for_60d_goal else 'NO'}`)\n"
            f"- **1. Date & Observation Day:** `{summary.calendar_date_utc}` | Day `{summary.observation_day_index}` (Calendar Day `{summary.calendar_day_number}`)\n"
            f"- **2. Feed Status:** `{summary.feed_status}` | Source: `{source_desc}`\n"
            f"- **3. Valid Quotes Received:** `{summary.valid_quotes_count:,}`\n"
            f"- **4. Completed Candle Formations:** M1: `{summary.m1_candles_count:,}` | M15: `{summary.m15_candles_count:,}` | H1: `{summary.h1_candles_count:,}`\n"
            f"- **5. Strategy Signals Generated:** `{summary.signals_generated}`\n"
            f"- **6. Accepted Trades:** `{summary.accepted_trades}`\n"
            f"- **7. Rejected Trades & Reasons:** `{summary.rejected_trades}` {summary.rejection_reasons if summary.rejection_reasons else '(None)'}\n"
            f"- **8. Open & Closed Positions:** Open: `{summary.open_positions_count}` | Closed: `{summary.closed_positions_count}`\n"
            f"- **9. Realized & Unrealized PnL:** Realized: `$+`{summary.realized_pnl:.2f} | Unrealized: `$+`{summary.unrealized_pnl:.2f}\n"
            f"- **10. Daily Drawdown:** Max Drawdown: `${summary.daily_drawdown_usd:.2f}` (`{summary.daily_drawdown_pct:.2f}%`)\n"
            f"- **11. Spread Statistics:** Average: `{summary.avg_spread_points:.1f} pts` (${summary.avg_spread_points*0.01:.2f}) | Max: `{summary.max_spread_points:.1f} pts`\n"
            f"- **12. Friction Incurred:** Slippage: `${summary.total_slippage_cost:.2f}` | Commission: `${summary.total_commission:.2f}`\n"
            f"- **13. Circuit Breaker Events:** `{summary.circuit_breaker_events_count}`\n"
            f"- **14. System Errors & Recoveries:** `{summary.system_errors_count}`\n"
            f"- **Notes:** {summary.notes or 'None'}\n"
        )
