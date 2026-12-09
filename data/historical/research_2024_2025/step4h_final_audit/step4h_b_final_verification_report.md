# Sub-Phase 7.4 Step 4H-B Final Verification Report
## Final Stop-Distance, Data-Boundary, and Signal Count Forensic Verification

**Project:** XAUUSD AI TRADER v2.1  
**Sub-Phase:** 7.4 Walk-Forward Validation & Strategy Improvement (Step 4H-B)  
**Execution Date:** 2026-11-26  
**Auditor / Engine Lead:** Antigravity AI Forensic Research  
**Mode:** AUDIT AND VERIFICATION ONLY — ZERO BACKTEST  
**Output Deliverables Directory:** `data/historical/research_2024_2025/step4h_final_audit/`  

---

## Executive Summary

This narrowly scoped forensic audit resolves the remaining three technical questions identified in Sub-Phase 7.4 Step 4H-A:
1. **Stop-Loss Distance Convention:** The exact price reference used for stop distance has been identified in source code. We show the exact numerical divergence between **Signal-Time BID Close** reference measurement and **Executable Side** measurement across BUY and SELL orders, establishing precise cash loss formulas and confirming capital feasibility thresholds.
2. **London Open Breakout Signal Reconciliation:** The discrepancy between Step 4G (115 samples) and Step 4H-A (168 samples) has been resolved. The actual number of raw M15 breakout bars in 2025 is **exactly 115** across **59 unique trading days**. The number 168 was a clerical transcription error in Step 4H-A. Furthermore, under the **One-Open-Position Invariant** (4-hour holding horizon), exactly **59 trades** are executed in 2025 (48.7% of raw signals are blocked as intra-session duplicate exposures).
3. **Dynamic Spread Gate Initial History:** The initialization of the first 30 M1 bars has been verified. In standalone mode, bars 0 to 14 strictly lack the required 15 historical observations and trigger **`FAIL_CLOSED_INSUFFICIENT_HISTORY`**. The apparent reporting of zero insufficient history in Step 4H-A was isolated to a pandas `min_periods` default on `.rolling().sum()`, which returned `NaN` and evaluated to `False` in boolean indexing. When pre-buffered with 2024 prehistory, 2025 starts with a full 30-bar history from minute 0. Zero future data leaks exist.

---

## 1. Source Files & Exact Functions Inspected

The following source files and functions were inspected line-by-line:

| Source File | Lines Inspected | Function / Component | Core Architectural Logic |
| :--- | :--- | :--- | :--- |
| `backend/strategy/deterministic.py` | 209–220, 289–301 | `evaluate_m5()` | Defines suggested entry price as `snap_m5.close` (BID). Sets `sl = round(entry - mult*atr, 2)` for BUY and `sl = round(entry + mult*atr, 2)` for SELL. |
| `backend/backtesting/engine.py` | 381–416, 475–510, 678–713 | `_evaluate_and_queue()`, `_run_bid_ask()` | Queues `PendingOrderIntent` at signal candle close $T$. Executes on the first eligible subsequent quote at candle open $T+1$ (`at_open=True`). |
| `backend/backtesting/bid_ask_model.py` | 287–320, 360–426, 514–585 | `open_trade()`, `process_quote()`, `_finalize_trade()` | BUY enters at Ask open + entry slip; SELL enters at Bid open - entry slip. BUY stop evaluates against Bid low; SELL stop evaluates against Ask high. Exit fills at `sl_price +/- exit_slip`. |
| `backend/backtesting/experiment_framework.py`| 540–575 | `_execute_bar_level_evaluation()` | Scales `sl_dist = target_atr * atr_sl_mult` from `pair.bid.close`. |
| `scratch/audit_execution_and_risk.py` | 20–45, 55–140 | `ChronologicalTrade` | Implements symmetric executable-side measurement: BUY stop on Bid, SELL stop on Ask (`(entry_bid + spread) + stop_dist`). |
| `scratch/audit_chronological_attainment.py` | 58–62, 70–75 | Setup 4 definition | Defines London Open Breakout: `((hours == 7) | ((hours == 8) & (mins <= 30))) & (close > prior_6h_high)`. |

---

## 2. Stop-Loss Distance Convention & Numerical Reconciliations

### 2.1 The Reference Price Formulation
Inspection of `backend/strategy/deterministic.py` and `backend/backtesting/engine.py` confirms:
- **Reference Price:** Stop distance is measured from **Signal-Time BID Close** (`snap_m5.close`).
- **Timing:** Evaluated at signal candle close (timestamp $T$). Order intent is queued for execution at next candle open (timestamp $T+1$).
- **Executable Side Fill at $T+1$:**
  - BUY fills at: $\text{Next Ask Open} + \text{Entry Slippage}$
  - SELL fills at: $\text{Next Bid Open} - \text{Entry Slippage}$

### 2.2 Execution Asymmetry vs Symmetric Modeling
1. **Raw Implementation Asymmetry (Convention B):**
   - For BUY: Stop is set at $\text{Signal Bid} - D$. It evaluates against Bid low. When triggered, it exits at $(\text{Signal Bid} - D) - \text{Exit Slip}$.  
     Actual cash loss distance $= D + \text{Spread} + \text{Entry Slip} + \text{Exit Slip}$.
   - For SELL: If stop is set at $\text{Signal Bid} + D$, but evaluated against Ask high (`ask_bar.high >= sl_price`), Ask is already higher by the spread!  
     Therefore, Ask triggers the stop when Bid has moved against the trade by only $D - \text{Spread}$.  
     Actual cash loss distance $= D + \text{Entry Slip} + \text{Exit Slip}$.
2. **Symmetric Executable-Side Measurement (Convention A, as in `audit_execution_and_risk.py`):**
   - To make BUY and SELL risk symmetric in market tolerance, `audit_execution_and_risk.py` set the SELL stop from Ask: $\text{Signal Ask} + D = \text{Signal Bid} + \text{Spread} + D$.  
     Both BUY and SELL then share identical market tolerance ($D$) and identical cash loss ($D + \text{Spread} + \text{Dual Slippage} + \text{Commission}$).

### 2.3 Exact Numerical Reconciliations (Market: Bid 2,500.00, Ask 2,500.40, Spread $0.40, Slip $0.05, Comm $0.05)

| Scenario & Direction | Stop Convention | Signal Bid / Ask | Entry Fill | Stop Trigger | Exit Fill | Dist Entry to Trigger | Dist Entry to Exit | Gross Loss | Comm | Net Cash Loss | Overhead Above Nominal |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **100 pt Scalp — BUY** | Symmetric Side (Bid) | 2500.00 / 2500.40 | 2500.45 | 2499.00 | 2498.95 | $1.45 (145 pts) | $1.50 (150 pts) | -$1.50 | $0.05 | **-$1.55** | +$0.55 (Spread+Slip+Comm) |
| **100 pt Scalp — SELL (A)**| Symmetric Side (Ask) | 2500.00 / 2500.40 | 2499.95 | 2501.40 | 2501.45 | $1.45 (145 pts) | $1.50 (150 pts) | -$1.50 | $0.05 | **-$1.55** | +$0.55 (Spread+Slip+Comm) |
| **100 pt Scalp — SELL (B)**| Raw Bid Reference | 2500.00 / 2500.40 | 2499.95 | 2501.00 | 2501.05 | $1.05 (105 pts) | $1.10 (110 pts) | -$1.10 | $0.05 | **-$1.15** | +$0.15 (Slip+Comm) |
| **150 pt Scalp — BUY** | Symmetric Side (Bid) | 2500.00 / 2500.40 | 2500.45 | 2498.50 | 2498.45 | $1.95 (195 pts) | $2.00 (200 pts) | -$2.00 | $0.05 | **-$2.05** | +$0.55 |
| **150 pt Scalp — SELL (A)**| Symmetric Side (Ask) | 2500.00 / 2500.40 | 2499.95 | 2501.90 | 2501.95 | $1.95 (195 pts) | $2.00 (200 pts) | -$2.00 | $0.05 | **-$2.05** | +$0.55 |
| **150 pt Scalp — SELL (B)**| Raw Bid Reference | 2500.00 / 2500.40 | 2499.95 | 2501.50 | 2501.55 | $1.55 (155 pts) | $1.60 (160 pts) | -$1.60 | $0.05 | **-$1.65** | +$0.15 |
| **428 pt Intraday — BUY** | Symmetric Side (Bid) | 2500.00 / 2500.40 | 2500.45 | 2495.72 | 2495.67 | $4.73 (473 pts) | $4.78 (478 pts) | -$4.78 | $0.05 | **-$4.83** | +$0.55 |
| **428 pt Intraday — SELL (A)**| Symmetric Side (Ask) | 2500.00 / 2500.40 | 2499.95 | 2504.68 | 2504.73 | $4.73 (473 pts) | $4.78 (478 pts) | -$4.78 | $0.05 | **-$4.83** | +$0.55 |
| **428 pt Intraday — SELL (B)**| Raw Bid Reference | 2500.00 / 2500.40 | 2499.95 | 2504.28 | 2504.33 | $4.33 (433 pts) | $4.38 (438 pts) | -$4.38 | $0.05 | **-$4.43** | +$0.15 |
| **763 pt Intraday — BUY** | Symmetric Side (Bid) | 2500.00 / 2500.40 | 2500.45 | 2492.37 | 2492.32 | $8.08 (808 pts) | $8.13 (813 pts) | -$8.13 | $0.05 | **-$8.18** | +$0.55 |
| **763 pt Intraday — SELL (A)**| Symmetric Side (Ask) | 2500.00 / 2500.40 | 2499.95 | 2508.03 | 2508.08 | $8.08 (808 pts) | $8.13 (813 pts) | -$8.13 | $0.05 | **-$8.18** | +$0.55 |
| **763 pt Intraday — SELL (B)**| Raw Bid Reference | 2500.00 / 2500.40 | 2499.95 | 2507.63 | 2507.68 | $7.68 (768 pts) | $7.73 (773 pts) | -$7.73 | $0.05 | **-$7.78** | +$0.15 |

Deliverable: [stop_distance_convention_reconciliation.csv](file:///D:/Ibrahim/XAUUSD_Algo_Trading/data/historical/research_2024_2025/step4h_final_audit/stop_distance_convention_reconciliation.csv)

### 2.4 Capital Feasibility Impact
Under the conservative Symmetric Model (Convention A), true cash risk on 0.01 lot is:
- **2024 (Mean Spread $0.3844):** Cash Risk $= D + \$0.5344$. Minimum capital $= (D + \$0.5344) / 0.005$.
- **2025 (Mean Spread $0.6158):** Cash Risk $= D + \$0.7658$. Minimum capital $= (D + \$0.7658) / 0.005$.

Even under Raw Bid Reference (Convention B), where SELL cash risk is $D + \$0.15$, the **BUY order risk remains governing** because risk limits must protect against the worst-case direction.  
Therefore, the minimum required capital reported in Step 4H-A is **100% mathematically correct and binding**:
- **100 pt scalp:** Minimum capital $= \mathbf{\$306.88}$ (2024) / $\mathbf{\$353.16}$ (2025).
- **$50, $75, and $100 accounts remain mathematically disqualified from trading 0.01 lot.**

---

## 3. London Open Breakout Signal Count Reconciliation

### 3.1 The 115 vs 168 Discrepancy Resolved
The user noted:
- Step 4G reported 2025 sample count: **115**
- Step 4H-A reported 2025 raw signals: **168**
- Step 4H-A reported 2025 accepted signals: **168**

A forensic rerun on the canonical 2025 dataset confirmed:
1. **Actual Raw M15 Signals in 2025:** Exactly **115 bars**!
   - Script `research_intraday.py` and `audit_chronological_attainment.py` correctly identified **115 M15 breakout bars**.
2. **Origin of "168":**
   - The number 168 was a **clerical / typographical error** introduced in `scratch/run_signal_cluster_and_test_evidence.py`.
   - The author manually hardcoded a dictionary containing 168, likely confusing it with the 168 hours in a calendar week or an extended morning session query.
3. **Cluster & One-Open-Position Reality:**
   - In Step 4H-A, the author mistakenly assumed that London Breakouts occur once per day, reporting a redundancy ratio of 1.00x (Raw = 168, Accepted = 168).
   - In reality, the London Breakout window spans **07:00 to 08:30 UTC** (six M15 bars: 07:00, 07:15, 07:30, 07:45, 08:00, 08:15).
   - During strong morning trend expansions, **multiple consecutive 15-minute bars break above the 6-hour high**!
   - In 2025: The 115 raw breakout bars occurred across **59 unique trading days**!
   - Under the **One-Open-Position Invariant** (4-hour holding horizon), after the first breakout of the morning is entered, all subsequent breakout bars on that morning are blocked.
   - Therefore, the true number of **accepted trades in 2025 is exactly 59** (not 168, and not 115)!
   - **48.70% of raw signals are blocked** as intra-session multi-fill duplicates.

### 3.2 Full Two-Year Comparison Table

| Metric | 2024 Canonical Dataset | 2025 Canonical Dataset | Forensic Reconciliation Finding |
| :--- | :--- | :--- | :--- |
| **Exact Raw M15 Signals** | **146 bars** (143 valid 24h horizon) | **115 bars** | 2024 had 3 signals on Dec 31 dropped for 24h horizon |
| **Independent Consecutive Clusters** | **102 clusters** | **76 clusters** | Average cluster spans 1.43 to 1.51 bars (22 min) |
| **Unique Breakout Trading Days** | **81 days** | **59 days** | Maximum 1 trade per day under 4h holding |
| **One-Open-Position Accepted Trades** | **81 trades** | **59 trades** | **True effective sample size** |
| **Intra-Session Duplicates Blocked** | **44.52% (65 bars)** | **48.70% (56 bars)** | Overlapping duplicate fills prevented |
| **Redundancy Ratio (Raw / Accepted)** | **1.80x** | **1.95x** | Step 4H-A claim of 1.00x was erroneous |

Deliverable: [signal_cluster_reconciliation.csv](file:///D:/Ibrahim/XAUUSD_Algo_Trading/data/historical/research_2024_2025/step4h_final_audit/signal_cluster_reconciliation.csv) (Reconciled)

---

## 4. Dynamic Spread Gate Initial History & First 40 Timestamps

### 4.1 Root Cause of "0 Insufficient History" in Step 4H-A
In Step 4H-A, `full_history_spread_gate_audit.csv` reported `Insufficient_History_Fail_Closed: 0`.
Forensic code audit revealed the exact bug:
```python
# Step 4H-A code:
rolling_valid_count = spread_pts.notna().rolling(window=30).sum().shift(1)
is_insufficient = rolling_valid_count < 15
```
In pandas, `.rolling(window=30).sum()` defaults to `min_periods=30`! Therefore:
1. For bars 0 to 29, `rolling_valid_count` was `NaN`.
2. In pandas boolean arithmetic, `NaN < 15` evaluates to **`False`**!
3. Because `is_insufficient` evaluated to `False` for the first 14 bars, `is_insufficient.sum()` returned **`0`**!
4. However, because `rolling_med` was also `NaN`, `spread_pts <= dynamic_cap` evaluated to `False`, so these bars were rejected by the gate, but **miscategorized as `Rejected by Dynamic Cap` rather than `Insufficient History`**!

When corrected with `min_periods=1` and `.fillna(0)`:
```python
rolling_valid_count = spread_pts.notna().rolling(window=30, min_periods=1).sum().shift(1).fillna(0)
is_insufficient = rolling_valid_count < 15
```
Bars 0 to 14 are properly classified as **`FAIL_CLOSED_INSUFFICIENT_HISTORY`**.

### 4.2 First 40 Timestamps Audit (2024 Standalone vs 2025 Pre-Buffered)

#### 2024 Standalone Dataset (Starts 2024-01-01 23:00 UTC):
- **Bars 0 to 14 (23:00 to 23:14 UTC):** Available historical observations scale from 0 to 14 ($N < 15$). Rolling median and cap are `NaN`. All 15 bars strictly trigger **`FAIL_CLOSED_INSUFFICIENT_HISTORY`**.
- **Bar 15 (23:15 UTC):** Available history reaches exactly 15 bars! Rolling median $= 47.20$ pts. Dynamic cap $= \min(80.0, 1.25 \times 47.20) = \mathbf{59.00\text{ pts}}$. Current spread $= 44.00$ pts $\le 59.00$ pts $\rightarrow$ **`ACCEPTED`**.
- **Bars 16 to 39 (23:16 to 23:39 UTC):** Fully operational, evaluating against rolling 16–30 bars. Zero future data leaks.

#### 2025 Dataset with 2024 Prehistory (Starts 2025-01-01 23:00 UTC):
- **Bar 0 (2025-01-01 23:00 UTC):** Pre-buffered with 30 bars from 2024-12-31! Rolling median $= 47.00$ pts. Dynamic cap $= 58.75$ pts. Current spread $= 74.70$ pts $> 58.75$ pts $\rightarrow$ **`REJECTED_EXCEEDS_CAP`**.
- **Bars 1 to 5:** Rollover/reopening spread exceeds cap (62.7 to 75.4 pts) $\rightarrow$ **`REJECTED_EXCEEDS_CAP`**.
- **Bar 6 (23:06 UTC):** Spread narrows to 54.70 pts $\le 60.00$ pts $\rightarrow$ **`ACCEPTED`**.
- **Bars 8 to 17:** Orderly liquid trading accepted (spreads 40.4 to 62.0 pts).

Deliverables:
- [spread_gate_initial_40_bars_audit.csv](file:///D:/Ibrahim/XAUUSD_Algo_Trading/data/historical/research_2024_2025/step4h_final_audit/spread_gate_initial_40_bars_audit.csv) (First 40 bars standalone for 2024 & 2025)
- [spread_gate_2025_with_prehistory_initial_40_bars.csv](file:///D:/Ibrahim/XAUUSD_Algo_Trading/data/historical/research_2024_2025/step4h_final_audit/spread_gate_2025_with_prehistory_initial_40_bars.csv) (First 40 bars of 2025 pre-buffered with 2024 data)

---

## 5. Summary of Corrected Deliverables in `data/historical/research_2024_2025/step4h_final_audit/`

| File Name | Description | Status |
| :--- | :--- | :--- |
| [stop_distance_convention_reconciliation.csv](file:///D:/Ibrahim/XAUUSD_Algo_Trading/data/historical/research_2024_2025/step4h_final_audit/stop_distance_convention_reconciliation.csv) | Full tabular comparison of Convention A (Symmetric Side) vs Convention B (Raw Bid Reference) across 4 stop distances. | **COMPLETE** |
| [signal_cluster_reconciliation.csv](file:///D:/Ibrahim/XAUUSD_Algo_Trading/data/historical/research_2024_2025/step4h_final_audit/signal_cluster_reconciliation.csv) | Corrected with reconciled London Breakout numbers: 2025 raw signals $= 115$, accepted trades $= 59$ (48.7% blocked). | **RECONCILED** |
| [spread_gate_initial_40_bars_audit.csv](file:///D:/Ibrahim/XAUUSD_Algo_Trading/data/historical/research_2024_2025/step4h_final_audit/spread_gate_initial_40_bars_audit.csv) | First 40 bars of 2024 and 2025 showing explicit `FAIL_CLOSED_INSUFFICIENT_HISTORY` on bars 0–14. | **COMPLETE** |
| [spread_gate_2025_with_prehistory_initial_40_bars.csv](file:///D:/Ibrahim/XAUUSD_Algo_Trading/data/historical/research_2024_2025/step4h_final_audit/spread_gate_2025_with_prehistory_initial_40_bars.csv) | First 40 bars of 2025 with 2024 prehistory, proving continuous point-in-time evaluation. | **COMPLETE** |
| [step4h_b_final_verification_report.md](file:///D:/Ibrahim/XAUUSD_Algo_Trading/data/historical/research_2024_2025/step4h_final_audit/step4h_b_final_verification_report.md) | Master Step 4H-B verification report. | **COMPLETE** |

---

## 6. Final Mandatory Stop

In strict compliance with Sub-Phase 7.4 Step 4H-B guidelines:
- **Zero strategy backtests have been executed.**
- **Zero strategy optimization has been performed.**
- **Zero parameters have been modified.**
- **Frozen Phase 3 strategy rules and Phase 4 risk controls remain untouched.**
- **Canonical historical datasets remain immutable and hash-verified.**

All three forensic issues are resolved, proven with code-level evidence, and documented.

**Antigravity is now STOPPED and awaits your further instructions.**
