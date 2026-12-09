"""
Unit Tests for Backtesting Quantitative Performance Metrics & Analytics.
Project: XAUUSD AI TRADER v2.1
"""
import pytest
from datetime import datetime, timezone

from backend.backtesting.schemas import BacktestTrade, EquityPoint
from backend.backtesting.metrics import MetricsCalculator


def make_reconciled_trade(
    trade_id: str,
    direction: str,
    raw_delta: float,
    commission: float = 0.70,
    spread_points: float = 30.0,
    slippage_points: float = 10.0,
    lots: float = 0.10,
    duration_minutes: float = 60.0,
    exit_day: str = "2025-01-02"
) -> BacktestTrade:
    entry_ts = datetime.fromisoformat(f"{exit_day}T09:00:00+00:00")
    exit_ts = datetime.fromisoformat(f"{exit_day}T10:00:00+00:00")

    raw_entry = 2650.00
    dir_sign = 1.0 if direction == "BUY" else -1.0
    raw_exit = raw_entry + (raw_delta * dir_sign)
    gross_pnl = round(raw_delta * 100.0 * lots, 2)

    spread_cost = round(spread_points * 1.00 * lots, 2)
    slippage_cost = round(slippage_points * 1.00 * lots, 2)
    total_friction = round(spread_cost + slippage_cost + commission, 2)
    net_pnl = round(gross_pnl - total_friction, 2)

    return BacktestTrade(
        trade_id=trade_id,
        symbol="XAUUSD",
        direction=direction,
        entry_time_utc=entry_ts,
        exit_time_utc=exit_ts,
        raw_entry_price=raw_entry,
        raw_exit_price=raw_exit,
        entry_price=round(raw_entry + (0.15 + 0.05) * dir_sign, 2),
        exit_price=round(raw_exit - (0.15 + 0.05) * dir_sign, 2),
        sl_price=raw_entry - (5.0 * dir_sign),
        tp_price=raw_entry + (10.0 * dir_sign),
        lots=lots,
        gross_pnl=gross_pnl,
        spread_cost=spread_cost,
        slippage_cost=slippage_cost,
        commission=commission,
        swap=0.0,
        total_friction=total_friction,
        net_pnl=net_pnl,
        is_reconciled=True,
        slippage_points=slippage_points,
        spread_points=spread_points,
        exit_reason="TAKE_PROFIT" if gross_pnl > 0 else "STOP_LOSS",
        holding_duration_minutes=duration_minutes,
        is_simulation_only=True
    )


def test_metrics_calculation_accurate_math_and_reconciliation():
    initial_equity = 10000.0
    # 4 trades:
    # t1: raw_delta = +10.00 -> gross = +100.00, friction = 3.00(spread) + 1.00(slip) + 0.70(comm) = 4.70 -> net = +95.30
    # t2: raw_delta = -5.00  -> gross = -50.00,  friction = 4.70 -> net = -54.70
    # t3: raw_delta = +20.00 -> gross = +200.00, friction = 4.70 -> net = +195.30
    # t4: raw_delta = -10.00 -> gross = -100.00, friction = 4.70 -> net = -104.70
    trades = [
        make_reconciled_trade("t1", "BUY", raw_delta=10.0, lots=0.10, duration_minutes=30.0),
        make_reconciled_trade("t2", "BUY", raw_delta=-5.0, lots=0.10, duration_minutes=45.0),
        make_reconciled_trade("t3", "SELL", raw_delta=20.0, lots=0.10, duration_minutes=60.0),
        make_reconciled_trade("t4", "SELL", raw_delta=-10.0, lots=0.10, duration_minutes=25.0),
    ]

    total_gross = 100.00 - 50.00 + 200.00 - 100.00  # 150.00
    total_friction = 4.70 * 4  # 18.80
    expected_net = round(total_gross - total_friction, 2)  # 131.20

    equity_curve = [
        EquityPoint(timestamp_utc=datetime(2025, 1, 2, 9, 0, tzinfo=timezone.utc), equity=10000.0, drawdown_pct=0.0),
        EquityPoint(timestamp_utc=datetime(2025, 1, 2, 10, 0, tzinfo=timezone.utc), equity=10095.30, drawdown_pct=0.0),
        EquityPoint(timestamp_utc=datetime(2025, 1, 2, 11, 0, tzinfo=timezone.utc), equity=10040.60, drawdown_pct=0.54),
        EquityPoint(timestamp_utc=datetime(2025, 1, 2, 12, 0, tzinfo=timezone.utc), equity=10235.90, drawdown_pct=0.0),
        EquityPoint(timestamp_utc=datetime(2025, 1, 2, 13, 0, tzinfo=timezone.utc), equity=10131.20, drawdown_pct=1.02),
    ]

    metrics = MetricsCalculator.calculate(
        initial_equity=initial_equity,
        trades=trades,
        equity_curve=equity_curve,
        total_trading_days=2.0
    )

    # 1. Equity & PnL Accounting Reconciliation
    assert metrics.initial_equity == 10000.0
    assert metrics.final_equity == 10131.20
    assert metrics.total_gross_pnl == 150.00
    assert metrics.total_friction_cost == 18.80
    assert metrics.total_net_pnl == 131.20
    assert metrics.accounting_reconciliation_error == 0.00
    assert metrics.is_fully_reconciled is True

    # 2. Trades & Win Rate
    assert metrics.total_trades == 4
    assert metrics.winning_trades == 2
    assert metrics.losing_trades == 2
    assert metrics.win_rate == 50.0

    # 3. Gross vs Net Profit Factors
    assert metrics.gross_profit == 300.00
    assert metrics.gross_loss == 150.00
    assert metrics.profit_factor_gross == 2.00
    assert metrics.net_profit == 290.60
    assert metrics.net_loss == 159.40
    assert metrics.profit_factor_net == round(290.60 / 159.40, 2)

    # 4. Friction Breakdown
    assert metrics.total_spread_cost == 12.00   # 4 * 3.00
    assert metrics.total_slippage_cost == 4.00  # 4 * 1.00
    assert metrics.total_commission_paid == 2.80 # 4 * 0.70
    assert metrics.total_friction_cost == 18.80

    # 5. Expectancy
    avg_win = round(290.60 / 2, 2)  # 145.30
    avg_loss = round(159.40 / 2, 2)  # 79.70
    expected_expectancy = round((0.5 * avg_win) - (0.5 * avg_loss), 2)
    assert metrics.expectancy_per_trade == expected_expectancy


def test_metrics_empty_trades():
    metrics = MetricsCalculator.calculate(
        initial_equity=10000.0,
        trades=[],
        equity_curve=[]
    )
    assert metrics.total_trades == 0
    assert metrics.final_equity == 10000.0
    assert metrics.total_net_pnl == 0.0
    assert metrics.win_rate == 0.0
    assert metrics.is_fully_reconciled is True


def test_period_breakdown():
    trades = [
        make_reconciled_trade("t1", "BUY", raw_delta=10.0, exit_day="2025-01-02"),
        make_reconciled_trade("t2", "BUY", raw_delta=-5.0, exit_day="2025-01-02"),
        make_reconciled_trade("t3", "SELL", raw_delta=15.0, exit_day="2025-01-03"),
    ]

    daily = MetricsCalculator.calculate_period_breakdown(trades, period_type="day")
    assert len(daily) == 2
    assert daily[0].period_key == "2025-01-02"
    assert daily[0].trades_count == 2
    assert daily[1].period_key == "2025-01-03"
    assert daily[1].trades_count == 1
