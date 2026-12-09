# SYNTHETIC ACCOUNTING TEST — NOT STRATEGY BACKTEST

> [!NOTE]
> **TEST TYPE:** SYNTHETIC ACCOUNTING TEST — NOT STRATEGY BACKTEST
> **Purpose:** Validates execution friction (spread, adverse slippage, commissions, swap) and mathematical reconciliation on synthetic test trade fixtures.
> **Executed At (UTC):** 2026-11-23 13:15:03 UTC
> **Canonical Dataset SHA-256:** `48a6561e6313d7af81f6111547def4abb7197980364d5ef3234ca1539473abec`
> **Statistical Notice:** These results DO NOT represent historical strategy performance. No strategy rules or signals were evaluated.

## 1. Simulated Friction Parameters [UNVERIFIED]
- **Spread:** 30.0 points ($0.30)
- **Slippage:** 10.0 points ($0.10)
- **Commission:** $7.00 per round lot
- **Swap (Long/Short):** $-5.00 / $1.00 per lot-day
- **Intrabar Resolution:** `PESSIMISTIC` (Stop Loss prioritized on collision)

## 2. Synthetic Test Fixture P&L Accounting & Reconciliation Proof
- **Accounting Status:** ✅ VERIFIED RECONCILED (Error: $0.00)
- **Initial Equity:** `$10,000.00`
- **Total Gross P&L (Synthetic):** `$0.00`
- **Less Spread Incurred:** `-$0.00`
- **Less Adverse Slippage:** `-$0.00`
- **Less Broker Commissions:** `-$0.00`
- **Plus Swap Financing:** `+$-0.00`
- **Equals Net P&L:** `$0.00 - $0.00 = $0.00`
- **Final Equity Equation:** `$10,000.00 + $0.00 = $10,000.00`
- **Reconciliation Error:** `$0.0000` (Exact to the cent)

## 3. Synthetic Fixture Summary
- **Total Test Trades:** 0
- **Test Wins / Losses:** 0W / 0L (Win Rate: 0.0%)
- **Test Profit Factor (Net):** 0.00
- **Test Profit Factor (Gross):** 0.00
- **Total Trading Friction:** `$0.00`

---
*SIMULATION ONLY: Results are derived from historical backtesting using unverified simulation assumptions (spread, slippage, commission, swap). Past simulated performance does not guarantee future live execution.*