"""
Unit Tests for Pessimistic Intrabar Execution Simulator.
Project: XAUUSD AI TRADER v2.1
"""
import pytest
from datetime import datetime, timezone

from backend.core.types import Candle, CandleTimeframe
from backend.backtesting.schemas import BacktestConfiguration
from backend.backtesting.intrabar_simulator import IntrabarSimulator


def make_candle(
    ts: datetime,
    open_: float = 2650.0,
    high: float = 2652.0,
    low: float = 2648.0,
    close: float = 2650.0
) -> Candle:
    return Candle(
        symbol="XAUUSD",
        timeframe=CandleTimeframe.M1,
        timestamp_utc=ts,
        open=open_,
        high=high,
        low=low,
        close=close,
        volume=100.0,
        is_closed=True,
        tick_count=100
    )


def test_intrabar_stop_loss_exit():
    cfg = BacktestConfiguration(spread_points=20.0, slippage_points=10.0, commission_per_lot=7.0)
    sim = IntrabarSimulator(cfg)
    t0 = datetime(2025, 1, 2, 10, 0, 0, tzinfo=timezone.utc)

    # Open BUY: entry candle close=2650.00
    # Fill entry = 2650.00 + 0.10 (spread/2) + 0.10 (slippage) = 2650.20
    entry_candle = make_candle(t0, close=2650.00)
    sim.open_trade(direction="BUY", entry_candle=entry_candle, sl_price=2645.00, tp_price=2660.00, lots=0.10)

    assert sim.has_active_trade is True
    assert sim.active_trade.raw_entry_price == 2650.00
    assert sim.active_trade.entry_price == 2650.20
    assert sim.active_trade.commission == 0.70  # 0.10 lots * $7.00

    # Candle hits SL: low=2644.00 (below SL 2645.00)
    t1 = datetime(2025, 1, 2, 10, 1, 0, tzinfo=timezone.utc)
    candle_sl = make_candle(t1, open_=2649.0, high=2649.5, low=2644.0, close=2644.5)
    result = sim.evaluate_candle(candle_sl)

    assert result is not None
    assert result.exit_reason == "STOP_LOSS"
    assert result.raw_exit_price == 2645.00
    assert result.exit_price == 2644.80  # 2645.00 - 0.10(spread/2) - 0.10(slippage)
    
    # Exact reconciliation check
    assert result.gross_pnl == -50.00  # (2645.00 - 2650.00) * 100 * 0.10
    assert result.spread_cost == 2.00  # 20 pts * 0.10 = $2.00
    assert result.slippage_cost == 2.00  # 20 pts * 0.10 = $2.00
    assert result.commission == 0.70
    assert result.total_friction == 4.70
    assert result.net_pnl == -54.70  # -50.00 - 4.70
    assert result.is_reconciled is True
    assert sim.has_active_trade is False


def test_mandatory_pessimistic_collision_both_sl_and_tp_hit():
    """
    MANDATORY PESSIMISTIC REQUIREMENT:
    When the same historical candle reaches both SL and TP,
    assume the Stop Loss was hit first.
    """
    cfg = BacktestConfiguration(spread_points=20.0, slippage_points=10.0)
    sim = IntrabarSimulator(cfg)
    t0 = datetime(2025, 1, 2, 10, 0, 0, tzinfo=timezone.utc)

    # Open BUY at 2650.00, SL=2645.00, TP=2660.00
    entry_candle = make_candle(t0, close=2650.00)
    sim.open_trade(direction="BUY", entry_candle=entry_candle, sl_price=2645.00, tp_price=2660.00, lots=0.10)

    # Monster volatile candle: Low=2640.00 (below SL 2645.00) AND High=2665.00 (above TP 2660.00)
    t1 = datetime(2025, 1, 2, 10, 1, 0, tzinfo=timezone.utc)
    volatile_candle = make_candle(t1, open_=2650.0, high=2665.0, low=2640.0, close=2662.0)
    result = sim.evaluate_candle(volatile_candle)

    assert result is not None
    # Pessimistic rule: SL MUST take priority!
    assert result.exit_reason == "STOP_LOSS"
    assert result.pessimistic_sl_tp_collision is True
    assert result.net_pnl < 0, "Pessimistic resolution must result in loss, never premature profit."
    assert result.is_reconciled is True


def test_gap_through_stop_loss_execution():
    """
    Verifies that when market gaps past Stop Loss (e.g. over weekend),
    trade executes at open price with adverse slippage (worse than SL).
    """
    cfg = BacktestConfiguration(spread_points=20.0, slippage_points=10.0)
    sim = IntrabarSimulator(cfg)
    t0 = datetime(2025, 1, 2, 10, 0, 0, tzinfo=timezone.utc)

    # Open BUY at 2650.00, SL=2645.00
    sim.open_trade(direction="BUY", entry_candle=make_candle(t0, close=2650.00), sl_price=2645.00, tp_price=2660.00, lots=0.10)

    # Gap down: Open is 2640.00 (already 5 dollars below SL!)
    t1 = datetime(2025, 1, 2, 10, 1, 0, tzinfo=timezone.utc)
    gap_candle = make_candle(t1, open_=2640.0, high=2642.0, low=2638.0, close=2641.0)
    result = sim.evaluate_candle(gap_candle)

    assert result is not None
    assert result.exit_reason == "STOP_LOSS"
    assert result.gap_through_sl is True
    assert result.raw_exit_price == 2640.00
    assert result.exit_price < 2645.00
    assert result.exit_price <= 2640.00
    assert result.is_reconciled is True


def test_overnight_swap_rollover():
    cfg = BacktestConfiguration(swap_long_per_lot_day=-5.0, swap_short_per_lot_day=1.0)
    sim = IntrabarSimulator(cfg)
    t0 = datetime(2025, 1, 2, 21, 55, 0, tzinfo=timezone.utc)

    # Open BUY at 21:55 UTC
    sim.open_trade(direction="BUY", entry_candle=make_candle(t0, close=2650.00), sl_price=2640.00, tp_price=2670.00, lots=1.0)

    # 22:00 UTC arrives (Forex rollover time)
    t1 = datetime(2025, 1, 2, 22, 0, 0, tzinfo=timezone.utc)
    sim.evaluate_candle(make_candle(t1, open_=2650.0, high=2651.0, low=2649.0, close=2650.0))

    assert sim.active_trade.accumulated_swap == -5.0  # 1.0 lot * -$5.00
