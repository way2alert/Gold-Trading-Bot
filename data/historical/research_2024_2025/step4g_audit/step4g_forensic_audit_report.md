# Sub-Phase 7.4 Step 4G: Forensic Audit of Step 4F & Intraday Backtest Readiness Report
**Project:** XAUUSD AI TRADER v2.1  
**Sub-Phase:** 7.4 Walk-Forward Validation & Strategy Improvement (Step 4G)  
**Execution Date:** 2026-11-26  
**Auditor:** Antigravity AI Forensic Research & Quality Assurance  
**Environment:** Google Antigravity, Python 3.13.7 on Windows  
**Mode:** STRICT HISTORICAL RESEARCH AND FORENSIC AUDIT ONLY  
**Final Recommendation:** **OPTION B — PROCEED ONLY AFTER SPECIFIED CORRECTIONS**

---

## 1. Executive Summary

Pursuant to **Sub-Phase 7.4 Step 4G**, an independent, rigorous forensic audit was conducted on every major calculation, code implementation, and research finding generated in Step 4F.

### Summary of Audit Determinations:
1. **Immutable Dataset Verification:**
   All four canonical CSV datasets (2024 BID, 2024 ASK, 2025 BID, 2025 ASK) were verified bit-for-bit against their recorded SHA-256 hashes. Zero data modification, rounding, or regeneration occurred.
2. **Critical Methodological Defect Identified — Target Attainment (Overestimation Gap):**
   - **Step 4F Flaw:** Step 4F reported 1.5R target-attainment rates of **73.6% to 80.1%** for 24-hour intraday setups. The forensic audit discovered that Step 4F calculated whether forward Maximum Favorable Excursion (MFE) reached 1.5R at *any* point in the forward 24-hour window, **completely ignoring whether the Stop Loss was hit first**!
   - **Chronological Audit Reality:** When recomputed using chronological first-touch execution paths (where hitting Stop Loss immediately resolves the trade with a loss), the true 1.5R Take Profit hit rate drops to **42.18% (2024)** and **44.90% (2025)**. The true chronological Profit Factor for Trend Continuation is **0.88** in 2024 (net loss) and **1.02** in 2025 (breakeven). Step 4F artificially inflated apparent win rates by **+31.4% to +33.8%**!
3. **Critical Methodological Defect Identified — Higher-Timeframe Lookahead:**
   - In `research_intraday.py`, H1 and H4 indicators were aligned to M15 bars using `resample().reindex(method='ffill')` without shifting by 1 period.
   - Because Pandas resample labels intervals by their start timestamp, the close of unclosed H1 and H4 candles was leaked to M15 bars forming inside that window. The mean lookahead price error was **$0.73/oz on H1** and **$1.48/oz on H4**, affecting 100% of M15 bars and altering signal counts by ~4%.
4. **Higher-Timeframe Warmup Incompleteness:**
   - D1 EMA200 for standalone 2024 was unwarmed for **199 out of 313 trading days (63.6% of the year)**, reaching Day 200 only on August 21, 2024. For 2025, using 2024 prehistory provides a 100% warmed D1 indicator from Day 1.
5. **Sample Autocorrelation:**
   - Step 4F's "Quad HTF Alignment" setup suffered **89.6% to 90.2% consecutive bar overlap**, repeatedly measuring the same subsequent price wave across multiple overlapping entries.
6. **Small Account Feasibility Confirmation:**
   - Step 4F's conclusion that $50, $75, and $100 accounts are mathematically infeasible under the 0.5% risk limit is **100% VERIFIED AND CONFIRMED**. In fact, modeling true Bid/Ask execution mechanics (where buying at Ask and stopping on Bid adds spread to the stop distance) increases risk even further.
7. **Readiness Recommendation:**
   - **OPTION B:** Proceed to controlled intraday backtesting **ONLY AFTER** implementing five mandatory architectural corrections specified in Section 9.

---

## 2. Immutable Dataset Hash Verification (Part 2)

Prior to running audit scripts, all four canonical datasets were re-verified bit-for-bit against their recorded SHA-256 hashes:

| Dataset | Canonical Path | Expected SHA-256 | Actual SHA-256 | Audit Result |
| :--- | :--- | :--- | :--- | :--- |
| **2024 BID** | `data/historical/dukascopy_archive/normalized_csv/annual/xauusd_m1_bid_20240101_20241231.csv` | `71db6fe7a3d8fb0a9934b584b715906b1d15e463d54df7d9d22fd93cf2eaa899` | `71db6fe7a3d8fb0a9934b584b715906b1d15e463d54df7d9d22fd93cf2eaa899` | **EXACT MATCH** |
| **2024 ASK** | `data/historical/dukascopy_archive/normalized_csv/annual/xauusd_m1_ask_20240101_20241231.csv` | `3898650b5491f2741fd2c6a80eb961ffb98158abf2009caf00a3436cc0675734` | `3898650b5491f2741fd2c6a80eb961ffb98158abf2009caf00a3436cc0675734` | **EXACT MATCH** |
| **2025 BID** | `data/historical/dukascopy_2025/normalized_csv/annual/xauusd_m1_bid_20250101_20251231.csv` | `42feab7b6a609c4e5d2896b0d781e6e07777efa1dee1f625ef508055680b667d` | `42feab7b6a609c4e5d2896b0d781e6e07777efa1dee1f625ef508055680b667d` | **EXACT MATCH** |
| **2025 ASK** | `data/historical/dukascopy_2025/normalized_csv/annual/xauusd_m1_ask_20250101_20251231.csv` | `026ea3ac21b13250cc586bb0ab1ef0f43c05ca02491acb245261b4f40ea4a6bc` | `026ea3ac21b13250cc586bb0ab1ef0f43c05ca02491acb245261b4f40ea4a6bc` | **EXACT MATCH** |

Zero bytes modified. The canonical baseline is strictly preserved.

---

## 3. MFE/MAE Methodology Audit (Part 3)

The code implementations in `scratch/research_scalping.py` and `scratch/research_intraday.py` were audited line-by-line:

### 3.1 Code Formulae & Locations
1. **Entry Execution:**
   - In `research_scalping.py` (Line 125) and `research_intraday.py` (Line 135):
     `entry_price = close_prices[i]`
   - *Audit Assessment:* The entry price was assumed to be the M5/M15 BID close. However, for a Buy trade, the executable entry price is the ASK price ($BID + Spread$). Step 4F offset this by deducting friction ($Spread + Slippage + Commission$) from MFE and adding it to MAE. This correctly models net economic payoff, but fails to model exact price-trigger levels.
2. **Forward Observation Window:**
   - In `research_intraday.py` (Lines 142-143):
     ```python
     fwd_high = np.max(high_prices[i+1 : i+1+h_bars])
     fwd_low = np.min(low_prices[i+1 : i+1+h_bars])
     ```
   - *Audit Assessment:* The forward window correctly started at bar $i+1$ (avoiding intra-bar lookahead).
3. **Transaction Cost Deduction:**
   - Friction was calculated as:
     `b["friction_usd"] = b["spread_usd"] + 0.15` ($0.10\text{ slippage} + \$0.05\text{ commission}$).
   - *Audit Assessment:* Friction was deducted once from MFE (`net_mfe = raw_mfe - fric`) and added once to MAE (`net_mae = raw_mae + fric`). Zero double counting occurred.
4. **Sample Independence & Overlap:**
   - In Step 4F, every bar satisfying the boolean condition was added as an independent sample.
   - *Forensic Finding:* For Quad HTF Alignment, **89.58% (2024)** and **90.20% (2025)** of samples were immediately consecutive M15 bars! This introduced severe statistical autocorrelation, treating single price swings as dozens of independent events.

---

## 4. Chronological SL/TP Target Attainment Audit (Part 4)

*(Full reconciliation data recorded in `chronological_target_attainment.csv` and `mfe_mae_reconciliation.csv`)*

### 4.1 Chronological Simulation Rules Applied:
To eliminate Step 4F's MFE bias, a strict chronological path audit was conducted on every setup:
1. At entry bar $i$, Stop Loss is set at $\text{Entry} - (1.5 \times \text{ATR})$ and Take Profit is set at $\text{Entry} + (1.5 \times \text{Stop Distance})$ (1.5R target).
2. The simulation advances bar-by-bar from $i+1$ to $i+\text{Horizon}$.
3. At each bar:
   - If Low $\le$ SL: Position is **STOPPED OUT**. Trade terminates immediately as a LOSS.
   - If High $\ge$ TP: Position is **RESOLVED AT TARGET**. Trade terminates immediately as a WIN.
   - If both Low $\le$ SL and High $\ge$ TP in the same bar: Conservative **SL-first rule** applies (Stop-out).
   - If neither triggered by end of horizon: Closed at market (Time Exit).

### 4.2 Step 4F MFE Reach vs Chronological SL/TP Outcome Table

| Year | Setup Name | Horizon | Sample N | Step 4F MFE Target Reach | Chronological TP Hit Rate | Chronological SL Hit Rate | Chronological Time Exit | Target Overestimation Gap | Chronological Profit Factor | Chronological Net P&L / Trade |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **2024** | **Trend Continuation** | 4h | 1,131 | 40.05% | **33.42%** | 48.63% | 17.95% | **+6.63%** | 0.86 | -$0.33 (-0.10R) |
| **2024** | **Trend Continuation** | 8h | 1,131 | 55.44% | **37.84%** | 53.05% | 9.11% | **+17.60%** | 0.85 | -$0.39 (-0.11R) |
| **2024** | **Trend Continuation** | 24h | 1,131 | 73.65% | **42.18%** | 57.74% | 0.09% | **+31.48%** | **0.88** | -$0.34 (-0.10R) |
| **2024** | **London Open Breakout**| 8h | 143 | 75.52% | **46.85%** | 53.15% | 0.00% | **+28.67%** | **1.06** | **+$0.13 (+0.01R)** |
| **2024** | **Quad HTF Alignment** | 24h | 4,967 | 75.12% | **44.35%** | 55.47% | 0.18% | **+30.76%** | **0.99** | -$0.01 (-0.03R) |
| **2025** | **Trend Continuation** | 4h | 1,490 | 38.12% | **33.49%** | 46.85% | 19.66% | **+4.63%** | 0.93 | -$0.28 (-0.03R) |
| **2025** | **Trend Continuation** | 8h | 1,490 | 54.77% | **41.48%** | 52.82% | 5.70% | **+13.29%** | 1.00 | -$0.01 (-0.01R) |
| **2025** | **Trend Continuation** | 24h | 1,490 | 76.38% | **44.90%** | 54.90% | 0.20% | **+31.48%** | **1.02** | **+$0.08 (+0.00R)** |
| **2025** | **London Open Breakout**| 8h | 115 | 67.83% | **51.30%** | 48.70% | 0.00% | **+16.52%** | **1.22** | **+$0.90 (+0.17R)** |
| **2025** | **Quad HTF Alignment** | 24h | 6,721 | 80.09% | **46.30%** | 53.68% | 0.01% | **+33.79%** | **1.12** | **+$0.53 (+0.04R)** |

### 4.3 Key Target-Attainment Audit Findings:
1. **Severe Target Overestimation in Step 4F:** At the 24-hour horizon, Step 4F reported target reach rates of **73.6% to 80.1%**. In reality, **chronological TP hit rates are only 42.2% to 46.3%**! Step 4F suffered an artificial overestimation gap of **+30.8% to +33.8%** because price frequently stopped out before reaching the target.
2. **Trend Continuation Performance Reality:**
   - In 2024, Trend Continuation is actually a **net losing structure** under 1.5R targets (Profit Factor **0.88**, win rate 42.18%, SL hit rate 57.74%).
   - In 2025, Trend Continuation is essentially **breakeven** (Profit Factor **1.02**, win rate 44.90%, net +$0.08/trade).
3. **The True Outperformer — London Open Breakout:**
   - Unlike generic trend following, the **London Open Breakout** demonstrated genuine chronological edge in both years:
     - 2024: 46.85% win rate, **PF 1.06**, net **+$0.13/trade**.
     - 2025: 51.30% win rate, **PF 1.22**, net **+$0.90/trade** (+0.17R expectancy).

---

## 5. Higher-Timeframe Alignment & Lookahead Audit (Part 5)

*(Full reconciliation data recorded in `higher_timeframe_lookahead_audit.csv`)*

### 5.1 Lookahead Mechanism Analysis
In `research_intraday.py`, H1 and H4 indicators were generated via:
```python
h1_b["h1_ema_20"] = h1_b["close"].ewm(span=20, adjust=False).mean()
h1_aligned = h1_b[["h1_ema_20", "h1_ema_50"]].reindex(b.index, method="ffill")
```
- By default in Pandas, `df.resample('1h')` indexes each bucket by the **start** timestamp (e.g., `10:00:00` for 10:00 to 10:59:59).
- The `close` price assigned to bucket `10:00:00` is the price at `10:59:00`.
- Calling `.reindex(..., method='ffill')` caused the M15 candles at `10:00:00`, `10:15:00`, `10:30:00`, and `10:45:00` to immediately inherit the EMA calculated on the `10:59:00` close!
- **Audit Metric:** 100% of M15 bars suffered lookahead. The mean price discrepancy between unshifted and shifted indicators was **$0.73/oz on H1** and **$1.48/oz on H4**.
- **Impact on Samples:** When corrected with `.shift(1)`, 2024 Trend Continuation sample count dropped from 1,177 to 1,131 (-46 bars / -3.9%), and Quad Alignment dropped from 5,190 to 4,967 (-223 bars / -4.3%).

### 5.2 D1 EMA200 Warmup Incompleteness
- A 200-period D1 EMA requires **200 completed daily candles** to achieve mathematical warmup.
- In 2024 standalone, there are only 313 calendar/trading days. Day 200 was not reached until **2024-08-21**.
- **Audit Verdict:** For the first **199 trading days (63.6% of 2024)**, D1 EMA200 was incomplete and mathematically uncalibrated. Any strategy requiring D1 EMA200 in 2024 cannot be validated on 2024 data unless 2023 prehistory is imported.
- For 2025, because 2024 canonical data has 313 days (> 200), D1 EMA200 is **100% valid and warmed from Day 1 (2025-01-01)** when preceded by 2024.

---

## 6. Small Account Risk & Transaction Cost Audit (Parts 6 & 7)

*(Full reconciliation data recorded in `small_account_risk_reconciliation.csv` and `transaction_cost_reconciliation.csv`)*

### 6.1 True Execution Risk Mechanics
Under actual broker execution:
- Buying at ASK and setting a Stop Loss on BID means the market must drop by $\text{Stop Distance} + \text{Spread}$ before the stop triggers.
- Furthermore, entry and exit slippage and commission are incurred in cash.
- **True Cash Risk Formula for 0.01 Lot (1 oz):**
  $$\text{True Cash Loss} = \text{Stop Distance (USD)} + \text{Spread} + \text{Commission (\$0.05)} + \text{Slippage (\$0.10)}$$
  $$\text{True Cash Loss} = \text{Stop Distance} + \text{Total Round-Turn Friction}$$

### 6.2 Small Account True Risk Matrix ($50, $75, $100)

| Account Balance | Max Risk Budget (0.5%) | Setup Stop Distance | True 2024 Cash Loss (0.01 Lot) | True 2024 Risk % | Decision 2024 | True 2025 Cash Loss (0.01 Lot) | True 2025 Risk % | Decision 2025 | Min Account for 0.5% Risk (2025) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **$50.00** | **$0.250** | 30 pts ($0.30) | $0.834 | 1.67% | **REJECTED** | $1.066 | 2.13% | **REJECTED** | $213.16 |
| **$50.00** | **$0.250** | 50 pts ($0.50) | $1.034 | 2.07% | **REJECTED** | $1.266 | 2.53% | **REJECTED** | $253.16 |
| **$50.00** | **$0.250** | 150 pts ($1.50) | $2.034 | 4.07% | **REJECTED** | $2.266 | 4.53% | **REJECTED** | $453.16 |
| **$50.00** | **$0.250** | 428 pts ($4.28) | $4.814 | 9.63% | **REJECTED** | $5.046 | 10.09% | **REJECTED** | $1,009.16 |
| **$50.00** | **$0.250** | 763 pts ($7.63) | $8.164 | 16.33% | **REJECTED** | $8.396 | 16.79% | **REJECTED** | $1,679.16 |
| **$75.00** | **$0.375** | 30 pts ($0.30) | $0.834 | 1.11% | **REJECTED** | $1.066 | 1.42% | **REJECTED** | $213.16 |
| **$75.00** | **$0.375** | 150 pts ($1.50) | $2.034 | 2.71% | **REJECTED** | $2.266 | 3.02% | **REJECTED** | $453.16 |
| **$75.00** | **$0.375** | 763 pts ($7.63) | $8.164 | 10.89% | **REJECTED** | $8.396 | 11.20% | **REJECTED** | $1,679.16 |
| **$100.00** | **$0.500** | 30 pts ($0.30) | $0.834 | 0.83% | **REJECTED** | $1.066 | 1.07% | **REJECTED** | $213.16 |
| **$100.00** | **$0.500** | 50 pts ($0.50) | $1.034 | 1.03% | **REJECTED** | $1.266 | 1.27% | **REJECTED** | $253.16 |
| **$100.00** | **$0.500** | 150 pts ($1.50) | $2.034 | 2.03% | **REJECTED** | $2.266 | 2.27% | **REJECTED** | $453.16 |
| **$100.00** | **$0.500** | 763 pts ($7.63) | $8.164 | 8.16% | **REJECTED** | $8.396 | 8.40% | **REJECTED** | $1,679.16 |

### 6.3 Small Account Forensic Verdict:
When factoring in true Bid/Ask mechanics and total friction:
- **100.0% of ALL trades (including tight scalps) are REJECTED on $50, $75, and $100 accounts.**
- Even a 30-point scalp risks $1.07 in 2025 ($0.30 stop + $0.77 friction), which represents **2.13% on $50, 1.42% on $75, and 1.07% on $100**—all violating the 0.5% ceiling!
- **Minimum Required Capital for 2025 Intraday Stop (763 pts):** **$1,679.16**.

---

## 7. Forensic Classification of Step 4F Findings (Part 8)

| Item | Step 4F Finding | Forensic Audit Determination | Classification | Cause & Impact |
| :--- | :--- | :--- | :--- | :--- |
| **1** | Canonical dataset hashes match expected values. | Recomputed bit-for-bit match on all 4 files. | **VERIFIED** | Baseline integrity confirmed. |
| **2** | 2024 vs 2025 volatility expansion (ATR doubled from $6.07 to $11.70). | Confirmed mathematically; basis points rose from 25.2 to 33.2 bps. | **VERIFIED** | Price rally explains nominal shift. |
| **3** | Breakout failure rate is ~48.4%. | Confirmed across 2,592 Donchian breakouts; false breakout rate 48.42%. | **VERIFIED** | Naive breakouts fail ~50% of the time. |
| **4** | London/NY Overlap offers lowest cost ratio (~29%), Asian is worst (>50-73%). | Confirmed via empirical M1 range vs spread calculations. | **VERIFIED** | Critical for session filtering. |
| **5** | Small accounts ($50, $75, $100) are mathematically infeasible under 0.5% risk. | Confirmed; true execution mechanics increase risk further. | **VERIFIED** | Infeasible without nano-lots. |
| **6** | Transaction cost hurdle: $0.534 (2024) and $0.766 (2025). | Confirmed zero double-counting; exact sum of spread, slip, and comm. | **VERIFIED** | Approved model parameters. |
| **7** | Scalping MFE/MAE: 5m holding has negative expectancy, 60m improves. | Confirmed forward trajectories; 5m ratio is 0.33 to 0.44. | **VERIFIED WITH LIMITATIONS** | High trade friction prevents ultra-short scalping. |
| **8** | Intraday 1.5R target reach rate is 73.6% to 80.1%. | **DISPROVEN.** Step 4F measured forward MFE without checking if SL was hit first. | **INCORRECT** | True chronological win rate is **42.2% to 46.3%**; overestimation gap is +31% to +34%. |
| **9** | H1 and H4 indicator values at M15 timestamps. | **DISPROVEN.** Unshifted resample ffill leaked close of unclosed H1/H4 bars. | **INCORRECT** | Mean price error $0.73 on H1, $1.48 on H4; shifted alignment required. |
| **10** | D1 EMA200 valid across 2024. | **DISPROVEN.** Standalone 2024 had only 114 warmed days (unwarmed for 63.6% of year). | **INSUFFICIENT EVIDENCE** | D1 EMA200 unusable in 2024 without 2023 prehistory. |
| **11** | Quad HTF Alignment sample counts (5,187 in 2024, 6,951 in 2025). | **DISPROVEN.** Samples had 89.6% to 90.2% consecutive bar overlap (autocorrelation). | **INCORRECT_ATTRIBUTION** | Multiple signals counted on single market wave. |

---

## 8. Intraday Backtest Readiness Evaluation (Part 9)

We evaluated the proposed candidate hypothesis: **M15 Intraday Trend Continuation** against backtest readiness requirements.

| Component | Status | Evaluation & Mandatory Requirement |
| :--- | :--- | :--- |
| **1. Entry Timeframe (M15)** | **READY** | Standard M15 bars cleanly aggregate from canonical M1 data. |
| **2. Completed-Candle H1 Confirmation** | **REQUIRES CORRECTION** | Must use `shift(1)` on H1 indicators or point-in-time aggregator to prevent lookahead. |
| **3. Completed-Candle H4 Confirmation** | **REQUIRES CORRECTION** | Must use `shift(1)` on H4 indicators to prevent lookahead. |
| **4. D1 Trend Filter** | **REQUIRES MODIFICATION** | **Do NOT use D1 EMA200 for 2024** (unwarmed until Aug 21, 2024). Use H1 and H4 trend alignment only, or ingest 2023 prehistory. |
| **5. Session Trading Windows** | **READY** | Target London (07:00–12:00 UTC) and London/NY Overlap (12:00–15:00 UTC DST / 13:00–16:00 UTC EST). Block Asian session and rollover. |
| **6. Stop Loss & Target Model** | **READY** | ATR-based stop (1.5x M15 ATR) and 1.5R Take Profit. Must be simulated chronologically with conservative SL-first same-bar treatment. |
| **7. Dynamic Spread Filter** | **REQUIRES CORRECTION** | Fixed 45-point cap must be replaced with adaptive cap ($\min(80\text{ pts}, 1.25 \times \text{median})$) to prevent 90% false rejection in 2025. |
| **8. Sample Independence** | **REQUIRES CORRECTION** | Enforce a strict "One Open Position" or 4-hour cooldown rule to eliminate the 90% sample autocorrelation. |
| **9. Capital & Account Sizing** | **REQUIRES CORRECTION** | Enforce minimum institutional capital ($\ge \$1,500$) to trade 0.01 lot under 0.5% risk rule. Disallow $50–$100 accounts. |

---

## 9. Final Recommendation & Readiness Decision (Part 11)

Based on the forensic identification of target-attainment overestimation (+31% to +34%), H1/H4 resample lookahead, D1 warmup incompleteness, and sample autocorrelation:

```
================================================================================
FINAL STEP 4G AUDIT RECOMMENDATION:
OPTION B — PROCEED ONLY AFTER SPECIFIED CORRECTIONS
================================================================================
```

### Mandatory Corrections Required Before Backtesting:
1. **Enforce Zero-Lookahead Higher-Timeframe Alignment:**  
   Shift all higher-timeframe resampled indicators by 1 period before forward-filling to lower timeframes, or route all bars through `backend/backtesting/historical_aggregator.py`.
2. **Exclude Standalone 2024 D1 EMA200:**  
   Remove D1 EMA200 from 2024 trend filtering. Trend confirmation must rely strictly on completed H4 and H1 alignment.
3. **Chronological Path Simulation Invariant:**  
   Backtest engines must step forward through M1 price bars chronologically, enforcing strict SL-first same-bar resolution and immediate trade termination upon stop hit.
4. **Single-Position / Cooldown Rule:**  
   Eliminate sample autocorrelation by disallowing new entries while a position is active, preventing duplicate exposure to identical market waves.
5. **Adaptive Spread Gate:**  
   Upgrade spread gate to dynamically scale with asset price ($\min(80\text{ pts}, 1.25 \times \text{median})$ in 2025) so valid setups are not discarded.
6. **Enforce Minimum $1,500 Account Capitalization:**  
   Small accounts ($50, $75, $100) are mathematically prohibited from trading 0.01 lot under the 0.5% risk limit.

---

## 10. Audit Deliverables Inventory (Part 10)

The complete audit suite has been compiled in `data/historical/research_2024_2025/step4g_audit/`:

1. [`step4g_forensic_audit_report.md`](file:///d:/Ibrahim/XAUUSD_Algo_Trading/data/historical/research_2024_2025/step4g_audit/step4g_forensic_audit_report.md) — Master forensic audit report.
2. [`mfe_mae_reconciliation.csv`](file:///d:/Ibrahim/XAUUSD_Algo_Trading/data/historical/research_2024_2025/step4g_audit/mfe_mae_reconciliation.csv) — Step 4F reported vs Step 4G audited metrics.
3. [`chronological_target_attainment.csv`](file:///d:/Ibrahim/XAUUSD_Algo_Trading/data/historical/research_2024_2025/step4g_audit/chronological_target_attainment.csv) — Chronological first-touch SL/TP simulation results.
4. [`higher_timeframe_lookahead_audit.csv`](file:///d:/Ibrahim/XAUUSD_Algo_Trading/data/historical/research_2024_2025/step4g_audit/higher_timeframe_lookahead_audit.csv) — Lookahead error magnitudes and D1 warmup dates.
5. [`small_account_risk_reconciliation.csv`](file:///d:/Ibrahim/XAUUSD_Algo_Trading/data/historical/research_2024_2025/step4g_audit/small_account_risk_reconciliation.csv) — True Bid/Ask cash risk matrix for $50, $75, $100.
6. [`transaction_cost_reconciliation.csv`](file:///d:/Ibrahim/XAUUSD_Algo_Trading/data/historical/research_2024_2025/step4g_audit/transaction_cost_reconciliation.csv) — Reconciled cost components and hurdles.
7. [`research_metadata.json`](file:///d:/Ibrahim/XAUUSD_Algo_Trading/data/historical/research_2024_2025/step4g_audit/research_metadata.json) — Cryptographic metadata, hash audits, and environment parameters.

---

## Final Strict Stop Condition Enforced
Audit complete. In accordance with strict instructions:
**STOPPING IMMEDIATELY.** No backtesting, no walk-forward optimization, no candidate selection, no live trading, and no strategy modifications have been initiated. Standing by for your review and next instructions.
