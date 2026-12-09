"""
Unit tests for 60-Day Paper Observation Initialization CLI and logic.
Project: XAUUSD AI TRADER v2.1
Mode: STRICT PAPER / SIMULATION ONLY
"""
import pytest
from datetime import datetime, timezone
from backend.observation.models import (
    ObservationDayStatus,
    ObservationLifecycleStatus,
)
from backend.observation.init_observation import (
    inspect_live_feed_availability,
    run_initialization,
)


def test_inspect_live_feed_availability_without_keys(monkeypatch):
    from backend.config.settings import settings
    monkeypatch.delenv("MARKET_DATA_PROVIDER", raising=False)
    monkeypatch.delenv("SIFTING_API_KEY", raising=False)
    monkeypatch.delenv("MASSIVE_API_KEY", raising=False)
    monkeypatch.delenv("TWELVEDATA_API_KEY", raising=False)
    monkeypatch.setattr(settings, "SIFTING_API_KEY", "")
    monkeypatch.setattr(settings, "MASSIVE_API_KEY", "")
    monkeypatch.setattr(settings, "TWELVEDATA_API_KEY", "")
    monkeypatch.setattr(settings, "MARKET_DATA_PROVIDER", "massive")

    is_avail, provider, detail = inspect_live_feed_availability()
    assert is_avail is False
    assert provider == "massive"
    assert "missing" in detail.lower()


def test_inspect_live_feed_availability_with_keys(monkeypatch):
    from backend.config.settings import settings
    monkeypatch.delenv("MARKET_DATA_PROVIDER", raising=False)
    monkeypatch.delenv("SIFTING_API_KEY", raising=False)
    monkeypatch.delenv("MASSIVE_API_KEY", raising=False)
    monkeypatch.delenv("TWELVEDATA_API_KEY", raising=False)
    monkeypatch.setattr(settings, "SIFTING_API_KEY", "")
    monkeypatch.setattr(settings, "MASSIVE_API_KEY", "dummy_valid_key")
    monkeypatch.setattr(settings, "MARKET_DATA_PROVIDER", "massive")

    is_avail, provider, detail = inspect_live_feed_availability()
    assert is_avail is True
    assert provider == "massive"


@pytest.mark.asyncio
async def test_run_initialization_marks_feed_unavailable_day(tmp_path, monkeypatch):
    test_db = str(tmp_path / "init_obs_test.db")
    from backend.config.settings import settings
    from backend.observation.tracker import ObservationLifecycleTracker
    monkeypatch.delenv("MARKET_DATA_PROVIDER", raising=False)
    monkeypatch.delenv("SIFTING_API_KEY", raising=False)
    monkeypatch.delenv("MASSIVE_API_KEY", raising=False)
    monkeypatch.delenv("TWELVEDATA_API_KEY", raising=False)
    monkeypatch.setattr(settings, "SIFTING_API_KEY", "")
    monkeypatch.setattr(settings, "MASSIVE_API_KEY", "")
    monkeypatch.setattr(settings, "TWELVEDATA_API_KEY", "")
    monkeypatch.setattr(settings, "MARKET_DATA_PROVIDER", "twelvedata")
    # Ensure weekday behavior deterministically even when suite runs on Saturday/Sunday
    monkeypatch.setattr(ObservationLifecycleTracker, "is_market_closed", lambda self, _d: (False, ""))

    tracker, lifecycle = await run_initialization(db_path=test_db, record_initial_day=True)

    # Status must remain PREPARATION_ONLY because valid days == 0
    assert lifecycle.lifecycle_status == ObservationLifecycleStatus.PREPARATION_ONLY
    assert lifecycle.valid_observation_days == 0
    assert lifecycle.feed_unavailable_days == 1
    assert lifecycle.calendar_days_elapsed == 1
    assert lifecycle.remaining_valid_days == 60
    assert lifecycle.progress_percentage == 0.0
    assert lifecycle.is_ready_for_evaluation is False

    # Check stored metadata
    start_date = await tracker.get_metadata("start_date_utc")
    today_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    assert start_date == today_utc

    feed_status = await tracker.get_metadata("feed_availability")
    assert feed_status == "UNAVAILABLE"
