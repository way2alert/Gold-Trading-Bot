"""
Phase B1 Unit Tests: Shared Runtime, DB Path, Secret Redaction & Honest Telemetry.
Project: XAUUSD AI TRADER v2.1
Mode: STRICT PAPER / SIMULATION ONLY
"""
import pytest
from datetime import datetime, timezone
from pathlib import Path

from backend.core.logger import logger, get_recent_logs, redact_secrets
from backend.telemetry.events import PriceTickEvent
from backend.storage.database import DatabaseManager
from backend.storage.repository import StorageRepository
from backend.strategy.schemas import SignalDecision, SignalDirection
from backend.core.types import FeedStatus
from backend.api.server import run_local_server
from backend.daemon.paper_runner import (
    DEFAULT_TELEMETRY_SNAPSHOT_PATH,
    PaperSimulationDaemon,
    resolve_telemetry_path,
)
from backend.market_data.replay_adapter import ReplayMarketDataAdapter


def test_price_tick_preserves_negative_raw_latency():
    """Verifies PriceTickEvent does not clamp negative raw latency measurements."""
    ev = PriceTickEvent(
        bid=2680.10,
        ask=2680.55,
        spread_points=45.0,
        feed_latency_ms=-38.15,
        feed_status="ONLINE",
        source="SIFTINGIO_INDICATIVE_SPOT",
    )
    assert ev.feed_latency_ms == pytest.approx(-38.15)
    assert ev.source == "SIFTINGIO_INDICATIVE_SPOT"


def test_logger_redacts_secrets_and_stores_ring_buffer(monkeypatch):
    """Verifies secret tokens are redacted in in-memory application log ring buffer."""
    monkeypatch.setenv("SIFTING_API_KEY", "super-secret-sifting-token-12345")
    logger.warning("Connecting with super-secret-sifting-token-12345 and Bearer mytoken999")
    logs = get_recent_logs(limit=5, level="WARNING")
    assert len(logs) >= 1
    latest = logs[0]["message"]
    assert "super-secret-sifting-token-12345" not in latest
    assert "mytoken999" not in latest
    assert "[REDACTED]" in latest


@pytest.mark.asyncio
async def test_signal_audit_log_save_and_query(tmp_path):
    """Verifies save_signal_decision and get_signal_history on existing signal_audit_log table."""
    db_file = str(tmp_path / "test_b1_signals.db")
    db = DatabaseManager(db_file)
    await db.connect()
    try:
        repo = StorageRepository(db)
        decision = SignalDecision(
            decision_id="dec-b1-01",
            timestamp_utc=datetime.now(timezone.utc),
            symbol="XAUUSD",
            final_direction=SignalDirection.NO_TRADE,
            candidate_direction=SignalDirection.NO_TRADE,
            feed_status=FeedStatus.ONLINE,
            rejection_reasons=["Warm-up insufficient: 10/200 H1 bars in buffer."],
            idempotency_key="idemp-b1-01",
        )
        await repo.save_signal_decision(decision)
        history = await repo.get_signal_history(limit=10)
        assert len(history) == 1
        assert history[0]["decision_id"] == "dec-b1-01"
        assert history[0]["final_direction"] == "NO_TRADE"
        assert "Warm-up insufficient" in history[0]["payload"]["rejection_reasons"][0]
    finally:
        await db.disconnect()


@pytest.mark.asyncio
async def test_launcher_rejects_non_localhost_binding():
    """Verifies unified launcher enforces strict localhost binding."""
    with pytest.raises(ValueError, match="Refusing non-localhost host"):
        await run_local_server(host="0.0.0.0", port=8000)


def test_telemetry_path_default_and_pytest_isolation(tmp_path, monkeypatch):
    """Preserves data/sifting_24h_telemetry.json outside pytest while isolating pytest runs."""
    # Inside active pytest, omitted telemetry_path must NOT resolve to production telemetry
    daemon_auto = PaperSimulationDaemon(
        db_path=str(tmp_path / "auto.db"),
        provider=ReplayMarketDataAdapter(symbol="XAUUSD"),
    )
    assert daemon_auto.telemetry_path != Path(DEFAULT_TELEMETRY_SNAPSHOT_PATH)
    assert daemon_auto.telemetry_path.parent == tmp_path

    # Explicit tmp_path argument is honored verbatim
    custom_path = tmp_path / "custom_telemetry.json"
    daemon_explicit = PaperSimulationDaemon(
        db_path=str(tmp_path / "explicit.db"),
        provider=ReplayMarketDataAdapter(symbol="XAUUSD"),
        telemetry_path=custom_path,
    )
    assert daemon_explicit.telemetry_path == custom_path

    # Outside pytest without override, default remains data/sifting_24h_telemetry.json
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.delenv("PAPER_TELEMETRY_PATH", raising=False)
    assert resolve_telemetry_path(None, "data/paper_trading.db") == Path(DEFAULT_TELEMETRY_SNAPSHOT_PATH)
