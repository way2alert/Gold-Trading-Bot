from enum import Enum
from typing import Optional
from datetime import datetime
from pydantic import BaseModel, Field


class SpecVerificationStatus(str, Enum):
    """
    Verification status of broker-specific instrument specifications.
    All broker specifications MUST remain UNVERIFIED until official broker
    API documentation or verified account parameter dumps are provided.
    """
    UNVERIFIED = "UNVERIFIED"
    BROKER_VERIFIED = "BROKER_VERIFIED"


class InstrumentSpec(BaseModel):
    """
    Broker-instrument-specific execution specifications for XAUUSD.
    When status is UNVERIFIED, this specification CANNOT be used for
    broker-specific order execution or live risk sizing.
    """
    symbol: str = Field(default="XAUUSD", description="Instrument trading symbol")
    contract_size: float = Field(default=100.0, description="Contract size (ounces per standard lot)")
    quote_currency: str = Field(default="USD", description="Currency in which quote is denominated")
    account_currency: str = Field(default="USD", description="Base account balance currency")
    tick_size: float = Field(default=0.01, description="Minimum price fluctuation ($0.01)")
    tick_value: float = Field(default=1.00, description="Monetary value of 1 tick for 1.0 standard lot")
    min_lot: float = Field(default=0.01, description="Minimum executable lot volume")
    max_lot: float = Field(default=20.00, description="Maximum executable lot volume per order")
    lot_step: float = Field(default=0.01, description="Allowed volume quantization increment")
    verification_status: SpecVerificationStatus = Field(
        default=SpecVerificationStatus.UNVERIFIED,
        description="Must be BROKER_VERIFIED before live broker-specific sizing is allowed"
    )
    verification_source: Optional[str] = Field(
        default=None,
        description="Official documentation URL or API endpoint source confirming specifications"
    )
    verified_at: Optional[datetime] = Field(
        default=None,
        description="UTC timestamp when specifications were confirmed"
    )

    @property
    def is_verified(self) -> bool:
        return self.verification_status == SpecVerificationStatus.BROKER_VERIFIED


# ==============================================================================
# UNVERIFIED DEFAULT SPECIFICATIONS (SAFETY LOCKOUT ACTIVE)
# NOTE: The values below are ASSUMPTIONS and MUST NOT be labeled as TradeWill verified.
# ==============================================================================
UNVERIFIED_TRADEWILL_XAUUSD_SPEC = InstrumentSpec(
    symbol="XAUUSD",
    contract_size=100.0,
    quote_currency="USD",
    account_currency="USD",
    tick_size=0.01,
    tick_value=1.00,
    min_lot=0.01,
    max_lot=20.00,
    lot_step=0.01,
    verification_status=SpecVerificationStatus.UNVERIFIED,
    verification_source=None,
    verified_at=None,
)

# Standard alias for simulation and backtesting modules
XAUUSD_SPEC_UNVERIFIED = UNVERIFIED_TRADEWILL_XAUUSD_SPEC


class UnverifiedBrokerSpecificationError(PermissionError):
    """Raised when broker-specific position sizing or order execution is attempted with unverified specs."""
    pass


def get_verified_broker_spec(spec: InstrumentSpec = UNVERIFIED_TRADEWILL_XAUUSD_SPEC) -> InstrumentSpec:
    """
    Returns the broker specification if verified; otherwise raises UnverifiedBrokerSpecificationError.
    Guarantees broker-specific sizing cannot run against assumed values.
    """
    if not spec.is_verified:
        raise UnverifiedBrokerSpecificationError(
            f"Broker specification for '{spec.symbol}' is {spec.verification_status.value}. "
            f"Broker-specific position sizing is strictly disabled until verified by official documentation."
        )
    return spec
