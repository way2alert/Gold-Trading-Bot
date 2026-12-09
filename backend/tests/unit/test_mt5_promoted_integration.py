"""
Stage 2B Promoted Integration Tests: Read-Only MT5 Adapter, Provider Resolution & Daemon Ordering.
Project: XAUUSD AI TRADER v2.1
Mode: STRICT PAPER / SIMULATION ONLY (Offline Mock IPC Client Only)
"""
import ast
import importlib.util
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.api.server import build_provider, run_local_server
from backend.config.settings import (
    PROVIDER_PROVENANCE_MAP,
    SUPPORTED_MARKET_DATA_PROVIDERS,
    resolve_market_data_provider,
)
from backend.core.types import FeedStatus
from backend.daemon.paper_runner import PaperSimulationDaemon, resolve_daemon_provider_adapter
from backend.market_data.mt5_adapter import MT5ReadOnlyQuoteAdapter
from backend.observation.models import (
    OFFICIAL_MASSIVE_ALLOWED_SOURCES,
    ObservationDailySummary,
    ObservationDayStatus,
    PROVENANCE_LIVE_MASSIVE,
)
from backend.observation.runtime import resolve_provider_provenance
from backend.observation.tracker import ContaminatedObservationDataError, ObservationLifecycleTracker


FORBIDDEN_EXECUTION_SYMBOLS = {
    "order_send",
    "order_check",
    "order_calc_margin",
    "order_calc_profit",
    "positions_get",
    "positions_total",
    "orders_get",
    "orders_total",
    "history_orders_get",
    "history_deals_get",
}


class FakeMT5IPCClient:
    TIMEFRAME_M1 = 1

    def __init__(self, ticks=None, connected: bool = True, call_log: list[str] | None = None):
        self._ticks = list(ticks or [])
        self._connected = connected
        self._call_log = call_log if call_log is not None else []
        self._initialized = False

    def initialize(self, **kwargs):
        self._initialized = True
        self._call_log.append("initialize")
        return True

    def shutdown(self):
        self._initialized = False
        self._call_log.append("shutdown")
        return True

    def terminal_info(self):
        return SimpleNamespace(connected=self._connected)

    def symbol_select(self, symbol: str, enable: bool = True):
        self._call_log.append(f"symbol_select:{symbol}:{enable}")
        return True

    def symbol_info(self, symbol: str):
        return SimpleNamespace(name=symbol, digits=2, point=0.01)

    def symbol_info_tick(self, symbol: str):
        if not self._ticks:
            return None
        return self._ticks.pop(0) if len(self._ticks) > 1 else self._ticks[0]

    def copy_rates_range(self, symbol: str, timeframe: int, date_from: datetime, date_to: datetime):
        self._call_log.append("copy_rates_range")
        base_sec = int((date_to - timedelta(minutes=10)).timestamp())
        return [
            {
                "time": base_sec + i * 60,
                "open": 2650.0 + i * 0.1,
                "high": 2650.5 + i * 0.1,
                "low": 2649.8 + i * 0.1,
                "close": 2650.2 + i * 0.1,
                "tick_volume": 25,
            }
            for i in range(5)
        ]

    def last_error(self):
        return (0, "OK")


def test_mt5_adapter_ast_has_zero_execution_apis():
    src = Path("backend/market_data/mt5_adapter.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    discovered: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute):
            discovered.add(node.attr)
        elif isinstance(node, ast.Name):
            discovered.add(node.id)
    assert discovered.isdisjoint(FORBIDDEN_EXECUTION_SYMBOLS), (
        f"Forbidden execution symbols found: {discovered & FORBIDDEN_EXECUTION_SYMBOLS}"
    )


def test_mt5_provider_resolution_and_monitoring_quarantine(monkeypatch):
    assert "mt5_readonly" in SUPPORTED_MARKET_DATA_PROVIDERS
    assert PROVIDER_PROVENANCE_MAP["mt5_readonly"] == "MT5_READ_ONLY_TICK_FEED"
    assert OFFICIAL_MASSIVE_ALLOWED_SOURCES == frozenset({PROVENANCE_LIVE_MASSIVE})

    monkeypatch.setattr(importlib.util, "find_spec", lambda name: object() if name == "MetaTrader5" else None)
    res = resolve_market_data_provider(cli_provider="mt5_readonly", allow_none=False)
    assert res.provider_name == "mt5_readonly"
    assert res.provenance_source == "MT5_READ_ONLY_TICK_FEED"
    assert res.is_indicative_only is True
    assert res.credential_status == "NOT_REQUIRED"
    assert res.has_credentials is True

    _, daemon_adapter = resolve_daemon_provider_adapter(cli_provider="mt5_readonly")
    srv_adapter = build_provider("mt5_readonly")
    assert isinstance(daemon_adapter, MT5ReadOnlyQuoteAdapter)
    assert isinstance(srv_adapter, MT5ReadOnlyQuoteAdapter)
    assert resolve_provider_provenance(daemon_adapter) == "MT5_READ_ONLY_TICK_FEED"


@pytest.mark.asyncio
async def test_mt5_missing_package_fails_closed(monkeypatch):
    monkeypatch.setattr(importlib.util, "find_spec", lambda _name: None)
    res = resolve_market_data_provider(cli_provider="mt5_readonly", allow_none=False)
    assert res.has_credentials is False
    assert res.is_live_provider is False
    with pytest.raises(ValueError, match="Fail-closed daemon startup aborted"):
        await run_local_server(host="127.0.0.1", port=8000, with_daemon=True, provider_name="mt5_readonly")


def test_mt5_spread_gate_isolates_rejected_spikes():
    now_utc = datetime.now(timezone.utc)
    ts_ms = int(now_utc.timestamp() * 1000)
    adapter = MT5ReadOnlyQuoteAdapter(
        symbol="XAUUSD",
        server_utc_offset_minutes=0,
        client=FakeMT5IPCClient(),
        max_allowed_spread_points=80.0,
    )

    # Boundary 80.00 pts accepted
    q_ok = adapter.process_tick({"time_msc": ts_ms, "bid": "2650.00", "ask": "2650.80"}, now_utc=now_utc)
    assert q_ok is not None
    assert q_ok.spread_points == pytest.approx(80.0)
    assert q_ok.source == "MT5_READ_ONLY_TICK_FEED"

    # 80.01 pts rejected fail-closed and isolated from accepted spread average
    t2 = now_utc + timedelta(milliseconds=100)
    q_wide = adapter.process_tick(
        {"time_msc": ts_ms + 100, "bid": "2650.00", "ask": "2650.81"},
        now_utc=t2,
    )
    assert q_wide is None
    assert adapter.get_feed_status() == FeedStatus.DEGRADED

    telem = adapter.get_telemetry_summary()
    assert telem["spread_points"]["avg"] == pytest.approx(80.0)
    assert telem["spread_points"]["accepted_samples"] == 1
    assert telem["rejected_spread_spikes"]["count"] == 1
    assert telem["rejected_spread_spikes"]["max_points"] == pytest.approx(81.0)


@pytest.mark.asyncio
async def test_daemon_connect_before_warmup_and_quarantine(tmp_path):
    events: list[str] = []
    client = FakeMT5IPCClient(call_log=events)
    adapter = MT5ReadOnlyQuoteAdapter(
        symbol="XAUUSD",
        server_utc_offset_minutes=0,
        client=client,
        poll_interval_sec=0.05,
        heartbeat_interval_sec=0.05,
    )
    daemon = PaperSimulationDaemon(
        db_path=str(tmp_path / "mt5_daemon.db"),
        telemetry_path=str(tmp_path / "mt5_telem.json"),
        provider=adapter,
        require_warmup=True,
        auto_backfill_warmup=True,
        watchdog_interval_sec=0.05,
    )

    await daemon.start()
    try:
        assert "initialize" in events
        assert "copy_rates_range" in events
        assert events.index("initialize") < events.index("copy_rates_range")
        assert adapter._dispatch_paused is False
        assert daemon.last_backfill_result is not None
        assert daemon.last_backfill_result["m1_fetched"] == 5

        snap = daemon._record_telemetry_snapshot(is_final=False)
        assert "rejected_spread_spikes" in snap
        assert daemon.observation_runtime.data_source == "MT5_READ_ONLY_TICK_FEED"
    finally:
        await daemon.stop()

    tracker = ObservationLifecycleTracker(db_path=str(tmp_path / "mt5_daemon.db"))
    await tracker.initialize()
    summary = await tracker.get_lifecycle_summary()
    assert summary.valid_observation_days == 0
    assert summary.is_ready_for_evaluation is False

    # Verify Option-A quarantine refuses valid observation claim on MT5 source
    with pytest.raises(ContaminatedObservationDataError):
        await tracker.record_daily_summary(
            ObservationDailySummary(
                calendar_date_utc=datetime.now(timezone.utc).strftime("%Y-%m-%d"),
                observation_day_index=1,
                calendar_day_number=1,
                status=ObservationDayStatus.VALID_OBSERVATION_DAY,
                feed_status="ONLINE",
                valid_quotes_count=25000,
                m1_candles_count=1400,
                m15_candles_count=96,
                h1_candles_count=24,
                data_source="MT5_READ_ONLY_TICK_FEED",
                is_valid_for_60d_goal=True,
            )
        )
