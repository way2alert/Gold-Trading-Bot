"""
Pessimistic Intrabar Execution Simulator.
Project: XAUUSD AI TRADER v2.1

Simulates execution friction, spread, adverse slippage, commissions, overnight swap,
and conservative intrabar resolution.
MANDATORY INVARIANTS:
1. If both SL and TP are touched in the same candle, the Stop Loss is assumed to be hit first.
2. Gaps through Stop Loss execute at the candle open with adverse slippage.
3. Strict Accounting Reconciliation:
   Gross PnL - Spread Cost - Slippage Cost - Commission + Swap == Net PnL.
"""
from typing import Optional
from datetime import datetime, timezone
import uuid

from backend.core.types import Candle
from backend.core.logger import logger
from backend.config.instrument_specs import XAUUSD_SPEC_UNVERIFIED
from backend.backtesting.schemas import (
    BacktestConfiguration,
    BacktestTrade,
    IntrabarResolutionPolicy
)


class ActiveSimulatedTrade:
    """Represents an ongoing simulated paper position during historical backtest."""
    def __init__(
        self,
        trade_id: str,
        symbol: str,
        direction: str,  # "BUY" or "SELL"
        entry_time_utc: datetime,
        raw_entry_price: float,
        entry_price: float,
        sl_price: float,
        tp_price: float,
        lots: float,
        commission: float,
        spread_points: float,
        entry_slippage_points: float
    ):
        self.trade_id = trade_id
        self.symbol = symbol
        self.direction = direction
        self.entry_time_utc = entry_time_utc
        self.raw_entry_price = raw_entry_price
        self.entry_price = entry_price
        self.sl_price = sl_price
        self.tp_price = tp_price
        self.lots = lots
        self.commission = commission
        self.spread_points = spread_points
        self.entry_slippage_points = entry_slippage_points
        self.accumulated_swap: float = 0.0
        self.last_rollover_date: Optional[str] = None


class IntrabarSimulator:
    """
    Simulates intrabar order execution with strict pessimistic conservatism
    and exact friction accounting reconciliation.
    """

    def __init__(self, config: BacktestConfiguration):
        self.config = config
        self.spec = XAUUSD_SPEC_UNVERIFIED
        self.policy = config.intrabar_policy
        self._active_trade: Optional[ActiveSimulatedTrade] = None

    @property
    def has_active_trade(self) -> bool:
        return self._active_trade is not None

    @property
    def active_trade(self) -> Optional[ActiveSimulatedTrade]:
        return self._active_trade

    def open_trade(
        self,
        direction: str,
        entry_candle: Candle,
        sl_price: float,
        tp_price: float,
        lots: float,
        at_open: bool = False
    ) -> ActiveSimulatedTrade:
        """
        Enters a new trade at the benchmark open (subsequent bar) or close (legacy) with explicit friction.
        """
        if self._active_trade is not None:
            raise RuntimeError("Cannot open trade: IntrabarSimulator already has an open position.")

        raw_entry = round(entry_candle.open if at_open else entry_candle.close, 2)
        spread_price = self.config.spread_points * self.spec.tick_size
        entry_slippage_price = self.config.slippage_points * self.spec.tick_size

        if direction == "BUY":
            fill_entry = raw_entry + (spread_price / 2.0) + entry_slippage_price
        elif direction == "SELL":
            fill_entry = raw_entry - (spread_price / 2.0) - entry_slippage_price
        else:
            raise ValueError(f"Invalid direction: {direction}")

        fill_entry = round(fill_entry, 2)
        commission = round(lots * self.config.commission_per_lot, 2)
        trade_id = f"sim-{uuid.uuid4().hex[:8]}"

        self._active_trade = ActiveSimulatedTrade(
            trade_id=trade_id,
            symbol=self.spec.symbol,
            direction=direction,
            entry_time_utc=entry_candle.timestamp_utc,
            raw_entry_price=raw_entry,
            entry_price=fill_entry,
            sl_price=sl_price,
            tp_price=tp_price,
            lots=lots,
            commission=commission,
            spread_points=self.config.spread_points,
            entry_slippage_points=self.config.slippage_points
        )

        return self._active_trade

    def evaluate_candle(self, candle: Candle) -> Optional[BacktestTrade]:
        """
        Evaluates current M1 candle against active trade.
        Returns completed BacktestTrade if exited; None if remains open.
        """
        if self._active_trade is None:
            return None

        trade = self._active_trade
        spread_price = self.config.spread_points * self.spec.tick_size
        slippage_price = self.config.slippage_points * self.spec.tick_size

        # 1. Overnight Swap Rollover at 22:00 UTC
        ts = candle.timestamp_utc.astimezone(timezone.utc)
        date_str = ts.strftime("%Y-%m-%d")
        if ts.hour == 22 and ts.minute == 0 and trade.last_rollover_date != date_str:
            rate = self.config.swap_long_per_lot_day if trade.direction == "BUY" else self.config.swap_short_per_lot_day
            multiplier = 3.0 if ts.weekday() == 2 else 1.0  # Wednesday triple swap
            swap_accrued = round(rate * trade.lots * multiplier, 2)
            trade.accumulated_swap = round(trade.accumulated_swap + swap_accrued, 2)
            trade.last_rollover_date = date_str

        # 2. Derive Indicative Bid/Ask quotes for the candle
        bid_open = candle.open - (spread_price / 2.0)
        bid_high = candle.high - (spread_price / 2.0)
        bid_low = candle.low - (spread_price / 2.0)

        ask_open = candle.open + (spread_price / 2.0)
        ask_high = candle.high + (spread_price / 2.0)
        ask_low = candle.low + (spread_price / 2.0)

        raw_exit_price: Optional[float] = None
        fill_exit_price: Optional[float] = None
        exit_reason: Optional[str] = None
        exit_slippage_points: float = 0.0
        pessimistic_collision = False
        gap_through_sl = False

        if trade.direction == "BUY":
            sl_hit = bid_low <= trade.sl_price
            tp_hit = bid_high >= trade.tp_price

            # MANDATORY PESSIMISTIC CHECK: Both touched in same bar
            if sl_hit and tp_hit:
                pessimistic_collision = True
                sl_hit = True
                tp_hit = False

            if sl_hit:
                exit_reason = "STOP_LOSS"
                exit_slippage_points = self.config.slippage_points
                if bid_open < trade.sl_price:
                    # Gapped below SL at open
                    gap_through_sl = True
                    raw_exit_price = round(candle.open, 2)
                    fill_exit_price = round(bid_open - slippage_price, 2)
                else:
                    raw_exit_price = trade.sl_price
                    fill_exit_price = round(trade.sl_price - (spread_price / 2.0) - slippage_price, 2)
            elif tp_hit:
                exit_reason = "TAKE_PROFIT"
                raw_exit_price = trade.tp_price
                exit_slippage_points = 0.0  # Limit order TP execution
                fill_exit_price = round(trade.tp_price - (spread_price / 2.0), 2)

        elif trade.direction == "SELL":
            sl_hit = ask_high >= trade.sl_price
            tp_hit = ask_low <= trade.tp_price

            # MANDATORY PESSIMISTIC CHECK: Both touched in same bar
            if sl_hit and tp_hit:
                pessimistic_collision = True
                sl_hit = True
                tp_hit = False

            if sl_hit:
                exit_reason = "STOP_LOSS"
                exit_slippage_points = self.config.slippage_points
                if ask_open > trade.sl_price:
                    # Gapped above SL at open
                    gap_through_sl = True
                    raw_exit_price = round(candle.open, 2)
                    fill_exit_price = round(ask_open + slippage_price, 2)
                else:
                    raw_exit_price = trade.sl_price
                    fill_exit_price = round(trade.sl_price + (spread_price / 2.0) + slippage_price, 2)
            elif tp_hit:
                exit_reason = "TAKE_PROFIT"
                raw_exit_price = trade.tp_price
                exit_slippage_points = 0.0
                fill_exit_price = round(trade.tp_price + (spread_price / 2.0), 2)

        if raw_exit_price is not None and exit_reason is not None and fill_exit_price is not None:
            return self._finalize_trade(
                trade=trade,
                exit_time_utc=candle.timestamp_utc,
                raw_exit_price=raw_exit_price,
                fill_exit_price=fill_exit_price,
                exit_slippage_points=exit_slippage_points,
                exit_reason=exit_reason,
                pessimistic_collision=pessimistic_collision,
                gap_through_sl=gap_through_sl
            )

        return None

    def close_trade_at_market(
        self,
        candle: Candle,
        exit_reason: str = "MANUAL_CLOSE"
    ) -> Optional[BacktestTrade]:
        """Forces immediate exit at current candle close benchmark."""
        if self._active_trade is None:
            return None

        trade = self._active_trade
        raw_exit = round(candle.close, 2)
        spread_price = self.config.spread_points * self.spec.tick_size
        slippage_price = self.config.slippage_points * self.spec.tick_size
        exit_slippage_points = self.config.slippage_points

        if trade.direction == "BUY":
            fill_exit = round(raw_exit - (spread_price / 2.0) - slippage_price, 2)
        else:
            fill_exit = round(raw_exit + (spread_price / 2.0) + slippage_price, 2)

        return self._finalize_trade(
            trade=trade,
            exit_time_utc=candle.timestamp_utc,
            raw_exit_price=raw_exit,
            fill_exit_price=fill_exit,
            exit_slippage_points=exit_slippage_points,
            exit_reason=exit_reason,
            pessimistic_collision=False,
            gap_through_sl=False
        )

    def calculate_unrealized_pnl(self, candle: Candle) -> float:
        """
        Calculates point-in-time unrealized Net PnL of active trade
        including spread, slippage, commission, and swap.
        """
        if self._active_trade is None:
            return 0.0

        trade = self._active_trade
        spread_price = self.config.spread_points * self.spec.tick_size
        slippage_price = self.config.slippage_points * self.spec.tick_size

        if trade.direction == "BUY":
            curr_exit = candle.close - (spread_price / 2.0) - slippage_price
            diff = curr_exit - trade.entry_price
        else:
            curr_exit = candle.close + (spread_price / 2.0) + slippage_price
            diff = trade.entry_price - curr_exit

        ticks = diff / self.spec.tick_size
        gross = ticks * self.spec.tick_value * trade.lots
        net = gross - trade.commission + trade.accumulated_swap
        return round(net, 2)

    def _finalize_trade(
        self,
        trade: ActiveSimulatedTrade,
        exit_time_utc: datetime,
        raw_exit_price: float,
        fill_exit_price: float,
        exit_slippage_points: float,
        exit_reason: str,
        pessimistic_collision: bool,
        gap_through_sl: bool
    ) -> BacktestTrade:
        """
        Finalizes trade and enforces exact friction accounting reconciliation:
        Gross PnL - Spread Cost - Slippage Cost - Commission + Swap == Net PnL.
        """
        direction_sign = 1.0 if trade.direction == "BUY" else -1.0
        
        # 1. Pure Market Gross PnL (on unadjusted benchmark prices)
        delta_raw = (raw_exit_price - trade.raw_entry_price) * direction_sign
        ticks_raw = delta_raw / self.spec.tick_size
        gross_pnl = round(ticks_raw * self.spec.tick_value * trade.lots, 2)

        # 2. Friction Costs
        spread_cost = round(trade.spread_points * self.spec.tick_value * trade.lots, 2)
        total_slippage_pts = trade.entry_slippage_points + exit_slippage_points
        slippage_cost = round(total_slippage_pts * self.spec.tick_value * trade.lots, 2)
        commission = trade.commission
        swap = trade.accumulated_swap

        total_friction = round(spread_cost + slippage_cost + commission - swap, 2)
        net_pnl = round(gross_pnl - total_friction, 2)

        # 3. Holding duration
        duration_sec = (exit_time_utc - trade.entry_time_utc).total_seconds()
        holding_duration_minutes = round(max(1.0, duration_sec / 60.0), 1)

        result = BacktestTrade(
            trade_id=trade.trade_id,
            symbol=trade.symbol,
            direction=trade.direction,
            entry_time_utc=trade.entry_time_utc,
            exit_time_utc=exit_time_utc,
            raw_entry_price=trade.raw_entry_price,
            raw_exit_price=raw_exit_price,
            entry_price=trade.entry_price,
            exit_price=fill_exit_price,
            sl_price=trade.sl_price,
            tp_price=trade.tp_price,
            lots=trade.lots,
            gross_pnl=gross_pnl,
            spread_cost=spread_cost,
            slippage_cost=slippage_cost,
            commission=commission,
            swap=swap,
            total_friction=total_friction,
            net_pnl=net_pnl,
            is_reconciled=True,
            slippage_points=total_slippage_pts,
            spread_points=trade.spread_points,
            exit_reason=exit_reason,
            holding_duration_minutes=holding_duration_minutes,
            pessimistic_sl_tp_collision=pessimistic_collision,
            gap_through_sl=gap_through_sl,
            is_simulation_only=True
        )

        self._active_trade = None
        return result
