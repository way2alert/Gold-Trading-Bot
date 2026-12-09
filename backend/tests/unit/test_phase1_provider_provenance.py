"""
Phase 1 Offline Tests: Unified Provider Resolution & SiftingIO Provenance Validation.
Project: XAUUSD AI TRADER v2.1
Mode: STRICT PAPER / SIMULATION ONLY (Offline Mock Credentials Only)
"""
import asyncio
import sqlite3
import sys
from unittest.mock import patch

import pytest

from backend.api.server import build_provider, run_local_server
from backend.config.settings import (
    PROVIDER_PROVENANCE_MAP,
    SUPPORTED_MARKET_DATA_PROVIDERS,
    SUPPORTED_SERVER_PROVIDERS,
    resolve_market_data_provider,
)
from backend.core.logger import get_recent_logs, logger
from backend.daemon.paper_runner import resolve_daemon_provider_adapter
from backend.market_data.sifting_adapter import SiftingForexAdapter
from backend.observation.init_observation import (
    inspect_live_feed_availability,
    main as init_observation_main,
    run_initialization,
)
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

settings_mod = sys.modules["backend.config.settings"]


# ===========================================================================
# A. Provider Resolution (CLI Precedence, Env Fallback, Defaults, Validation)
# ===========================================================================

def test_provider_cli_precedence_over_env_and_settings(monkeypatch):
    monkeypatch.setattr(settings_mod, "sync_windows_user_env", lambda: None)
    monkeypatch.setenv("MARKET_DATA_PROVIDER", "twelvedata")
    monkeypatch.setattr(settings_mod.settings, "MARKET_DATA_PROVIDER", "massive")
    monkeypatch.delenv("SIFTING_API_KEY", raising=False)
    monkeypatch.setattr(settings_mod.settings, "SIFTING_API_KEY", "")

    res = resolve_market_data_provider(cli_provider="sifting")
    assert res.provider_name == "sifting"
    assert res.selection_source == "CLI"
    assert res.provenance_source == PROVENANCE_SIFTINGIO_INDICATIVE_SPOT
    assert res.is_indicative_only is True
    assert res.has_credentials is False
    assert res.credential_status == "NOT_CONFIGURED"
    assert "SIFTING_API_KEY" in res.diagnostic


def test_provider_env_fallback_and_settings_default(monkeypatch):
    monkeypatch.setattr(settings_mod, "sync_windows_user_env", lambda: None)

    # Env takes precedence over Settings fallback
    monkeypatch.setenv("MARKET_DATA_PROVIDER", "sifting")
    monkeypatch.setattr(settings_mod.settings, "MARKET_DATA_PROVIDER", "twelvedata")
    res_env = resolve_market_data_provider(cli_provider=None)
    assert res_env.provider_name == "sifting"
    assert res_env.selection_source == "ENV"

    # Settings fallback when env var not set
    monkeypatch.delenv("MARKET_DATA_PROVIDER", raising=False)
    res_def = resolve_market_data_provider(cli_provider=None)
    assert res_def.provider_name == "twelvedata"
    assert res_def.selection_source == "SETTINGS"


def test_supported_and_unknown_providers(monkeypatch):
    monkeypatch.setattr(settings_mod, "sync_windows_user_env", lambda: None)
    for p in SUPPORTED_MARKET_DATA_PROVIDERS:
        res = resolve_market_data_provider(cli_provider=p, allow_none=False)
        assert res.provider_name == p
        assert res.provenance_source == PROVIDER_PROVENANCE_MAP[p]

    assert "none" in SUPPORTED_SERVER_PROVIDERS
    res_none = resolve_market_data_provider(cli_provider="none", allow_none=True)
    assert res_none.provider_name == "none"

    with pytest.raises(ValueError, match="Unsupported market data provider"):
        resolve_market_data_provider(cli_provider="none", allow_none=False)

    for bad in ("unknown_broker", "", "   ", "gemini"):
        with pytest.raises(ValueError, match="Unsupported market data provider"):
            resolve_market_data_provider(cli_provider=bad, allow_none=True)


@pytest.mark.asyncio
async def test_server_and_daemon_refuse_silent_substitution(monkeypatch):
    monkeypatch.setattr(settings_mod, "sync_windows_user_env", lambda: None)
    monkeypatch.delenv("SIFTING_API_KEY", raising=False)
    monkeypatch.setattr(settings_mod.settings, "SIFTING_API_KEY", "")

    # Server refuses --with-daemon + provider='none' rather than silently substituting sifting
    with pytest.raises(ValueError, match="Cannot start --with-daemon with provider 'none'"):
        await run_local_server(host="127.0.0.1", port=8000, with_daemon=True, provider_name="none")

    # Server refuses --with-daemon + sifting when credentials missing
    with pytest.raises(ValueError, match="Fail-closed daemon startup aborted"):
        await run_local_server(host="127.0.0.1", port=8000, with_daemon=True, provider_name="sifting")

    # Daemon CLI resolver also fails closed on missing credentials
    with pytest.raises(ValueError, match="Fail-closed startup aborted"):
        resolve_daemon_provider_adapter(cli_provider="sifting")


@pytest.mark.asyncio
async def test_init_observation_provider_cli_and_verbatim_provenance(tmp_path, monkeypatch):
    monkeypatch.setattr(settings_mod, "sync_windows_user_env", lambda: None)
    monkeypatch.setattr(settings_mod.settings, "MARKET_DATA_PROVIDER", "twelvedata")
    monkeypatch.setenv("SIFTING_API_KEY", "dummy-init-sifting-token-123456")

    avail, prov, detail = inspect_live_feed_availability(cli_provider="sifting")
    assert avail is True
    assert prov == "sifting"
    assert "dummy-init-sifting-token-123456" not in detail

    db_file = str(tmp_path / "init_sifting_obs.db")
    with patch("backend.observation.tracker.ObservationLifecycleTracker.is_market_closed", return_value=(False, "Open")):
        tracker, lifecycle = await run_initialization(
            db_path=db_file,
            record_initial_day=True,
            provider="sifting",
        )

    assert lifecycle.valid_observation_days == 0
    assert await tracker.get_metadata("feed_provider") == "sifting"
    assert await tracker.get_metadata("feed_provenance") == PROVENANCE_SIFTINGIO_INDICATIVE_SPOT
    assert await tracker.get_metadata("valid_counter_started") == "false"

    conn = sqlite3.connect(db_file)
    try:
        row = conn.execute("SELECT status, data_source, is_valid_for_60d_goal FROM observation_daily_audit").fetchone()
        assert row == (ObservationDayStatus.INCOMPLETE_OBSERVATION_DAY.value, PROVENANCE_SIFTINGIO_INDICATIVE_SPOT, 0)
    finally:
        conn.close()


def test_init_observation_cli_provider_flag(tmp_path, monkeypatch):
    monkeypatch.setattr(settings_mod, "sync_windows_user_env", lambda: None)
    monkeypatch.delenv("SIFTING_API_KEY", raising=False)
    monkeypatch.setattr(settings_mod.settings, "SIFTING_API_KEY", "")
    db_file = str(tmp_path / "cli_init_sifting.db")
    monkeypatch.setattr(sys, "argv", ["init_observation.py", "--db-path", db_file, "--provider", "sifting"])

    init_observation_main()

    conn = sqlite3.connect(db_file)
    try:
        meta = dict(conn.execute("SELECT key, value FROM observation_metadata").fetchall())
        assert meta["feed_provider"] == "sifting"
        assert meta["feed_availability"] == "UNAVAILABLE"
        assert meta["valid_counter_started"] == "false"
    finally:
        conn.close()


# ===========================================================================
# B. Credential Handling & Zero Secret Leakage
# ===========================================================================

def test_missing_blank_dummy_credentials_and_secret_redaction(monkeypatch):
    monkeypatch.setattr(settings_mod, "sync_windows_user_env", lambda: None)
    monkeypatch.setattr(settings_mod.settings, "SIFTING_API_KEY", "")

    # Missing
    monkeypatch.delenv("SIFTING_API_KEY", raising=False)
    res_missing = resolve_market_data_provider(cli_provider="sifting")
    assert res_missing.has_credentials is False
    adapter_missing = build_provider("sifting")
    assert isinstance(adapter_missing, SiftingForexAdapter)
    assert "NOT_CONFIGURED" in repr(adapter_missing)
    assert adapter_missing.get_feed_status().value == "DISCONNECTED"

    # Blank whitespace
    monkeypatch.setenv("SIFTING_API_KEY", "   ")
    res_blank = resolve_market_data_provider(cli_provider="sifting")
    assert res_blank.has_credentials is False

    # Dummy key works without leaking value anywhere
    dummy_secret = "dummy-secret-token-never-expose-8877"
    monkeypatch.setenv("SIFTING_API_KEY", dummy_secret)
    res_ok = resolve_market_data_provider(cli_provider="sifting")
    assert res_ok.has_credentials is True
    assert res_ok.credential_status == "CONFIGURED"
    assert dummy_secret not in res_ok.diagnostic

    adapter_ok = build_provider("sifting")
    assert dummy_secret not in repr(adapter_ok)

    # Logger redacts dummy secret in memory ring buffer
    logger.warning(f"Diagnostic test message with {dummy_secret}")
    logs = get_recent_logs(limit=5)
    assert dummy_secret not in str(logs)


# ===========================================================================
# C. Provenance Validation & Contamination Quarantine
# ===========================================================================

@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad_source",
    ["replay", "historical", "simulated", "synthetic", "none", "", "   ", "unknown_feed"],
)
async def test_disallowed_and_unknown_provenance_rejected(tmp_path, bad_source):
    tracker = ObservationLifecycleTracker(db_path=str(tmp_path / "prov_bad.db"))
    await tracker.initialize()

    # Claiming is_valid_for_60d_goal=True is rejected
    bad_summary = ObservationDailySummary(
        calendar_date_utc="2026-12-01",
        observation_day_index=1,
        calendar_day_number=1,
        status=ObservationDayStatus.VALID_OBSERVATION_DAY,
        feed_status="ONLINE",
        valid_quotes_count=10000,
        m1_candles_count=1300,
        h1_candles_count=22,
        data_source=bad_source,
        is_valid_for_60d_goal=True,
    )
    with pytest.raises(ContaminatedObservationDataError):
        await tracker.record_daily_summary(bad_summary)

    # Claiming VALID_OBSERVATION_DAY status even with is_valid_for_60d_goal=False is also rejected
    bad_status_claim = bad_summary.model_copy(update={"is_valid_for_60d_goal": False})
    with pytest.raises(ContaminatedObservationDataError):
        await tracker.record_daily_summary(bad_status_claim)


@pytest.mark.asyncio
async def test_siftingio_indicative_spot_provenance_policy_and_verbatim_storage(tmp_path):
    assert SiftingForexAdapter.PROVENANCE_SOURCE == PROVENANCE_SIFTINGIO_INDICATIVE_SPOT
    assert PROVENANCE_SIFTINGIO_INDICATIVE_SPOT != PROVENANCE_LIVE_MASSIVE

    # 1. Permanent policy blocks enabling SIFTINGIO_INDICATIVE_SPOT for 60-day goal
    with pytest.raises(ValueError, match="MUST NEVER increment"):
        ObservationConfig(allow_sifting_indicative_spot=True)

    db_default = str(tmp_path / "sifting_policy_default.db")
    tracker_default = ObservationLifecycleTracker(db_path=db_default)
    await tracker_default.initialize()

    sifting_valid_claim = ObservationDailySummary(
        calendar_date_utc="2026-12-01",
        observation_day_index=1,
        calendar_day_number=1,
        status=ObservationDayStatus.VALID_OBSERVATION_DAY,
        feed_status="ONLINE",
        valid_quotes_count=15000,
        m1_candles_count=1350,
        m15_candles_count=90,
        h1_candles_count=22,
        data_source=PROVENANCE_SIFTINGIO_INDICATIVE_SPOT,
        is_valid_for_60d_goal=True,
    )
    with pytest.raises(ContaminatedObservationDataError, match="Approved policy violation"):
        await tracker_default.record_daily_summary(sifting_valid_claim)

    # Non-counting SiftingIO feed reliability monitoring entry records verbatim provenance safely
    sifting_monitoring = sifting_valid_claim.model_copy(
        update={
            "status": ObservationDayStatus.INCOMPLETE_OBSERVATION_DAY,
            "is_valid_for_60d_goal": False,
        }
    )
    await tracker_default.record_daily_summary(sifting_monitoring)
    lifecycle_default = await tracker_default.get_lifecycle_summary()
    assert lifecycle_default.valid_observation_days == 0

    md = tracker_default.format_daily_markdown(sifting_monitoring)
    assert PROVENANCE_SIFTINGIO_INDICATIVE_SPOT in md
    assert "Not Broker-Executable" in md
    assert PROVENANCE_LIVE_MASSIVE not in md

    conn = sqlite3.connect(db_default)
    try:
        stored_src = conn.execute(
            "SELECT data_source, is_valid_for_60d_goal FROM observation_daily_audit WHERE calendar_date_utc = '2026-12-01'"
        ).fetchone()
        assert stored_src == (PROVENANCE_SIFTINGIO_INDICATIVE_SPOT, 0)
    finally:
        conn.close()


# ===========================================================================
# D. M1 Late-Bound Credential Forwarding (Server & Daemon Factories)
# ===========================================================================

def test_m1_late_bound_massive_credential_forwarding(monkeypatch):
    from backend.market_data.massive_adapter import MassiveForexAdapter

    monkeypatch.setattr(settings_mod, "sync_windows_user_env", lambda: None)
    monkeypatch.setattr(settings_mod.settings, "MASSIVE_API_KEY", "")
    monkeypatch.delenv("MASSIVE_API_KEY", raising=False)
    monkeypatch.setattr(settings_mod.settings, "MARKET_DATA_PROVIDER", "twelvedata")
    monkeypatch.delenv("MARKET_DATA_PROVIDER", raising=False)

    # Missing credentials fail closed in daemon factory and produce NOT_CONFIGURED in server factory
    with pytest.raises(ValueError, match="Fail-closed startup aborted"):
        resolve_daemon_provider_adapter(cli_provider="massive")
    unauth_srv = build_provider("massive")
    assert isinstance(unauth_srv, MassiveForexAdapter)
    assert "NOT_CONFIGURED" in repr(unauth_srv)

    # Late-bound env credential after module import reaches both factories
    dummy_massive = "dummy-late-massive-key-9911"
    monkeypatch.setenv("MASSIVE_API_KEY", dummy_massive)

    srv_adapter = build_provider("massive")
    res_daemon, daemon_adapter = resolve_daemon_provider_adapter(cli_provider="massive")
    assert isinstance(srv_adapter, MassiveForexAdapter)
    assert isinstance(daemon_adapter, MassiveForexAdapter)
    assert srv_adapter.api_key == dummy_massive
    assert daemon_adapter.api_key == dummy_massive
    assert res_daemon.selection_source == "CLI"
    assert res_daemon.has_credentials is True
    assert "CONFIGURED" in repr(srv_adapter)
    assert dummy_massive not in repr(srv_adapter)
    assert dummy_massive not in repr(daemon_adapter)
    assert dummy_massive not in res_daemon.diagnostic

    logger.warning(f"M1 massive diagnostic {dummy_massive}")
    assert dummy_massive not in str(get_recent_logs(limit=5))


def test_m1_late_bound_twelvedata_credential_forwarding_and_consistency(monkeypatch):
    from backend.market_data.twelvedata_adapter import TwelveDataAdapter

    monkeypatch.setattr(settings_mod, "sync_windows_user_env", lambda: None)
    monkeypatch.setattr(settings_mod.settings, "TWELVEDATA_API_KEY", "")
    monkeypatch.delenv("TWELVEDATA_API_KEY", raising=False)

    with pytest.raises(ValueError, match="Fail-closed startup aborted"):
        resolve_daemon_provider_adapter(cli_provider="twelvedata")
    unauth_srv = build_provider("twelvedata")
    assert isinstance(unauth_srv, TwelveDataAdapter)
    assert "NOT_CONFIGURED" in repr(unauth_srv)

    # Set provider via ENV while leaving settings default different -> ENV overrides settings, CLI overrides ENV
    dummy_td = "dummy-late-twelvedata-key-7744"
    monkeypatch.setenv("MARKET_DATA_PROVIDER", "twelvedata")
    monkeypatch.setattr(settings_mod.settings, "MARKET_DATA_PROVIDER", "replay")
    monkeypatch.setenv("TWELVEDATA_API_KEY", dummy_td)

    srv_adapter = build_provider("twelvedata")
    res_env, daemon_adapter = resolve_daemon_provider_adapter(cli_provider=None)
    assert isinstance(srv_adapter, TwelveDataAdapter)
    assert isinstance(daemon_adapter, TwelveDataAdapter)
    assert srv_adapter.api_key == dummy_td
    assert daemon_adapter.api_key == dummy_td
    assert res_env.selection_source == "ENV"
    assert res_env.provider_name == "twelvedata"
    assert "CONFIGURED" in repr(srv_adapter)
    assert dummy_td not in repr(srv_adapter)
    assert dummy_td not in repr(daemon_adapter)
    assert dummy_td not in res_env.diagnostic

    logger.warning(f"M1 twelvedata diagnostic {dummy_td}")
    assert dummy_td not in str(get_recent_logs(limit=5))
