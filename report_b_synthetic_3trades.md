# SYNTHETIC ACCOUNTING TEST — NOT STRATEGY BACKTEST

> [!NOTE]
> **TEST TYPE:** SYNTHETIC ACCOUNTING TEST — NOT STRATEGY BACKTEST
> **Purpose:** Validates execution friction (spread, adverse slippage, commissions, swap) and mathematical reconciliation on synthetic test trade fixtures.
> **Executed At (UTC):** 2026-11-23 13:19:21 UTC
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
- **Total Gross P&L (Synthetic):** `$200.00`
- **Less Spread Incurred:** `-$9.00`
- **Less Adverse Slippage:** `-$3.00`
- **Less Broker Commissions:** `-$2.10`
- **Plus Swap Financing:** `+$-0.00`
- **Equals Net P&L:** `$200.00 - $14.10 = $185.90`
- **Final Equity Equation:** `$10,000.00 + $185.90 = $10,185.90`
- **Reconciliation Error:** `$0.0000` (Exact to the cent)

## 3. Synthetic Fixture Summary
- **Total Test Trades:** 3
- **Test Wins / Losses:** 2W / 1L (Win Rate: 66.7%)
- **Test Profit Factor (Net):** 2.78
- **Test Profit Factor (Gross):** 3.00
- **Total Trading Friction:** `$14.10`

---
*SIMULATION ONLY: Results are derived from historical backtesting using unverified simulation assumptions (spread, slippage, commission, swap). Past simulated performance does not guarantee future live execution.*