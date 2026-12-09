import pytest
import asyncio
from datetime import datetime, timezone
from backend.config.instrument_specs import InstrumentSpec
from backend.storage.database import DatabaseManager
from backend.storage.repository import StorageRepository
from backend.risk.circuit_breaker import PersistentCircuitBreakerManager, CircuitBreakerType
from backend.risk.manager import RiskManager
from backend.broker.schemas import OrderIntent
from backend.broker.paper_broker import PaperBroker
from backend.broker.execution_bridge import recover_system_state
from backend.strategy.schemas import SignalDecision, SignalDirection
from backend.core.types import PriceQuote, FeedStatus


@pytest.fixture
async def system_setup(tmp_path):
    db_file = str(tmp_path / "test_concurrency.db")
    db = DatabaseManager(db_file)
    await db.connect()
    repo = StorageRepository(db)
    cb_manager = PersistentCircuitBreakerManager(repo)
    spec = InstrumentSpec(symbol="XAUUSD", tick_size=0.01, tick_value=1.0)
    rm = RiskManager(repo, cb_manager, spec)
    broker = PaperBroker(repo, rm, spec)
    yield db, repo, cb_manager, rm, broker, db_file
    await db.disconnect()


def make_quote() -> PriceQuote:
    now_utc = datetime.now(timezone.utc)
    return PriceQuote(
        symbol="XAUUSD", bid=2650.0, ask=2650.3,
        timestamp_utc=now_utc, provider_timestamp_utc=now_utc,
        source="twelvedata", feed_status=FeedStatus.ONLINE
    )


def make_intent(key: str) -> OrderIntent:
    now_utc = datetime.now(timezone.utc)
    decision = SignalDecision(
        decision_id=f"dec-{key}",
        timestamp_utc=now_utc,
        final_direction=SignalDirection.BUY,
        candidate_direction=SignalDirection.BUY,
        feed_status=FeedStatus.ONLINE,
        idempotency_key=key
    )
    return OrderIntent(
        signal_decision=decision,
        direction="BUY",
        approved_lots=0.10,
        entry_price=2650.30,
        sl_price=2645.00,
        tp_price=2660.00,
        idempotency_key=key
    )


@pytest.mark.asyncio
async def test_concurrent_order_requests_race_condition(system_setup):
    """
    CRITICAL REQUIREMENT:
    Verify that concurrent order events strictly result in exactly 1 open position,
    and all others are rejected by the concurrency lock.
    """
    _, _, _, _, broker, _ = system_setup
    quote = make_quote()

    # Launch 5 concurrent order intents with distinct idempotency keys
    tasks = [
        broker.open_position(make_intent(f"conc_{i}"), quote)
        for i in range(5)
    ]
    results = await asyncio.gather(*tasks)

    successes = [r for r in results if r.success]
    failures = [r for r in results if not r.success]

    # Exactly 1 must succeed; 4 must fail
    assert len(successes) == 1
    assert len(failures) == 4
    assert all("Maximum one open position limit reached" in f.message for f in failures)


@pytest.mark.asyncio
async def test_duplicate_order_idempotency_rejection(system_setup):
    """Verify that duplicate order with the same idempotency key is rejected."""
    _, _, _, _, broker, _ = system_setup
    quote = make_quote()
    intent = make_intent("duplicate_key_123")

    # First attempt succeeds
    r1 = await broker.open_position(intent, quote)
    assert r1.success is True

    # Duplicate attempt with identical key must be rejected
    r2 = await broker.open_position(intent, quote)
    assert r2.success is False
    assert "Duplicate order detected" in r2.message


@pytest.mark.asyncio
async def test_system_restart_recovery(system_setup):
    """
    CRITICAL REQUIREMENT:
    Verify that application restart reconstructs active open position and
    circuit breakers from SQLite disk storage.
    """
    db, repo, cb_manager, rm, broker, db_file = system_setup
    quote = make_quote()

    # 1. Open position and trip a circuit breaker in session 1
    await broker.open_position(make_intent("recover_pos_1"), quote)
    await cb_manager.trip(CircuitBreakerType.DAILY_LOSS_LIMIT, "1.5% daily drawdown reached")

    # 2. Simulate process crash / restart: close DB connection
    await db.disconnect()

    # 3. Create fresh instances on the same SQLite file
    fresh_db = DatabaseManager(db_file)
    fresh_repo = StorageRepository(fresh_db)
    fresh_cb = PersistentCircuitBreakerManager(fresh_repo)
    spec = InstrumentSpec(symbol="XAUUSD", tick_size=0.01, tick_value=1.0)
    fresh_rm = RiskManager(fresh_repo, fresh_cb, spec)
    fresh_broker = PaperBroker(fresh_repo, fresh_rm, spec)

    recovery_report = await recover_system_state(fresh_db, fresh_cb, fresh_broker)

    # 4. Assert recovered state
    assert recovery_report["recovery_status"] == "SUCCESS"
    assert CircuitBreakerType.DAILY_LOSS_LIMIT.value in recovery_report["active_circuit_breakers"]
    assert fresh_broker.active_position is not None
    assert fresh_broker.active_position.position_id == recovery_report["active_paper_position"]
    assert fresh_broker.active_position.entry_price == broker.active_position.entry_price

    await fresh_db.disconnect()
