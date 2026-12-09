import pytest
from backend.config.instrument_specs import (
    InstrumentSpec,
    SpecVerificationStatus,
    UNVERIFIED_TRADEWILL_XAUUSD_SPEC,
    UnverifiedBrokerSpecificationError
)
from backend.risk.schemas import SizingRejectionReason
from backend.risk.sizing import (
    BrokerPositionSizingEngine,
    SimulationSizingModel
)


def test_broker_sizing_engine_refuses_unverified_specs():
    """Verify broker-specific sizing strictly raises UnverifiedBrokerSpecificationError."""
    engine = BrokerPositionSizingEngine(UNVERIFIED_TRADEWILL_XAUUSD_SPEC)
    with pytest.raises(UnverifiedBrokerSpecificationError) as exc_info:
        engine.calculate_lots(account_equity=10000.0, entry_price=2650.0, stop_loss_price=2645.0)
    assert "permanently disabled until verified" in str(exc_info.value)


def test_simulation_sizing_exact_math():
    """
    Verify standard simulation sizing math:
    Equity = $10,000, Risk = 0.5% ($50).
    Entry = 2650.00, SL = 2645.00 -> SL Dist = $5.00 = 500 ticks.
    Tick value = $1.00. Risk/lot = $500.
    Expected lots = $50 / $500 = 0.10 lots.
    """
    spec = InstrumentSpec(
        symbol="XAUUSD",
        contract_size=100.0,
        tick_size=0.01,
        tick_value=1.00,
        min_lot=0.01,
        max_lot=20.00,
        lot_step=0.01
    )
    model = SimulationSizingModel(spec)
    result = model.calculate_lots(
        account_equity=10000.0,
        entry_price=2650.00,
        stop_loss_price=2645.00,
        risk_percentage=0.005
    )

    assert result.is_approved is True
    assert result.is_simulation_only is True
    assert result.quantized_lots == 0.10
    assert result.raw_lots == 0.10
    assert result.risk_capital_currency == 50.0
    assert result.effective_risk_percentage == 0.50
    assert result.sl_distance_price == 5.0
    assert result.sl_distance_ticks == 500.0


def test_lot_step_quantization_flooring_safety():
    """
    CRITICAL SAFETY REQUIREMENT:
    Verify that raw lots are strictly floored to lot_step to prevent risk inflation.
    Never round up!
    """
    spec = InstrumentSpec(
        symbol="XAUUSD",
        contract_size=100.0,
        tick_size=0.01,
        tick_value=1.00,
        min_lot=0.01,
        max_lot=20.00,
        lot_step=0.01
    )
    model = SimulationSizingModel(spec)

    # Equity = $10,000, Risk 0.5% = $50.
    # SL distance = $4.65 -> 465 ticks -> $465/lot.
    # Raw lots = 50 / 465 = 0.1075268... lots.
    result = model.calculate_lots(
        account_equity=10000.0,
        entry_price=2650.00,
        stop_loss_price=2645.35,
        risk_percentage=0.005
    )

    assert result.is_approved is True
    # Must floor to 0.10, NEVER round up to 0.11!
    assert result.quantized_lots == 0.10
    # Effective risk percentage must be strictly <= 0.50%
    assert result.effective_risk_percentage <= 0.500001
    assert result.effective_risk_percentage == round((0.10 * 465.0 / 10000.0) * 100.0, 4)


def test_minimum_lot_rejection_when_risk_exceeded():
    """
    CRITICAL REQUIREMENT:
    Rejection whenever minimum lot would exceed the configured risk budget.
    Never round up to min lot if it violates the 0.5% risk limit.
    """
    spec = InstrumentSpec(
        symbol="XAUUSD",
        contract_size=100.0,
        tick_size=0.01,
        tick_value=1.00,
        min_lot=0.01,
        max_lot=20.00,
        lot_step=0.01
    )
    model = SimulationSizingModel(spec)

    # Small account: Equity = $500.
    # 0.5% Risk Budget = $2.50.
    # SL distance = $5.00 -> $500/lot.
    # Raw lots = 2.50 / 500 = 0.005 lots.
    # 0.005 is less than min_lot (0.01).
    # If 0.01 were traded, loss would be $5.00 = 1.0% (> 0.5%).
    result = model.calculate_lots(
        account_equity=500.0,
        entry_price=2650.00,
        stop_loss_price=2645.00,
        risk_percentage=0.005
    )

    assert result.is_approved is False
    assert result.rejection_reason == SizingRejectionReason.MIN_LOT_EXCEEDS_RISK_BUDGET
    assert "exceeding allowed risk budget" in result.message


def test_maximum_lot_capping():
    """Verify orders exceeding maximum permissible lot are safely capped."""
    spec = InstrumentSpec(
        symbol="XAUUSD",
        contract_size=100.0,
        tick_size=0.01,
        tick_value=1.00,
        min_lot=0.01,
        max_lot=5.00,  # Max 5 lots
        lot_step=0.01
    )
    model = SimulationSizingModel(spec)

    # Large account: Equity = $1,000,000, 0.5% Risk = $5,000.
    # SL = $1.00 -> 100 ticks = $100/lot.
    # Raw lots = 5,000 / 100 = 50.0 lots (> max_lot 5.0).
    result = model.calculate_lots(
        account_equity=1000000.0,
        entry_price=2650.00,
        stop_loss_price=2649.00,
        risk_percentage=0.005
    )

    assert result.is_approved is True
    assert result.quantized_lots == 5.00  # Capped at max_lot
    assert result.effective_risk_percentage < 0.50


def test_account_currency_conversion():
    """Verify sizing math when account currency conversion factor applies."""
    spec = InstrumentSpec(
        symbol="XAUUSD",
        contract_size=100.0,
        quote_currency="USD",
        account_currency="EUR",
        tick_size=0.01,
        tick_value=1.00,  # $1.00 USD per tick
        min_lot=0.01,
        max_lot=20.00,
        lot_step=0.01
    )
    model = SimulationSizingModel(spec)

    # Account Equity = 10,000 EUR. Risk 0.5% = 50 EUR.
    # Exchange rate USD to EUR = 0.90 EUR per USD.
    # Tick value in EUR = $1.00 * 0.90 = 0.90 EUR.
    # SL Distance = $5.00 = 500 ticks.
    # Risk per standard lot in EUR = 500 * 0.90 = 450 EUR.
    # Raw lots = 50 / 450 = 0.1111... lots -> quantized = 0.11 lots.
    result = model.calculate_lots(
        account_equity=10000.0,
        entry_price=2650.00,
        stop_loss_price=2645.00,
        risk_percentage=0.005,
        quote_to_account_rate=0.90
    )

    assert result.is_approved is True
    assert result.quantized_lots == 0.11
    assert result.tick_value_account_currency == 0.90
    assert result.effective_risk_percentage <= 0.50


def test_invalid_parameters_rejection():
    """Verify rejection on negative equity, zero stop distance, or invalid specs."""
    spec = InstrumentSpec(symbol="XAUUSD")
    model = SimulationSizingModel(spec)

    # Negative equity
    r1 = model.calculate_lots(account_equity=-1000.0, entry_price=2650.0, stop_loss_price=2645.0)
    assert r1.is_approved is False
    assert r1.rejection_reason == SizingRejectionReason.INVALID_ACCOUNT_EQUITY

    # Zero stop distance
    r2 = model.calculate_lots(account_equity=10000.0, entry_price=2650.0, stop_loss_price=2650.0)
    assert r2.is_approved is False
    assert r2.rejection_reason == SizingRejectionReason.INVALID_STOP_DISTANCE

    # Invalid spec
    bad_spec = InstrumentSpec(symbol="XAUUSD", tick_size=0.0)
    bad_model = SimulationSizingModel(bad_spec)
    r3 = bad_model.calculate_lots(account_equity=10000.0, entry_price=2650.0, stop_loss_price=2645.0)
    assert r3.is_approved is False
    assert r3.rejection_reason == SizingRejectionReason.INVALID_SPECIFICATION_VALUES
