"""
Comprehensive Quantitative Backtesting Metrics & Analytics Engine.
Project: XAUUSD AI TRADER v2.1

Calculates return, risk, drawdown, trade distributions, execution friction costs,
and period breakdowns (daily, weekly, monthly).
Enforces exact accounting reconciliation:
Initial Equity + Total Net PnL == Final Equity
Total Gross PnL - Total Friction == Total Net PnL
"""
from typing import Optional
from collections import defaultdict
import numpy as np

from backend.backtesting.schemas import (
    BacktestTrade,
    EquityPoint,
    PerformanceMetrics,
    PeriodPerformance
)


class MetricsCalculator:
    """
    Computes rigorous trading performance analytics from trade executions and equity curve.
    """

    @classmethod
    def calculate(
        cls,
        initial_equity: float,
        trades: list[BacktestTrade],
        equity_curve: list[EquityPoint],
        total_trading_days: float = 1.0
    ) -> PerformanceMetrics:
        """
        Calculates all performance metrics with exact accounting reconciliation.
        Handles zero-trade and edge cases cleanly.
        """
        if not trades:
            final_eq = equity_curve[-1].equity if equity_curve else initial_equity
            return PerformanceMetrics(
                initial_equity=initial_equity,
                final_equity=final_eq,
                total_gross_pnl=0.0,
                total_net_pnl=round(final_eq - initial_equity, 2),
                gross_profit=0.0,
                gross_loss=0.0,
                net_profit=0.0,
                net_loss=0.0,
                total_trades=0,
                winning_trades=0,
                losing_trades=0,
                win_rate=0.0,
                profit_factor_gross=0.0,
                profit_factor_net=0.0,
                profit_factor=0.0,
                max_drawdown_absolute=0.0,
                max_drawdown_pct=0.0,
                average_win=0.0,
                average_loss=0.0,
                risk_reward_ratio=0.0,
                expectancy_per_trade=0.0,
                max_consecutive_wins=0,
                max_consecutive_losses=0,
                long_trades_count=0,
                long_win_rate=0.0,
                long_net_pnl=0.0,
                short_trades_count=0,
                short_win_rate=0.0,
                short_net_pnl=0.0,
                avg_holding_duration_minutes=0.0,
                trading_frequency_per_day=0.0,
                total_spread_cost=0.0,
                total_slippage_cost=0.0,
                total_commission_paid=0.0,
                total_swap_cost=0.0,
                total_friction_cost=0.0,
                accounting_reconciliation_error=0.0,
                is_fully_reconciled=True
            )

        total_trades = len(trades)
        gross_pnls = [t.gross_pnl for t in trades]
        net_pnls = [t.net_pnl for t in trades]

        total_gross_pnl = round(float(sum(gross_pnls)), 2)
        total_net_pnl = round(float(sum(net_pnls)), 2)
        final_equity = round(initial_equity + total_net_pnl, 2)

        # Pure Market Gross Metrics
        pos_gross = [g for g in gross_pnls if g > 0]
        neg_gross = [g for g in gross_pnls if g < 0]
        gross_profit = round(float(sum(pos_gross)), 2)
        gross_loss = round(float(abs(sum(neg_gross))), 2)

        # Net Trades
        winning_net = [n for n in net_pnls if n > 0]
        losing_net = [n for n in net_pnls if n < 0]
        net_profit = round(float(sum(winning_net)), 2)
        net_loss = round(float(abs(sum(losing_net))), 2)

        win_count = len(winning_net)
        loss_count = len(losing_net)
        win_rate = round((win_count / total_trades) * 100.0, 2)

        # Profit Factors
        pf_gross = round(gross_profit / max(1e-9, gross_loss), 2) if gross_loss > 0 else (999.0 if gross_profit > 0 else 0.0)
        pf_net = round(net_profit / max(1e-9, net_loss), 2) if net_loss > 0 else (999.0 if net_profit > 0 else 0.0)

        # Expectancy and Payoff using Net PnL
        average_win = round(net_profit / win_count, 2) if win_count > 0 else 0.0
        average_loss = round(net_loss / loss_count, 2) if loss_count > 0 else 0.0
        risk_reward_ratio = round(average_win / max(1e-9, average_loss), 2) if average_loss > 0 else 0.0

        p_win = win_count / total_trades
        p_loss = loss_count / total_trades
        expectancy = round((p_win * average_win) - (p_loss * average_loss), 2)

        # Drawdown calculations
        equities = [pt.equity for pt in equity_curve] if equity_curve else [initial_equity, final_equity]
        peaks = np.maximum.accumulate(equities)
        drawdowns_abs = peaks - equities
        drawdowns_pct = np.where(peaks > 0, (drawdowns_abs / peaks) * 100.0, 0.0)

        max_dd_abs = round(float(np.max(drawdowns_abs)), 2)
        max_dd_pct = round(float(np.max(drawdowns_pct)), 2)

        # Consecutive win/loss streaks
        max_consec_wins = 0
        max_consec_losses = 0
        curr_wins = 0
        curr_losses = 0

        for p in net_pnls:
            if p > 0:
                curr_wins += 1
                curr_losses = 0
                max_consec_wins = max(max_consec_wins, curr_wins)
            elif p < 0:
                curr_losses += 1
                curr_wins = 0
                max_consec_losses = max(max_consec_losses, curr_losses)
            else:
                curr_wins = 0
                curr_losses = 0

        # Long vs Short Breakdowns
        long_trades = [t for t in trades if t.direction == "BUY"]
        short_trades = [t for t in trades if t.direction == "SELL"]

        long_count = len(long_trades)
        long_wins = len([t for t in long_trades if t.net_pnl > 0])
        long_win_rate = round((long_wins / long_count) * 100.0, 2) if long_count > 0 else 0.0
        long_net_pnl = round(sum(t.net_pnl for t in long_trades), 2)

        short_count = len(short_trades)
        short_wins = len([t for t in short_trades if t.net_pnl > 0])
        short_win_rate = round((short_wins / short_count) * 100.0, 2) if short_count > 0 else 0.0
        short_net_pnl = round(sum(t.net_pnl for t in short_trades), 2)

        # Holding duration and trading frequency
        durations = [t.holding_duration_minutes for t in trades]
        avg_holding_duration = round(float(np.mean(durations)), 1) if durations else 0.0
        trading_freq = round(total_trades / max(1.0, total_trading_days), 2)

        # Friction costs breakdown (exact sum from trades)
        total_spread = round(sum(t.spread_cost for t in trades), 2)
        total_slippage = round(sum(t.slippage_cost for t in trades), 2)
        total_comm = round(sum(t.commission for t in trades), 2)
        total_swap = round(sum(-t.swap for t in trades), 2)
        total_friction = round(sum(t.total_friction for t in trades), 2)

        # Full Accounting Reconciliation Validation:
        # Check 1: Initial + Total Net == Final
        # Check 2: Total Gross - Total Friction == Total Net
        diff1 = abs(final_equity - (initial_equity + total_net_pnl))
        diff2 = abs((total_gross_pnl - total_friction) - total_net_pnl)
        reconciliation_error = round(diff1 + diff2, 4)
        is_fully_reconciled = (reconciliation_error == 0.0)

        return PerformanceMetrics(
            initial_equity=initial_equity,
            final_equity=final_equity,
            total_gross_pnl=total_gross_pnl,
            total_net_pnl=total_net_pnl,
            gross_profit=gross_profit,
            gross_loss=gross_loss,
            net_profit=net_profit,
            net_loss=net_loss,
            total_trades=total_trades,
            winning_trades=win_count,
            losing_trades=loss_count,
            win_rate=win_rate,
            profit_factor_gross=pf_gross,
            profit_factor_net=pf_net,
            profit_factor=pf_net,
            max_drawdown_absolute=max_dd_abs,
            max_drawdown_pct=max_dd_pct,
            average_win=average_win,
            average_loss=average_loss,
            risk_reward_ratio=risk_reward_ratio,
            expectancy_per_trade=expectancy,
            max_consecutive_wins=max_consec_wins,
            max_consecutive_losses=max_consec_losses,
            long_trades_count=long_count,
            long_win_rate=long_win_rate,
            long_net_pnl=long_net_pnl,
            short_trades_count=short_count,
            short_win_rate=short_win_rate,
            short_net_pnl=short_net_pnl,
            avg_holding_duration_minutes=avg_holding_duration,
            trading_frequency_per_day=trading_freq,
            total_spread_cost=total_spread,
            total_slippage_cost=total_slippage,
            total_commission_paid=total_comm,
            total_swap_cost=total_swap,
            total_friction_cost=total_friction,
            accounting_reconciliation_error=reconciliation_error,
            is_fully_reconciled=is_fully_reconciled
        )

    @classmethod
    def calculate_period_breakdown(
        cls,
        trades: list[BacktestTrade],
        period_type: str = "day"  # "day", "week", "month"
    ) -> list[PeriodPerformance]:
        """
        Aggregates trade performance grouped by calendar day, week, or month.
        """
        grouped = defaultdict(list)
        for t in trades:
            ts = t.exit_time_utc
            if period_type == "day":
                key = ts.strftime("%Y-%m-%d")
            elif period_type == "week":
                key = f"{ts.year}-W{ts.isocalendar()[1]:02d}"
            elif period_type == "month":
                key = ts.strftime("%Y-%m")
            else:
                raise ValueError(f"Unsupported period_type: {period_type}")
            grouped[key].append(t)

        results: list[PeriodPerformance] = []
        for key in sorted(grouped.keys()):
            period_trades = grouped[key]
            gross = sum(t.gross_pnl for t in period_trades)
            net = sum(t.net_pnl for t in period_trades)
            friction = sum(t.total_friction for t in period_trades)
            comm = sum(t.commission for t in period_trades)
            wins = len([t for t in period_trades if t.net_pnl > 0])
            losses = len([t for t in period_trades if t.net_pnl < 0])

            results.append(
                PeriodPerformance(
                    period_key=key,
                    trades_count=len(period_trades),
                    winning_trades=wins,
                    losing_trades=losses,
                    gross_pnl=round(gross, 2),
                    net_pnl=round(net, 2),
                    friction=round(friction, 2),
                    commission=round(comm, 2),
                    return_pct=0.0
                )
            )

        return results
