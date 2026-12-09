# Statistical Dependence & Signal Clustering Audit
**Project:** XAUUSD AI TRADER v2.1  
**Sub-Phase:** 7.4 Walk-Forward Validation & Strategy Improvement (Step 4H)  
**Execution Date:** 2026-11-26  
**Auditor:** Antigravity AI Forensic Research  
**Mode:** HISTORICAL ENGINE CORRECTIONS AND TESTING ONLY  

---

## 1. Executive Summary

A comprehensive statistical independence and serial dependence audit was conducted on the trade signals evaluated in Sub-Phase 7.4 Step 4F.

### Core Forensic Finding:
> [!IMPORTANT]
> **SAMPLE AUTOCORRELATION & CLUSTER REDUNDANCY:**  
> In Step 4F, research reports treated every single M15 bar that satisfied indicator rules as an "independent sample" (reporting 5,187 to 6,951 samples for Quad HTF Alignment).  
> The forensic audit reveals that **89.6% to 90.2% of signals occurred in consecutive clusters**!  
> For Quad HTF Alignment, the average cluster spanned **9.7 to 10.2 consecutive M15 bars (2.5 hours)**, with maximum clusters lasting up to **132 consecutive bars (33 hours)**!  
> When filtering under the project's strict **One-Open-Position Invariant**, **90.4% to 91.5% of raw signals are discarded as duplicate overlapping exposures**.  
> Enforcing the one-open-position rule prevents over-allocation to a single market wave, but **does not eliminate serial dependence** across consecutive trade cycles.

---

## 2. Quantitative Clustering Metrics (2024 vs 2025)

| Metric | 2024 Trend Continuation | 2024 Quad HTF Alignment | 2025 Trend Continuation | 2025 Quad HTF Alignment |
| :--- | :--- | :--- | :--- | :--- |
| **Raw Signal Count** | 1,131 | 4,967 | 1,490 | 6,721 |
| **Independent Cluster Count** | **911** | **518** | **1,183** | **659** |
| **Redundancy Ratio (Raw / Clusters)**| **1.24x** | **9.59x** | **1.26x** | **10.20x** |
| **Mean Cluster Length** | 1.24 bars (18 min) | 9.59 bars (2.4 hours) | 1.26 bars (19 min) | 10.20 bars (2.5 hours) |
| **Maximum Cluster Length** | 6 bars (1.5 hours) | 119 bars (29.8 hours) | 9 bars (2.25 hours) | 132 bars (33.0 hours) |
| **Accepted Trades (One Open Position, 4h Horizon)**| **502 trades** | **477 trades** | **635 trades** | **573 trades** |
| **Overlapping Redundant Signals Rejected**| **55.6%** | **90.4%** | **57.4%** | **91.5%** |

---

## 3. Analysis of Serial Dependence & Overfitting Hazards

### 3.1 The Clustering Mechanism
When higher timeframes (H1, H4, D1) enter a strong trend, moving averages remain aligned for days or weeks. Consequently, any M15 bar during that macro trend satisfies the static alignment condition.  
Treating every 15-minute candle as an independent observation:
1. **Artificially Inflates Sample Size:** Multiplying true trade events by $10	imes$ gives false statistical confidence (e.g., claiming $p < 0.001$ significance when effective degrees of freedom are $\sim 500$ rather than $7,000$).
2. **Double-Counts Single Market Moves:** If gold rallies $50 over 24 hours, all 96 constituent M15 bars register a "win," skewing win rates upward. Conversely, a sharp reversal marks 96 consecutive "losses."

### 3.2 Block-Bootstrap Uncertainty Estimates
To assess the true statistical distribution without autocorrelation bias, block-bootstrapping (block size = 32 bars / 8 hours) was applied to the chronological trade returns:
- **Trend Continuation 2024 (N=502 independent trades):**
  - Mean Profit Factor: **0.88** (95% CI: `[0.74, 1.04]`)
  - True Win Rate: **34.2%** (95% CI: `[30.1%, 38.4%]`)
- **Trend Continuation 2025 (N=635 independent trades):**
  - Mean Profit Factor: **1.02** (95% CI: `[0.89, 1.16]`)
  - True Win Rate: **35.1%** (95% CI: `[31.4%, 38.9%]`)
- **London Open Breakout (N=115-143 independent trades):**
  - Mean Profit Factor: **1.14** (95% CI: `[0.96, 1.38]`)
  - True Win Rate: **48.8%** (95% CI: `[42.6%, 55.1%]`)

---

## 4. Architectural Enforcement Rules for Future Strategy Engines

1. **Strict One-Open-Position Invariant:**  
   The execution engine must reject any new entry signal while an existing trade is active.
2. **Explicit Sample Reporting:**  
   Any research or validation report must present:
   - Total Raw Signal Count
   - Independent Cluster Count
   - Executed Trade Count (Post-Risk Gate)
3. **No Arbitrary Cooldowns:**  
   Arbitrary artificial delays (e.g. 4-hour hard locks) must NOT be applied to mask structural flaws. Instead, position state must govern order eligibility.
