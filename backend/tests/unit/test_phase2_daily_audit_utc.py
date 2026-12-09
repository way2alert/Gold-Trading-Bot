"""
Phase 2 Unit Tests: Complete Daily Audit Upsert, Approved Counter Policy & UTC Session Rules.
Project: XAUUSD AI TRADER v2.1
Mode: STRICT PAPER / SIMULATION ONLY (Isolated SQLite Databases Only)
"""
import json
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from backend.observation.models import (
    ObservationConfig,
    ObservationDailySummary,
    ObservationDayStatus,
    PROVENANCE_LIVE_MASSIVE,
    PROVENANCE_SIFTINGIO_INDICATIVE_SPOT,
)
from backend.observation.tracker import (
    ContaminatedObservationDataError,
    ObservationLifecycleTracker,
)


@pytest.mark.asyncio
async def test_complete_daily_upsert_updates_all_mutable_metrics_and_preserves_immutables(tmp_path):
    """Verifies ON CONFLICT DO UPDATE refreshes every mutable metric without altering IDs/created_at or creating duplicates."""
    db_file = str(tmp_path / "upsert_test.db")
    tracker = ObservationLifecycleTracker(db_path=db_file)
    await tracker.initialize()

    t_initial = datetime(2026, 12, 1, 8, 0, 0, tzinfo=timezone.utc)
    initial = ObservationDailySummary(
        calendar_date_utc="2026-12-01",
        observation_day_index=1,
        calendar_day_number=1,
        status=ObservationDayStatus.INCOMPLETE_OBSERVATION_DAY,
        feed_status="DEGRADED",
        valid_quotes_count=120,
        m1_candles_count=5,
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
        avg_spread_points=18.5,
        max_spread_points=22.0,
        total_slippage_cost=0.0,
        total_commission=0.0,
        circuit_breaker_events_count=0,
        system_errors_count=0,
        data_source=PROVENANCE_LIVE_MASSIVE,
        is_valid_for_60d_goal=False,
        notes="Initial snapshot",
        created_at_utc=t_initial,
    )
    await tracker.record_daily_summary(initial)

    t_later = t_initial + timedelta(hours=14)
    updated = ObservationDailySummary(
        calendar_date_utc="2026-12-01",
        observation_day_index=99,  # Must NOT overwrite original day index 1
        calendar_day_number=99,    # Must NOT overwrite original calendar_day_number 1
        status=ObservationDayStatus.VALID_OBSERVATION_DAY,
        feed_status="ONLINE",
        valid_quotes_count=18500,
        m1_candles_count=1360,
        m15_candles_count=90,
        h1_candles_count=22,
        signals_generated=4,
        accepted_trades=2,
        rejected_trades=2,
        rejection_reasons=["Spread gate exceeded", "Max daily trades"],
        open_positions_count=1,
        closed_positions_count=1,
        realized_pnl=142.35,
        unrealized_pnl=-12.40,
        daily_drawdown_usd=35.10,
        daily_drawdown_pct=0.35,
        avg_spread_points=29.4,
        max_spread_points=68.0,
        total_slippage_cost=1.80,
        total_commission=2.50,
        circuit_breaker_events_count=1,
        system_errors_count=0,
        data_source=PROVENANCE_LIVE_MASSIVE,
        is_valid_for_60d_goal=True,
        notes="End-of-day finalized",
        created_at_utc=t_later,  # Must NOT overwrite original created_at_utc
    )
    await tracker.record_daily_summary(updated)

    conn = sqlite3.connect(db_file)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute("SELECT * FROM observation_daily_audit").fetchall()
        assert len(rows) == 1  # No duplicate rows per calendar_date_utc
        r = dict(rows[0])

        # Immutable fields preserved
        assert r["calendar_date_utc"] == "2026-12-01"
        assert r["observation_day_index"] == 1
        assert r["calendar_day_number"] == 1
        assert r["created_at_utc"] == t_initial.isoformat()

        # All 25 mutable metrics updated
        assert r["status"] == ObservationDayStatus.VALID_OBSERVATION_DAY.value
        assert r["feed_status"] == "ONLINE"
        assert r["valid_quotes_count"] == 18500
        assert r["m1_candles_count"] == 1360
        assert r["m15_candles_count"] == 90
        assert r["h1_candles_count"] == 22
        assert r["signals_generated"] == 4
        assert r["accepted_trades"] == 2
        assert r["rejected_trades"] == 2
        assert json.loads(r["rejection_reasons_json"]) == ["Spread gate exceeded", "Max daily trades"]
        assert r["open_positions_count"] == 1
        assert r["closed_positions_count"] == 1
        assert r["realized_pnl"] == pytest.approx(142.35)
        assert r["unrealized_pnl"] == pytest.approx(-12.40)
        assert r["daily_drawdown_usd"] == pytest.approx(35.10)
        assert r["daily_drawdown_pct"] == pytest.approx(0.35)
        assert r["avg_spread_points"] == pytest.approx(29.4)
        assert r["max_spread_points"] == pytest.approx(68.0)
        assert r["total_slippage_cost"] == pytest.approx(1.80)
        assert r["total_commission"] == pytest.approx(2.50)
        assert r["circuit_breaker_events_count"] == 1
        assert r["system_errors_count"] == 0
        assert r["data_source"] == PROVENANCE_LIVE_MASSIVE
        assert r["is_valid_for_60d_goal"] == 1
        assert r["notes"] == "End-of-day finalized"
    finally:
        conn.close()


@pytest.mark.asyncio
async def test_status_counter_mismatch_and_threshold_safeguards(tmp_path):
    """Valid-counter flag cannot contradict day status, market-open status, or daily quality thresholds."""
    tracker = ObservationLifecycleTracker(db_path=str(tmp_path / "mismatch.db"))
    await tracker.initialize()

    # 1. Invalid status + is_valid_for_60d_goal=True -> rejected
    s1 = ObservationDailySummary(
        calendar_date_utc="2026-12-01",
        observation_day_index=1,
        calendar_day_number=1,
        status=ObservationDayStatus.INCOMPLETE_OBSERVATION_DAY,
        feed_status="ONLINE",
        valid_quotes_count=10000,
        m1_candles_count=1300,
        h1_candles_count=22,
        data_source=PROVENANCE_LIVE_MASSIVE,
        is_valid_for_60d_goal=True,
    )
    with pytest.raises(ContaminatedObservationDataError):
        await tracker.record_daily_summary(s1)

    # 2. VALID_OBSERVATION_DAY + is_valid_for_60d_goal=False -> rejected
    s2 = s1.model_copy(
        update={
            "status": ObservationDayStatus.VALID_OBSERVATION_DAY,
            "is_valid_for_60d_goal": False,
        }
    )
    with pytest.raises(ContaminatedObservationDataError):
        await tracker.record_daily_summary(s2)

    # 3. VALID_OBSERVATION_DAY + below-threshold M1/H1/quotes -> rejected
    s3 = s1.model_copy(
        update={
            "status": ObservationDayStatus.VALID_OBSERVATION_DAY,
            "is_valid_for_60d_goal": True,
            "m1_candles_count": 1199,
        }
    )
    with pytest.raises(ContaminatedObservationDataError):
        await tracker.record_daily_summary(s3)

    # 4. Closed Saturday claiming VALID_OBSERVATION_DAY -> rejected
    s4 = s1.model_copy(
        update={
            "calendar_date_utc": "2026-11-28",
            "status": ObservationDayStatus.VALID_OBSERVATION_DAY,
            "is_valid_for_60d_goal": True,
        }
    )
    with pytest.raises(ContaminatedObservationDataError):
        await tracker.record_daily_summary(s4)


@pytest.mark.asyncio
async def test_siftingio_monitoring_only_never_increments_official_counter(tmp_path):
    """SIFTINGIO_INDICATIVE_SPOT logs full reliability metrics verbatim while official counter remains 0/60."""
    db_file = str(tmp_path / "sifting_mon.db")
    tracker = ObservationLifecycleTracker(db_path=db_file)
    await tracker.initialize()
    assert tracker.config.allow_sifting_indicative_spot is False

    # Cannot count as valid even with > 5000 quotes and > 1200 M1 candles
    claim_valid = ObservationDailySummary(
        calendar_date_utc="2026-12-01",
        observation_day_index=1,
        calendar_day_number=1,
        status=ObservationDayStatus.VALID_OBSERVATION_DAY,
        feed_status="ONLINE",
        valid_quotes_count=25000,
        m1_candles_count=1400,
        h1_candles_count=24,
        data_source=PROVENANCE_SIFTINGIO_INDICATIVE_SPOT,
        is_valid_for_60d_goal=True,
    )
    with pytest.raises(ContaminatedObservationDataError, match="MUST NEVER increment"):
        await tracker.record_daily_summary(claim_valid)

    # Permitted for non-counting feed reliability monitoring with verbatim provenance
    note = tracker.build_utc_session_note(
        "2026-12-01",
        ObservationDayStatus.INCOMPLETE_OBSERVATION_DAY,
        PROVENANCE_SIFTINGIO_INDICATIVE_SPOT,
    )
    mon_entry = claim_valid.model_copy(
        update={
            "status": ObservationDayStatus.INCOMPLETE_OBSERVATION_DAY,
            "is_valid_for_60d_goal": False,
            "notes": note,
        }
    )
    await tracker.record_daily_summary(mon_entry)

    lifecycle = await tracker.get_lifecycle_summary()
    assert lifecycle.valid_observation_days == 0
    assert lifecycle.remaining_valid_days == 60

    conn = sqlite3.connect(db_file)
    try:
        row = conn.execute(
            "SELECT data_source, valid_quotes_count, m1_candles_count, is_valid_for_60d_goal "
            "FROM observation_daily_audit WHERE calendar_date_utc = '2026-12-01'"
        ).fetchone()
        assert row == (PROVENANCE_SIFTINGIO_INDICATIVE_SPOT, 25000, 1400, 0)
    finally:
        conn.close()


def test_utc_sunday_2200_saturday_holiday_and_threshold_classification():
    """Tests Sunday pre-open vs >=22:00 UTC reopen, Saturday/holiday closures, and exact quality thresholds."""
    tracker = ObservationLifecycleTracker("dummy.db")
    assert tracker.config.min_valid_quotes_per_day == 5000
    assert tracker.config.min_m1_candles_per_day == 1200
    assert tracker.config.min_h1_candles_per_day == 20

    # Sunday pre-open (21:59 UTC) -> closed
    sun_pre = datetime(2026, 11, 29, 21, 59, 0, tzinfo=timezone.utc)
    assert tracker.is_sunday_reopen_window(sun_pre) is False
    closed_pre, reason_pre = tracker.is_market_closed("2026-11-29", timestamp_utc=sun_pre)
    assert closed_pre is True
    assert "Sunday" in reason_pre

    # Sunday post-open (22:00 UTC) -> reopened window, partial session NEVER counts as valid day
    sun_open = datetime(2026, 11, 29, 22, 0, 0, tzinfo=timezone.utc)
    assert tracker.is_sunday_reopen_window(sun_open) is True
    closed_open, reason_open = tracker.is_market_closed("2026-11-29", timestamp_utc=sun_open)
    assert closed_open is False
    assert "22:00-23:59 UTC" in reason_open

    assert tracker.classify_day_status(
        "2026-11-29", valid_quotes=0, m1_candles=0, h1_candles=0, system_errors=0, sunday_reopen_active=False
    ) == ObservationDayStatus.MARKET_CLOSED_DAY

    sun_status = tracker.classify_day_status(
        "2026-11-29", valid_quotes=8000, m1_candles=120, h1_candles=2, system_errors=0, sunday_reopen_active=True
    )
    assert sun_status == ObservationDayStatus.INCOMPLETE_OBSERVATION_DAY

    sun_note = tracker.build_utc_session_note(
        "2026-11-29", sun_status, PROVENANCE_SIFTINGIO_INDICATIVE_SPOT, sunday_reopen_active=True, sunday_reopen_quotes=1250
    )
    assert "Sunday 22:00 UTC session reopen active (1250 post-22:00 UTC quotes)" in sun_note
    assert "never qualifies as VALID_OBSERVATION_DAY" in sun_note

    # Saturday & Holiday closures preserved
    assert tracker.classify_day_status(
        "2026-11-28", valid_quotes=10000, m1_candles=1300, h1_candles=22, system_errors=0
    ) == ObservationDayStatus.MARKET_CLOSED_DAY
    assert tracker.classify_day_status(
        "2026-12-25", valid_quotes=10000, m1_candles=1300, h1_candles=22, system_errors=0
    ) == ObservationDayStatus.MARKET_CLOSED_DAY

    # Thresholds strictly enforced on active weekday
    assert tracker.classify_day_status("2026-12-01", 4999, 1200, 20, 0) == ObservationDayStatus.INCOMPLETE_OBSERVATION_DAY
    assert tracker.classify_day_status("2026-12-01", 5000, 1199, 20, 0) == ObservationDayStatus.INCOMPLETE_OBSERVATION_DAY
    assert tracker.classify_day_status("2026-12-01", 5000, 1200, 19, 0) == ObservationDayStatus.INCOMPLETE_OBSERVATION_DAY
    assert tracker.classify_day_status("2026-12-01", 5000, 1200, 20, 0) == ObservationDayStatus.VALID_OBSERVATION_DAY


# ===========================================================================
# M2 — Positive Official Provenance Allowlist & Lifecycle Aggregate Isolation
# ===========================================================================

@pytest.mark.asyncio
async def test_m2_positive_allowlist_and_monitoring_isolation(tmp_path):
    """Only positive official live sources qualify and feed official lifecycle aggregates."""
    db_file = str(tmp_path / "m2_allowlist.db")
    tracker = ObservationLifecycleTracker(db_path=db_file)
    await tracker.initialize()

    # 1. Record 1 valid official live_massive day
    valid_massive = ObservationDailySummary(
        calendar_date_utc="2026-12-01",
        observation_day_index=1,
        calendar_day_number=1,
        status=ObservationDayStatus.VALID_OBSERVATION_DAY,
        feed_status="ONLINE",
        valid_quotes_count=12000,
        m1_candles_count=1300,
        m15_candles_count=88,
        h1_candles_count=22,
        accepted_trades=2,
        realized_pnl=125.50,
        data_source=PROVENANCE_LIVE_MASSIVE,
        is_valid_for_60d_goal=True,
    )
    await tracker.record_daily_summary(valid_massive)

    # 2. Record SiftingIO monitoring-only entry with trades/PnL -> persisted verbatim, excluded from ALL official metrics
    sifting_mon = ObservationDailySummary(
        calendar_date_utc="2026-12-02",
        observation_day_index=2,
        calendar_day_number=2,
        status=ObservationDayStatus.INCOMPLETE_OBSERVATION_DAY,
        feed_status="ONLINE",
        valid_quotes_count=20000,
        m1_candles_count=1400,
        m15_candles_count=96,
        h1_candles_count=24,
        accepted_trades=7,
        realized_pnl=999.99,
        data_source=PROVENANCE_SIFTINGIO_INDICATIVE_SPOT,
        is_valid_for_60d_goal=False,
    )
    await tracker.record_daily_summary(sifting_mon)

    # 3. Direct persistence attempts for disallowed/unknown/MT5 provenance fail closed
    for bad_src in (
        PROVENANCE_SIFTINGIO_INDICATIVE_SPOT,
        "MT5_READ_ONLY_TICK_FEED",
        "replay",
        "historical",
        "simulated",
        "synthetic",
        "unknown_provider",
        "TWELVEDATA_STREAM",
    ):
        attempt = valid_massive.model_copy(update={"calendar_date_utc": "2026-12-03", "data_source": bad_src})
        with pytest.raises(ContaminatedObservationDataError):
            await tracker.record_daily_summary(attempt)

    # 4. Option A: require_live_massive_provenance=False is forbidden by policy and cannot open any bypass
    with pytest.raises(ValueError, match="permanently requires live_massive"):
        ObservationConfig(require_live_massive_provenance=False)

    bypass_tracker = ObservationLifecycleTracker(db_path=db_file)
    bypass_tracker.config = ObservationConfig.model_construct(
        **{**bypass_tracker.config.model_dump(), "require_live_massive_provenance": False}
    )
    for forbidden in (
        PROVENANCE_SIFTINGIO_INDICATIVE_SPOT,
        "TWELVEDATA_STREAM",
        "twelvedata_rest",
        "twelvedata_ws",
        "MT5_READ_ONLY_TICK_FEED",
        "unknown_feed",
        "replay",
    ):
        with pytest.raises(ContaminatedObservationDataError):
            await bypass_tracker.record_daily_summary(
                valid_massive.model_copy(update={"calendar_date_utc": "2026-12-03", "data_source": forbidden})
            )

    # 5. Simulate tampered/corrupt non-official rows directly in SQLite -> positive allowlist still ignores them
    conn = sqlite3.connect(db_file)
    try:
        for idx, (dt_str, bad_src) in enumerate(
            [
                ("2026-12-04", "MT5_READ_ONLY_TICK_FEED"),
                ("2026-12-05", "synthetic"),
                ("2026-12-06", "unknown_source"),
                ("2026-12-07", "replay"),
                ("2026-12-08", "TWELVEDATA_STREAM"),
            ],
            start=4,
        ):
            conn.execute(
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
                VALUES (?, ?, ?, 'VALID_OBSERVATION_DAY', 'ONLINE', 25000, 1400, 96, 24, 5, 4, 0, '[]', 0, 4, 500.0, 0, 0, 0, 20, 30, 0, 0, 0, 0, ?, 1, 'tamper', '2026-12-04T00:00:00+00:00')
                """,
                (dt_str, idx, idx, bad_src),
            )
        conn.commit()
    finally:
        conn.close()

    lifecycle = await tracker.get_lifecycle_summary()
    assert lifecycle.valid_observation_days == 1
    assert lifecycle.calendar_days_elapsed == 1
    assert lifecycle.incomplete_days == 0
    assert lifecycle.total_accepted_trades == 2
    assert lifecycle.total_realized_pnl == pytest.approx(125.50)

    # SiftingIO monitoring row remains preserved verbatim in SQLite
    conn = sqlite3.connect(db_file)
    try:
        row = conn.execute(
            "SELECT data_source, is_valid_for_60d_goal FROM observation_daily_audit WHERE calendar_date_utc = '2026-12-02'"
        ).fetchone()
        assert row == (PROVENANCE_SIFTINGIO_INDICATIVE_SPOT, 0)
    finally:
        conn.close()


# ===========================================================================
# M3 — Strict UTC Date Validation & SQLite Busy Timeout
# ===========================================================================

@pytest.mark.parametrize(
    "bad_date",
    [
        "bad-date",
        "",
        "   ",
        "2026-02-30",
        "2026-13-01",
        "2026-00-10",
        "2026-04-31",
        "2026-12-5",
        "20261201",
        None,
        12345,
    ],
)
@pytest.mark.asyncio
async def test_m3_strict_utc_date_validation_rejects_malformed_dates(tmp_path, bad_date):
    tracker = ObservationLifecycleTracker(db_path=str(tmp_path / "m3_dates.db"))
    await tracker.initialize()

    with pytest.raises(ValueError):
        tracker.is_market_closed(bad_date)  # type: ignore[arg-type]

    with pytest.raises(ValueError):
        tracker.classify_day_status(bad_date, 10000, 1300, 22, 0)  # type: ignore[arg-type]

    if isinstance(bad_date, str):
        bad_summary = ObservationDailySummary(
            calendar_date_utc=bad_date,
            observation_day_index=1,
            calendar_day_number=1,
            status=ObservationDayStatus.VALID_OBSERVATION_DAY,
            feed_status="ONLINE",
            valid_quotes_count=10000,
            m1_candles_count=1300,
            h1_candles_count=22,
            data_source=PROVENANCE_LIVE_MASSIVE,
            is_valid_for_60d_goal=True,
        )
        with pytest.raises(ContaminatedObservationDataError):
            await tracker.record_daily_summary(bad_summary)


def test_m3_valid_leap_and_calendar_dates_preserved():
    tracker = ObservationLifecycleTracker("dummy.db")
    # Leap year valid date (2024-02-29 is a Thursday)
    is_closed_leap, _ = tracker.is_market_closed("2024-02-29")
    assert is_closed_leap is False
    # Non-leap year Feb 29 rejected
    with pytest.raises(ValueError):
        tracker.is_market_closed("2026-02-29")
    # Valid normal weekday
    is_closed_normal, _ = tracker.is_market_closed("2026-12-01")
    assert is_closed_normal is False


@pytest.mark.asyncio
async def test_m3_sqlite_busy_timeout_clean_close_and_rollback(tmp_path):
    db_file = tmp_path / "m3_busy.db"
    tracker = ObservationLifecycleTracker(db_path=str(db_file))
    await tracker.initialize()

    async with tracker._connect() as conn:
        async with conn.execute("PRAGMA busy_timeout;") as cur:
            row = await cur.fetchone()
            assert row is not None and row[0] == 5000

    # Verify exception mid-transaction rolls back cleanly and closes the connection
    with pytest.raises(RuntimeError, match="forced rollback"):
        async with tracker._connect() as conn:
            await conn.execute(
                "INSERT INTO observation_metadata (key, value, updated_at_utc) VALUES ('k1', 'v1', '2026-12-01T00:00:00+00:00')"
            )
            raise RuntimeError("forced rollback")

    assert await tracker.get_metadata("k1") is None
    # Verify closed connections do not hold Windows locks (can delete/verify tmp_path file)
    assert db_file.exists()
