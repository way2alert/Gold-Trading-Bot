from enum import Enum
from typing import Optional
from datetime import datetime, timezone
from pydantic import BaseModel, Field

from backend.config.instrument_specs import InstrumentSpec
from backend.config.settings import settings
from backend.storage.repository import StorageRepository
from backend.risk.circuit_breaker import PersistentCircuitBreakerManager, CircuitBreakerType
from backend.risk.sizing import SimulationSizingModel
from backend.risk.schemas import PositionSizingResult
from backend.core.logger import logger


class RiskRejectionReason(str, Enum):
    """Reason why an order intent was rejected by the Risk Manager."""
    CIRCUIT_BREAKER_ACTIVE = "CIRCUIT_BREAKER_ACTIVE"
    ACTIVE_POSITION_EXISTS = "ACTIVE_POSITION_EXISTS"
    DAILY_HALTED = "DAILY_HALTED"
    MAX_DAILY_TRADES_REACHED = "MAX_DAILY_TRADES_REACHED"
    CONSECUTIVE_LOSS_LIMIT_REACHED = "CONSECUTIVE_LOSS_LIMIT_REACHED"
    DAILY_LOSS_LIMIT_EXCEEDED = "DAILY_LOSS_LIMIT_EXCEEDED"
    INVALID_ORDER_PRICES = "INVALID_ORDER_PRICES"
    SIZING_REJECTED = "SIZING_REJECTED"


class RiskApprovalResult(BaseModel):
    """Outcome of risk manager trade authorization."""
    is_approved: bool
    rejection_reason: Optional[RiskRejectionReason] = None
    approved_lots: Optional[float] = None
    risk_capital_currency: float = 0.0
    effective_risk_percentage: float = 0.0
    sizing_result: Optional[PositionSizingResult] = None
    message: str


class RiskManager:
    """
    Comprehensive Risk & Capital Preservation Engine.
    
    Hard Rules & Invariants:
    1. Maximum 0.5% account equity risk per trade (strictly floored).
    2. Maximum 1 open paper position at any given time.
    3. Maximum 3 trades per calendar day (UTC).
    4. Maximum daily loss: 1.5% of starting daily equity (UTC day reset).
    5. Trading pause after 2 consecutive losing trades.
    6. Minimum lot rejection: If minimum lot risks > 0.5%, reject trade.
    7. Input validation: Rejects invalid SL, TP, entry price, or inverted levels.
    8. Anti-Martingale: Never increases risk to compensate for past losses.
    9. Final Authority: Gemini or external signals can NEVER override risk limits.
    """
    def __init__(
        self,
        repo: StorageRepository,
        circuit_breakers: PersistentCircuitBreakerManager,
        spec: InstrumentSpec,
        max_risk_pct_per_trade: float = 0.005,  # 0.5%
        max_daily_loss_pct: float = 0.015,       # 1.5%
        max_daily_trades: int = 3,
        max_consecutive_losses: int = 2,
        initial_equity: Optional[float] = None,
    ):
        self.repo = repo
        self.circuit_breakers = circuit_breakers
        self.spec = spec
        self.max_risk_pct_per_trade = max_risk_pct_per_trade
        self.max_daily_loss_pct = max_daily_loss_pct
        self.max_daily_trades = max_daily_trades
        self.max_consecutive_losses = max_consecutive_losses
        resolved_eq = float(initial_equity if initial_equity is not None else settings.INITIAL_PAPER_EQUITY)
        if resolved_eq <= 0.0:
            raise ValueError(f"initial_equity must be positive, got {resolved_eq}")
        self.initial_equity = resolved_eq
        self.sizing_model = SimulationSizingModel(spec)

    async def get_current_equity(self, current_time_utc: Optional[datetime] = None) -> float:
        """Returns authoritative compounded equity from persisted daily_metrics."""
        now_utc = (current_time_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        return await self.repo.get_current_compounded_equity(
            date_utc=now_utc.strftime("%Y-%m-%d"),
            fallback_initial_equity=self.initial_equity,
        )

    async def validate_new_trade(
        self,
        account_equity: float,
        direction: str,  # "BUY" or "SELL"
        entry_price: float,
        sl_price: float,
        tp_price: float,
        current_time_utc: Optional[datetime] = None,
        signal_spread_usd: float = 0.0,
        entry_slippage_usd: float = 0.0,
        exit_slippage_usd: float = 0.0,
        commission_per_lot: float = 0.0,
        entry_gap_usd: float = 0.0,
        nominal_stop_distance_usd: Optional[float] = None,
        entry_price_is_executable: bool = False,
    ) -> RiskApprovalResult:
        """
        Evaluates order intent against all risk rules, persistent circuit breakers,
        and lot sizing constraints.
        """
        now_utc = (current_time_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        today_str = now_utc.strftime("%Y-%m-%d")

        # Automatically check and rollover day-boundary for daily-scoped breakers
        await self.circuit_breakers.reset_daily_breakers_on_new_day(today_str)

        # 1. Check if ANY persistent circuit breaker is active
        is_tripped, trip_reason = await self.circuit_breakers.is_tripped()
        if is_tripped:
            return RiskApprovalResult(
                is_approved=False,
                rejection_reason=RiskRejectionReason.CIRCUIT_BREAKER_ACTIVE,
                message=f"Order rejected: Persistent safety circuit breaker is active. Reason: {trip_reason}"
            )

        # 2. Check open position limit: Strictly 1 open position max
        open_pos = await self.repo.get_open_paper_position(self.spec.symbol)
        if open_pos is not None:
            return RiskApprovalResult(
                is_approved=False,
                rejection_reason=RiskRejectionReason.ACTIVE_POSITION_EXISTS,
                message=f"Order rejected: Active position {open_pos.position_id} ({open_pos.direction} {open_pos.lots} lots) is currently open."
            )

        # 3. Check Daily Loss, Consecutive Losses, and Daily Trade Count
        metrics = await self.repo.get_or_create_daily_metrics(today_str, account_equity)
        if metrics.is_halted:
            return RiskApprovalResult(
                is_approved=False,
                rejection_reason=RiskRejectionReason.DAILY_HALTED,
                message=f"Order rejected: Trading is halted for today ({today_str}). Reason: {metrics.halt_reason}"
            )

        # Check maximum daily trades (3 max)
        if metrics.trades_count >= self.max_daily_trades:
            reason = f"Daily trade limit reached ({metrics.trades_count}/{self.max_daily_trades})."
            await self.circuit_breakers.trip(CircuitBreakerType.MAX_DAILY_TRADES_LIMIT, reason)
            metrics.is_halted = True
            metrics.halt_reason = reason
            await self.repo.save_daily_metrics(metrics)
            return RiskApprovalResult(
                is_approved=False,
                rejection_reason=RiskRejectionReason.MAX_DAILY_TRADES_REACHED,
                message=f"Order rejected: {reason}"
            )

        # Check consecutive losing trades (2 max)
        if metrics.consecutive_losses >= self.max_consecutive_losses:
            reason = f"Consecutive loss limit reached ({metrics.consecutive_losses}/{self.max_consecutive_losses}). Trading paused."
            await self.circuit_breakers.trip(CircuitBreakerType.CONSECUTIVE_LOSS_LIMIT, reason)
            metrics.is_halted = True
            metrics.halt_reason = reason
            await self.repo.save_daily_metrics(metrics)
            return RiskApprovalResult(
                is_approved=False,
                rejection_reason=RiskRejectionReason.CONSECUTIVE_LOSS_LIMIT_REACHED,
                message=f"Order rejected: {reason}"
            )

        # Check cumulative daily loss limit (1.5% max)
        max_allowed_loss_amount = self.max_daily_loss_pct * metrics.starting_equity
        if metrics.realized_pnl <= -1.0 * max_allowed_loss_amount:
            loss_pct = (abs(metrics.realized_pnl) / metrics.starting_equity) * 100.0
            reason = f"Daily loss limit reached (-${abs(metrics.realized_pnl):.2f} / -{loss_pct:.2f}% >= {self.max_daily_loss_pct * 100:.2f}%)."
            await self.circuit_breakers.trip(CircuitBreakerType.DAILY_LOSS_LIMIT, reason)
            metrics.is_halted = True
            metrics.halt_reason = reason
            await self.repo.save_daily_metrics(metrics)
            return RiskApprovalResult(
                is_approved=False,
                rejection_reason=RiskRejectionReason.DAILY_LOSS_LIMIT_EXCEEDED,
                message=f"Order rejected: {reason}"
            )

        # 4. Validate Order Prices & Directional Alignment
        if entry_price <= 0 or sl_price <= 0 or tp_price <= 0:
            return RiskApprovalResult(
                is_approved=False,
                rejection_reason=RiskRejectionReason.INVALID_ORDER_PRICES,
                message=f"Order prices must be strictly positive (entry={entry_price}, sl={sl_price}, tp={tp_price})"
            )

        if direction == "BUY":
            if not (sl_price < entry_price < tp_price):
                return RiskApprovalResult(
                    is_approved=False,
                    rejection_reason=RiskRejectionReason.INVALID_ORDER_PRICES,
                    message=f"Invalid BUY prices: SL ({sl_price}) must be < Entry ({entry_price}) < TP ({tp_price})"
                )
        elif direction == "SELL":
            if not (tp_price < entry_price < sl_price):
                return RiskApprovalResult(
                    is_approved=False,
                    rejection_reason=RiskRejectionReason.INVALID_ORDER_PRICES,
                    message=f"Invalid SELL prices: TP ({tp_price}) must be < Entry ({entry_price}) < SL ({sl_price})"
                )
        else:
            return RiskApprovalResult(
                is_approved=False,
                rejection_reason=RiskRejectionReason.INVALID_ORDER_PRICES,
                message=f"Invalid direction '{direction}'. Must be BUY or SELL."
            )

        # 5. Calculate Quantized Position Sizing
        sizing_result = self.sizing_model.calculate_lots(
            account_equity=account_equity,
            entry_price=entry_price,
            stop_loss_price=sl_price,
            risk_percentage=self.max_risk_pct_per_trade,
            direction=direction,
            signal_spread_usd=signal_spread_usd,
            entry_gap_usd=entry_gap_usd,
            entry_slippage_usd=entry_slippage_usd,
            exit_slippage_usd=exit_slippage_usd,
            commission_per_lot=commission_per_lot,
            nominal_stop_distance_usd=nominal_stop_distance_usd,
            entry_price_is_executable=entry_price_is_executable,
        )

        if not sizing_result.is_approved:
            return RiskApprovalResult(
                is_approved=False,
                rejection_reason=RiskRejectionReason.SIZING_REJECTED,
                sizing_result=sizing_result,
                message=f"Position sizing rejected: {sizing_result.message}"
            )

        # 6. Approved
        return RiskApprovalResult(
            is_approved=True,
            approved_lots=sizing_result.quantized_lots,
            risk_capital_currency=sizing_result.risk_capital_currency,
            effective_risk_percentage=sizing_result.effective_risk_percentage,
            sizing_result=sizing_result,
            message=(
                f"Risk approved: {sizing_result.quantized_lots} lots risks "
                f"${sizing_result.risk_capital_currency:.2f} ({sizing_result.effective_risk_percentage:.3f}% equity)."
            )
        )

    def revalidate_pre_fill_risk(
        self,
        account_equity: float,
        direction: str,
        initial_approved_lots: float,
        actual_entry_quote: float,
        sl_price: float,
        entry_slippage_usd: float = 0.05,
        exit_slippage_usd: float = 0.05,
        commission_per_lot: float = 5.00,
    ) -> PositionSizingResult:
        """
        Stage 2 Risk Revalidation immediately before simulated order fill.
        Re-evaluates actual cash risk per lot under prevailing candle open quotes.
        Downsizes or rejects the order if actual execution conditions cause planned cash risk to exceed 0.5%.
        """
        return self.sizing_model.revalidate_risk_at_fill(
            account_equity=account_equity,
            direction=direction,
            initial_approved_lots=initial_approved_lots,
            actual_entry_quote=actual_entry_quote,
            sl_price=sl_price,
            entry_slippage_usd=entry_slippage_usd,
            exit_slippage_usd=exit_slippage_usd,
            commission_per_lot=commission_per_lot,
            risk_percentage=self.max_risk_pct_per_trade,
        )

    async def record_trade_opened(
        self,
        account_equity: float,
        current_time_utc: Optional[datetime] = None
    ) -> None:
        """
        Atomically increments the daily trade count upon order acceptance/fill.
        Ensures rejected orders do NOT count, and count persists across restarts.
        """
        now_utc = (current_time_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        today_str = now_utc.strftime("%Y-%m-%d")
        metrics = await self.repo.increment_daily_trade_count(today_str, starting_equity=account_equity)
        logger.info(
            f"Daily Trade Counter Incremented: {metrics.trades_count}/{self.max_daily_trades} "
            f"accepted entries for {today_str}."
        )

    async def check_equity_drawdown(
        self,
        current_unrealized_pnl: float,
        open_commission: float = 0.0,
        current_time_utc: Optional[datetime] = None
    ) -> tuple[bool, Optional[str]]:
        """
        Evaluates equity-based daily loss limit:
        Total Daily Equity Change = Realized PnL + Current Unrealized PnL - Open Commission.
        If total drawdown exceeds 1.5% of UTC day-start equity, trips DAILY_LOSS_LIMIT.
        Returns: (is_breached, reason)
        """
        now_utc = (current_time_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        today_str = now_utc.strftime("%Y-%m-%d")
        metrics = await self.repo.get_or_create_daily_metrics(today_str, starting_equity=self.initial_equity)

        # Total net equity change today
        total_equity_change = metrics.realized_pnl + current_unrealized_pnl - open_commission
        max_allowed_loss = self.max_daily_loss_pct * metrics.starting_equity

        if total_equity_change <= -1.0 * max_allowed_loss:
            loss_pct = (abs(total_equity_change) / metrics.starting_equity) * 100.0
            reason = (
                f"Equity-based daily loss limit of {self.max_daily_loss_pct * 100:.1f}% reached: "
                f"Total Drawdown=-${abs(total_equity_change):.2f} (-{loss_pct:.2f}%) "
                f"[Realized=${metrics.realized_pnl:.2f}, Unrealized=${current_unrealized_pnl:.2f}, Comm=-${open_commission:.2f}]."
            )
            await self.circuit_breakers.trip(CircuitBreakerType.DAILY_LOSS_LIMIT, reason)
            metrics.is_halted = True
            metrics.halt_reason = reason
            await self.repo.save_daily_metrics(metrics)
            return True, reason

        return False, None

    async def record_trade_completion(
        self,
        realized_pnl: float,
        current_time_utc: Optional[datetime] = None
    ) -> None:
        """
        Updates daily metrics upon trade closure:
        tracks realized PnL and consecutive losses.
        Note: trades_count was already incremented upon trade opening.
        """
        now_utc = (current_time_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        today_str = now_utc.strftime("%Y-%m-%d")

        metrics = await self.repo.get_or_create_daily_metrics(today_str, starting_equity=self.initial_equity)
        metrics.realized_pnl += realized_pnl

        # Track consecutive losses
        if realized_pnl < 0:
            metrics.consecutive_losses += 1
            if metrics.consecutive_losses >= self.max_consecutive_losses:
                reason = f"2 consecutive losses reached (-${abs(realized_pnl):.2f}). Trading paused."
                await self.circuit_breakers.trip(CircuitBreakerType.CONSECUTIVE_LOSS_LIMIT, reason)
                metrics.is_halted = True
                metrics.halt_reason = reason
        else:
            # Win or scratch resets consecutive losses counter
            metrics.consecutive_losses = 0

        # Check daily loss limit against realized PnL
        max_allowed_loss_amount = self.max_daily_loss_pct * metrics.starting_equity
        if metrics.realized_pnl <= -1.0 * max_allowed_loss_amount:
            loss_pct = (abs(metrics.realized_pnl) / metrics.starting_equity) * 100.0
            reason = f"Daily loss limit of 1.5% reached (-${abs(metrics.realized_pnl):.2f} / -{loss_pct:.2f}%)."
            await self.circuit_breakers.trip(CircuitBreakerType.DAILY_LOSS_LIMIT, reason)
            metrics.is_halted = True
            metrics.halt_reason = reason

        await self.repo.save_daily_metrics(metrics)
        logger.info(
            f"Daily Metrics Updated for {today_str}: Trades={metrics.trades_count}/{self.max_daily_trades}, "
            f"Consecutive Losses={metrics.consecutive_losses}, Net Realized PnL=${metrics.realized_pnl:.2f}, Halted={metrics.is_halted}"
        )
