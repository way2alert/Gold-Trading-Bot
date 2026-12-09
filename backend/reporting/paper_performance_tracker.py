"""
Automated Performance Reporting & Statistical Evaluation Engine for Paper Observation.
Project: XAUUSD AI TRADER v2.1
Mode: STRICT PAPER / SIMULATION ONLY

Extracts historical paper trade ledgers, daily metrics, and circuit breaker events from SQLite,
and computes all 14 mandatory statistical and operational metrics:
1. Total trades
2. BUY and SELL trades breakdown
3. Win rate (%)
4. Gross profit and loss
5. Net profit after costs (spread, slippage, commission, swap)
6. Profit Factor
7. Expectancy per trade
8. Maximum drawdown (peak-to-trough)
9. Daily and weekly returns
10. Spread and slippage costs incurred
11. Session-wise performance (Asian, London, New York)
12. Long vs Short performance
13. Consecutive wins and losses
14. Risk-rule violations and circuit breaker events
"""
import math
import asyncio
import argparse
from typing import Optional, Any
from datetime import datetime, timezone
from pydantic import BaseModel, Field

from backend.storage.database import DatabaseManager
from backend.storage.repository import StorageRepository
from backend.storage.models import PaperPositionRecord, PositionStatus, ExitReason, DailyMetricsRecord, CircuitBreakerRecord


class SessionMetrics(BaseModel):
    session_name: str
    trade_count: int = 0
    wins: int = 0
    losses: int = 0
    win_rate_pct: float = 0.0
    net_pnl: float = 0.0


class DirectionalMetrics(BaseModel):
    direction: str  # BUY or SELL
    trade_count: int = 0
    wins: int = 0
    losses: int = 0
    win_rate_pct: float = 0.0
    gross_profit: float = 0.0
    gross_loss: float = 0.0
    net_pnl: float = 0.0


class PaperPerformanceReport(BaseModel):
    """Consolidated statistical and performance evaluation model."""
    generated_at_utc: datetime
    database_path: str
    initial_equity: float = 10000.0
    current_equity: float = 10000.0

    # 1. Trade Counts
    total_trades: int = 0
    closed_trades: int = 0
    open_trades: int = 0

    # 2. Buy vs Sell
    buy_trades: int = 0
    sell_trades: int = 0

    # 3. Win Rate
    winning_trades: int = 0
    losing_trades: int = 0
    breakeven_trades: int = 0
    win_rate_pct: float = 0.0

    # 4. Gross PnL
    gross_profit: float = 0.0
    gross_loss: float = 0.0
    gross_pnl: float = 0.0

    # 5. Net Profit After Costs
    net_pnl: float = 0.0
    return_on_equity_pct: float = 0.0

    # 6. Profit Factor
    profit_factor: float = 0.0

    # 7. Expectancy
    expectancy_per_trade: float = 0.0
    average_win: float = 0.0
    average_loss: float = 0.0
    win_loss_ratio: float = 0.0

    # 8. Maximum Drawdown
    max_drawdown_usd: float = 0.0
    max_drawdown_pct: float = 0.0

    # 9. Daily and Weekly Returns
    daily_returns: dict[str, float] = Field(default_factory=dict)
    average_daily_pnl: float = 0.0

    # 10. Spread and Friction Costs
    total_spread_cost: float = 0.0
    total_slippage_cost: float = 0.0
    total_commission: float = 0.0
    total_swap: float = 0.0
    total_friction_cost: float = 0.0

    # 11. Session-wise Performance
    asian_session: SessionMetrics = Field(default_factory=lambda: SessionMetrics(session_name="Asian (00:00-08:00 UTC)"))
    london_session: SessionMetrics = Field(default_factory=lambda: SessionMetrics(session_name="London (08:00-13:00 UTC)"))
    ny_session: SessionMetrics = Field(default_factory=lambda: SessionMetrics(session_name="New York (13:00-22:00 UTC)"))

    # 12. Long vs Short Performance
    long_metrics: DirectionalMetrics = Field(default_factory=lambda: DirectionalMetrics(direction="BUY"))
    short_metrics: DirectionalMetrics = Field(default_factory=lambda: DirectionalMetrics(direction="SELL"))

    # 13. Consecutive Streaks
    max_consecutive_wins: int = 0
    max_consecutive_losses: int = 0

    # 14. Risk Rule Violations & Circuit Breakers
    active_circuit_breakers: list[str] = Field(default_factory=list)
    circuit_breaker_events_count: int = 0
    daily_halts_count: int = 0


class PaperPerformanceTracker:
    """
    Extracts paper trade records from SQLite and computes the full performance evaluation.
    """
    def __init__(self, db_path: str = "data/paper_trading.db", initial_equity: float = 10000.0):
        self.db_path = db_path
        self.initial_equity = initial_equity

    def _determine_session(self, dt: datetime) -> str:
        hour = dt.hour
        if 0 <= hour < 8:
            return "asian"
        elif 8 <= hour < 13:
            return "london"
        elif 13 <= hour < 22:
            return "ny"
        else:
            return "asian"

    async def generate_report(self) -> PaperPerformanceReport:
        db = DatabaseManager(self.db_path)
        await db.connect()
        repo = StorageRepository(db)

        try:
            positions = await repo.get_all_positions()
            tripped_breakers = await repo.get_all_tripped_circuit_breakers()

            # Query daily metrics
            daily_rows = []
            async with db.connection.execute("SELECT * FROM daily_metrics ORDER BY date_utc ASC") as cursor:
                daily_rows = await cursor.fetchall()

            # Query circuit events
            event_rows = []
            async with db.connection.execute("SELECT * FROM circuit_breaker_events") as cursor:
                event_rows = await cursor.fetchall()

        finally:
            await db.disconnect()

        now_utc = datetime.now(timezone.utc)
        report = PaperPerformanceReport(
            generated_at_utc=now_utc,
            database_path=self.db_path,
            initial_equity=self.initial_equity
        )

        report.active_circuit_breakers = [b.key for b in tripped_breakers]
        report.circuit_breaker_events_count = len(event_rows)
        report.daily_halts_count = sum(1 for d in daily_rows if d["is_halted"])

        # Populate daily returns
        for d in daily_rows:
            report.daily_returns[d["date_utc"]] = float(d["realized_pnl"])

        report.total_trades = len(positions)
        closed_positions = [p for p in positions if p.status == PositionStatus.CLOSED and p.realized_pnl is not None]
        open_positions = [p for p in positions if p.status == PositionStatus.OPEN]

        report.closed_trades = len(closed_positions)
        report.open_trades = len(open_positions)

        if not closed_positions:
            return report

        # Sort chronologically by close time (oldest first)
        closed_positions.sort(key=lambda x: x.closed_at_utc or x.opened_at_utc)

        current_streak_wins = 0
        current_streak_losses = 0
        max_streak_wins = 0
        max_streak_losses = 0

        running_equity = self.initial_equity
        peak_equity = self.initial_equity
        max_drawdown_usd = 0.0
        max_drawdown_pct = 0.0

        for pos in closed_positions:
            pnl = pos.realized_pnl or 0.0
            direction = pos.direction.upper()

            # Track Long vs Short
            if direction == "BUY":
                report.buy_trades += 1
                report.long_metrics.trade_count += 1
                report.long_metrics.net_pnl += pnl
                if pnl > 0:
                    report.long_metrics.wins += 1
                    report.long_metrics.gross_profit += pnl
                else:
                    report.long_metrics.losses += 1
                    report.long_metrics.gross_loss += abs(pnl)
            else:
                report.sell_trades += 1
                report.short_metrics.trade_count += 1
                report.short_metrics.net_pnl += pnl
                if pnl > 0:
                    report.short_metrics.wins += 1
                    report.short_metrics.gross_profit += pnl
                else:
                    report.short_metrics.losses += 1
                    report.short_metrics.gross_loss += abs(pnl)

            # Session attribution based on open time
            session = self._determine_session(pos.opened_at_utc)
            session_target = (
                report.asian_session if session == "asian"
                else report.london_session if session == "london"
                else report.ny_session
            )
            session_target.trade_count += 1
            session_target.net_pnl += pnl
            if pnl > 0:
                session_target.wins += 1
            else:
                session_target.losses += 1

            # Wins / Losses & Streaks
            if pnl > 0:
                report.winning_trades += 1
                report.gross_profit += pnl
                current_streak_wins += 1
                current_streak_losses = 0
                max_streak_wins = max(max_streak_wins, current_streak_wins)
            elif pnl < 0:
                report.losing_trades += 1
                report.gross_loss += abs(pnl)
                current_streak_losses += 1
                current_streak_wins = 0
                max_streak_losses = max(max_streak_losses, current_streak_losses)
            else:
                report.breakeven_trades += 1
                current_streak_wins = 0
                current_streak_losses = 0

            # Friction accounting
            spread_cost = pos.spread_at_open_points * 0.01 * pos.lots * 100.0  # standard lot = 100 oz
            slippage_cost = pos.slippage_at_open_points * 0.01 * pos.lots * 100.0
            report.total_spread_cost += spread_cost
            report.total_slippage_cost += slippage_cost
            report.total_commission += pos.commission
            report.total_swap += pos.swap

            # Running Equity & Drawdown
            running_equity += pnl
            if running_equity > peak_equity:
                peak_equity = running_equity
            dd_usd = peak_equity - running_equity
            dd_pct = (dd_usd / peak_equity) * 100.0 if peak_equity > 0 else 0.0
            if dd_usd > max_drawdown_usd:
                max_drawdown_usd = dd_usd
            if dd_pct > max_drawdown_pct:
                max_drawdown_pct = dd_pct

        report.current_equity = round(running_equity, 2)
        report.net_pnl = round(running_equity - self.initial_equity, 2)
        report.gross_pnl = round(report.gross_profit - report.gross_loss, 2)
        report.return_on_equity_pct = round((report.net_pnl / self.initial_equity) * 100.0, 2)

        report.total_friction_cost = round(
            report.total_spread_cost + report.total_slippage_cost + report.total_commission + report.total_swap, 2
        )

        report.max_drawdown_usd = round(max_drawdown_usd, 2)
        report.max_drawdown_pct = round(max_drawdown_pct, 2)

        report.max_consecutive_wins = max_streak_wins
        report.max_consecutive_losses = max_streak_losses

        # Win Rates
        if report.closed_trades > 0:
            report.win_rate_pct = round((report.winning_trades / report.closed_trades) * 100.0, 2)
            report.expectancy_per_trade = round(report.net_pnl / report.closed_trades, 2)

        if report.long_metrics.trade_count > 0:
            report.long_metrics.win_rate_pct = round((report.long_metrics.wins / report.long_metrics.trade_count) * 100.0, 2)
            report.long_metrics.net_pnl = round(report.long_metrics.net_pnl, 2)
            report.long_metrics.gross_profit = round(report.long_metrics.gross_profit, 2)
            report.long_metrics.gross_loss = round(report.long_metrics.gross_loss, 2)

        if report.short_metrics.trade_count > 0:
            report.short_metrics.win_rate_pct = round((report.short_metrics.wins / report.short_metrics.trade_count) * 100.0, 2)
            report.short_metrics.net_pnl = round(report.short_metrics.net_pnl, 2)
            report.short_metrics.gross_profit = round(report.short_metrics.gross_profit, 2)
            report.short_metrics.gross_loss = round(report.short_metrics.gross_loss, 2)

        for s in [report.asian_session, report.london_session, report.ny_session]:
            if s.trade_count > 0:
                s.win_rate_pct = round((s.wins / s.trade_count) * 100.0, 2)
                s.net_pnl = round(s.net_pnl, 2)

        # Profit Factor
        if report.gross_loss > 0:
            report.profit_factor = round(report.gross_profit / report.gross_loss, 2)
        elif report.gross_profit > 0:
            report.profit_factor = 999.99
        else:
            report.profit_factor = 0.0

        # Averages
        if report.winning_trades > 0:
            report.average_win = round(report.gross_profit / report.winning_trades, 2)
        if report.losing_trades > 0:
            report.average_loss = round(report.gross_loss / report.losing_trades, 2)
        if report.average_loss > 0:
            report.win_loss_ratio = round(report.average_win / report.average_loss, 2)

        if len(report.daily_returns) > 0:
            report.average_daily_pnl = round(sum(report.daily_returns.values()) / len(report.daily_returns), 2)

        return report

    def format_markdown(self, report: PaperPerformanceReport) -> str:
        """Formats the calculated metrics into a clean markdown document."""
        pf_str = f"{report.profit_factor:.2f}" if report.profit_factor < 999.0 else "∞ (No losses)"
        lines = [
            "# CONSOLIDATED PAPER OBSERVATION PERFORMANCE REPORT",
            f"**Database:** `{report.database_path}`  ",
            f"**Generated At:** {report.generated_at_utc.strftime('%Y-%m-%d %H:%M:%S UTC')}  ",
            "",
            "## 1. Capital & Net Performance",
            f"- **Starting Equity:** `${report.initial_equity:,.2f}`",
            f"- **Current Equity:** `${report.current_equity:,.2f}`",
            f"- **Net Profit / Loss:** `${report.net_pnl:+,.2f}` ({report.return_on_equity_pct:+.2f}%)",
            f"- **Gross Profit:** `${report.gross_profit:,.2f}` | **Gross Loss:** `-${report.gross_loss:,.2f}`",
            f"- **Profit Factor:** `{pf_str}`",
            f"- **Expectancy Per Trade:** `${report.expectancy_per_trade:+,.2f}`",
            f"- **Maximum Peak-to-Trough Drawdown:** `${report.max_drawdown_usd:,.2f}` ({report.max_drawdown_pct:.2f}%)",
            "",
            "## 2. Trade Execution & Win Rate",
            f"- **Total Recorded Trades:** `{report.total_trades}` (Closed: `{report.closed_trades}`, Open: `{report.open_trades}`)",
            f"- **Winning Trades:** `{report.winning_trades}` ({report.win_rate_pct:.1f}%)",
            f"- **Losing Trades:** `{report.losing_trades}`",
            f"- **Average Win:** `${report.average_win:,.2f}` | **Average Loss:** `-${report.average_loss:,.2f}`",
            f"- **Win/Loss Ratio:** `{report.win_loss_ratio:.2f}`",
            f"- **Max Consecutive Wins:** `{report.max_consecutive_wins}` | **Max Consecutive Losses:** `{report.max_consecutive_losses}`",
            "",
            "## 3. Directional & Session Breakdown",
            f"- **Long (BUY):** `{report.long_metrics.trade_count}` trades | Win Rate: `{report.long_metrics.win_rate_pct:.1f}%` | Net PnL: `${report.long_metrics.net_pnl:+,.2f}`",
            f"- **Short (SELL):** `{report.short_metrics.trade_count}` trades | Win Rate: `{report.short_metrics.win_rate_pct:.1f}%` | Net PnL: `${report.short_metrics.net_pnl:+,.2f}`",
            f"- **Asian Session:** `{report.asian_session.trade_count}` trades | Net: `${report.asian_session.net_pnl:+,.2f}`",
            f"- **London Session:** `{report.london_session.trade_count}` trades | Net: `${report.london_session.net_pnl:+,.2f}`",
            f"- **New York Session:** `{report.ny_session.trade_count}` trades | Net: `${report.ny_session.net_pnl:+,.2f}`",
            "",
            "## 4. Friction & Execution Costs",
            f"- **Total Friction Costs:** `${report.total_friction_cost:,.2f}`",
            f"- **Spread Incurred:** `${report.total_spread_cost:,.2f}`",
            f"- **Slippage Incurred:** `${report.total_slippage_cost:,.2f}`",
            f"- **Commissions:** `${report.total_commission:,.2f}`",
            f"- **Swap:** `${report.total_swap:,.2f}`",
            "",
            "## 5. Risk Governance & Circuit Breakers",
            f"- **Active Circuit Breakers:** `{len(report.active_circuit_breakers)}` ({report.active_circuit_breakers or 'None'})",
            f"- **Daily Halts Tripped:** `{report.daily_halts_count}`",
            f"- **Circuit Breaker Events Total:** `{report.circuit_breaker_events_count}`",
            f"- **Daily Return Average:** `${report.average_daily_pnl:+,.2f}`/day over `{len(report.daily_returns)}` days recorded"
        ]
        return "\n".join(lines)


async def main_cli():
    parser = argparse.ArgumentParser(description="XAUUSD AI TRADER v2.1 — Paper Performance Tracker")
    parser.add_argument("--db-path", default="data/paper_trading.db", help="Path to SQLite database")
    parser.add_argument("--equity", type=float, default=10000.0, help="Initial equity")
    parser.add_argument("--json", action="store_true", help="Output raw JSON")
    args = parser.parse_args()

    tracker = PaperPerformanceTracker(db_path=args.db_path, initial_equity=args.equity)
    report = await tracker.generate_report()

    if args.json:
        print(report.model_dump_json(indent=2))
    else:
        print(tracker.format_markdown(report))


if __name__ == "__main__":
    asyncio.run(main_cli())
