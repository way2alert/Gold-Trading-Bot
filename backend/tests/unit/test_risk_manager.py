import pytest
from datetime import datetime, timezone
from backend.config.instrument_specs import InstrumentSpec
from backend.storage.database import DatabaseManager
from backend.storage.repository import StorageRepository
from backend.risk.circuit_breaker import PersistentCircuitBreakerManager, CircuitBreakerType
from backend.risk.manager import RiskManager, RiskRejectionReason


@pytest.fixture
async def risk_setup(tmp_path):
    db_file = str(tmp_path / "test_risk.db")
    db = DatabaseManager(db_file)
    await db.connect()
    repo = StorageRepository(db)
    cb_manager = PersistentCircuitBreakerManager(repo)
    spec = InstrumentSpec(
        symbol="XAUUSD",
        contract_size=100.0,
        tick_size=0.01,
        tick_value=1.00,
        min_lot=0.01,
        max_lot=20.00,
        lot_step=0.01
    )
    rm = RiskManager(
        repo=repo,
        circuit_breakers=cb_manager,
        spec=spec,
        max_risk_pct_per_trade=0.005,
        max_daily_loss_pct=0.015,
        max_daily_trades=3,
        max_consecutive_losses=2
    )
    yield rm, repo, cb_manager
    await db.disconnect()


@pytest.mark.asyncio
async def test_risk_manager_clean_approval(risk_setup):
    """Verify standard risk approval for valid parameters."""
    rm, _, _ = risk_setup
    result = await rm.validate_new_trade(
        account_equity=10000.0,
        direction="BUY",
        entry_price=2650.00,
        sl_price=2645.00,
        tp_price=2660.00
    )
    assert result.is_approved is True
    assert result.approved_lots == 0.10
    assert result.effective_risk_percentage == 0.50


@pytest.mark.asyncio
async def test_risk_manager_consecutive_losses_limit(risk_setup):
    """Verify trading is paused after 2 consecutive losing trades."""
    rm, _, _ = risk_setup
    now_utc = datetime(2026, 11, 23, 10, 0, 0, tzinfo=timezone.utc)

    # Trade 1: Loss
    await rm.record_trade_completion(-45.0, now_utc)
    res1 = await rm.validate_new_trade(9955.0, "BUY", 2650.0, 2645.0, 2660.0, now_utc)
    assert res1.is_approved is True

    # Trade 2: Second consecutive loss -> Triggers consecutive loss pause!
    await rm.record_trade_completion(-50.0, now_utc)
    res2 = await rm.validate_new_trade(9905.0, "BUY", 2650.0, 2645.0, 2660.0, now_utc)
    assert res2.is_approved is False
    assert res2.rejection_reason in (RiskRejectionReason.CONSECUTIVE_LOSS_LIMIT_REACHED, RiskRejectionReason.CIRCUIT_BREAKER_ACTIVE, RiskRejectionReason.DAILY_HALTED)


@pytest.mark.asyncio
async def test_risk_manager_daily_loss_limit(risk_setup):
    """Verify 1.5% maximum daily loss limit shuts down trading for the day."""
    rm, _, _ = risk_setup
    now_utc = datetime(2026, 11, 23, 10, 0, 0, tzinfo=timezone.utc)

    # 1.5% of $10,000 = $150.00.
    # Record a loss of -$160.00
    await rm.record_trade_completion(-160.0, now_utc)

    res = await rm.validate_new_trade(9840.0, "BUY", 2650.0, 2645.0, 2660.0, now_utc)
    assert res.is_approved is False
    assert res.rejection_reason in (RiskRejectionReason.DAILY_LOSS_LIMIT_EXCEEDED, RiskRejectionReason.CIRCUIT_BREAKER_ACTIVE, RiskRejectionReason.DAILY_HALTED)


@pytest.mark.asyncio
async def test_risk_manager_max_daily_trades(risk_setup):
    """Verify maximum 3 trades per day limit blocks 4th trade."""
    rm, _, _ = risk_setup
    now_utc = datetime(2026, 11, 23, 10, 0, 0, tzinfo=timezone.utc)

    # 3 accepted entries opened
    await rm.record_trade_opened(10000.0, now_utc)
    await rm.record_trade_completion(50.0, now_utc)
    await rm.record_trade_opened(10050.0, now_utc)
    await rm.record_trade_completion(40.0, now_utc)
    await rm.record_trade_opened(10090.0, now_utc)
    await rm.record_trade_completion(60.0, now_utc)

    # 4th trade attempted
    res = await rm.validate_new_trade(10150.0, "BUY", 2650.0, 2645.0, 2660.0, now_utc)
    assert res.is_approved is False
    assert res.rejection_reason in (RiskRejectionReason.MAX_DAILY_TRADES_REACHED, RiskRejectionReason.CIRCUIT_BREAKER_ACTIVE, RiskRejectionReason.DAILY_HALTED)


@pytest.mark.asyncio
async def test_risk_manager_invalid_price_levels(risk_setup):
    """Verify rejection when order prices are inverted or invalid."""
    rm, _, _ = risk_setup

    # BUY with SL > Entry
    r1 = await rm.validate_new_trade(10000.0, "BUY", entry_price=2650.0, sl_price=2655.0, tp_price=2660.0)
    assert r1.is_approved is False
    assert r1.rejection_reason == RiskRejectionReason.INVALID_ORDER_PRICES

    # SELL with TP > Entry
    r2 = await rm.validate_new_trade(10000.0, "SELL", entry_price=2650.0, sl_price=2655.0, tp_price=2655.0)
    assert r2.is_approved is False
    assert r2.rejection_reason == RiskRejectionReason.INVALID_ORDER_PRICES
