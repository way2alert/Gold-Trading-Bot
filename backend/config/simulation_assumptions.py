from pydantic import BaseModel, Field


class SimulationAssumptionsConfig(BaseModel):
    """
    SIMULATION EXECUTION ASSUMPTIONS.
    
    WARNING: These friction and pricing parameters are UNVERIFIED SIMULATION ASSUMPTIONS.
    They do NOT reflect official TradeWill execution parameters or live execution guarantees.
    All reports and UI cards must label these clearly as SIMULATION ASSUMPTIONS.
    """
    SIMULATION_SPREAD_POINTS: float = Field(
        default=30.0,
        description="Assumed average bid/ask spread on gold in points (30.0 points = $0.30 per oz)"
    )
    SIMULATION_SLIPPAGE_POINTS: float = Field(
        default=5.0,
        description="Assumed average execution slippage in points (5.0 points = $0.05 per oz)"
    )
    SIMULATION_EXIT_SLIPPAGE_POINTS: float = Field(
        default=5.0,
        description="Assumed average exit execution slippage in points (5.0 points = $0.05 per oz)"
    )
    SIMULATION_GAP_SLIPPAGE_POINTS: float = Field(
        default=10.0,
        description="Assumed additional adverse gap slippage on stop-loss gap-through in points (10.0 points = $0.10 per oz)"
    )
    SIMULATION_GAP_THRESHOLD_POINTS: float = Field(
        default=20.0,
        description="Assumed price penetration threshold beyond SL to classify as gap-through (20.0 points = $0.20 per oz)"
    )
    SIMULATION_COMMISSION_PER_LOT: float = Field(
        default=5.00,
        description="Assumed round-turn commission per standard lot in USD"
    )
    SIMULATION_SWAP_LONG_POINTS: float = Field(
        default=-12.5,
        description="Assumed overnight financing debit points for long positions at 00:00 UTC rollover"
    )
    SIMULATION_SWAP_SHORT_POINTS: float = Field(
        default=4.2,
        description="Assumed overnight financing credit points for short positions at 00:00 UTC rollover"
    )
    IS_BROKER_VERIFIED: bool = Field(
        default=False,
        description="Permanent flag confirming these parameters are simulation approximations only"
    )
    LABEL: str = Field(
        default="SIMULATION_ASSUMPTIONS_UNVERIFIED",
        description="Prominent telemetry label"
    )


# Default singleton instance for paper simulation
DEFAULT_SIMULATION_ASSUMPTIONS = SimulationAssumptionsConfig()
