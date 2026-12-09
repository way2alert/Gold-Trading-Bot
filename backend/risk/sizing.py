import math
from typing import Optional
from backend.config.instrument_specs import (
    InstrumentSpec,
    SpecVerificationStatus,
    UnverifiedBrokerSpecificationError
)
from backend.risk.schemas import (
    SizingRejectionReason,
    PositionSizingResult
)


class BrokerPositionSizingEngine:
    """
    Broker-Specific Position Sizing Gatekeeper.
    
    SAFETY INVARIANT:
    All TradeWill specifications are initialized as UNVERIFIED.
    This engine refuses to calculate position sizing for unverified broker specifications
    and strictly raises UnverifiedBrokerSpecificationError.
    """
    def __init__(self, spec: InstrumentSpec):
        self.spec = spec

    def calculate_lots(self, *args, **kwargs) -> PositionSizingResult:
        if not self.spec.is_verified:
            raise UnverifiedBrokerSpecificationError(
                f"Broker specification for '{self.spec.symbol}' is {self.spec.verification_status.value}. "
                f"Broker-specific position sizing is permanently disabled until verified by official documentation."
            )
        raise NotImplementedError("Live broker sizing is not enabled in paper environment.")


class SimulationSizingModel:
    """
    SIMULATION ONLY - POSITION SIZING MODEL.
    
    Mathematical & Safety Guarantees:
    1. Label: Clearly marked as SIMULATION ONLY.
    2. Zero Rounding-Up Past Risk Budget:
       Raw lots are ALWAYS floored to the nearest lot_step.
    3. Minimum Lot Protection:
       If the smallest allowed lot size (e.g. 0.01) would incur a loss greater than
       the allocated risk capital (0.5%), the trade is REJECTED with
       MIN_LOT_EXCEEDS_RISK_BUDGET. The engine NEVER rounds up to min_lot.
    4. Account Currency Conversion:
       Converts tick value to account currency using quote_to_account exchange rate.
    """
    LABEL = "SIMULATION ONLY - NOT VERIFIED AGAINST BROKER"

    def __init__(self, spec: InstrumentSpec):
        self.spec = spec

    def calculate_lots(
        self,
        account_equity: float,
        entry_price: float,
        stop_loss_price: float,
        risk_percentage: float = 0.005,  # 0.5% default
        quote_to_account_rate: float = 1.0,  # 1.0 for USD/USD
        direction: str = "BUY",
        signal_spread_usd: float = 0.0,
        entry_gap_usd: float = 0.0,
        entry_slippage_usd: float = 0.0,
        exit_slippage_usd: float = 0.0,
        commission_per_lot: float = 0.0,
        nominal_stop_distance_usd: Optional[float] = None,
        entry_price_is_executable: bool = False,
    ) -> PositionSizingResult:
        """
        Calculates quantized lot size adhering to strict risk budget and volume constraints.
        If friction parameters are supplied, routes through calculate_friction_adjusted_lots.
        """
        if (
            signal_spread_usd > 0
            or entry_gap_usd > 0
            or entry_slippage_usd > 0
            or exit_slippage_usd > 0
            or commission_per_lot > 0
            or nominal_stop_distance_usd is not None
            or entry_price_is_executable
        ):
            return self.calculate_friction_adjusted_lots(
                account_equity=account_equity,
                entry_price=entry_price,
                stop_loss_price=stop_loss_price,
                direction=direction,
                signal_spread_usd=signal_spread_usd,
                entry_gap_usd=entry_gap_usd,
                entry_slippage_usd=entry_slippage_usd,
                exit_slippage_usd=exit_slippage_usd,
                commission_per_lot=commission_per_lot,
                risk_percentage=risk_percentage,
                quote_to_account_rate=quote_to_account_rate,
                nominal_stop_distance_usd=nominal_stop_distance_usd,
                entry_price_is_executable=entry_price_is_executable,
            )

        # 1. Validate Account Equity
        if account_equity <= 0:
            return PositionSizingResult(
                is_approved=False,
                risk_capital_currency=0.0,
                sl_distance_price=0.0,
                sl_distance_ticks=0.0,
                rejection_reason=SizingRejectionReason.INVALID_ACCOUNT_EQUITY,
                message=f"Account equity must be positive, got {account_equity}"
            )

        # 2. Validate Stop Distance
        sl_distance_price = abs(entry_price - stop_loss_price)
        if sl_distance_price <= 0:
            return PositionSizingResult(
                is_approved=False,
                risk_capital_currency=account_equity * risk_percentage,
                sl_distance_price=0.0,
                sl_distance_ticks=0.0,
                rejection_reason=SizingRejectionReason.INVALID_STOP_DISTANCE,
                message=f"Stop loss distance must be positive, got entry={entry_price}, SL={stop_loss_price}"
            )

        # 3. Validate Instrument Specification Values
        if (
            self.spec.tick_size <= 0
            or self.spec.tick_value <= 0
            or self.spec.min_lot <= 0
            or self.spec.max_lot < self.spec.min_lot
            or self.spec.lot_step <= 0
            or self.spec.contract_size <= 0
            or quote_to_account_rate <= 0
        ):
            return PositionSizingResult(
                is_approved=False,
                risk_capital_currency=account_equity * risk_percentage,
                sl_distance_price=sl_distance_price,
                sl_distance_ticks=0.0,
                rejection_reason=SizingRejectionReason.INVALID_SPECIFICATION_VALUES,
                message="Instrument specification contains invalid or non-positive values"
            )

        # 4. Core Quantitative Sizing Math
        risk_capital = account_equity * risk_percentage
        sl_distance_ticks = sl_distance_price / self.spec.tick_size
        tick_value_account = self.spec.tick_value * quote_to_account_rate

        # Risk in account currency for 1.0 standard lot
        risk_per_standard_lot = sl_distance_ticks * tick_value_account
        if risk_per_standard_lot <= 0:
            return PositionSizingResult(
                is_approved=False,
                rejection_reason=SizingRejectionReason.INVALID_STOP_DISTANCE,
                message="Calculated risk per lot is zero or negative."
            )

        raw_lots = risk_capital / risk_per_standard_lot

        # 5. Lot-Step Flooring (Never round up!)
        # Use small epsilon (1e-9) to counteract binary floating-point representation artifacts
        quantized_lots = math.floor((raw_lots + 1e-9) / self.spec.lot_step) * self.spec.lot_step
        quantized_lots = round(quantized_lots, 4)

        # 6. Minimum Lot Rejection Guard
        if quantized_lots < self.spec.min_lot:
            min_lot_loss = self.spec.min_lot * risk_per_standard_lot
            min_lot_risk_pct = (min_lot_loss / account_equity) * 100.0
            return PositionSizingResult(
                is_approved=False,
                quantized_lots=quantized_lots,
                raw_lots=raw_lots,
                risk_capital_currency=risk_capital,
                effective_risk_percentage=round(min_lot_risk_pct, 4),
                sl_distance_price=sl_distance_price,
                sl_distance_ticks=sl_distance_ticks,
                tick_value_account_currency=tick_value_account,
                rejection_reason=SizingRejectionReason.MIN_LOT_EXCEEDS_RISK_BUDGET,
                message=(
                    f"Minimum lot size ({self.spec.min_lot}) would risk ${min_lot_loss:.2f} "
                    f"({min_lot_risk_pct:.3f}%), exceeding allowed risk budget of "
                    f"${risk_capital:.2f} ({risk_percentage * 100:.2f}%). Order strictly rejected."
                )
            )

        # 7. Maximum Lot Handling
        if quantized_lots > self.spec.max_lot:
            quantized_lots = self.spec.max_lot

        # 8. Effective Risk Calculation
        effective_loss = quantized_lots * risk_per_standard_lot
        effective_risk_pct = (effective_loss / account_equity) * 100.0

        return PositionSizingResult(
            is_approved=True,
            quantized_lots=quantized_lots,
            raw_lots=round(raw_lots, 4),
            risk_capital_currency=round(risk_capital, 2),
            effective_risk_percentage=round(effective_risk_pct, 4),
            sl_distance_price=round(sl_distance_price, 4),
            sl_distance_ticks=round(sl_distance_ticks, 2),
            tick_value_account_currency=round(tick_value_account, 4),
            is_simulation_only=True,
            rejection_reason=None,
            message=(
                f"Sizing approved: {quantized_lots} lots risks ${effective_loss:.2f} "
                f"({effective_risk_pct:.3f}% of equity) with SL distance of {sl_distance_price:.2f}."
            )
        )

    def calculate_friction_adjusted_lots(
        self,
        account_equity: float,
        entry_price: float,
        stop_loss_price: float,
        direction: str = "BUY",
        signal_spread_usd: float = 0.25,
        entry_gap_usd: float = 0.0,
        entry_slippage_usd: float = 0.05,
        exit_slippage_usd: float = 0.05,
        commission_per_lot: float = 5.00,
        risk_percentage: float = 0.005,  # 0.5% default
        quote_to_account_rate: float = 1.0,
        nominal_stop_distance_usd: Optional[float] = None,
        entry_price_is_executable: bool = False,
    ) -> PositionSizingResult:
        """
        Friction-Adjusted Position Sizing adhering to strict 0.5% risk budget.
        Accounts for:
        - Nominal stop distance (D_nom)
        - Signal-time spread (S_sig)
        - Entry gap (Delta P_gap)
        - Entry slippage (Slip_ent)
        - Exit slippage (Slip_ext)
        - Round-turn commission ($5.00/lot default)
        
        Zero double-counting:
        Under Convention B:
        - For BUY: sl_price is Bid_sig - D_nom. Distance abs(entry - sl) = D_nom.
          Spread is added once.
        - For SELL: sl_price is Ask_sig + D_nom = Bid_sig + S_sig + D_nom.
          If entry_price is Bid_sig, abs(sl - entry) = D_nom + S_sig.
          Spread is ALREADY included in abs(sl - entry); it is not added again.
        """
        # 1. Validate Account Equity
        if account_equity <= 0:
            return PositionSizingResult(
                is_approved=False,
                risk_capital_currency=0.0,
                sl_distance_price=0.0,
                sl_distance_ticks=0.0,
                rejection_reason=SizingRejectionReason.INVALID_ACCOUNT_EQUITY,
                message=f"Account equity must be positive, got {account_equity}"
            )

        # 2. Derive Nominal Distance D_nom (zero spread double-counting, reject invalid/inside-spread stops)
        if nominal_stop_distance_usd is not None:
            d_nom = float(nominal_stop_distance_usd)
        else:
            raw_diff = abs(entry_price - stop_loss_price)
            if signal_spread_usd > 0 and (
                entry_price_is_executable or direction.upper() == "SELL"
            ):
                # When entry_price is executable (BUY@Ask, SELL@Bid) or SELL under Convention B,
                # raw_diff already includes signal_spread_usd once; strip it and reject if <= 0.
                d_nom = round(raw_diff - signal_spread_usd, 4) if raw_diff > signal_spread_usd else 0.0
            else:
                d_nom = raw_diff

        if d_nom <= 0:
            return PositionSizingResult(
                is_approved=False,
                risk_capital_currency=account_equity * risk_percentage,
                sl_distance_price=0.0,
                sl_distance_ticks=0.0,
                rejection_reason=SizingRejectionReason.INVALID_STOP_DISTANCE,
                message=f"Stop loss distance must be positive, got entry={entry_price}, SL={stop_loss_price}"
            )

        # 3. Validate Instrument Specification Values
        if (
            self.spec.tick_size <= 0
            or self.spec.tick_value <= 0
            or self.spec.min_lot <= 0
            or self.spec.max_lot < self.spec.min_lot
            or self.spec.lot_step <= 0
            or self.spec.contract_size <= 0
            or quote_to_account_rate <= 0
        ):
            return PositionSizingResult(
                is_approved=False,
                risk_capital_currency=account_equity * risk_percentage,
                sl_distance_price=d_nom,
                sl_distance_ticks=0.0,
                rejection_reason=SizingRejectionReason.INVALID_SPECIFICATION_VALUES,
                message="Instrument specification contains invalid or non-positive values"
            )

        # 4. Total Price Risk per Unit (oz)
        # Includes: Nominal Stop Distance + Spread + Entry Gap + Entry Slippage + Exit Slippage
        price_risk_per_unit = (
            d_nom
            + signal_spread_usd
            + entry_gap_usd
            + entry_slippage_usd
            + exit_slippage_usd
        )

        # Convert to account currency per standard lot (100 oz)
        sl_distance_ticks = price_risk_per_unit / self.spec.tick_size
        tick_value_account = self.spec.tick_value * quote_to_account_rate
        price_risk_per_lot = sl_distance_ticks * tick_value_account
        
        # Add round-turn commission per lot
        risk_per_standard_lot = price_risk_per_lot + commission_per_lot
        if risk_per_standard_lot <= 0:
            return PositionSizingResult(
                is_approved=False,
                rejection_reason=SizingRejectionReason.INVALID_STOP_DISTANCE,
                message="Calculated risk per lot is zero or negative."
            )

        # 5. Core Quantitative Sizing Math
        risk_capital = account_equity * risk_percentage
        raw_lots = risk_capital / risk_per_standard_lot

        # 6. Lot-Step Flooring (Never round up!)
        quantized_lots = math.floor((raw_lots + 1e-9) / self.spec.lot_step) * self.spec.lot_step
        quantized_lots = round(quantized_lots, 4)

        # 7. Minimum Lot Rejection Guard
        if quantized_lots < self.spec.min_lot:
            min_lot_loss = self.spec.min_lot * risk_per_standard_lot
            min_lot_risk_pct = (min_lot_loss / account_equity) * 100.0
            return PositionSizingResult(
                is_approved=False,
                quantized_lots=quantized_lots,
                raw_lots=raw_lots,
                risk_capital_currency=risk_capital,
                effective_risk_percentage=round(min_lot_risk_pct, 4),
                sl_distance_price=d_nom,
                sl_distance_ticks=sl_distance_ticks,
                tick_value_account_currency=tick_value_account,
                rejection_reason=SizingRejectionReason.MIN_LOT_EXCEEDS_RISK_BUDGET,
                message=(
                    f"Minimum lot size ({self.spec.min_lot}) would risk ${min_lot_loss:.2f} "
                    f"({min_lot_risk_pct:.3f}%), exceeding allowed risk budget of "
                    f"${risk_capital:.2f} ({risk_percentage * 100:.2f}%). Order strictly rejected."
                )
            )

        # 8. Maximum Lot Capping
        if quantized_lots > self.spec.max_lot:
            quantized_lots = self.spec.max_lot

        # 9. Effective Risk Calculation
        effective_loss = quantized_lots * risk_per_standard_lot
        effective_risk_pct = (effective_loss / account_equity) * 100.0

        return PositionSizingResult(
            is_approved=True,
            quantized_lots=quantized_lots,
            raw_lots=round(raw_lots, 4),
            risk_capital_currency=round(risk_capital, 2),
            effective_risk_percentage=round(effective_risk_pct, 4),
            sl_distance_price=round(d_nom, 4),
            sl_distance_ticks=round(sl_distance_ticks, 2),
            tick_value_account_currency=round(tick_value_account, 4),
            is_simulation_only=True,
            rejection_reason=None,
            message=(
                f"Sizing approved: {quantized_lots} lots risks ${effective_loss:.2f} "
                f"({effective_risk_pct:.3f}% of equity) with friction-adjusted cash risk of ${risk_per_standard_lot:.2f}/lot."
            )
        )

    def revalidate_risk_at_fill(
        self,
        account_equity: float,
        direction: str,
        initial_approved_lots: float,
        actual_entry_quote: float,  # Ask open for BUY, Bid open for SELL
        sl_price: float,
        entry_slippage_usd: float = 0.05,
        exit_slippage_usd: float = 0.05,
        commission_per_lot: float = 5.00,
        risk_percentage: float = 0.005,
        quote_to_account_rate: float = 1.0,
    ) -> PositionSizingResult:
        """
        Stage 2 Pre-Fill Risk Revalidation immediately before simulated entry fill.
        Re-evaluates actual cash risk per lot under prevailing candle open quotes.
        
        Guarantees:
        1. Downsizes or rejects order if actual estimated cash risk exceeds 0.5% of account equity.
        2. Never increases position size beyond initial_approved_lots.
        3. Rejects trade if downsized lots < min_lot.
        """
        if account_equity <= 0:
            return PositionSizingResult(
                is_approved=False,
                risk_capital_currency=0.0,
                sl_distance_price=0.0,
                sl_distance_ticks=0.0,
                rejection_reason=SizingRejectionReason.INVALID_ACCOUNT_EQUITY,
                message=f"Account equity must be positive, got {account_equity}"
            )

        if initial_approved_lots < self.spec.min_lot:
            return PositionSizingResult(
                is_approved=False,
                rejection_reason=SizingRejectionReason.MIN_LOT_EXCEEDS_RISK_BUDGET,
                message=f"Initial approved lots {initial_approved_lots} < min_lot {self.spec.min_lot}"
            )

        # Actual entry fill and stop exit fill prices
        if direction.upper() == "BUY":
            actual_entry_fill = actual_entry_quote + entry_slippage_usd
            actual_stop_fill = sl_price - exit_slippage_usd
            actual_price_loss = actual_entry_fill - actual_stop_fill
        else:  # SELL
            actual_entry_fill = actual_entry_quote - entry_slippage_usd
            actual_stop_fill = sl_price + exit_slippage_usd
            actual_price_loss = actual_stop_fill - actual_entry_fill

        if actual_price_loss <= 0:
            return PositionSizingResult(
                is_approved=False,
                rejection_reason=SizingRejectionReason.INVALID_STOP_DISTANCE,
                message=f"Non-positive price loss distance: {actual_price_loss}"
            )

        # Loss per standard lot
        ticks = actual_price_loss / self.spec.tick_size
        tick_value_acc = self.spec.tick_value * quote_to_account_rate
        loss_per_standard_lot = (ticks * tick_value_acc) + commission_per_lot

        risk_budget = account_equity * risk_percentage
        planned_risk = initial_approved_lots * loss_per_standard_lot

        # Check if initial lots satisfy risk budget (with float tolerance)
        if planned_risk <= risk_budget + 1e-6:
            effective_risk_pct = (planned_risk / account_equity) * 100.0
            return PositionSizingResult(
                is_approved=True,
                quantized_lots=initial_approved_lots,
                raw_lots=initial_approved_lots,
                risk_capital_currency=round(risk_budget, 2),
                effective_risk_percentage=round(effective_risk_pct, 4),
                sl_distance_price=round(actual_price_loss, 4),
                sl_distance_ticks=round(ticks, 2),
                tick_value_account_currency=round(tick_value_acc, 4),
                is_simulation_only=True,
                message=f"Revalidation passed: {initial_approved_lots} lots risks ${planned_risk:.2f} ({effective_risk_pct:.3f}%)."
            )

        # Downsize required: compute maximum permissible lots
        raw_downsized = risk_budget / loss_per_standard_lot
        downsized_lots = math.floor((raw_downsized + 1e-9) / self.spec.lot_step) * self.spec.lot_step
        downsized_lots = round(downsized_lots, 4)
        downsized_lots = min(downsized_lots, initial_approved_lots)

        if downsized_lots < self.spec.min_lot:
            min_lot_loss = self.spec.min_lot * loss_per_standard_lot
            min_lot_risk_pct = (min_lot_loss / account_equity) * 100.0
            return PositionSizingResult(
                is_approved=False,
                quantized_lots=downsized_lots,
                raw_lots=raw_downsized,
                risk_capital_currency=round(risk_budget, 2),
                effective_risk_percentage=round(min_lot_risk_pct, 4),
                sl_distance_price=round(actual_price_loss, 4),
                sl_distance_ticks=round(ticks, 2),
                tick_value_account_currency=round(tick_value_acc, 4),
                rejection_reason=SizingRejectionReason.MIN_LOT_EXCEEDS_RISK_BUDGET,
                message=(
                    f"Revalidation rejected: Minimum lot ({self.spec.min_lot}) would risk ${min_lot_loss:.2f} "
                    f"({min_lot_risk_pct:.3f}%), exceeding budget of ${risk_budget:.2f}."
                )
            )

        effective_loss = downsized_lots * loss_per_standard_lot
        effective_risk_pct = (effective_loss / account_equity) * 100.0

        return PositionSizingResult(
            is_approved=True,
            quantized_lots=downsized_lots,
            raw_lots=round(raw_downsized, 4),
            risk_capital_currency=round(risk_budget, 2),
            effective_risk_percentage=round(effective_risk_pct, 4),
            sl_distance_price=round(actual_price_loss, 4),
            sl_distance_ticks=round(ticks, 2),
            tick_value_account_currency=round(tick_value_acc, 4),
            is_simulation_only=True,
            message=(
                f"Revalidation downsized: Order downsized from {initial_approved_lots} to {downsized_lots} lots "
                f"due to adverse price movement/friction. Effective risk: ${effective_loss:.2f} ({effective_risk_pct:.3f}%)."
            )
        )

    calculate_position_size = calculate_lots
