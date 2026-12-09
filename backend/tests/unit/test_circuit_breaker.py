import pytest
from backend.storage.database import DatabaseManager
from backend.storage.repository import StorageRepository
from backend.risk.circuit_breaker import (
    PersistentCircuitBreakerManager,
    CircuitBreakerType
)


@pytest.fixture
async def temp_db(tmp_path):
    db_file = str(tmp_path / "test_cb.db")
    db = DatabaseManager(db_file)
    await db.connect()
    yield db
    await db.disconnect()


@pytest.mark.asyncio
async def test_circuit_breaker_trip_and_persistence(temp_db):
    """Verify that circuit breaker trip persists and survives manager reload."""
    repo = StorageRepository(temp_db)
    cb_manager = PersistentCircuitBreakerManager(repo)

    # 1. Initially clear
    tripped, reason = await cb_manager.is_tripped(CircuitBreakerType.DAILY_LOSS_LIMIT)
    assert tripped is False

    # 2. Trip breaker
    await cb_manager.trip(CircuitBreakerType.DAILY_LOSS_LIMIT, "1.5% daily drawdown exceeded", requires_manual_reset=True)
    tripped, reason = await cb_manager.is_tripped(CircuitBreakerType.DAILY_LOSS_LIMIT)
    assert tripped is True
    assert "1.5% daily drawdown" in reason

    # 3. Simulate process restart by instantiating a fresh manager on same DB
    fresh_cb_manager = PersistentCircuitBreakerManager(repo)
    recovered = await fresh_cb_manager.recover_on_boot()
    assert len(recovered) == 1
    assert recovered[0].key == CircuitBreakerType.DAILY_LOSS_LIMIT.value

    tripped_after_restart, _ = await fresh_cb_manager.is_tripped()
    assert tripped_after_restart is True


@pytest.mark.asyncio
async def test_circuit_breaker_reset(temp_db):
    """Verify circuit breaker reset functionality."""
    repo = StorageRepository(temp_db)
    cb_manager = PersistentCircuitBreakerManager(repo)

    await cb_manager.trip(CircuitBreakerType.MARKET_FEED_COMPROMISED, "WebSocket disconnected")
    tripped, _ = await cb_manager.is_tripped(CircuitBreakerType.MARKET_FEED_COMPROMISED)
    assert tripped is True

    await cb_manager.reset(CircuitBreakerType.MARKET_FEED_COMPROMISED)
    tripped, _ = await cb_manager.is_tripped(CircuitBreakerType.MARKET_FEED_COMPROMISED)
    assert tripped is False


@pytest.mark.asyncio
async def test_multiple_circuit_breakers(temp_db):
    """Verify multiple distinct circuit breaker categories."""
    repo = StorageRepository(temp_db)
    cb_manager = PersistentCircuitBreakerManager(repo)

    await cb_manager.trip(CircuitBreakerType.CONSECUTIVE_LOSS_LIMIT, "2 consecutive losses")
    await cb_manager.trip(CircuitBreakerType.MANUAL_EMERGENCY_STOP, "Operator kill switch")

    tripped, reasons = await cb_manager.is_tripped()
    assert tripped is True
    assert "CONSECUTIVE_LOSS_LIMIT" in reasons
    assert "MANUAL_EMERGENCY_STOP" in reasons

    await cb_manager.reset_all()
    tripped_after, _ = await cb_manager.is_tripped()
    assert tripped_after is False
