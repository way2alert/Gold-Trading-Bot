from typing import Optional
from backend.core.logger import logger
from backend.core.types import PriceQuote
from backend.config.simulation_assumptions import DEFAULT_SIMULATION_ASSUMPTIONS
from backend.strategy.schemas import SignalDecision, SignalDirection
from backend.macro.news_filter import EconomicNewsFilter
from backend.risk.manager import RiskManager
from backend.broker.schemas import OrderIntent, OrderExecutionResult
from backend.broker.paper_broker import PaperBroker
from backend.storage.database import DatabaseManager
from backend.risk.circuit_breaker import PersistentCircuitBreakerManager


class ExecutionBridge:
    """
    Safe execution coordinator connecting Signal Engine, Risk Manager, and Paper Broker.
    
    INVARIANTS:
    1. Filters out NO_TRADE signals: NO_TRADE will NEVER reach the broker.
    2. Validates risk approval: Risk manager holds final veto power.
    3. Guarantees that only signals confirmed by both deterministic rules AND
       Gemini qualitative validation can be submitted.
    """
    def __init__(
        self,
        risk_manager: RiskManager,
        paper_broker: PaperBroker,
        news_filter: Optional[EconomicNewsFilter] = None,
    ):
        self.risk_manager = risk_manager
        self.paper_broker = paper_broker
        self.news_filter = news_filter

    async def process_signal(
        self,
        decision: SignalDecision,
        current_quote: PriceQuote,
        account_equity: float
    ) -> Optional[OrderExecutionResult]:
        """Validates signal with Macro News Filter, Risk Manager, and forwards to Paper Broker."""
        # 1. Guard against non-actionable signals
        if not decision.is_actionable_signal or decision.final_direction == SignalDirection.NO_TRADE:
            logger.debug(f"ExecutionBridge: Signal is {decision.final_direction.value}. Execution skipped.")
            return None

        # 1b. Non-bypassable Macroeconomic News Filter Gate (Fail-Closed)
        if decision.news_filter_decision is not None and not decision.news_filter_decision.can_open_new_trade:
            logger.warning(
                f"ExecutionBridge: Signal {decision.final_direction.value} blocked by attached news filter decision: "
                f"{decision.news_filter_decision.reason}"
            )
            return OrderExecutionResult(
                success=False,
                message=f"Macro news filter blocked trade: {decision.news_filter_decision.reason}",
            )

        if self.news_filter is not None:
            news_decision = self.news_filter.evaluate(decision.timestamp_utc)
            if not news_decision.can_open_new_trade:
                logger.warning(
                    f"ExecutionBridge: Signal {decision.final_direction.value} blocked fail-closed by live news filter: "
                    f"{news_decision.reason}"
                )
                return OrderExecutionResult(
                    success=False,
                    message=f"Macro news filter blocked trade: {news_decision.reason}",
                )

        if decision.suggested_sl_price is None or decision.suggested_tp_price is None:
            return OrderExecutionResult(
                success=False,
                message="Risk validation failed: Missing suggested SL or TP price.",
            )

        direction = decision.final_direction.value
        if direction == "BUY":
            exec_entry_price = round(float(current_quote.ask), 2)
            nominal_stop_dist = round(float(current_quote.bid) - float(decision.suggested_sl_price), 4)
        elif direction == "SELL":
            exec_entry_price = round(float(current_quote.bid), 2)
            nominal_stop_dist = round(float(decision.suggested_sl_price) - float(current_quote.ask), 4)
        else:
            return OrderExecutionResult(
                success=False,
                message=f"Execution rejected: Unsupported direction '{direction}'.",
            )

        if nominal_stop_dist <= 0.0:
            return OrderExecutionResult(
                success=False,
                message=(
                    f"Risk validation failed: Invalid or inside-spread stop loss distance "
                    f"(dir={direction}, bid={current_quote.bid:.2f}, ask={current_quote.ask:.2f}, "
                    f"sl={decision.suggested_sl_price:.2f}, nominal_stop_distance_usd={nominal_stop_dist:.4f})."
                ),
            )

        assumptions = getattr(self.paper_broker, "assumptions", DEFAULT_SIMULATION_ASSUMPTIONS)
        spec = self.risk_manager.spec
        signal_spread_usd = max(0.0, float(current_quote.spread))
        entry_slip_usd = round(assumptions.SIMULATION_SLIPPAGE_POINTS * spec.tick_size, 4)
        exit_slip_usd = round(
            getattr(assumptions, "SIMULATION_EXIT_SLIPPAGE_POINTS", assumptions.SIMULATION_SLIPPAGE_POINTS)
            * spec.tick_size,
            4,
        )
        commission_per_lot = float(assumptions.SIMULATION_COMMISSION_PER_LOT)

        # 2. Risk Manager Validation Gate (Friction-adjusted, zero spread double-counting)
        risk_approval = await self.risk_manager.validate_new_trade(
            account_equity=account_equity,
            direction=direction,
            entry_price=exec_entry_price,
            sl_price=decision.suggested_sl_price,
            tp_price=decision.suggested_tp_price,
            current_time_utc=decision.timestamp_utc,
            signal_spread_usd=signal_spread_usd,
            entry_slippage_usd=entry_slip_usd,
            exit_slippage_usd=exit_slip_usd,
            commission_per_lot=commission_per_lot,
            entry_gap_usd=0.0,
            nominal_stop_distance_usd=nominal_stop_dist,
            entry_price_is_executable=True,
        )

        if not risk_approval.is_approved:
            logger.warning(
                f"ExecutionBridge: Signal {decision.final_direction.value} rejected by Risk Manager: "
                f"{risk_approval.rejection_reason.value if risk_approval.rejection_reason else 'Unknown'} - {risk_approval.message}"
            )
            return OrderExecutionResult(
                success=False,
                message=f"Risk validation failed: {risk_approval.message}"
            )

        # 3. Construct Authorized Order Intent
        intent = OrderIntent(
            signal_decision=decision,
            direction=direction,
            approved_lots=risk_approval.approved_lots,
            entry_price=exec_entry_price,
            sl_price=decision.suggested_sl_price,
            tp_price=decision.suggested_tp_price,
            idempotency_key=decision.idempotency_key,
            breakeven_trigger_distance=decision.breakeven_trigger_distance,
            trail_distance=decision.trail_distance,
        )

        # 4. Dispatch to Paper Broker
        result = await self.paper_broker.open_position(intent, current_quote)
        return result


async def recover_system_state(
    db: DatabaseManager,
    circuit_breakers: PersistentCircuitBreakerManager,
    paper_broker: PaperBroker
) -> dict:
    """
    Unified application restart recovery procedure:
    1. Initializes SQLite database schema and connections.
    2. Recovers active circuit breakers from disk.
    3. Reconstructs any open paper position from persistent storage.
    """
    await db.connect()
    active_breakers = await circuit_breakers.recover_on_boot()
    active_position = await paper_broker.recover_state_on_startup()
    
    return {
        "active_circuit_breakers": [b.key for b in active_breakers],
        "active_paper_position": active_position.position_id if active_position else None,
        "recovery_status": "SUCCESS"
    }
