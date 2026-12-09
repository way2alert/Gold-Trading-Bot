import pytest
from backend.config.instrument_specs import (
    InstrumentSpec,
    SpecVerificationStatus,
    UNVERIFIED_TRADEWILL_XAUUSD_SPEC,
    UnverifiedBrokerSpecificationError,
    get_verified_broker_spec
)
from backend.config.simulation_assumptions import (
    SimulationAssumptionsConfig,
    DEFAULT_SIMULATION_ASSUMPTIONS
)
from backend.config.settings import settings


def test_unverified_specs_status_lockout():
    """Verify default broker specifications are UNVERIFIED and locked out."""
    assert UNVERIFIED_TRADEWILL_XAUUSD_SPEC.verification_status == SpecVerificationStatus.UNVERIFIED
    assert UNVERIFIED_TRADEWILL_XAUUSD_SPEC.is_verified is False
    assert UNVERIFIED_TRADEWILL_XAUUSD_SPEC.verification_source is None

    # Broker sizing must be rejected when status is UNVERIFIED
    with pytest.raises(UnverifiedBrokerSpecificationError) as exc_info:
        get_verified_broker_spec(UNVERIFIED_TRADEWILL_XAUUSD_SPEC)
    assert "strictly disabled until verified" in str(exc_info.value)


def test_verified_spec_allowed():
    """Verify that only explicitly verified specifications are permitted."""
    verified_spec = InstrumentSpec(
        symbol="XAUUSD",
        contract_size=100.0,
        verification_status=SpecVerificationStatus.BROKER_VERIFIED,
        verification_source="https://official-broker-doc.com/specs"
    )
    assert verified_spec.is_verified is True
    assert get_verified_broker_spec(verified_spec) == verified_spec


def test_simulation_assumptions_prominent_labeling():
    """Verify that simulation assumptions are explicitly marked as unverified."""
    assumptions = DEFAULT_SIMULATION_ASSUMPTIONS
    assert assumptions.IS_BROKER_VERIFIED is False
    assert assumptions.LABEL == "SIMULATION_ASSUMPTIONS_UNVERIFIED"
    assert assumptions.SIMULATION_SPREAD_POINTS == 30.0
    assert assumptions.SIMULATION_SLIPPAGE_POINTS == 5.0
    assert assumptions.SIMULATION_COMMISSION_PER_LOT == 5.00


def test_settings_safety_invariants():
    """Verify critical safety configuration invariants."""
    assert settings.ENABLE_TRADEWILL_ADAPTER is False
    assert settings.ACTIVE_BROKER == "paper"
    assert settings.MAX_FEED_LATENCY_MS == 3000
    assert settings.MAX_ALLOWED_SPREAD_POINTS == 80.0
