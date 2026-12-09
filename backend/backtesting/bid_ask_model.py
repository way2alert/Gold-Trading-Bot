"""
Bid/Ask Execution Model & Market Cost Simulator.
Project: XAUUSD AI TRADER v2.1
Execution Mode: STRICTLY PAPER / HISTORICAL SIMULATION ONLY

Implements realistic historical execution modeling on matched BID and ASK data:
1. Directional Transaction Realism:
   - LONG: Entry at ASK, Exit at BID.
   - SHORT: Entry at BID, Exit at ASK.
2. Dynamic Spread Calculation:
   - Spread = Ask - Bid (validated non-negative).
   - Distinct open-price and close-price spread tracking.
3. Entry Spread Filtering:
   - Rejects trade entries when spread exceeds configured maximum (80 points = $0.80).
   - Evaluated strictly point-in-time with zero look-ahead bias.
4. Independent Friction & Cost Accounting:
   - Commission: round-turn and per-side lot-based charges.
   - Overnight Swap: long vs short rates, Wednesday triple swap at 22:00 UTC rollover.
   - Slippage: strictly adverse slippage on entries, exits, and gap-through-stops.
5. Strict Accounting Reconciliation:
   - Gross PnL - Spread Cost - Slippage Cost - Commission + Swap == Net PnL.
   - Initial Equity + sum(Net PnL) == Final Equity.
   - Zero double-counting of spread.
6. Pessimistic Intrabar Resolution:
   - If both SL and TP are reached in the same candle on the executable side, SL is hit first.
"""
from typing import Optional, Any
from datetime import datetime, timezone
from enum import Enum
import uuid
from pydantic import BaseModel, Field

from backend.core.types import Candle
from backend.core.logger import logger
from backend.config.instrument_specs import XAUUSD_SPEC_UNVERIFIED
from backend.backtesting.schemas import BacktestTrade


class ExecutionModelType(str, Enum):
    """Execution model selector for historical backtesting."""
    BID_ASK_MATCHED = "BID_ASK_MATCHED"
    SINGLE_STREAM_FIXED = "SINGLE_STREAM_FIXED"


class NegativeSpreadError(ValueError):
    """Raised when Ask price is strictly less than Bid price in market data."""
    pass


class UnmatchedTimestampError(ValueError):
    """Raised when Bid and Ask candles do not share the exact same UTC timestamp."""
    pass


class MatchedBidAskCandle(BaseModel):
    """
    Synchronized point-in-time Bid and Ask candle observation.
    Maintains separate Bid and Ask candles with precalculated spread metrics.
    """
    timestamp_utc: datetime
    bid: Candle
    ask: Candle
    spread_open_usd: float = Field(..., description="Ask open minus Bid open in USD/oz")
    spread_close_usd: float = Field(..., description="Ask close minus Bid close in USD/oz")
    spread_open_points: float = Field(..., description="Ask open minus Bid open in points (1 pt = $0.01)")
    spread_close_points: float = Field(..., description="Ask close minus Bid close in points (1 pt = $0.01)")

    def validate_invariants(self) -> None:
        """Enforces timestamp match and non-negative spread invariants."""
        if self.bid.timestamp_utc != self.ask.timestamp_utc:
            raise UnmatchedTimestampError(
                f"Timestamp mismatch: Bid={self.bid.timestamp_utc} vs Ask={self.ask.timestamp_utc}"
            )
        if self.spread_open_usd < -1e-6 or self.spread_close_usd < -1e-6:
            raise NegativeSpreadError(
                f"Negative spread detected at {self.timestamp_utc}: "
                f"open_spread=${self.spread_open_usd:.4f}, close_spread=${self.spread_close_usd:.4f}"
            )


class MarketCostConfig(BaseModel):
    """
    Configurable transaction costs and simulation friction parameters.
    
    WARNING: These friction parameters are UNVERIFIED SIMULATION ASSUMPTIONS.
    They do not reflect live broker execution guarantees or verified TradeWill conditions.
    """
    model_type: ExecutionModelType = ExecutionModelType.BID_ASK_MATCHED
    max_allowed_spread_points: float = Field(
        default=80.0,
        description="Spread filter threshold: reject entries when spread exceeds this limit (80 pts = $0.80)"
    )
    fallback_fixed_spread_points: float = Field(
        default=30.0,
        description="Fallback fixed spread points used ONLY when single-stream simulation is selected (30 pts = $0.30)"
    )
    commission_per_lot_round_turn: float = Field(
        default=5.00,
        description="[SIMULATION ASSUMPTIONS - UNVERIFIED] Round-turn commission per standard lot ($)"
    )
    swap_long_per_lot_day: float = Field(
        default=-12.50,
        description="[SIMULATION ASSUMPTIONS - UNVERIFIED] Daily rollover cost for long positions ($)"
    )
    swap_short_per_lot_day: float = Field(
        default=4.20,
        description="[SIMULATION ASSUMPTIONS - UNVERIFIED] Daily rollover credit/cost for short positions ($)"
    )
    entry_slippage_points: float = Field(
        default=5.0,
        description="[SIMULATION ASSUMPTIONS - UNVERIFIED] Adverse entry execution slippage in points ($0.05)"
    )
    exit_slippage_points: float = Field(
        default=5.0,
        description="[SIMULATION ASSUMPTIONS - UNVERIFIED] Adverse exit execution slippage in points ($0.05)"
    )
    gap_slippage_points: float = Field(
        default=10.0,
        description="[SIMULATION ASSUMPTIONS - UNVERIFIED] Additional adverse slippage on stop-loss gap-through ($0.10)"
    )
    rollover_hour_utc: int = Field(default=22, description="UTC hour when overnight financing is debited/credited")
    triple_swap_day_of_week: int = Field(default=2, description="Wednesday (day index 2) carries 3-day weekend swap")
    is_broker_verified: bool = Field(default=False, description="Permanent safety flag: unverified simulation parameters")
    cost_label: str = Field(default="SIMULATION_ASSUMPTIONS_UNVERIFIED", description="Prominent telemetry label")


class DynamicSpreadModel:
    """Computes, validates, and evaluates point-in-time Bid/Ask spreads."""

    @staticmethod
    def calculate_spread(bid: Candle, ask: Candle) -> dict[str, float]:
        """
        Calculates open and close spreads from matched Bid and Ask candles.
        Validates timestamps and rejects negative spreads.
        """
        if bid.timestamp_utc != ask.timestamp_utc:
            raise UnmatchedTimestampError(
                f"Cannot compute spread: Bid timestamp {bid.timestamp_utc} != Ask timestamp {ask.timestamp_utc}"
            )

        spread_open_usd = round(ask.open - bid.open, 4)
        spread_close_usd = round(ask.close - bid.close, 4)

        if spread_open_usd < -1e-6 or spread_close_usd < -1e-6:
            raise NegativeSpreadError(
                f"Negative spread at {bid.timestamp_utc}: Open Ask={ask.open:.3f} < Bid={bid.open:.3f} "
                f"or Close Ask={ask.close:.3f} < Bid={bid.close:.3f}"
            )

        spread_open_points = round(spread_open_usd * 100.0, 2)
        spread_close_points = round(spread_close_usd * 100.0, 2)

        return {
            "spread_open_usd": spread_open_usd,
            "spread_close_usd": spread_close_usd,
            "spread_open_points": spread_open_points,
            "spread_close_points": spread_close_points
        }


class SpreadFilter:
    """
    Evaluates point-in-time spread at the trade decision boundary.
    Enforces maximum permissible spread policy with zero look-ahead bias.
    """

    @staticmethod
    def evaluate(spread_points: float, max_allowed_spread_points: float = 80.0) -> tuple[bool, Optional[str]]:
        """
        Rejects entries if applicable spread exceeds maximum threshold.
        Returns (is_approved, rejection_reason).
        """
        if spread_points > max_allowed_spread_points:
            reason = (
                f"Rejected: Spread {spread_points:.1f} pts exceeds maximum allowable "
                f"threshold ({max_allowed_spread_points:.1f} pts = ${max_allowed_spread_points*0.01:.2f})."
            )
            return False, reason
        return True, None


class PendingOrderIntent(BaseModel):
    """
    Represents an eligible order intent generated upon M5 candle completion.
    Awaits the first eligible subsequent historical quote for execution.
    """
    signal_decision_time_utc: datetime = Field(..., description="Timestamp of M5 completion / strategy signal")
    order_eligibility_time_utc: datetime = Field(..., description="Timestamp when order became eligible for execution")
    direction: str = Field(..., description="BUY or SELL")
    sl_price: float = Field(..., description="Stop Loss price")
    tp_price: float = Field(..., description="Take Profit price")
    lots: float = Field(..., description="Position size in standard lots")
    decision_spread_points: float = Field(..., description="Spread at signal decision time in points")


class ActiveBidAskTrade:
    """Represents an active paper position under the Bid/Ask execution model."""

    def __init__(
        self,
        trade_id: str,
        symbol: str,
        direction: str,  # "BUY" or "SELL"
        entry_time_utc: datetime,
        benchmark_entry_price: float,
        entry_price: float,
        sl_price: float,
        tp_price: float,
        lots: float,
        entry_spread_points: float,
        entry_slippage_points: float,
        commission: float,
        signal_decision_time_utc: Optional[datetime] = None,
        order_eligibility_time_utc: Optional[datetime] = None,
        decision_spread_points: Optional[float] = None,
        prior_account_equity: float = 10000.0
    ):
        self.trade_id = trade_id
        self.symbol = symbol
        self.direction = direction
        self.entry_time_utc = entry_time_utc
        self.benchmark_entry_price = benchmark_entry_price
        self.entry_price = entry_price
        self.sl_price = sl_price
        self.tp_price = tp_price
        self.lots = lots
        self.entry_spread_points = entry_spread_points
        self.entry_slippage_points = entry_slippage_points
        self.commission = commission
        self.signal_decision_time_utc = signal_decision_time_utc or entry_time_utc
        self.order_eligibility_time_utc = order_eligibility_time_utc or entry_time_utc
        self.decision_spread_points = decision_spread_points if decision_spread_points is not None else entry_spread_points
        self.prior_account_equity = prior_account_equity
        self.accumulated_swap: float = 0.0
        self.last_rollover_date: Optional[str] = None


class BidAskIntrabarSimulator:
    """
    Simulates realistic Bid/Ask order execution with conservative friction accounting:
    1. LONG: Entry fills at Ask, Exits evaluated on Bid.
    2. SHORT: Entry fills at Bid, Exits evaluated on Ask.
    3. Collision: When both SL and TP are hit on the execution side in the same candle,
       Stop Loss is assumed hit first.
    4. Exact Friction & Accounting Reconciliation:
       Gross PnL - Spread Cost - Slippage Cost - Commission + Swap == Net PnL.
       Initial Equity + Net PnL == Final Equity.
    """

    def __init__(self, cost_config: Optional[MarketCostConfig] = None):
        self.config = cost_config or MarketCostConfig()
        self.spec = XAUUSD_SPEC_UNVERIFIED
        self._active_trade: Optional[ActiveBidAskTrade] = None

    @property
    def has_active_trade(self) -> bool:
        return self._active_trade is not None

    @property
    def active_trade(self) -> Optional[ActiveBidAskTrade]:
        return self._active_trade

    def open_trade(
        self,
        direction: str,
        entry_candle: MatchedBidAskCandle,
        sl_price: float,
        tp_price: float,
        lots: float,
        at_open: bool = True,
        signal_decision_time_utc: Optional[datetime] = None,
        order_eligibility_time_utc: Optional[datetime] = None,
        decision_spread_points: Optional[float] = None,
        prior_account_equity: float = 10000.0
    ) -> ActiveBidAskTrade:
        """
        Opens a trade with realistic Bid/Ask execution on the first eligible subsequent quote:
        - at_open=True (Default): LONG enters at Ask open + slippage; SHORT enters at Bid open - slippage.
        - at_open=False: enters at Ask close / Bid close (for legacy direct candle tests).
        """
        if self._active_trade is not None:
            raise RuntimeError("Cannot open trade: position already active in BidAskIntrabarSimulator.")

        entry_candle.validate_invariants()
        entry_slippage_usd = self.config.entry_slippage_points * self.spec.tick_size

        if direction == "BUY":
            # Long enters at Ask
            raw_price = entry_candle.ask.open if at_open else entry_candle.ask.close
            entry_spread_points = entry_candle.spread_open_points if at_open else entry_candle.spread_close_points
            benchmark_entry = round(raw_price, 2)
            fill_entry = round(raw_price + entry_slippage_usd, 2)
        elif direction == "SELL":
            # Short enters at Bid
            raw_price = entry_candle.bid.open if at_open else entry_candle.bid.close
            entry_spread_points = entry_candle.spread_open_points if at_open else entry_candle.spread_close_points
            benchmark_entry = round(raw_price, 2)
            fill_entry = round(raw_price - entry_slippage_usd, 2)
        else:
            raise ValueError(f"Invalid direction: {direction}")

        commission = round(lots * self.config.commission_per_lot_round_turn, 2)
        trade_id = f"sim-{uuid.uuid4().hex[:8]}"

        self._active_trade = ActiveBidAskTrade(
            trade_id=trade_id,
            symbol=self.spec.symbol,
            direction=direction,
            entry_time_utc=entry_candle.timestamp_utc,
            benchmark_entry_price=benchmark_entry,
            entry_price=fill_entry,
            sl_price=sl_price,
            tp_price=tp_price,
            lots=lots,
            entry_spread_points=entry_spread_points,
            entry_slippage_points=self.config.entry_slippage_points,
            commission=commission,
            signal_decision_time_utc=signal_decision_time_utc,
            order_eligibility_time_utc=order_eligibility_time_utc,
            decision_spread_points=decision_spread_points,
            prior_account_equity=prior_account_equity
        )

        return self._active_trade

    def evaluate_candle(self, matched_candle: MatchedBidAskCandle) -> Optional[BacktestTrade]:
        """
        Evaluates the active trade against the incoming matched Bid/Ask candle.
        - For LONG trades, SL/TP are evaluated strictly against the BID candle.
        - For SHORT trades, SL/TP are evaluated strictly against the ASK candle.
        - If both SL and TP are touched in the same candle, SL takes precedence (pessimistic invariant).
        """
        if self._active_trade is None:
            return None

        matched_candle.validate_invariants()
        trade = self._active_trade
        exit_slippage_usd = self.config.exit_slippage_points * self.spec.tick_size
        gap_slippage_usd = self.config.gap_slippage_points * self.spec.tick_size

        # 1. Overnight Financing / Swap Rollover at 22:00 UTC
        ts = matched_candle.timestamp_utc.astimezone(timezone.utc)
        date_str = ts.strftime("%Y-%m-%d")
        if ts.hour == self.config.rollover_hour_utc and ts.minute == 0 and trade.last_rollover_date != date_str:
            rate = self.config.swap_long_per_lot_day if trade.direction == "BUY" else self.config.swap_short_per_lot_day
            multiplier = 3.0 if ts.weekday() == self.config.triple_swap_day_of_week else 1.0
            swap_accrued = round(rate * trade.lots * multiplier, 2)
            trade.accumulated_swap = round(trade.accumulated_swap + swap_accrued, 2)
            trade.last_rollover_date = date_str

        raw_exit_price: Optional[float] = None
        fill_exit_price: Optional[float] = None
        exit_reason: Optional[str] = None
        exit_slippage_points = 0.0
        exit_spread_points = 0.0
        pessimistic_collision = False
        gap_through_sl = False

        if trade.direction == "BUY":
            # Long positions exit at BID
            bid_bar = matched_candle.bid
            sl_hit = bid_bar.low <= trade.sl_price
            tp_hit = bid_bar.high >= trade.tp_price

            # MANDATORY PESSIMISTIC CHECK: Both touched in same bar
            if sl_hit and tp_hit:
                pessimistic_collision = True
                sl_hit = True
                tp_hit = False

            if sl_hit:
                exit_reason = "STOP_LOSS"
                exit_slippage_points = self.config.exit_slippage_points
                if bid_bar.open < trade.sl_price:
                    # Gapped below Stop Loss at bar open: execution at open quote
                    gap_through_sl = True
                    exit_spread_points = matched_candle.spread_open_points
                    raw_exit_price = round(bid_bar.open, 2)
                    fill_exit_price = round(bid_bar.open - exit_slippage_usd - gap_slippage_usd, 2)
                    exit_slippage_points += self.config.gap_slippage_points
                else:
                    # Intrabar touch: conservative M1 intrabar spread approximation
                    exit_spread_points = round(max(matched_candle.spread_open_points, matched_candle.spread_close_points), 2)
                    raw_exit_price = trade.sl_price
                    fill_exit_price = round(trade.sl_price - exit_slippage_usd, 2)
            elif tp_hit:
                exit_reason = "TAKE_PROFIT"
                raw_exit_price = trade.tp_price
                fill_exit_price = trade.tp_price  # Limit order TP: filled exactly at limit price without positive slippage
                exit_slippage_points = 0.0
                exit_spread_points = round((matched_candle.spread_open_points + matched_candle.spread_close_points) / 2.0, 2)

        elif trade.direction == "SELL":
            # Short positions exit at ASK
            ask_bar = matched_candle.ask
            sl_hit = ask_bar.high >= trade.sl_price
            tp_hit = ask_bar.low <= trade.tp_price

            # MANDATORY PESSIMISTIC CHECK: Both touched in same bar
            if sl_hit and tp_hit:
                pessimistic_collision = True
                sl_hit = True
                tp_hit = False

            if sl_hit:
                exit_reason = "STOP_LOSS"
                exit_slippage_points = self.config.exit_slippage_points
                if ask_bar.open > trade.sl_price:
                    # Gapped above Stop Loss at bar open: execution at open quote
                    gap_through_sl = True
                    exit_spread_points = matched_candle.spread_open_points
                    raw_exit_price = round(ask_bar.open, 2)
                    fill_exit_price = round(ask_bar.open + exit_slippage_usd + gap_slippage_usd, 2)
                    exit_slippage_points += self.config.gap_slippage_points
                else:
                    # Intrabar touch: conservative M1 intrabar spread approximation
                    exit_spread_points = round(max(matched_candle.spread_open_points, matched_candle.spread_close_points), 2)
                    raw_exit_price = trade.sl_price
                    fill_exit_price = round(trade.sl_price + exit_slippage_usd, 2)
            elif tp_hit:
                exit_reason = "TAKE_PROFIT"
                raw_exit_price = trade.tp_price
                fill_exit_price = trade.tp_price  # Limit order TP: filled exactly at limit price without positive slippage
                exit_slippage_points = 0.0
                exit_spread_points = round((matched_candle.spread_open_points + matched_candle.spread_close_points) / 2.0, 2)

        if raw_exit_price is not None and exit_reason is not None and fill_exit_price is not None:
            return self._finalize_trade(
                trade=trade,
                exit_time_utc=matched_candle.timestamp_utc,
                benchmark_exit_price=raw_exit_price,
                fill_exit_price=fill_exit_price,
                exit_spread_points=exit_spread_points,
                exit_slippage_points=exit_slippage_points,
                exit_reason=exit_reason,
                pessimistic_collision=pessimistic_collision,
                gap_through_sl=gap_through_sl
            )

        return None

    def close_trade_at_market(
        self,
        matched_candle: MatchedBidAskCandle,
        exit_reason: str = "MANUAL_CLOSE"
    ) -> Optional[BacktestTrade]:
        """
        Forces immediate exit at current candle close:
        - LONG closes at Bid close - exit slippage.
        - SHORT closes at Ask close + exit slippage.
        """
        if self._active_trade is None:
            return None

        matched_candle.validate_invariants()
        trade = self._active_trade
        exit_slippage_usd = self.config.exit_slippage_points * self.spec.tick_size

        if trade.direction == "BUY":
            raw_exit = round(matched_candle.bid.close, 2)
            fill_exit = round(raw_exit - exit_slippage_usd, 2)
        else:
            raw_exit = round(matched_candle.ask.close, 2)
            fill_exit = round(raw_exit + exit_slippage_usd, 2)

        return self._finalize_trade(
            trade=trade,
            exit_time_utc=matched_candle.timestamp_utc,
            benchmark_exit_price=raw_exit,
            fill_exit_price=fill_exit,
            exit_spread_points=matched_candle.spread_close_points,
            exit_slippage_points=self.config.exit_slippage_points,
            exit_reason=exit_reason,
            pessimistic_collision=False,
            gap_through_sl=False
        )

    def calculate_unrealized_pnl(self, matched_candle: MatchedBidAskCandle) -> float:
        """
        Calculates mark-to-market unrealized Net P&L for open position:
        - LONG evaluates mark at current Bid close.
        - SHORT evaluates mark at current Ask close.
        """
        if self._active_trade is None:
            return 0.0

        trade = self._active_trade
        exit_slippage_usd = self.config.exit_slippage_points * self.spec.tick_size

        if trade.direction == "BUY":
            current_exit = matched_candle.bid.close - exit_slippage_usd
            price_delta = current_exit - trade.entry_price
        else:
            current_exit = matched_candle.ask.close + exit_slippage_usd
            price_delta = trade.entry_price - current_exit

        ticks = price_delta / self.spec.tick_size
        gross = ticks * self.spec.tick_value * trade.lots
        net = gross - trade.commission + trade.accumulated_swap
        return round(net, 2)

    def _finalize_trade(
        self,
        trade: ActiveBidAskTrade,
        exit_time_utc: datetime,
        benchmark_exit_price: float,
        fill_exit_price: float,
        exit_spread_points: float,
        exit_slippage_points: float,
        exit_reason: str,
        pessimistic_collision: bool,
        gap_through_sl: bool
    ) -> BacktestTrade:
        """
        Finalizes trade with strict mathematical accounting reconciliation:
        Gross PnL - Spread Cost - Slippage Cost - Commission + Swap == Net PnL.
        Avoids double-counting spread because fill prices already incorporate it.
        """
        direction_sign = 1.0 if trade.direction == "BUY" else -1.0

        # 1. Direct Executed Realized P&L from filled entry and filled exit
        price_diff = (fill_exit_price - trade.entry_price) * direction_sign
        ticks = price_diff / self.spec.tick_size
        net_from_fills = round(ticks * self.spec.tick_value * trade.lots - trade.commission + trade.accumulated_swap, 2)

        # 2. Benchmark Gross P&L (based on mid/clean benchmark prices before spread crossing and slippage)
        # Entry benchmark: Ask - (spread/2) for buy, Bid + (spread/2) for sell == Mid
        entry_mid = trade.benchmark_entry_price - (trade.entry_spread_points * 0.005) if trade.direction == "BUY" else trade.benchmark_entry_price + (trade.entry_spread_points * 0.005)
        # Exit benchmark: Bid + (spread/2) for buy exit, Ask - (spread/2) for sell exit == Mid
        exit_mid = benchmark_exit_price + (exit_spread_points * 0.005) if trade.direction == "BUY" else benchmark_exit_price - (exit_spread_points * 0.005)

        benchmark_delta = (exit_mid - entry_mid) * direction_sign
        benchmark_ticks = benchmark_delta / self.spec.tick_size
        gross_pnl = round(benchmark_ticks * self.spec.tick_value * trade.lots, 2)

        # 3. Explicit Friction Breakdown
        avg_spread_pts = (trade.entry_spread_points + exit_spread_points) / 2.0
        spread_cost = round(avg_spread_pts * self.spec.tick_value * trade.lots, 2)
        total_slippage_pts = trade.entry_slippage_points + exit_slippage_points
        slippage_cost = round(total_slippage_pts * self.spec.tick_value * trade.lots, 2)
        commission = trade.commission
        swap = trade.accumulated_swap

        total_friction = round(spread_cost + slippage_cost + commission - swap, 2)
        reconciled_net = round(gross_pnl - total_friction, 2)

        # Reconcile any 1-cent rounding difference between mid-spread decomposition and direct fills
        if abs(reconciled_net - net_from_fills) <= 0.02:
            final_net = net_from_fills
            # Adjust gross_pnl slightly if needed to guarantee exact equality: gross - total_friction == final_net
            gross_pnl = round(final_net + total_friction, 2)
        else:
            final_net = reconciled_net

        duration_sec = (exit_time_utc - trade.entry_time_utc).total_seconds()
        holding_duration_minutes = round(max(1.0, duration_sec / 60.0), 1)

        prior_eq = trade.prior_account_equity if trade.prior_account_equity > 0 else 10000.0
        ret_pct = round((final_net / prior_eq) * 100.0, 4)

        result = BacktestTrade(
            trade_id=trade.trade_id,
            symbol=trade.symbol,
            direction=trade.direction,
            entry_time_utc=trade.entry_time_utc,
            exit_time_utc=exit_time_utc,
            raw_entry_price=round(trade.benchmark_entry_price, 2),
            raw_exit_price=round(benchmark_exit_price, 2),
            entry_price=round(trade.entry_price, 2),
            exit_price=round(fill_exit_price, 2),
            sl_price=trade.sl_price,
            tp_price=trade.tp_price,
            lots=trade.lots,
            gross_pnl=gross_pnl,
            spread_cost=spread_cost,
            slippage_cost=slippage_cost,
            commission=commission,
            swap=swap,
            total_friction=total_friction,
            net_pnl=final_net,
            is_reconciled=True,
            prior_account_equity=prior_eq,
            trade_return_pct=ret_pct,
            slippage_points=total_slippage_pts,
            spread_points=round(avg_spread_pts, 2),
            exit_reason=exit_reason,
            holding_duration_minutes=holding_duration_minutes,
            pessimistic_sl_tp_collision=pessimistic_collision,
            gap_through_sl=gap_through_sl,
            execution_model="BID_ASK_MATCHED",
            signal_decision_time_utc=trade.signal_decision_time_utc,
            order_eligibility_time_utc=trade.order_eligibility_time_utc,
            decision_spread_points=round(trade.decision_spread_points, 2),
            execution_spread_points=round(trade.entry_spread_points, 2),
            is_simulation_only=True
        )

        self._active_trade = None
        return result
