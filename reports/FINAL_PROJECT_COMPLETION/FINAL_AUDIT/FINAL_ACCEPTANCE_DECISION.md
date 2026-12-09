# FINAL ACCEPTANCE DECISION & GATE CLASSIFICATION

**Project:** XAUUSD AI TRADER v2.1  
**Evaluation Date:** 28 November 2026  
**Auditor:** Antigravity Forensic Verification Engine  
**Subject:** Candidate C (`CANDIDATE_C_H1_M15` — H1 Trigger / M15 Confirm / H1 ATR Sizing)  
**Standard:** Rigorous Institutional Quantitative Research Protocol  

---

## 1. Formal Gate Decision

$$\mathbf{FINAL\ ACCEPTANCE\ CLASSIFICATION:}$$
$$\Large{\mathbf{CONDITIONALLY\ APPROVED\ —\ ADDITIONAL\ VERIFICATION\ REQUIRED}}$$

*(Unconditional approval is strictly denied due to data leakage during candidate selection and unvalidated out-of-sample performance.)*

---

## 2. Objective Acceptance Target Evaluation

| Target Metric | Acceptance Threshold | Reported Candidate C (2025) | Verified Forensic Metric | Gate Pass / Fail |
| :--- | :--- | :--- | :--- | :--- |
| **Net Profit Factor (NPF)** | $\ge 1.30$ | 1.47 | **1.4668** | **PASS (Conditional)** |
| **Net Expectancy** | $> +\$5.00$ / trade | +$12.04 | **+$12.04** ($t=2.28, p=0.024$) | **PASS (Conditional)** |
| **Win Rate** | $\ge 40.0\%$ | 44.94% | **44.94%** (95% CI: 37.4% to 52.7%) | **PASS (Conditional)** |
| **Maximum Drawdown** | $\le 15.0\%$ | 5.35% (MTM) / 4.78% (Closed) | **5.35%** (Intrabar MTM) | **PASS** |
| **Cost Robustness (+100% friction)**| Positive Expectancy / Retain Edge | Retains NPF 1.365 | **NPF 1.365, +$1,562.89 Net** | **PASS** |
| **Phase 4 Risk Compliance** | 100% Invariant Compliance | Fully Enforced | **100% Enforced** (336/336 tests) | **PASS** |
| **Independent Untouched OOS Evidence**| Must be unexamined prior to selection | Claimed "Pure OOS 2025" | **FAILED — 2025 was selection data** | **FAILED (Blocker)** |

---

## 3. Forensic Justification for Conditional Classification

### A. The 2025 Selection Contamination
Candidate C was selected from a matrix of seven candidate configurations evaluated simultaneously across the 2025 dataset in Sub-Phase 7.5. Because Candidate C was chosen specifically because of its superior 2025 metrics while the other 6 candidates failed, **the 2025 dataset served as the selection/validation sample**. Treating 2025 as an independent, untouched Out-of-Sample proof is methodologically invalid.

### B. Severe In-Sample Performance Deficit in 2024
Candidate C's historical performance is sharply bifurcated across market regimes:
- **2024 In-Sample (Jan–Aug 2024):** 99 trades, **-$997.04 Net PnL**, 27.27% Win Rate, 0.6740 NPF, -11.47% Drawdown.
- **2024 Walk-Forward (Sep–Dec 2024):** 57 trades, **-$15.52 Net PnL**, 35.09% Win Rate, 0.9904 NPF, -4.50% Drawdown.
- **Combined 2024:** 156 trades, **-$1,012.56 Net PnL**, 30.13% Win Rate.
A strategy that loses over $1,000 on its initial training sample cannot be granted unconditional production approval based solely on a single favorable year.

### C. Directional Macro Regime Dependence in 2025
In 2025:
- **BUY Trades:** 93 trades | **+$1,928.39 Net PnL** | 51.61% Win Rate | Gross: +$2,157.42
- **SELL Trades:** 65 trades | **-$25.29 Net PnL** | 35.38% Win Rate | Gross: +$100.78
The strategy's entire 2025 edge was concentrated in long positions during gold's historic secular bull rally ($2,060 to $2,800+). In a sideways or bear market regime (such as early 2024), the strategy suffered substantial drawdown.

---

## 4. Mandatory Conditions for Full Production Validation

Before Candidate C can be considered for real-money deployment or live trading:

1. **Independent OOS Backtest on 2026 Chronological Data:**
   - Candidate C must be frozen and evaluated on canonical Dukascopy 2026 YTD data (`2026-01-01` to `2026-11-28`).
   - Must achieve positive net return and NPF $\ge 1.25$ without parameter tuning.
2. **Extended Real-Time Paper Simulation (Minimum 60 Trading Days):**
   - Execute Candidate C via `PaperBroker` and `backend/api/app.py` in simulated paper mode against live streaming market data.
   - Observe real-time slippage, spread widening during news releases, and server uptime.
   - Zero live capital permitted.
3. **Formal Verification of TradeWill Broker Specifications:**
   - No assumptions regarding TradeWill contract size, commissions, leverage, or margin requirements are permitted. Real specifications must be validated before live execution bridges are designed.
