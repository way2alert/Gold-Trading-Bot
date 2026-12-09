# MULTIPLE-TESTING STATISTICAL AUDIT & SELECTION BIAS ANALYSIS
## Rigorous Econometric Verification of Candidate C

**Project:** XAUUSD AI TRADER v2.1  
**Audit Date:** 28 November 2026  
**Auditor:** Antigravity Quantitative Verification Engine  
**Subject:** Candidate C (`CANDIDATE_C_H1_M15`)  
**Standard:** Institutional Financial Econometrics (Harvey, Liu, & Zhu 2016; Bailey & Lopez de Prado 2014)  

---

## 1. Executive Summary & Core Conclusion

In Sub-Phase 7.5, Candidate C was reported as having achieved:
- **Net Expectancy:** $+\$12.04$ per trade
- **Unadjusted $t$-Statistic:** $2.2805$
- **Unadjusted $p$-Value:** $0.0239$ ($\le 0.05$)

This audit independently recalculates these figures, applies formal corrections for **multiple hypothesis testing across the seven evaluated candidate configurations**, adjusts for small-sample degrees of freedom, and models serial dependence and regime clustering.

$$\mathbf{AUDIT\ FINDING:\ STATISTICAL\ SIGNIFICANCE\ DISPROVED\ AFTER\ MULTIPLE\ TESTING\ CORRECTION}$$
$$\mathbf{p_{\text{unadjusted}} = 0.0239 \quad \Longrightarrow \quad p_{\text{Bonferroni}} = \mathbf{0.1674} > 0.05}$$
$$\mathbf{95\%\ Family\text{-}Wise\ Confidence\ Interval:\ [-\$2.34,\ +\$26.43]\ (Spans\ Negative\ Territory)}$$

---

## 2. Unadjusted Sample Statistics (2025 Ledger)

Based on the 158 closed trades in `candidate_c_h1_m15_oos_trades.csv`:

$$\begin{aligned}
N &= 158 \\
\text{Mean Net Return } (\bar{x}) &= +\$12.0449 \\
\text{Sample Standard Deviation } (s) &= \$66.3905 \\
\text{Standard Error } (SE = s / \sqrt{N}) &= \frac{66.3905}{\sqrt{158}} = \$5.2818 \\
t\text{-Statistic } (t = \bar{x} / SE) &= \frac{12.0449}{5.2818} = 2.2805 \\
\text{Degrees of Freedom } (df) &= 157 \\
\text{Two-Tailed Unadjusted } p\text{-Value} &= \mathbf{0.02392}
\end{aligned}$$

Under a naive single-hypothesis test ($\alpha = 0.05$), $p = 0.0239$ appears statistically significant. However, this assumption is invalid because Candidate C was **not** tested in isolation.

---

## 3. Multiple Testing Correction ($M = 7$ Candidate Configurations)

In Sub-Phase 7.5, seven candidate configurations were backtested over the exact same 2025 dataset in `run_subphase_7_5_matrix.py`:
1. `CANDIDATE_0_BASELINE` (M5 Baseline)
2. `CANDIDATE_B_M15_H1` (M15 Trigger / H1 Confirm)
3. `CANDIDATE_C_H1_M15` (H1 Trigger / M15 Confirm)
4. `CANDIDATE_D1_M15_LONDON` (M15 + London Filter)
5. `CANDIDATE_D2_M15_NY` (M15 + New York Filter)
6. `CANDIDATE_D3_M15_OVERLAP` (M15 + Overlap Filter)
7. `CANDIDATE_D4_M15_TIGHT_SPREAD` (M15 + Spread $\le 40$ pts)

When testing $M$ strategies and selecting the maximum performer, the probability of at least one false discovery increases dramatically:
$$\alpha_{\text{family}} = 1 - (1 - \alpha)^M = 1 - (1 - 0.05)^7 = \mathbf{30.17\%}$$

### A. Bonferroni Multiple Testing Correction
The Bonferroni-adjusted significance threshold is:
$$\alpha_{\text{Bonf}} = \frac{\alpha}{M} = \frac{0.05}{7} = \mathbf{0.007143}$$
The Bonferroni-adjusted $p$-value for Candidate C is:
$$p_{\text{Bonf}} = \min(1.0, M \times p_{\text{unadjusted}}) = 7 \times 0.02392 = \mathbf{0.16744}$$

> **Conclusion:** Because $p_{\text{Bonf}} = 0.1674 > 0.05$, the null hypothesis ($H_0: \text{Expectancy} \le 0$) **CANNOT BE REJECTED**.

### B. Holm-Bonferroni Step-Down Procedure
Ordering candidate $p$-values from lowest to highest:
- $k = 1$ (Candidate C): Threshold is $\frac{0.05}{7 - 1 + 1} = \frac{0.05}{7} = 0.007143$.
- Candidate C's $p$-value ($0.02392$) exceeds $0.007143$.
- Under the Holm step-down protocol, testing terminates immediately at step 1.
- Adjusted $p$-value: **$p_{\text{Holm}} = 0.1674 > 0.05$ (FAILED)**.

### C. Family-Wise Confidence Interval
Using the Bonferroni critical value $t_{0.00714/2, 157} \approx 2.723$:
$$\text{CI}_{95\%\text{ FWER}} = 12.0449 \pm (2.723 \times 5.2818) = \mathbf{[-\$2.34,\ +\$26.43]}$$
Because the lower confidence bound is **negative (-$2.34)**, Candidate C's positive expectancy cannot be certified at a 95% family-wise confidence level.

---

## 4. Serial Dependence & Macro-Regime Clustering

### A. Violation of Independence (Non-i.i.d. Returns)
Standard $t$-tests assume independent and identically distributed observations. In a trend-following breakout strategy:
- Consecutive trades during strong trend legs exhibit positive serial correlation.
- Trades during range-bound regimes exhibit clustered stop-outs.

### B. Regime Concentration Audit
- **BUY Positions:** 93 trades | **+$1,928.39 Net PnL** | Win Rate: 51.61%
- **SELL Positions:** 65 trades | **-$25.29 Net PnL** | Win Rate: 35.38%
- **Regime Context:** 2025 was one of the strongest secular gold bull markets in financial history (surging from ~$2,060 to over $2,800/oz). Long trades accounted for **101.3%** of all net profits, while short trades were net negative.
- **In-Sample Context (2024):** During 2024 (a more balanced/volatile market), Candidate C lost **-$1,012.56 Net PnL** with a 30.13% win rate.

---

## 5. Formal Econometric Verdict

$$\mathbf{VERDICT:\ NO\ STATISTICALLY\ PROVEN\ EDGE}$$

1. The apparent profitability of Candidate C in 2025 cannot be distinguished from **candidate selection bias** resulting from evaluating seven strategy permutations.
2. The empirical performance was heavily driven by a **single macro-regime tailwind** (the 2025 gold bull run).
3. Claims of "statistically proven positive edge" are scientifically unsupported.
4. Candidate C may only proceed to forward paper observation as a **research candidate**, strictly prohibited from live financial capital.
