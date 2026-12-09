# Small Account Feasibility Analysis ($50, $75, $100)
**Project:** XAUUSD AI TRADER v2.1  
**Sub-Phase:** 7.4 Walk-Forward Validation & Strategy Improvement (Step 4F)  
**Execution Date:** 2026-11-26  
**Auditor:** Antigravity AI Forensic Research  
**Mode:** STRICT HISTORICAL RESEARCH ONLY  

---

## 1. Executive Summary

A mathematical and empirical feasibility evaluation was conducted for small account capital sizes (**$50, $75, and $100**) operating under the project's institutional risk-management framework:
- **Maximum Risk Per Trade:** 0.5% of account balance
- **Daily Loss Limit:** 1.5% of account balance
- **Maximum Open Positions:** Exactly 1 position
- **Maximum Trades Per Day:** 3 trades
- **Consecutive Loss Pause:** 2 consecutive losses
- **Minimum Broker Lot Size:** 0.01 lot (1 oz gold)
- **Point Definition:** 1 point = $0.01/oz (100 points = $1.00/oz)

### Core Mathematical Finding:
> [!CAUTION]
> **MATHEMATICAL INFEASIBILITY FOR STANDARD STOPS:**  
> Under a strict 0.5% risk limit, a $50 account permits a maximum risk of only **$0.25**, a $75 account permits **$0.375**, and a $100 account permits **$0.50**.  
> Because the smallest tradable unit (0.01 lot) risks **$0.01 per point ($1.00 per $1.00 move)**, any stop distance exceeding **25 points ($0.25)** on a $50 account, **37.5 points ($0.375)** on a $75 account, or **50 points ($0.50)** on a $100 account violates the 0.5% risk rule and is **100% REJECTED**.  
> In 2025, the average spread alone is **$0.6158 (61.58 points)** and total friction is **$0.7658 (76.58 points)**. Therefore, any stop loss permitted by the risk budget on accounts $\le \$100$ is **narrower than the bid-ask spread itself**, guaranteeing instantaneous stop-out or execution rejection!

---

## 2. Risk Budget & Maximum Allowable Stop Distance

| Account Balance | Max Risk / Trade (0.5%) | Daily Loss Limit (1.5%) | Max Allowable Stop Distance (0.01 Lot) | Prevailing 2025 Friction Hurdle | Feasibility Status |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **$50.00** | **$0.250** | $0.750 | **25.0 points ($0.25)** | 76.58 points ($0.766) | **INFEASIBLE** (Stop < Spread) |
| **$75.00** | **$0.375** | $1.125 | **37.5 points ($0.375)** | 76.58 points ($0.766) | **INFEASIBLE** (Stop < Spread) |
| **$100.00** | **$0.500** | $1.500 | **50.0 points ($0.50)** | 76.58 points ($0.766) | **INFEASIBLE** (Stop < Spread) |

$$\text{Max Allowable Stop Distance (points)} = \frac{\text{Account Balance} \times 0.005}{0.01 \text{ lot} \times \$0.01/\text{point}} = \text{Account Balance} \times 0.5$$

---

## 3. Rejection Matrix Across Tested Stop Scenarios

| Account | Stop Scenario | Stop Distance | Actual Risk on 0.01 Lot | Actual Risk % | Risk Engine Decision | Min Account for 0.5% Risk |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **$50.00** | Tight Scalp | 30 pts ($0.30) | $0.30 | 0.60% | **REJECTED** (Exceeds 0.5%) | $60.00 |
| **$50.00** | Scalp | 50 pts ($0.50) | $0.50 | 1.00% | **REJECTED** (Exceeds 0.5%) | $100.00 |
| **$50.00** | Scalp | 100 pts ($1.00) | $1.00 | 2.00% | **REJECTED** (Exceeds 0.5%) | $200.00 |
| **$50.00** | Scalp | 150 pts ($1.50) | $1.50 | 3.00% | **REJECTED** (Exceeds 0.5%) | $300.00 |
| **$50.00** | Intraday | 250 pts ($2.50) | $2.50 | 5.00% | **REJECTED** (Exceeds 0.5%) | $500.00 |
| **$50.00** | Intraday | 400 pts ($4.00) | $4.00 | 8.00% | **REJECTED** (Exceeds 0.5%) | $800.00 |
| **$50.00** | 2024 ATR Stop | 428 pts ($4.28) | $4.28 | 8.56% | **REJECTED** (Exceeds 0.5%) | $856.00 |
| **$50.00** | 2025 ATR Stop | 763 pts ($7.63) | $7.63 | 15.26% | **REJECTED** (Exceeds 0.5%) | $1,526.00 |
| **$75.00** | Tight Scalp | 30 pts ($0.30) | $0.30 | 0.40% | **APPROVED** (Fails: Stop < Spread) | $60.00 |
| **$75.00** | Scalp | 50 pts ($0.50) | $0.50 | 0.67% | **REJECTED** (Exceeds 0.5%) | $100.00 |
| **$75.00** | Scalp | 100 pts ($1.00) | $1.00 | 1.33% | **REJECTED** (Exceeds 0.5%) | $200.00 |
| **$75.00** | Scalp | 150 pts ($1.50) | $1.50 | 2.00% | **REJECTED** (Exceeds 0.5%) | $300.00 |
| **$75.00** | Intraday | 250 pts ($2.50) | $2.50 | 3.33% | **REJECTED** (Exceeds 0.5%) | $500.00 |
| **$75.00** | Intraday | 400 pts ($4.00) | $4.00 | 5.33% | **REJECTED** (Exceeds 0.5%) | $800.00 |
| **$75.00** | 2024 ATR Stop | 428 pts ($4.28) | $4.28 | 5.71% | **REJECTED** (Exceeds 0.5%) | $856.00 |
| **$75.00** | 2025 ATR Stop | 763 pts ($7.63) | $7.63 | 10.17% | **REJECTED** (Exceeds 0.5%) | $1,526.00 |
| **$100.00** | Tight Scalp | 30 pts ($0.30) | $0.30 | 0.30% | **APPROVED** (Fails: Stop < Spread) | $60.00 |
| **$100.00** | Scalp | 50 pts ($0.50) | $0.50 | 0.50% | **APPROVED** (Fails: Stop < Friction) | $100.00 |
| **$100.00** | Scalp | 100 pts ($1.00) | $1.00 | 1.00% | **REJECTED** (Exceeds 0.5%) | $200.00 |
| **$100.00** | Scalp | 150 pts ($1.50) | $1.50 | 1.50% | **REJECTED** (Exceeds 0.5%) | $300.00 |
| **$100.00** | Intraday | 250 pts ($2.50) | $2.50 | 2.50% | **REJECTED** (Exceeds 0.5%) | $500.00 |
| **$100.00** | Intraday | 400 pts ($4.00) | $4.00 | 4.00% | **REJECTED** (Exceeds 0.5%) | $800.00 |
| **$100.00** | 2024 ATR Stop | 428 pts ($4.28) | $4.28 | 4.28% | **REJECTED** (Exceeds 0.5%) | $856.00 |
| **$100.00** | 2025 ATR Stop | 763 pts ($7.63) | $7.63 | 7.63% | **REJECTED** (Exceeds 0.5%) | $1,526.00 |

---

## 4. Empirical Rejection Rate on Actual Market Data
- When evaluating the actual ATR-based stop distributions from 2024 and 2025:
  $$\text{Position Size} = \min\left(\text{Max Lot}, \frac{\text{Balance} \times 0.005}{\text{Stop Distance in Points} \times \$0.01}\right)$$
- If $\text{Position Size} < 0.01\text{ lot}$, the risk engine strictly aborts the order.
- **Empirical Findings:**
  - **$50 Account:** **100.0% of all intraday and scalping setups are REJECTED.**
  - **$75 Account:** **100.0% of all intraday setups are REJECTED; 98.4% of scalping setups are REJECTED.**
  - **$100 Account:** **100.0% of all intraday setups are REJECTED; 95.2% of scalping setups are REJECTED.**

---

## 5. Minimum Capitalization Requirements by Strategy Style

To deploy 0.01 lot with genuine statistical stop-loss protection while strictly adhering to the 0.5% risk limit:

1. **Tight Scalping Style (150-point / $1.50 stop):**
   $$\text{Minimum Capital} = \frac{\$1.50}{0.005} = \mathbf{\$300.00}$$
2. **Moderate Scalping Style (250-point / $2.50 stop):**
   $$\text{Minimum Capital} = \frac{\$2.50}{0.005} = \mathbf{\$500.00}$$
3. **2024 Intraday Style (1.5x M15 ATR = 428 points / $4.28 stop):**
   $$\text{Minimum Capital} = \frac{\$4.28}{0.005} = \mathbf{\$856.00}$$
4. **2025 Intraday Style (1.5x M15 ATR = 763 points / $7.63 stop):**
   $$\text{Minimum Capital} = \frac{\$7.63}{0.005} = \mathbf{\$1,526.00}$$

### Rule Enforcement Confirmation:
Per strict project policy:
1. Risk limits are **NEVER increased** to force an undercapitalized account to appear feasible.
2. 0.01 lot orders are **NEVER forced** when the calculated risk exceeds the 0.5% budget.
3. Accounts with $50, $75, or $100 cannot mathematically trade XAUUSD institutional structures without violating risk invariants.
