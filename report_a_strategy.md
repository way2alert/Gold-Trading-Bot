# Historical Strategy Backtest Report — XAUUSD (v2.1)

> [!NOTE]
> **Execution Mode:** Paper / Historical Strategy Backtest Only
> **Executed At (UTC):** 2026-11-23 13:15:03 UTC
> **Canonical Dataset SHA-256:** `48a6561e6313d7af81f6111547def4abb7197980364d5ef3234ca1539473abec`
> **Timestamp Convention:** `START_OF_BAR`
> **Indicator Warm-up Status:** ⚠️ INSUFFICIENT (5/200 H1 bars)

> [!WARNING]
> **EVALUATION VALIDITY:** NOT VALID FOR STRATEGY PERFORMANCE EVALUATION
> **Data Sufficiency Status:** NOT VALID FOR STRATEGY PERFORMANCE EVALUATION: Dataset has 5 completed H1 bars, but strategy requires minimum 200 completed H1 candles for H1 EMA 200 warm-up.
> **Strategy Trades:** Exactly 0 strategy trades were generated because H1 EMA 200 indicator warm-up (200 completed H1 bars) was not met. Strategy criteria were strictly preserved and not lowered.

## 1. Simulation Friction & Assumptions [UNVERIFIED]
- **Spread:** 30.0 points ($0.30)
- **Slippage:** 10.0 points ($0.10)
- **Commission:** $7.00 per round lot
- **Swap (Long/Short):** $-5.00 / $1.00 per lot-day
- **Intrabar Resolution:** `PESSIMISTIC` (Stop Loss prioritized on collision)

## 2. Market Data Quality & Data Sufficiency
- **Identifier:** `synthetic_test_set`
- **Total Raw Rows:** 300
- **Valid M1 Candles:** 300
- **Available H1 Candles:** 5 (Required for EMA 200: 200)
- **Invalid Rows Rejected:** 0
- **Deduplicated Rows:** 0
- **Gaps Detected:** 0 (0.0 mins total)
- **Coverage Ratio:** 100.00%
- **Data Range (UTC):** 2025-01-02 08:00:00+00:00 -> 2025-01-02 12:59:00+00:00
- **Evaluation Validity:** NOT VALID FOR STRATEGY PERFORMANCE EVALUATION

## 3. Executive Performance Analytics
| Metric | Value | Description |
| :--- | :--- | :--- |
| **Initial Equity** | $10,000.00 | Starting paper capital |
| **Final Equity** | $10,000.00 | Ending paper balance |
| **Total Net Profit / Loss**| **$0.00** | Cumulative net return after all friction |
| **Total Gross PnL** | $0.00 | Pure market P&L before all friction |
| **Total Trading Friction** | **$0.00** | Spread + Slippage + Commission - Swap |
| **Gross Profit / Loss** | $0.00 / $0.00 | Gains vs losses before friction |
| **Net Profit / Loss** | $0.00 / $0.00 | Gains vs losses after friction |
| **Total Closed Strategy Trades** | 0 | Completed round-turn strategy trades |
| **Win Rate** | **0.0%** (0W / 0L) | Percentage of winning net trades |
| **Profit Factor (Net)** | **0.00** | Net Profit / Net Loss |
| **Profit Factor (Gross)** | 0.00 | Gross Profit / Gross Loss |
| **Max Drawdown ($)** | $0.00 | Peak-to-trough drop in USD |
| **Max Drawdown (%)** | **0.00%** | Peak-to-trough percentage drop |
| **Expectancy per Trade**| **$0.00** | Expected value per trade based on net PnL |
| **Average Win / Loss** | $0.00 / $0.00 | Average dollar amount per net win/loss |
| **Risk / Reward (Payoff)**| 0.00 | Net Average Win / Net Average Loss ratio |
| **Max Consecutive Streaks**| 0 Wins / 0 Losses | Longest winning and losing runs |
| **Avg Holding Duration**| 0.0 min | Mean trade time in market |
| **Trading Frequency** | 0.00 trades/day | Average entries per trading day |

## 4. Exact Friction Accounting & Reconciliation Proof
- **Accounting Status:** ✅ VERIFIED RECONCILED (Error: $0.00)
- **Gross P&L:** `$0.00`
- **Less Spread Cost:** `-$0.00`
- **Less Slippage Cost:** `-$0.00`
- **Less Commissions:** `-$0.00`
- **Plus Swap Financing:** `+$-0.00`
- **Equals Net P&L:** `$0.00 - $0.00 = $0.00`
- **Equity Equation:** `$10,000.00 (Initial) + $0.00 (Net) = $10,000.00 (Final)`

> [!IMPORTANT]
> **Statistical Reality:** STATISTICAL DISCLAIMER: High win rate alone does NOT guarantee strategy profitability. Mathematical expectancy, risk/reward ratio, and drawdown control govern capital preservation.

## 5. Directional Breakdown (Long vs Short)
- **BUY (Long):** 0 trades | Win Rate: 0.0% | Net PnL: $0.00
- **SELL (Short):** 0 trades | Win Rate: 0.0% | Net PnL: $0.00

---
*SIMULATION ONLY: Results are derived from historical backtesting using unverified simulation assumptions (spread, slippage, commission, swap). Past simulated performance does not guarantee future live execution.*