# SUB-PHASE 7.4 — STEP 4B FORMAL CLOSURE
**Project:** XAUUSD AI TRADER v2.1  
**Execution Environment:** Windows | Google Antigravity | Python 3.13.7  
**Date:** 2026-11-27  
**Status:** FORMALLY CLOSED & ARCHIVED  
**Verdict:** **VERIFIED WITH CORRECTIONS**

---

## 1. PURPOSE & MANDATE

This document establishes the formal, binding archival record closing Sub-Phase 7.4 Step 4B. It reconciles all historical execution models, corrects previous reporting inaccuracies, and establishes baseline ground truth prior to commencing Sub-Phase 7.5 Strategic Architecture Migration.

---

## 2. SUMMARY OF VERIFIED STEP 4B RECONCILIATIONS

### 2.1 November–December 2025 Equity Continuity ($10.55 Explanation)
- **Observed Values:** November 30, 2025 (23:59:00 UTC) Ending Equity = **$8,429.04**; December 1, 2025 (00:00:00 UTC) Starting Equity = **$8,439.59**.
- **Forensic Verification:** 
  - Trade `sim-8f46dbba` (0.05 lots BUY) was actively open across the midnight UTC boundary (entered 2025-11-30 23:40:00 UTC, exited 2025-12-01 01:28:00 UTC at Take Profit).
  - Realized cash balance at both 23:59:00 and 00:00:00 UTC was strictly identical at **$8,435.66** ($\Delta = \$0.00$).
  - Between 23:59:00 and 00:00:00 UTC, the market quote rose by $2.11 ($4221.706 $\rightarrow$ $4223.816$), moving open mark-to-market unrealized P&L from **-$6.62** to **+$3.93** ($\Delta = +\$10.55$).
  - The $10.55 shift is **100% verified as an open-position mark-to-market valuation change**, not a reporting error, aggregation glitch, or calculation bug.

### 2.2 Taxonomy of Multi-Year Compounding Models
To eliminate ambiguity, three multi-year evaluation models are formally documented:
1. **Model A (Independent Annual Runs - Ground Truth):**
   - 2024 Full Year: Initial $10,000.00 $\rightarrow$ Final $7,050.92$ (Net P&L: **-$2,949.08**, Return: **-29.4908%**, Max DD: **30.09%**).
   - 2025 Full Year: Initial $10,000.00 $\rightarrow$ Final $8,450.29$ (Net P&L: **-$1,549.71**, Return: **-15.4971%**, Max DD: **22.01%**).
   - Sum of Dollar Losses: $-\$2,949.08 + (-\$1,549.71) = \mathbf{-\$4,498.79}$.
   - *Correction:* Step 4's "$5,501.21 (Compound Est.)" was simple additive subtraction of Model A dollar losses.
2. **Model B (Mathematical Geometric Compounding):**
   - Pure mathematical compounding of independent percentage returns:
     $$R_{\text{geom}} = (1 - 0.294908) \times (1 - 0.154971) - 1 = -40.4177\% \implies \text{Final Equity} = \mathbf{\$5,958.23} \quad (\text{Net Loss: } -\$4,041.77)$$
   - *Correction:* Step 4's report overstated the cumulative loss by **$457.02**.
3. **Model C (Sequential Dynamic Sizing Simulation):**
   - Year 2 trades sized dynamically on Year 1 ending capital ($7,050.92) under Stage 1/Stage 2 risk sizing.
   - Sizing is subject to **0.01 lot quantization distortions**, **0.01 lot minimum floor rules**, **daily loss breaker scaling** ($105.76 vs $150.00 daily loss cap), and **path-dependent trade sequence mutations**.
   - **Crucial Clarification:** Model C was **NOT executed** in Step 4B per safety restrictions. The $5,958.23 figure is strictly the **Model B mathematical geometric benchmark**, NOT an executed sequential simulation.

### 2.3 Direct Fill vs. Decomposed Ledger Net P&L ($28.37 Aggregate Discrepancy)
- **Aggregate Variance:** +$15.83 in 2024, +$12.54 in 2025, total **+$28.37** across 855 trades (mean: **+$0.0332 per trade**, max: **$0.37**).
- **Forensic Cause:** Dukascopy canonical quotes contain 3 decimals (e.g. `2021.415`). Applying Python IEEE 754 round-half-to-even to sub-cent quotes with 5.0 points ($0.05) slippage produces an effective fill slippage of $0.04 (9 trades) or $0.06 (266 trades).
- **Simulator Policy:** In `BidAskIntrabarSimulator._finalize_trade`, when fill discrepancy exceeds $0.02 (274 trades, 32.0%), the engine strictly charges the **contractual modeled friction** (5.0 points slippage = $0.05/lot and exact spread cost) via decomposed `reconciled_net`, protecting the ledger from sub-cent quote quantization noise. Total variance represents only **0.44% of total friction** and **0.63% of net loss**.

### 2.4 Three-Method Trade Accounting Reconciliation
- **Method 1:** Direct fill prices ($(\text{Exit} - \text{Entry}) \times \text{Lots} \times 100 \times \text{Dir} - \text{Comm} + \text{Swap}$).
- **Method 2:** Friction decomposition ($\text{Gross P\&L} - \text{Total Friction}$).
- **Method 3:** Ledger recorded Net P&L.
- **Finding:** Method 2 and Method 3 are **identically equal to 0.000000 on every single trade** across all 855 trades. Method 1 differs only by the sub-cent rounding quantization described above.

---

## 3. CORRECTION OF TERMINOLOGY & STRATEGY SPECIFICATION

The following corrections are formally adopted across all project documentation:
1. **Execution Resolution vs. Signal Resolution:**
   - The existing Phase 3 deterministic strategy evaluates primary signals on the **5-minute (M5) timeframe**, confirmed against **M15 and H1 higher timeframes**.
   - The **1-minute (M1) resolution is the historical execution-data feed**, used strictly for intrabar Bid/Ask order execution, slippage simulation, stop-loss trigger detection, and mark-to-market equity curve generation.
2. **Gross P&L Interpretation:**
   - A positive Gross P&L (+$1,903.34 over 2 years, Gross PF: 1.10) is **NOT proof of a statistically reliable trading edge**. In financial econometrics, gross alpha that cannot absorb standard transaction costs is economically non-viable.
3. **Higher-Timeframe Profit Target Distances:**
   - The assertion that M15/H1 target distances of $10.00–$25.00/oz will reduce friction to <3% must be treated strictly as an **untested research hypothesis** until verified in Sub-Phase 7.5.

---

## 4. FORMAL ARCHIVAL STATUS

Sub-Phase 7.4 is formally complete and archived. The repository now transitions to **Sub-Phase 7.5: Strategic Architecture Migration**.
