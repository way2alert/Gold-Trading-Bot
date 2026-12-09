# SUB-PHASE 7.5: EXECUTION COST & FRICTION SENSITIVITY ANALYSIS
## Quantitative Decomposition of Retail Broker Friction & Cost Robustness

**Document ID:** `SUBPHASE_7_5_EXECUTION_COST_ANALYSIS`  
**Project:** XAUUSD AI TRADER v2.1  
**Mode:** STRICT HISTORICAL SIMULATION ONLY  

---

## 1. COMPREHENSIVE FRICTION BREAKDOWN ACROSS CANDIDATES

Execution friction was modeled at full institutional realism, combining point-in-time Bid/Ask spreads, asymmetric entry and exit slippage, gap-through stop slippage, round-turn commissions, and overnight financing swaps.

### 2025 Full-Year Friction Breakdown Matrix:
| Strategy Candidate | Trade Count | Gross P&L | Spread Cost | Slippage Cost | Commission | Swaps | Total Friction | Net P&L | Friction / Gross |
|:---|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| **Candidate 0 (Baseline M5)** | 429 | +$1,443.87 | $2,448.01 | $339.05 | $204.35 | -$2.17 | **$2,993.58** | **-$1,549.71** | **207.3%** |
| **Candidate B (M15 All)** | 267 | -$840.06 | $802.50 | $113.80 | $67.25 | -$13.52 | **$997.07** | **-$1,837.13** | N/A (Negative Gross) |
| **Candidate C (H1/M15)** | 158 | +$2,258.20 | $280.56 | $36.50 | $23.15 | -$14.89 | **$355.10** | **+$1,903.10** | **15.7%** |
| **Candidate D1 (M15 London)** | 178 | -$844.47 | $533.37 | $78.15 | $45.05 | -$7.73 | **$664.30** | **-$1,508.77** | N/A |
| **Candidate D2 (M15 NY)** | 160 | +$410.01 | $467.51 | $62.45 | $37.90 | -$20.75 | **$588.61** | **-$178.60** | **143.6%** |
| **Candidate D3 (M15 Overlap)** | 122 | +$95.83 | $350.92 | $47.85 | $28.70 | -$8.88 | **$436.35** | **-$340.52** | **455.3%** |
| **Candidate D4 (Tight Spread)**| 30 | +$124.58 | $109.91 | $17.60 | $10.85 | -$2.71 | **$141.07** | **-$16.49** | **113.2%** |

### Key Findings:
1. **Spread Dominance:** Across all candidates, Bid/Ask spread accounts for **76% to 82%** of all transaction costs. Commission and slippage represent minor components.
2. **The Timeframe Multiplier:** By transitioning from M5 to H1, total annual execution friction plummeted from **$2,993.58 down to $355.10** (an **88.1% cost reduction**), while gross profitability increased from +$1,443.87 to +$2,258.20 (+56.4%).

---

## 2. COST SENSITIVITY & STRESS TESTING ON CANDIDATE C

To prove that Candidate C's out-of-sample edge is not a simulation artifact, the strategy was subjected to **+50%** and **+100%** cost inflation stress tests (simulating catastrophic broker slippage, widening spreads, and high commissions):

| Stress Scenario | Cost Multiplier | Gross P&L | Total Friction | Net P&L | Net PF | Win Rate | Net Expectancy | Max DD | Gate Pass |
|:---|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| **Baseline (100% Costs)** | 1.0x | $2,258.20 | $355.10 | **+$1,903.10** | **1.47** | 44.94% | **+$12.04** | 4.78% | **PASS** |
| **Stress (+50% Costs)** | 1.5x | $2,258.20 | $525.21 | **+$1,733.00** | **1.41** | 44.94% | **+$10.97** | 5.07% | **PASS** |
| **Stress (+100% Costs)** | 2.0x | $2,258.20 | $695.31 | **+$1,562.89** | **1.365** | 44.94% | **+$9.89** | 5.37% | **PASS** |

### Stress Audit Verification:
Even if all retail broker spreads, adverse execution slippage, and round-turn commissions are **DOUBLED (200% costs)**, Candidate C:
- Retains a Net Profit Factor of **1.365** (exceeding the 1.30 threshold).
- Generates **+$1,562.89** net return (+15.6% RoE).
- Delivers **+$9.89 per trade** net expectancy (almost double the $5.00 gate threshold).
- Maintains a maximum equity drawdown of only **5.37%**.

---

## 3. CONVENTION B EXECUTION RECONCILIATION

Under Convention B (implemented in Sub-Phase 7.4 Step 1 and Step 2B):
- BUY positions exit at `min(Bid, SL) - exit_slippage`.
- SELL positions exit at `max(Ask, SL) + exit_slippage`.
- The stop loss for SELL orders is anchored to `Ask_close`, ensuring symmetric distance in quote space.
- Across all 158 trades of Candidate C, accounting identities reconcile to the exact cent:
  $$\\text{Gross P\\&L} - \\text{Total Friction} \\equiv \\text{Net P\\&L} \\quad (\\text{Reconciliation Error} = \\$0.0000)$$
