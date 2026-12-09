"""
Phase 3D Offline Tests: UTC Midnight Rollover, Sunday 22:00 UTC Transition & Closures.
Project: XAUUSD AI TRADER v2.1
Mode: STRICT PAPER / SIMULATION ONLY (Isolated tmp_path DBs, Deterministic Timestamps)
"""
from datetime import datetime, timedelta, timezone

import pytest

from backend.core.types import CandleTimeframe, FeedStatus, PriceQuote
from backend.market_data.massive_adapter import MassiveForexAdapter
from backend.market_data.mt5_adapter import MT5ReadOnlyQuoteAdapter
from backend.observation.models import (
    ObservationConfig,
    ObservationDayStatus,
    PROVENANCE_LIVE_MASSIVE,
    PROVENANCE_MT5_READ_ONLY_TICK_FEED,
)
from backend.observation.runtime import ObservationRuntimeManager
from backend.observation.tracker import ObservationLifecycleTracker


@pytest.mark.asyncio
async def test_phase3d_utc_midnight_rollover_finalization_and_restart_preservation(tmp_path):
    """
    Tests 2026-12-01 (Tuesday) accumulating full Massive thresholds -> 2026-12-02 00:00 UTC rollover:
    - Finalizes Day 1 once as VALID_OBSERVATION_DAY (1/60)
    - Initializes Day 2 cleanly with reset intraday counters
    - Duplicate rollover/finalize calls never double-count or overwrite Day 1
    - Restart on Day 2 preserves Day 1 finalized status and Day 2 metrics
    """
    db_file = str(tmp_path / "phase3d_rollover.db")
    tracker = ObservationLifecycleTracker(db_path=db_file)
    provider = MassiveForexAdapter(api_key="dummy-m-3d")
    runtime = ObservationRuntimeManager(tracker=tracker, provider=provider)

    t_day1 = datetime(2026, 12, 1, 10, 0, 0, tzinfo=timezone.utc)
    await runtime.initialize(now_utc=t_day1, feed_status=FeedStatus.ONLINE)

    for i in range(5200):
        q = PriceQuote(
            symbol="XAUUSD",
            bid=3650.00 + (i % 10) * 0.01,
            ask=3650.30 + (i % 10) * 0.01,
            timestamp_utc=t_day1 + timedelta(seconds=i),
            provider_timestamp_utc=t_day1 + timedelta(seconds=i),
            source="massive_ws",
            feed_status=FeedStatus.ONLINE,
        )
        runtime.record_validated_quote(q)
    for _ in range(1250):
        runtime.record_closed_candle(CandleTimeframe.M1)
    for _ in range(21):
        runtime.record_closed_candle(CandleTimeframe.H1)

    # Cross midnight UTC to 2026-12-02 00:00:05 UTC
    t_day2 = datetime(2026, 12, 2, 0, 0, 5, tzinfo=timezone.utc)
    rolled = await runtime.handle_time_progression(t_day2, current_feed_status=FeedStatus.ONLINE)
    assert rolled is not None
    assert rolled.calendar_date_utc == "2026-12-01"
    assert rolled.status == ObservationDayStatus.VALID_OBSERVATION_DAY
    assert rolled.is_valid_for_60d_goal is True
    assert "2026-12-01" in runtime.finalized_dates

    # New day counters reset cleanly
    assert runtime.current_date_utc == "2026-12-02"
    snap2 = runtime.get_current_snapshot()
    assert snap2["valid_quotes_count"] == 0
    assert snap2["m1_candles_count"] == 0
    assert snap2["observation_day_index"] == 2
    assert snap2["calendar_day_number"] == 2

    # Record 1 quote on Day 2 then verify duplicate rollover doesn't re-finalize Day 1
    runtime.record_validated_quote(
        PriceQuote(
            symbol="XAUUSD",
            bid=3652.00,
            ask=3652.30,
            timestamp_utc=t_day2,
            provider_timestamp_utc=t_day2,
            source="massive_ws",
            feed_status=FeedStatus.ONLINE,
        )
    )
    assert await runtime.handle_time_progression(t_day2 + timedelta(minutes=1)) is None
    await runtime.persist_current_day(finalize_eod=False)

    # Restart on Day 2 preserves Day 1 valid + Day 2 intraday count
    runtime_restarted = ObservationRuntimeManager(tracker=tracker, provider=provider)
    await runtime_restarted.initialize(now_utc=t_day2 + timedelta(minutes=2), feed_status=FeedStatus.ONLINE)
    assert "2026-12-01" in runtime_restarted.finalized_dates
    assert runtime_restarted.current_date_utc == "2026-12-02"
    assert runtime_restarted.get_current_snapshot()["valid_quotes_count"] == 1

    lifecycle = await tracker.get_lifecycle_summary()
    assert lifecycle.valid_observation_days == 1
    assert lifecycle.calendar_days_elapsed == 2


@pytest.mark.asyncio
async def test_phase3d_sunday_2200_utc_partial_session_and_restart_continuity(tmp_path):
    """
    Tests Sunday 2026-11-29:
    - At 21:59 UTC: market closed (MARKET_CLOSED_DAY)
    - At 22:00 UTC: partial session transition persisted (INCOMPLETE_OBSERVATION_DAY)
    - Survives restart on Sunday 22:30 UTC without losing sunday_reopen_active
    - At Monday 00:00 UTC rollover: Sunday finalizes INCOMPLETE_OBSERVATION_DAY, never VALID_OBSERVATION_DAY
    """
    db_file = str(tmp_path / "phase3d_sunday.db")
    tracker = ObservationLifecycleTracker(db_path=db_file)
    provider = MassiveForexAdapter(api_key="dummy-m-sun")
    runtime = ObservationRuntimeManager(tracker=tracker, provider=provider)

    sun_pre = datetime(2026, 11, 29, 21, 59, 0, tzinfo=timezone.utc)
    s_init = await runtime.initialize(now_utc=sun_pre, feed_status=FeedStatus.DISCONNECTED)
    assert s_init.status == ObservationDayStatus.MARKET_CLOSED_DAY
    assert runtime.get_current_snapshot()["sunday_reopen_active"] is False

    # Cross 22:00 UTC Sunday reopen
    sun_open = datetime(2026, 11, 29, 22, 0, 5, tzinfo=timezone.utc)
    await runtime.handle_time_progression(sun_open, current_feed_status=FeedStatus.ONLINE)
    runtime.update_feed_status(FeedStatus.ONLINE)
    for _ in range(100):
        runtime.record_validated_quote(
            PriceQuote(
                symbol="XAUUSD",
                bid=3640.00,
                ask=3640.30,
                timestamp_utc=sun_open,
                provider_timestamp_utc=sun_open,
                source="massive_ws",
                feed_status=FeedStatus.ONLINE,
            )
        )
    mid_sun = await runtime.persist_current_day(finalize_eod=False)
    assert mid_sun.status == ObservationDayStatus.INCOMPLETE_OBSERVATION_DAY
    assert mid_sun.is_valid_for_60d_goal is False
    assert "Sunday 22:00 UTC session reopen active (100 post-22:00 UTC quotes)" in (mid_sun.notes or "")

    # Restart at 22:30 UTC restores Sunday partial-session state cleanly
    sun_late = datetime(2026, 11, 29, 22, 30, 0, tzinfo=timezone.utc)
    runtime2 = ObservationRuntimeManager(tracker=tracker, provider=provider)
    await runtime2.initialize(now_utc=sun_late, feed_status=FeedStatus.ONLINE)
    assert runtime2.get_current_snapshot()["sunday_reopen_active"] is True
    assert runtime2.get_current_snapshot()["sunday_reopen_quotes"] == 100

    # Rollover into Monday 2026-11-30 00:00:01 UTC -> Sunday must stay non-valid
    mon_open = datetime(2026, 11, 30, 0, 0, 1, tzinfo=timezone.utc)
    sun_final = await runtime2.handle_time_progression(mon_open, current_feed_status=FeedStatus.ONLINE)
    assert sun_final is not None
    assert sun_final.calendar_date_utc == "2026-11-29"
    assert sun_final.status == ObservationDayStatus.INCOMPLETE_OBSERVATION_DAY
    assert sun_final.is_valid_for_60d_goal is False
    assert (await tracker.get_lifecycle_summary()).valid_observation_days == 0


@pytest.mark.asyncio
async def test_phase3d_saturday_and_holiday_never_qualify(tmp_path):
    for closed_dt in (
        datetime(2026, 11, 28, 15, 0, 0, tzinfo=timezone.utc),  # Saturday
        datetime(2026, 12, 25, 15, 0, 0, tzinfo=timezone.utc),  # Bullion holiday
    ):
        db_file = str(tmp_path / f"closed_{closed_dt.strftime('%Y%m%d')}.db")
        tracker = ObservationLifecycleTracker(db_path=db_file)
        runtime = ObservationRuntimeManager(tracker=tracker, provider=MassiveForexAdapter(api_key="dummy-m"))
        await runtime.initialize(now_utc=closed_dt, feed_status=FeedStatus.ONLINE)
        res = await runtime.finalize_day()
        assert res.status == ObservationDayStatus.MARKET_CLOSED_DAY
        assert res.is_valid_for_60d_goal is False


@pytest.mark.asyncio
async def test_phase3d_mt5_readonly_rollover_respects_allow_mt5_opt_in(tmp_path):
    """
    Ensures ObservationRuntimeManager.build_summary() uses tracker._official_allowed_sources():
    - With allow_mt5_readonly_feed=True: full weekday MT5_READ_ONLY_TICK_FEED day counts as VALID_OBSERVATION_DAY.
    - With allow_mt5_readonly_feed=False: same metrics stay INCOMPLETE_OBSERVATION_DAY.
    """
    t_day1 = datetime(2026, 12, 7, 8, 0, 0, tzinfo=timezone.utc)
    t_day2 = datetime(2026, 12, 8, 0, 0, 5, tzinfo=timezone.utc)

    for allow_mt5 in (True, False):
        db_file = str(tmp_path / f"mt5_rollover_{allow_mt5}.db")
        tracker = ObservationLifecycleTracker(
            db_path=db_file,
            config=ObservationConfig(allow_mt5_readonly_feed=allow_mt5),
        )
        runtime = ObservationRuntimeManager(tracker=tracker, provider=MT5ReadOnlyQuoteAdapter())
        await runtime.initialize(now_utc=t_day1, feed_status=FeedStatus.ONLINE)

        for i in range(5200):
            runtime.record_validated_quote(
                PriceQuote(
                    symbol="XAUUSD",
                    bid=3760.00,
                    ask=3760.14,
                    timestamp_utc=t_day1 + timedelta(seconds=i),
                    provider_timestamp_utc=t_day1 + timedelta(seconds=i),
                    source=PROVENANCE_MT5_READ_ONLY_TICK_FEED,
                    feed_status=FeedStatus.ONLINE,
                )
            )
        for _ in range(1250):
            runtime.record_closed_candle(CandleTimeframe.M1)
        for _ in range(21):
            runtime.record_closed_candle(CandleTimeframe.H1)

        rolled = await runtime.handle_time_progression(t_day2, current_feed_status=FeedStatus.ONLINE)
        assert rolled is not None
        assert rolled.calendar_date_utc == "2026-12-07"
        assert rolled.data_source == PROVENANCE_MT5_READ_ONLY_TICK_FEED
        if allow_mt5:
            assert rolled.status == ObservationDayStatus.VALID_OBSERVATION_DAY
            assert rolled.is_valid_for_60d_goal is True
            assert await tracker.get_metadata("valid_counter_started") == "true"
            assert (await tracker.get_lifecycle_summary()).valid_observation_days == 1
        else:
            assert rolled.status == ObservationDayStatus.INCOMPLETE_OBSERVATION_DAY
            assert rolled.is_valid_for_60d_goal is False
            assert await tracker.get_metadata("valid_counter_started") == "false"
            assert (await tracker.get_lifecycle_summary()).valid_observation_days == 0
