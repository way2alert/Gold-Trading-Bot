"""
Unit tests for 60-Day Paper Observation Lifecycle Tracker.
Project: XAUUSD AI TRADER v2.1
Mode: STRICT PAPER / SIMULATION ONLY
"""
import pytest
from datetime import datetime, timezone
from backend.observation.models import (
    ObservationDayStatus,
    ObservationLifecycleStatus,
    ObservationConfig,
    ObservationDailySummary
)
from backend.observation.tracker import (
    ObservationLifecycleTracker,
    ContaminatedObservationDataError
)


@pytest.mark.asyncio
async def test_observation_tracker_initialization(tmp_path):
    test_db = str(tmp_path / "obs_test.db")
    tracker = ObservationLifecycleTracker(db_path=test_db)
    await tracker.initialize()

    lifecycle = await tracker.get_lifecycle_summary()
    assert lifecycle.lifecycle_status == ObservationLifecycleStatus.PREPARATION_ONLY
    assert lifecycle.target_valid_days == 60
    assert lifecycle.valid_observation_days == 0
    assert lifecycle.remaining_valid_days == 60
    assert lifecycle.progress_percentage == 0.0


def test_market_closed_classification():
    tracker = ObservationLifecycleTracker("dummy.db")

    # Saturday
    is_closed, reason = tracker.is_market_closed("2026-11-28")
    assert is_closed is True
    assert "Saturday" in reason

    # Sunday
    is_closed, reason = tracker.is_market_closed("2026-11-29")
    assert is_closed is True
    assert "Sunday" in reason

    # Good Friday holiday
    is_closed, reason = tracker.is_market_closed("2026-04-03")
    assert is_closed is True
    assert "holiday" in reason.lower()

    # Normal Tuesday
    is_closed, reason = tracker.is_market_closed("2026-11-24")
    assert is_closed is False


def test_day_quality_classification():
    tracker = ObservationLifecycleTracker("dummy.db")

    # 1. Saturday -> Market Closed
    status = tracker.classify_day_status(
        calendar_date_utc="2026-11-28", valid_quotes=10000,
        m1_candles=1440, h1_candles=24, system_errors=0
    )
    assert status == ObservationDayStatus.MARKET_CLOSED_DAY

    # 2. Weekday with system error -> System Failure
    status = tracker.classify_day_status(
        calendar_date_utc="2026-11-25", valid_quotes=10000,
        m1_candles=1440, h1_candles=24, system_errors=1
    )
    assert status == ObservationDayStatus.SYSTEM_FAILURE_DAY

    # 3. Weekday with zero quotes -> Feed Unavailable
    status = tracker.classify_day_status(
        calendar_date_utc="2026-11-25", valid_quotes=20,
        m1_candles=0, h1_candles=0, system_errors=0
    )
    assert status == ObservationDayStatus.FEED_UNAVAILABLE_DAY

    # 4. Weekday with partial quotes (< 5000) -> Incomplete
    status = tracker.classify_day_status(
        calendar_date_utc="2026-11-25", valid_quotes=3000,
        m1_candles=600, h1_candles=10, system_errors=0
    )
    assert status == ObservationDayStatus.INCOMPLETE_OBSERVATION_DAY

    # 5. Weekday fully meeting thresholds -> Valid Observation Day
    status = tracker.classify_day_status(
        calendar_date_utc="2026-11-25", valid_quotes=25000,
        m1_candles=1400, h1_candles=24, system_errors=0
    )
    assert status == ObservationDayStatus.VALID_OBSERVATION_DAY


@pytest.mark.asyncio
async def test_replay_contamination_protection(tmp_path):
    test_db = str(tmp_path / "contamination.db")
    tracker = ObservationLifecycleTracker(db_path=test_db)
    await tracker.initialize()

    # Attempt to record replay data claiming to be a valid live observation day
    replay_summary = ObservationDailySummary(
        calendar_date_utc="2026-11-25",
        observation_day_index=1,
        calendar_day_number=1,
        status=ObservationDayStatus.VALID_OBSERVATION_DAY,
        feed_status="ONLINE",
        valid_quotes_count=20000,
        m1_candles_count=1400,
        m15_candles_count=96,
        h1_candles_count=24,
        data_source="replay",  # Non-live source
        is_valid_for_60d_goal=True  # Illegitimately claiming to count toward 60 days
    )

    with pytest.raises(ContaminatedObservationDataError):
        await tracker.record_daily_summary(replay_summary)


@pytest.mark.asyncio
async def test_daily_summary_persistence_and_progress(tmp_path):
    test_db = str(tmp_path / "progress.db")
    tracker = ObservationLifecycleTracker(db_path=test_db)
    await tracker.initialize()

    # Record 1 valid day
    day1 = ObservationDailySummary(
        calendar_date_utc="2026-11-25",
        observation_day_index=1,
        calendar_day_number=1,
        status=ObservationDayStatus.VALID_OBSERVATION_DAY,
        feed_status="ONLINE",
        valid_quotes_count=22000,
        m1_candles_count=1380,
        m15_candles_count=92,
        h1_candles_count=23,
        signals_generated=2,
        accepted_trades=1,
        rejected_trades=1,
        rejection_reasons=["Consecutive loss limit reached"],
        realized_pnl=85.50,
        avg_spread_points=24.5,
        max_spread_points=42.0,
        data_source="live_massive",
        is_valid_for_60d_goal=True
    )
    await tracker.record_daily_summary(day1)

    lifecycle = await tracker.get_lifecycle_summary()
    assert lifecycle.valid_observation_days == 1
    assert lifecycle.calendar_days_elapsed == 1
    assert lifecycle.remaining_valid_days == 59
    assert lifecycle.progress_percentage == pytest.approx(1.67, abs=0.01)
    assert lifecycle.total_accepted_trades == 1
    assert lifecycle.total_realized_pnl == 85.50

    md = tracker.format_daily_markdown(day1)
    assert "DAILY OBSERVATION REPORT — DAY 1" in md
    assert "VALID_OBSERVATION_DAY" in md
    assert "Consecutive loss limit reached" in md


@pytest.mark.asyncio
async def test_tracker_metadata_and_invalid_feed_lifecycle(tmp_path):
    test_db = str(tmp_path / "metadata_test.db")
    tracker = ObservationLifecycleTracker(db_path=test_db)
    await tracker.initialize()

    # Test metadata
    await tracker.set_metadata("start_date_utc", "2026-11-30")
    val = await tracker.get_metadata("start_date_utc")
    assert val == "2026-11-30"

    missing = await tracker.get_metadata("non_existent_key")
    assert missing is None

    # Record an invalid day (Feed Unavailable)
    feed_unavail_day = ObservationDailySummary(
        calendar_date_utc="2026-11-30",
        observation_day_index=1,
        calendar_day_number=1,
        status=ObservationDayStatus.FEED_UNAVAILABLE_DAY,
        feed_status="DISCONNECTED",
        valid_quotes_count=0,
        m1_candles_count=0,
        m15_candles_count=0,
        h1_candles_count=0,
        data_source="none",
        is_valid_for_60d_goal=False,
        notes="Market open but no genuine live feed configured."
    )
    await tracker.record_daily_summary(feed_unavail_day)

    lifecycle = await tracker.get_lifecycle_summary()
    assert lifecycle.valid_observation_days == 0
    assert lifecycle.calendar_days_elapsed == 1
    assert lifecycle.feed_unavailable_days == 1
    assert lifecycle.remaining_valid_days == 60
    assert lifecycle.progress_percentage == 0.0
    # Must remain PREPARATION_ONLY until first valid day completes
    assert lifecycle.lifecycle_status == ObservationLifecycleStatus.PREPARATION_ONLY
    assert lifecycle.is_ready_for_evaluation is False
