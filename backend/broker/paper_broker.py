import uuid
import asyncio
from typing import Optional
from datetime import datetime, timezone
import aiosqlite

from backend.config.instrument_specs import InstrumentSpec
from backend.config.settings import settings
from backend.config.simulation_assumptions import SimulationAssumptionsConfig, DEFAULT_SIMULATION_ASSUMPTIONS
from backend.core.types import PriceQuote, FeedStatus
from backend.core.logger import logger
from backend.storage.models import PaperPositionRecord, PositionStatus, ExitReason
from backend.storage.repository import StorageRepository
from backend.risk.manager import RiskManager
from backend.strategy.schemas import SignalDirection
from backend.broker.schemas import OrderIntent, OrderExecutionResult, PositionCloseResult


class PaperBroker:
    """
    Simulated Paper Broker Execution Engine.
    
    SAFETY & REALISM GUARANTEES:
    1. Simulation Transparency: Prominently marked as PAPER/SIMULATED.
       Never claims to represent actual broker or TradeWill fills.
    2. Zero Live Execution: 100% self-contained in memory and local SQLite.
    3. Concurrency Lock: Enforces strict one-open-position limit even during race conditions.
    4. Execution Friction: Incorporates configurable spread, slippage, and ECN commissions.
    5. Zero Stale Fills: Refuses to simulate order entry or SL/TP exits against stale quotes.
    6. Recovery: Reconstructs open paper position from persistent SQLite on boot.
    """
    LABEL = "SIMULATED PAPER BROKER ONLY - NOT LIVE EXECUTION"

    def __init__(
        self,
        repo: StorageRepository,
        risk_manager: RiskManager,
        spec: InstrumentSpec,
        assumptions: SimulationAssumptionsConfig = DEFAULT_SIMULATION_ASSUMPTIONS,
        execution_lock: Optional[asyncio.Lock] = None,
        initial_equity: Optional[float] = None,
    ):
        self.repo = repo
        self.risk_manager = risk_manager
        self.spec = spec
        self.assumptions = assumptions
        resolved_eq = float(
            initial_equity
            if initial_equity is not None
            else getattr(risk_manager, "initial_equity", settings.INITIAL_PAPER_EQUITY)
        )
        self.initial_equity = resolved_eq

        self._active_position: Optional[PaperPositionRecord] = None
        self._concurrency_lock = execution_lock or asyncio.Lock()
        self._last_quote: Optional[PriceQuote] = None

    @property
    def active_position(self) -> Optional[PaperPositionRecord]:
        return self._active_position

    @property
    def execution_lock(self) -> asyncio.Lock:
        """Exposes the shared synchronization boundary protecting order entry and emergency halts."""
        return self._concurrency_lock

    async def open_position(
        self,
        intent: OrderIntent,
        current_quote: PriceQuote
    ) -> OrderExecutionResult:
        """
        Simulates order entry under concurrency lock, applying spread, slippage, and commissions.
        """
        # 1. Reject NO_TRADE candidates
        if intent.signal_decision.final_direction == SignalDirection.NO_TRADE:
            return OrderExecutionResult(
                success=False,
                message="Execution rejected: Signal direction is NO_TRADE. NO_TRADE can never open a position."
            )

        # 2. Strict thread-safe concurrency lock (Shared Synchronization Boundary)
        async with self._concurrency_lock:
            try:
                # 2a. Revalidate safety circuit breakers immediately prior to fill under concurrency lock
                is_tripped, trip_reason = await self.risk_manager.circuit_breakers.is_tripped()
                if is_tripped:
                    return OrderExecutionResult(
                        success=False,
                        message=f"Execution rejected: Safety circuit breaker active during fill attempt. Reason: {trip_reason}"
                    )

                # 2b. Revalidate daily metrics halt status
                now_utc = datetime.now(timezone.utc)
                today_utc = now_utc.strftime("%Y-%m-%d")
                daily_metrics = await self.repo.get_or_create_daily_metrics(today_utc, starting_equity=self.initial_equity)
                if daily_metrics.is_halted:
                    return OrderExecutionResult(
                        success=False,
                        message=f"Execution rejected: System trading is halted. Reason: {daily_metrics.halt_reason}"
                    )

                # 2c. Check idempotency to prevent duplicate orders
                if await self.repo.has_idempotency_key(intent.idempotency_key):
                    return OrderExecutionResult(
                        success=False,
                        message=f"Execution rejected: Duplicate order detected. Idempotency key {intent.idempotency_key} already processed."
                    )

                # 2d. Enforce single open position limit
                open_pos = await self.repo.get_open_paper_position(self.spec.symbol)
                if open_pos is not None or self._active_position is not None:
                    return OrderExecutionResult(
                        success=False,
                        message="Execution rejected: Maximum one open position limit reached."
                    )
            except Exception as exc:
                logger.error(f"Database failure or uncertainty during pre-trade checks: {exc}")
                return OrderExecutionResult(
                    success=False,
                    message=f"Database failure during pre-execution check: {exc}. Fail-closed policy enforced."
                )

            # 3. Market Feed Freshness Gate
            if current_quote.is_stale or current_quote.feed_status != FeedStatus.ONLINE:
                return OrderExecutionResult(
                    success=False,
                    message=f"Execution rejected: Market data feed is {current_quote.feed_status.value} (is_stale={current_quote.is_stale}). Cannot execute on stale quotes."
                )

            # 4. Model Friction: Spread, Slippage & Commission
            spread_points = self.assumptions.SIMULATION_SPREAD_POINTS
            slippage_points = self.assumptions.SIMULATION_SLIPPAGE_POINTS
            slippage_price = slippage_points * self.spec.tick_size
            exit_slippage_points = getattr(
                self.assumptions, "SIMULATION_EXIT_SLIPPAGE_POINTS", slippage_points
            )
            exit_slippage_price = exit_slippage_points * self.spec.tick_size

            if intent.direction == "BUY":
                # BUY fills at Ask + adverse slippage
                actual_entry_quote = float(current_quote.ask)
                fill_price = actual_entry_quote + slippage_price
            elif intent.direction == "SELL":
                # SELL fills at Bid - adverse slippage
                actual_entry_quote = float(current_quote.bid)
                fill_price = actual_entry_quote - slippage_price
            else:
                return OrderExecutionResult(
                    success=False,
                    message=f"Execution rejected: Unsupported direction '{intent.direction}'."
                )

            fill_price = round(fill_price, 2)

            # 4b. Stage 2 Pre-Fill Risk Revalidation under concurrency lock
            compounded_eq = round(daily_metrics.starting_equity + daily_metrics.realized_pnl, 2)
            reval = self.risk_manager.revalidate_pre_fill_risk(
                account_equity=compounded_eq,
                direction=intent.direction,
                initial_approved_lots=intent.approved_lots,
                actual_entry_quote=actual_entry_quote,
                sl_price=intent.sl_price,
                entry_slippage_usd=slippage_price,
                exit_slippage_usd=exit_slippage_price,
                commission_per_lot=self.assumptions.SIMULATION_COMMISSION_PER_LOT,
            )
            if not reval.is_approved:
                return OrderExecutionResult(
                    success=False,
                    message=f"Execution rejected by pre-fill risk revalidation: {reval.message}",
                )

            final_lots = reval.quantized_lots
            commission = round(final_lots * self.assumptions.SIMULATION_COMMISSION_PER_LOT, 2)
            now_utc = datetime.now(timezone.utc)

            # 5. Build and Persist Position Record
            position_id = f"pos-{uuid.uuid4().hex[:10]}"
            initial_peak = (
                round(current_quote.bid, 2)
                if intent.direction == "BUY"
                else round(current_quote.ask, 2)
            )
            record = PaperPositionRecord(
                position_id=position_id,
                symbol=self.spec.symbol,
                direction=intent.direction,
                lots=final_lots,
                entry_price=fill_price,
                sl_price=intent.sl_price,
                tp_price=intent.tp_price,
                spread_at_open_points=spread_points,
                slippage_at_open_points=slippage_points,
                commission=commission,
                swap=0.0,
                status=PositionStatus.OPEN,
                opened_at_utc=now_utc,
                idempotency_key=intent.idempotency_key,
                is_simulation_only=True,
                breakeven_trigger_distance=intent.breakeven_trigger_distance,
                trail_distance=intent.trail_distance,
                peak_favorable_price=(
                    initial_peak
                    if intent.trail_distance is not None and intent.breakeven_trigger_distance is not None
                    else None
                ),
            )

            try:
                await self.repo.create_paper_position(record)
                self._active_position = record
                self._last_quote = current_quote

                # Atomically increment daily trade count upon successful order acceptance
                await self.risk_manager.record_trade_opened(account_equity=compounded_eq, current_time_utc=now_utc)

                logger.info(
                    f"PAPER BROKER FILL: {record.direction} {record.lots} lots {record.symbol} @ {record.entry_price} "
                    f"[SL={record.sl_price}, TP={record.tp_price}, Comm=${record.commission}]. (SIMULATED)"
                )
                return OrderExecutionResult(
                    success=True,
                    position=record,
                    fill_price=fill_price,
                    spread_applied_points=spread_points,
                    slippage_applied_points=slippage_points,
                    commission=commission,
                    is_simulation_only=True,
                    message=f"Simulated {record.direction} filled at {fill_price:.2f}."
                )
            except aiosqlite.IntegrityError as ie:
                logger.warning(f"Database constraint violation on paper open: {ie}")
                return OrderExecutionResult(
                    success=False,
                    message=f"Database constraint violation: Open position already exists or duplicate order key ({ie})."
                )
            except Exception as exc:
                logger.error(f"Fail-closed on database insert during paper open: {exc}")
                return OrderExecutionResult(
                    success=False,
                    message=f"Database failure during order persistence: {exc}. Fail-closed policy enforced."
                )

    async def update_price(self, quote: PriceQuote) -> Optional[PositionCloseResult]:
        """
        Monitors incoming price quotes and triggers automatic SL/TP exits.
        Calculates current unrealized PnL to enforce equity-based daily loss limits.
        Never triggers exits or updates quote state on stale or disconnected data.
        """
        # Guard: Never simulate fills or mutate quote state on stale prices
        if quote.is_stale or quote.feed_status != FeedStatus.ONLINE:
            return None

        prev_quote = self._last_quote
        self._last_quote = quote
        if self._active_position is None:
            return None

        pos = self._active_position
        exit_price: Optional[float] = None
        exit_reason: Optional[ExitReason] = None
        applied_exit_slip_pts: float = 0.0

        # Friction parameters
        exit_slip_pts = getattr(
            self.assumptions, "SIMULATION_EXIT_SLIPPAGE_POINTS", self.assumptions.SIMULATION_SLIPPAGE_POINTS
        )
        gap_slip_pts = getattr(self.assumptions, "SIMULATION_GAP_SLIPPAGE_POINTS", 10.0)
        gap_thresh_pts = getattr(self.assumptions, "SIMULATION_GAP_THRESHOLD_POINTS", 20.0)

        exit_slip_usd = round(exit_slip_pts * self.spec.tick_size, 2)
        gap_slip_usd = round(gap_slip_pts * self.spec.tick_size, 2)
        gap_threshold_usd = round(gap_thresh_pts * self.spec.tick_size, 2)

        # 1. Calculate current unrealized P&L at market quote
        current_market_price = quote.bid if pos.direction == "BUY" else quote.ask
        direction_sign = 1.0 if pos.direction == "BUY" else -1.0
        delta = (current_market_price - pos.entry_price) * direction_sign
        ticks = delta / self.spec.tick_size
        unrealized_gross = round(ticks * self.spec.tick_value * pos.lots, 2)
        unrealized_net = round(unrealized_gross - pos.commission - pos.swap, 2)

        # 2. Check equity-based daily drawdown (Realized + Current Unrealized)
        is_dd_breached, dd_reason = await self.risk_manager.check_equity_drawdown(
            current_unrealized_pnl=unrealized_net,
            open_commission=pos.commission,
            current_time_utc=quote.timestamp_utc
        )
        if is_dd_breached:
            # Active Management Policy:
            # Liquidate open position at current market price WITH adverse exit slippage
            if pos.direction == "BUY":
                emergency_exit_price = round(quote.bid - exit_slip_usd, 2)
            else:
                emergency_exit_price = round(quote.ask + exit_slip_usd, 2)

            logger.critical(
                f"EQUITY-BASED DAILY LOSS BREACH: {dd_reason}. "
                f"Emergency liquidating position at {emergency_exit_price:.2f} (market={current_market_price:.2f})."
            )
            return await self._close_position_internal(
                pos,
                emergency_exit_price,
                ExitReason.EMERGENCY_STOP,
                exit_slippage_points=float(exit_slip_pts),
            )

        # 3. Standard SL/TP evaluation (Pessimistic SL priority enforced by evaluating SL before TP)
        if pos.direction == "BUY":
            # For BUY, evaluate against Bid
            if quote.bid <= pos.sl_price:
                exit_reason = ExitReason.STOP_LOSS
                penetration = round(pos.sl_price - quote.bid, 2)
                is_gap = penetration >= gap_threshold_usd
                if prev_quote is not None:
                    time_gap = (quote.timestamp_utc - prev_quote.timestamp_utc).total_seconds() >= 10.0
                    jumped_sl = prev_quote.bid > pos.sl_price
                    if time_gap and jumped_sl:
                        is_gap = True

                if is_gap:
                    # Gapped through SL: market Bid minus exit slippage minus gap slippage
                    exit_price = round(quote.bid - exit_slip_usd - gap_slip_usd, 2)
                    applied_exit_slip_pts = float(exit_slip_pts + gap_slip_pts)
                else:
                    # Contractual Intrabar touch: pos.sl_price minus regular exit slippage (Option A)
                    # Note: Modeled assumption for backtest parity; does not guarantee real market execution.
                    exit_price = round(pos.sl_price - exit_slip_usd, 2)
                    applied_exit_slip_pts = float(exit_slip_pts)
            elif quote.bid >= pos.tp_price:
                # Limit order TP: filled at limit price without positive slippage
                exit_price = pos.tp_price
                exit_reason = ExitReason.TAKE_PROFIT

        elif pos.direction == "SELL":
            # For SELL, evaluate against Ask (Convention B executable side)
            if quote.ask >= pos.sl_price:
                exit_reason = ExitReason.STOP_LOSS
                penetration = round(quote.ask - pos.sl_price, 2)
                is_gap = penetration >= gap_threshold_usd
                if prev_quote is not None:
                    time_gap = (quote.timestamp_utc - prev_quote.timestamp_utc).total_seconds() >= 10.0
                    jumped_sl = prev_quote.ask < pos.sl_price
                    if time_gap and jumped_sl:
                        is_gap = True

                if is_gap:
                    # Gapped through SL: market Ask plus exit slippage plus gap slippage
                    exit_price = round(quote.ask + exit_slip_usd + gap_slip_usd, 2)
                    applied_exit_slip_pts = float(exit_slip_pts + gap_slip_pts)
                else:
                    # Contractual Intrabar touch: pos.sl_price plus regular exit slippage (Option A)
                    # Note: Modeled assumption for backtest parity; does not guarantee real market execution.
                    exit_price = round(pos.sl_price + exit_slip_usd, 2)
                    applied_exit_slip_pts = float(exit_slip_pts)
            elif quote.ask <= pos.tp_price:
                # Limit order TP: filled at limit price without positive slippage
                exit_price = pos.tp_price
                exit_reason = ExitReason.TAKE_PROFIT

        if exit_price is not None and exit_reason is not None:
            return await self._close_position_internal(
                pos,
                exit_price,
                exit_reason,
                exit_slippage_points=applied_exit_slip_pts,
            )

        # 4. 1R Breakeven + ATR Trailing Stop progression (strictly post-SL/TP check)
        await self._advance_trailing_stop_if_enabled(pos, quote)

        return None

    async def _advance_trailing_stop_if_enabled(
        self,
        pos: PaperPositionRecord,
        quote: PriceQuote,
    ) -> None:
        """
        Ratchets SL to breakeven at +1R and trails behind peak favorable price.
        Matches Candidate E (`ATR_TRAIL_1R`) backtest semantics.
        """
        if pos.trail_distance is None or pos.trail_distance <= 0.0:
            return
        if pos.breakeven_trigger_distance is None or pos.breakeven_trigger_distance <= 0.0:
            return

        old_sl = pos.sl_price
        old_peak = pos.peak_favorable_price

        if pos.direction == "BUY":
            fav = round(quote.bid, 2)
            new_peak = max(old_peak if old_peak is not None else pos.entry_price, fav)
            new_sl = old_sl
            if new_peak >= pos.entry_price + pos.breakeven_trigger_distance:
                new_sl = max(
                    old_sl,
                    round(pos.entry_price, 2),
                    round(new_peak - pos.trail_distance, 2),
                )
        elif pos.direction == "SELL":
            fav = round(quote.ask, 2)
            new_peak = min(old_peak if old_peak is not None else pos.entry_price, fav)
            new_sl = old_sl
            if new_peak <= pos.entry_price - pos.breakeven_trigger_distance:
                new_sl = min(
                    old_sl,
                    round(pos.entry_price, 2),
                    round(new_peak + pos.trail_distance, 2),
                )
        else:
            return

        sl_changed = abs(new_sl - old_sl) >= 0.005
        peak_changed = old_peak is None or abs(new_peak - old_peak) >= 0.05
        pos.peak_favorable_price = new_peak
        pos.sl_price = new_sl

        if sl_changed or peak_changed:
            await self.repo.update_position_trailing_state(
                position_id=pos.position_id,
                sl_price=new_sl,
                peak_favorable_price=new_peak,
            )
            if sl_changed:
                logger.info(
                    f"[PaperBroker] Trailing SL ratcheted for {pos.position_id} ({pos.direction}): "
                    f"{old_sl:.2f} -> {new_sl:.2f} (peak={new_peak:.2f})"
                )

    async def close_position_manually(
        self,
        exit_reason: ExitReason = ExitReason.MANUAL_CLOSE,
        lock_already_acquired: bool = False
    ) -> Optional[PositionCloseResult]:
        """Manually closes the active paper position at last-known market price with adverse exit slippage."""
        if self._active_position is None:
            open_pos = await self.repo.get_open_paper_position(self.spec.symbol)
            if open_pos is None:
                return None
            self._active_position = open_pos

        pos = self._active_position
        exit_slip_pts = getattr(
            self.assumptions, "SIMULATION_EXIT_SLIPPAGE_POINTS", self.assumptions.SIMULATION_SLIPPAGE_POINTS
        )
        exit_slip_usd = exit_slip_pts * self.spec.tick_size

        applied_exit_slip_pts = 0.0
        if self._last_quote:
            if pos.direction == "BUY":
                exit_price = round(self._last_quote.bid - exit_slip_usd, 2)
            else:
                exit_price = round(self._last_quote.ask + exit_slip_usd, 2)
            applied_exit_slip_pts = float(exit_slip_pts)
        else:
            exit_price = pos.entry_price

        return await self._close_position_internal(
            pos,
            exit_price,
            exit_reason,
            lock_already_acquired=lock_already_acquired,
            exit_slippage_points=applied_exit_slip_pts,
        )

    async def _close_position_internal(
        self,
        pos: PaperPositionRecord,
        exit_price: float,
        exit_reason: ExitReason,
        lock_already_acquired: bool = False,
        exit_slippage_points: float = 0.0,
    ) -> PositionCloseResult:
        """Internal helper to calculate P&L, update database, and notify risk manager."""
        if lock_already_acquired:
            return await self._execute_position_close(pos, exit_price, exit_reason, exit_slippage_points)
        async with self._concurrency_lock:
            return await self._execute_position_close(pos, exit_price, exit_reason, exit_slippage_points)

    async def _execute_position_close(
        self,
        pos: PaperPositionRecord,
        exit_price: float,
        exit_reason: ExitReason,
        exit_slippage_points: float = 0.0,
    ) -> PositionCloseResult:
        now_utc = datetime.now(timezone.utc)
        # Calculate PnL
        direction_sign = 1.0 if pos.direction == "BUY" else -1.0
        price_delta = (exit_price - pos.entry_price) * direction_sign
        ticks = price_delta / self.spec.tick_size
        gross_pnl = round(ticks * self.spec.tick_value * pos.lots, 2)
        net_pnl = round(gross_pnl - pos.commission - pos.swap, 2)
        exit_slippage_cost = round(exit_slippage_points * self.spec.tick_value * pos.lots, 4)

        # Persist close to SQLite
        await self.repo.close_paper_position(
            position_id=pos.position_id,
            exit_price=exit_price,
            exit_reason=exit_reason,
            realized_pnl=net_pnl,
            closed_at_utc=now_utc
        )

        # Update Risk Manager metrics (daily loss, consecutive loss tracker)
        await self.risk_manager.record_trade_completion(realized_pnl=net_pnl, current_time_utc=now_utc)

        self._active_position = None
        logger.info(
            f"PAPER BROKER CLOSE: {pos.direction} {pos.lots} lots @ {exit_price} "
            f"[{exit_reason.value}]. Gross=${gross_pnl}, Comm=${pos.commission}, Net=${net_pnl}. (SIMULATED)"
        )

        return PositionCloseResult(
            position_id=pos.position_id,
            direction=pos.direction,
            lots=pos.lots,
            entry_price=pos.entry_price,
            exit_price=exit_price,
            exit_reason=exit_reason,
            gross_pnl=gross_pnl,
            commission=pos.commission,
            swap=pos.swap,
            slippage_cost=exit_slippage_cost,
            realized_pnl=net_pnl,
            closed_at_utc=now_utc,
            is_simulation_only=True
        )

    async def recover_state_on_startup(self) -> Optional[PaperPositionRecord]:
        """
        Reconstructs active paper position from persistent SQLite on boot.
        Guarantees that a server restart does not lose track of open simulated positions.
        """
        open_pos = await self.repo.get_open_paper_position(self.spec.symbol)
        if open_pos:
            self._active_position = open_pos
            logger.warning(
                f"PAPER BROKER RECOVERY: Restored active open position {open_pos.position_id} "
                f"({open_pos.direction} {open_pos.lots} lots @ {open_pos.entry_price}) from database."
            )
        else:
            self._active_position = None
            logger.info("PAPER BROKER RECOVERY: No open positions found in database.")
        return self._active_position
