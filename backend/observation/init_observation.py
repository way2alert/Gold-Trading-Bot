"""
60-Day Paper Observation Initialization & Daily Audit CLI.
Project: XAUUSD AI TRADER v2.1
Mode: STRICT PAPER / SIMULATION ONLY

Initializes the observation calendar, validates data feed availability,
records daily telemetry, and tracks progress toward the 60 valid observation days goal.
"""
import sys
import argparse
import asyncio
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from backend.core.logger import logger
from backend.config.settings import (
    SUPPORTED_MARKET_DATA_PROVIDERS,
    resolve_market_data_provider,
)
from backend.observation.models import (
    ObservationDayStatus,
    ObservationLifecycleStatus,
    ObservationDailySummary,
    ObservationLifecycleSummary,
    PROVENANCE_SIFTINGIO_INDICATIVE_SPOT,
)
from backend.observation.tracker import ObservationLifecycleTracker

DEFAULT_DB_PATH = "data/paper_trading.db"


def inspect_live_feed_availability(cli_provider: Optional[str] = None) -> tuple[bool, str, str]:
    """
    Inspects whether a genuine, accessible XAUUSD BID/ASK data source is configured
    using the unified provider resolver.

    Returns:
        (is_available: bool, provider_name: str, detail_message: str)
    """
    resolution = resolve_market_data_provider(cli_provider=cli_provider, allow_none=False)
    return resolution.is_live_provider, resolution.provider_name, resolution.diagnostic


async def run_initialization(
    db_path: str = DEFAULT_DB_PATH,
    record_initial_day: bool = True,
    provider: Optional[str] = None,
) -> tuple[ObservationLifecycleTracker, ObservationLifecycleSummary]:
    """
    Executes the initialization of the 60-day observation campaign.
    """
    tracker = ObservationLifecycleTracker(db_path=db_path)
    await tracker.initialize()

    now_utc = datetime.now(timezone.utc)
    today_utc = now_utc.strftime("%Y-%m-%d")
    now_iso = now_utc.isoformat()

    # 1. Inspect live feed availability via shared resolver
    resolution = resolve_market_data_provider(cli_provider=provider, allow_none=False)
    is_feed_available = resolution.is_live_provider
    provider_name = resolution.provider_name
    feed_detail = resolution.diagnostic

    # 2. Store baseline observation metadata
    await tracker.set_metadata("initialization_date_utc", today_utc)
    await tracker.set_metadata("start_date_utc", today_utc)
    await tracker.set_metadata("initialized_at_utc", now_iso)
    await tracker.set_metadata("observation_mode", "STRICT_PAPER_SIMULATION")
    await tracker.set_metadata("target_valid_days", "60")
    await tracker.set_metadata("valid_counter_started", "false")
    await tracker.set_metadata("feed_availability", "AVAILABLE" if is_feed_available else "UNAVAILABLE")
    await tracker.set_metadata("feed_provider", provider_name)
    await tracker.set_metadata("feed_provenance", resolution.provenance_source)
    await tracker.set_metadata("feed_diagnostic", feed_detail)

    logger.info(
        f"[Observation] Tracker initialized at {now_iso}. Feed available: {is_feed_available} "
        f"({provider_name}, provenance={resolution.provenance_source})."
    )

    # 3. Record Day 1 calendar entry if requested (never pre-marks Day 1 valid at 0 quotes)
    if record_initial_day:
        is_closed, closed_reason = tracker.is_market_closed(today_utc)
        recorded_source = resolution.provenance_source if is_feed_available else (
            "replay" if provider_name == "replay" else "none"
        )

        if is_closed:
            day_status = ObservationDayStatus.MARKET_CLOSED_DAY
            feed_status = "MARKET_CLOSED"
            is_valid_day = False
            notes = f"MARKET CLOSED: {closed_reason}."
        elif not is_feed_available:
            day_status = ObservationDayStatus.FEED_UNAVAILABLE_DAY
            feed_status = "DISCONNECTED"
            is_valid_day = False
            notes = (
                f"INVALID — LIVE FEED UNAVAILABLE: Market scheduled open, but no genuine live "
                f"XAUUSD BID/ASK data feed configured ({feed_detail}). In accordance with strict "
                f"data integrity rules, synthetic, midpoint, and replay fallback are prohibited. "
                f"Does not count toward the 60 valid observation days."
            )
        else:
            day_status = ObservationDayStatus.INCOMPLETE_OBSERVATION_DAY
            feed_status = "DISCONNECTED"
            is_valid_day = False
            indicative_note = (
                " SIFTINGIO_INDICATIVE_SPOT is permitted ONLY for feed reliability monitoring "
                "and MUST NEVER increment the official 60-day valid observation counter."
                if recorded_source == PROVENANCE_SIFTINGIO_INDICATIVE_SPOT
                else ""
            )
            notes = (
                f"INITIALIZED ({provider_name} / {recorded_source}): Awaiting >= 5,000 valid quotes "
                f"and >= 1,200 M1 candles before day validation.{indicative_note}"
            )

        day_summary = ObservationDailySummary(
            calendar_date_utc=today_utc,
            observation_day_index=1,
            calendar_day_number=1,
            status=day_status,
            feed_status=feed_status,
            valid_quotes_count=0,
            m1_candles_count=0,
            m15_candles_count=0,
            h1_candles_count=0,
            signals_generated=0,
            accepted_trades=0,
            rejected_trades=0,
            rejection_reasons=[],
            open_positions_count=0,
            closed_positions_count=0,
            realized_pnl=0.0,
            unrealized_pnl=0.0,
            daily_drawdown_usd=0.0,
            daily_drawdown_pct=0.0,
            avg_spread_points=0.0,
            max_spread_points=0.0,
            total_slippage_cost=0.0,
            total_commission=0.0,
            circuit_breaker_events_count=0,
            system_errors_count=0,
            data_source=recorded_source,
            is_valid_for_60d_goal=is_valid_day,
            notes=notes
        )
        await tracker.record_daily_summary(day_summary)

    lifecycle = await tracker.get_lifecycle_summary()
    return tracker, lifecycle


def main():
    parser = argparse.ArgumentParser(description="Initialize 60-Day Paper Observation Tracker")
    parser.add_argument("--db-path", default=DEFAULT_DB_PATH, help="Path to SQLite database")
    parser.add_argument("--skip-initial-day", action="store_true", help="Do not record initial calendar day entry")
    parser.add_argument(
        "--provider",
        choices=list(SUPPORTED_MARKET_DATA_PROVIDERS),
        default=None,
        help="Market data provider override (takes precedence over MARKET_DATA_PROVIDER env/settings)",
    )
    args = parser.parse_args()

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        tracker, lifecycle = loop.run_until_complete(
            run_initialization(
                db_path=args.db_path,
                record_initial_day=not args.skip_initial_day,
                provider=args.provider,
            )
        )
        is_feed_available, provider, detail = inspect_live_feed_availability(cli_provider=args.provider)

        print("\n" + "=" * 70)
        print("XAUUSD AI TRADER v2.1 — 60-DAY PAPER OBSERVATION INITIALIZATION REPORT")
        print("=" * 70)
        print(f"1. Actual Initialization Date: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}")
        print(f"2. Observation Status:         {lifecycle.lifecycle_status.value}")
        print(f"3. Genuine Live Feed:          {'AVAILABLE' if is_feed_available else 'NOT AVAILABLE'} ({detail})")
        print(f"4. Valid Days Completed:       {lifecycle.valid_observation_days} / {lifecycle.target_valid_days}")
        print(f"5. Invalid Days Count:         {lifecycle.feed_unavailable_days + lifecycle.market_closed_days + lifecycle.incomplete_days}")
        print(f"   - Feed Unavailable Days:    {lifecycle.feed_unavailable_days}")
        print(f"   - Market Closed Days:       {lifecycle.market_closed_days}")
        print(f"   - Incomplete Days:          {lifecycle.incomplete_days}")
        print(f"6. 60-Day Counter Started:     {'YES' if lifecycle.valid_observation_days > 0 else 'NO (0 valid days completed)'}")
        print(f"7. Calendar Days Elapsed:      {lifecycle.calendar_days_elapsed}")
        print(f"8. Remaining Valid Days:       {lifecycle.remaining_valid_days}")
        print(f"9. Ready for Evaluation:       {'YES' if lifecycle.is_ready_for_evaluation else 'NO'}")
        print("=" * 70 + "\n")
    finally:
        loop.close()


if __name__ == "__main__":
    main()
