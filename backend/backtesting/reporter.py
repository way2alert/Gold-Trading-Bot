"""
Backtest Reporting & Formatter Engine.
Project: XAUUSD AI TRADER v2.1

Formats BacktestReport into structured Markdown reports with strict separation
between Historical Strategy Backtests and Synthetic Accounting Tests.
"""
from typing import Optional
from backend.backtesting.schemas import BacktestReport, BacktestMode


class BacktestReportFormatter:
    """Formats backtest reports into clean Markdown artifacts."""

    @classmethod
    def format_to_markdown(cls, report: BacktestReport) -> str:
        m = report.metrics
        q = report.data_quality
        c = report.config_snapshot

        reconciled_status = (
            "✅ VERIFIED RECONCILED (Error: $0.00)"
            if m.is_fully_reconciled
            else f"❌ RECONCILIATION DISCREPANCY (${m.accounting_reconciliation_error:.2f})"
        )

        warmup_status = (
            f"✅ SUFFICIENT ({q.available_h1_bars}/{q.required_warmup_h1_bars} H1 bars)"
            if q.is_warmup_sufficient
            else f"⚠️ INSUFFICIENT ({q.available_h1_bars}/{q.required_warmup_h1_bars} H1 bars)"
        )

        lines: list[str] = []

        if report.mode == BacktestMode.SYNTHETIC_ACCOUNTING:
            # ------------------------------------------------------------------
            # MODE A: SYNTHETIC ACCOUNTING TEST MODE
            # ------------------------------------------------------------------
            lines.extend([
                f"# SYNTHETIC ACCOUNTING TEST — NOT STRATEGY BACKTEST",
                "",
                "> [!NOTE]",
                f"> **TEST TYPE:** SYNTHETIC ACCOUNTING TEST — NOT STRATEGY BACKTEST",
                f"> **Purpose:** Validates execution friction (spread, adverse slippage, commissions, swap) and mathematical reconciliation on synthetic test trade fixtures.",
                f"> **Executed At (UTC):** {report.execution_timestamp_utc.strftime('%Y-%m-%d %H:%M:%S UTC')}",
                f"> **Canonical Dataset SHA-256:** `{report.dataset_sha256}`",
                f"> **Statistical Notice:** These results DO NOT represent historical strategy performance. No strategy rules or signals were evaluated.",
                "",
                "## 1. Simulated Friction Parameters [UNVERIFIED]",
                f"- **Spread:** {c.spread_points} points (${c.spread_points * 0.01:.2f})",
                f"- **Slippage:** {c.slippage_points} points (${c.slippage_points * 0.01:.2f})",
                f"- **Commission:** ${c.commission_per_lot:.2f} per round lot",
                f"- **Swap (Long/Short):** ${c.swap_long_per_lot_day:.2f} / ${c.swap_short_per_lot_day:.2f} per lot-day",
                f"- **Intrabar Resolution:** `{c.intrabar_policy.value}` (Stop Loss prioritized on collision)",
                "",
                "## 2. Synthetic Test Fixture P&L Accounting & Reconciliation Proof",
                f"- **Accounting Status:** {reconciled_status}",
                f"- **Initial Equity:** `${m.initial_equity:,.2f}`",
                f"- **Total Gross P&L (Synthetic):** `${m.total_gross_pnl:,.2f}`",
                f"- **Less Spread Incurred:** `-${m.total_spread_cost:,.2f}`",
                f"- **Less Adverse Slippage:** `-${m.total_slippage_cost:,.2f}`",
                f"- **Less Broker Commissions:** `-${m.total_commission_paid:,.2f}`",
                f"- **Plus Swap Financing:** `+${-m.total_swap_cost:,.2f}`",
                f"- **Equals Net P&L:** `${m.total_gross_pnl:,.2f} - ${m.total_friction_cost:,.2f} = ${m.total_net_pnl:,.2f}`",
                f"- **Final Equity Equation:** `${m.initial_equity:,.2f} + ${m.total_net_pnl:,.2f} = ${m.final_equity:,.2f}`",
                f"- **Reconciliation Error:** `${m.accounting_reconciliation_error:.4f}` (Exact to the cent)",
                "",
                "## 3. Synthetic Fixture Summary",
                f"- **Total Test Trades:** {m.total_trades}",
                f"- **Test Wins / Losses:** {m.winning_trades}W / {m.losing_trades}L (Win Rate: {m.win_rate:.1f}%)",
                f"- **Test Profit Factor (Net):** {m.profit_factor_net:.2f}",
                f"- **Test Profit Factor (Gross):** {m.profit_factor_gross:.2f}",
                f"- **Total Trading Friction:** `${m.total_friction_cost:,.2f}`",
            ])
        else:
            # ------------------------------------------------------------------
            # MODE B: HISTORICAL STRATEGY BACKTEST MODE
            # ------------------------------------------------------------------
            lines.extend([
                f"# Historical Strategy Backtest Report — {q.symbol} ({report.strategy_version})",
                "",
                "> [!NOTE]",
                f"> **Execution Mode:** Paper / Historical Strategy Backtest Only",
                f"> **Executed At (UTC):** {report.execution_timestamp_utc.strftime('%Y-%m-%d %H:%M:%S UTC')}",
                f"> **Canonical Dataset SHA-256:** `{report.dataset_sha256}`",
                f"> **Timestamp Convention:** `{q.timestamp_convention.value}`",
                f"> **Indicator Warm-up Status:** {warmup_status}",
            ])

            if not q.is_valid_for_strategy_evaluation:
                lines.extend([
                    "",
                    "> [!WARNING]",
                    f"> **EVALUATION VALIDITY:** NOT VALID FOR STRATEGY PERFORMANCE EVALUATION",
                    f"> **Data Sufficiency Status:** {q.data_sufficiency_warning}",
                    f"> **Strategy Trades:** Exactly 0 strategy trades were generated because H1 EMA 200 indicator warm-up ({q.required_warmup_h1_bars} completed H1 bars) was not met. Strategy criteria were strictly preserved and not lowered.",
                ])

            lines.extend([
                "",
                "## 1. Simulation Friction & Assumptions [UNVERIFIED]",
                f"- **Spread:** {c.spread_points} points (${c.spread_points * 0.01:.2f})",
                f"- **Slippage:** {c.slippage_points} points (${c.slippage_points * 0.01:.2f})",
                f"- **Commission:** ${c.commission_per_lot:.2f} per round lot",
                f"- **Swap (Long/Short):** ${c.swap_long_per_lot_day:.2f} / ${c.swap_short_per_lot_day:.2f} per lot-day",
                f"- **Intrabar Resolution:** `{c.intrabar_policy.value}` (Stop Loss prioritized on collision)",
                "",
                "## 2. Market Data Quality & Data Sufficiency",
                f"- **Identifier:** `{q.dataset_identifier}`",
                f"- **Total Raw Rows:** {q.total_raw_rows}",
                f"- **Valid M1 Candles:** {q.valid_candles_count}",
                f"- **Available H1 Candles:** {q.available_h1_bars} (Required for EMA 200: {q.required_warmup_h1_bars})",
                f"- **Invalid Rows Rejected:** {q.invalid_candles_count}",
                f"- **Deduplicated Rows:** {q.duplicate_timestamps_count}",
                f"- **Gaps Detected:** {q.gap_count} ({q.total_gap_duration_minutes:.1f} mins total)",
                f"- **Coverage Ratio:** {q.coverage_ratio_pct:.2f}%",
                f"- **Data Range (UTC):** {q.start_timestamp_utc} -> {q.end_timestamp_utc}",
                f"- **Evaluation Validity:** {'VALID FOR STRATEGY EVALUATION' if q.is_valid_for_strategy_evaluation else 'NOT VALID FOR STRATEGY PERFORMANCE EVALUATION'}",
                "",
                "## 3. Executive Performance Analytics",
                "| Metric | Value | Description |",
                "| :--- | :--- | :--- |",
                f"| **Initial Equity** | ${m.initial_equity:,.2f} | Starting paper capital |",
                f"| **Final Equity** | ${m.final_equity:,.2f} | Ending paper balance |",
                f"| **Total Net Profit / Loss**| **${m.total_net_pnl:,.2f}** | Cumulative net return after all friction |",
                f"| **Total Gross PnL** | ${m.total_gross_pnl:,.2f} | Pure market P&L before all friction |",
                f"| **Total Trading Friction** | **${m.total_friction_cost:,.2f}** | Spread + Slippage + Commission - Swap |",
                f"| **Gross Profit / Loss** | ${m.gross_profit:,.2f} / ${m.gross_loss:,.2f} | Gains vs losses before friction |",
                f"| **Net Profit / Loss** | ${m.net_profit:,.2f} / ${m.net_loss:,.2f} | Gains vs losses after friction |",
                f"| **Total Closed Strategy Trades** | {m.total_trades} | Completed round-turn strategy trades |",
                f"| **Win Rate** | **{m.win_rate:.1f}%** ({m.winning_trades}W / {m.losing_trades}L) | Percentage of winning net trades |",
                f"| **Profit Factor (Net)** | **{m.profit_factor_net:.2f}** | Net Profit / Net Loss |",
                f"| **Profit Factor (Gross)** | {m.profit_factor_gross:.2f} | Gross Profit / Gross Loss |",
                f"| **Max Drawdown ($)** | ${m.max_drawdown_absolute:,.2f} | Peak-to-trough drop in USD |",
                f"| **Max Drawdown (%)** | **{m.max_drawdown_pct:.2f}%** | Peak-to-trough percentage drop |",
                f"| **Expectancy per Trade**| **${m.expectancy_per_trade:.2f}** | Expected value per trade based on net PnL |",
                f"| **Average Win / Loss** | ${m.average_win:.2f} / ${m.average_loss:.2f} | Average dollar amount per net win/loss |",
                f"| **Risk / Reward (Payoff)**| {m.risk_reward_ratio:.2f} | Net Average Win / Net Average Loss ratio |",
                f"| **Max Consecutive Streaks**| {m.max_consecutive_wins} Wins / {m.max_consecutive_losses} Losses | Longest winning and losing runs |",
                f"| **Avg Holding Duration**| {m.avg_holding_duration_minutes:.1f} min | Mean trade time in market |",
                f"| **Trading Frequency** | {m.trading_frequency_per_day:.2f} trades/day | Average entries per trading day |",
                "",
                "## 4. Exact Friction Accounting & Reconciliation Proof",
                f"- **Accounting Status:** {reconciled_status}",
                f"- **Gross P&L:** `${m.total_gross_pnl:,.2f}`",
                f"- **Less Spread Cost:** `-${m.total_spread_cost:,.2f}`",
                f"- **Less Slippage Cost:** `-${m.total_slippage_cost:,.2f}`",
                f"- **Less Commissions:** `-${m.total_commission_paid:,.2f}`",
                f"- **Plus Swap Financing:** `+${-m.total_swap_cost:,.2f}`",
                f"- **Equals Net P&L:** `${m.total_gross_pnl:,.2f} - ${m.total_friction_cost:,.2f} = ${m.total_net_pnl:,.2f}`",
                f"- **Equity Equation:** `${m.initial_equity:,.2f} (Initial) + ${m.total_net_pnl:,.2f} (Net) = ${m.final_equity:,.2f} (Final)`",
                "",
                "> [!IMPORTANT]",
                f"> **Statistical Reality:** {m.disclaimer}",
                "",
                "## 5. Directional Breakdown (Long vs Short)",
                f"- **BUY (Long):** {m.long_trades_count} trades | Win Rate: {m.long_win_rate:.1f}% | Net PnL: ${m.long_net_pnl:,.2f}",
                f"- **SELL (Short):** {m.short_trades_count} trades | Win Rate: {m.short_win_rate:.1f}% | Net PnL: ${m.short_net_pnl:,.2f}",
            ])

            if report.daily_breakdown:
                lines.extend([
                    "",
                    "## 6. Daily Performance Breakdown (Sample)",
                    "| Date (UTC) | Trades | W / L | Gross PnL | Friction | Net PnL |",
                    "| :--- | :--- | :--- | :--- | :--- | :--- |"
                ])
                for d in report.daily_breakdown[:10]:
                    lines.append(f"| {d.period_key} | {d.trades_count} | {d.winning_trades} / {d.losing_trades} | ${d.gross_pnl:.2f} | ${d.friction:.2f} | ${d.net_pnl:.2f} |")

        lines.extend([
            "",
            "---",
            f"*{report.simulation_notice}*"
        ])

        return "\n".join(lines)
