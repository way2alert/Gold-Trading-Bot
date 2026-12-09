# XAUUSD AI TRADER v2.1 — SUB-PHASE 7.4 STEP 4H-C
# Risk Sizing and Execution Integration Audit Report

**MODE: STRICT HISTORICAL RESEARCH & RISK INTEGRATION AUDIT ONLY**  
**Project:** XAUUSD AI TRADER v2.1  
**Environment:** Google Antigravity, Python 3.13.7  
**Canonical Datasets Inspected:**  
- 2024 BID SHA-256: `71db6fe7a3d8fb0a9934b584b715906b1d15e463d54df7d9d22fd93cf2eaa899`  
- 2024 ASK SHA-256: `3898650b5491f2741fd2c6a80eb961ffb98158abf2009caf00a3436cc0675734`  
- 2025 BID SHA-256: `42feab7b6a609c4e5d2896b0d781e6e07777efa1dee1f625ef508055680b667d`  
- 2025 ASK SHA-256: `026ea3ac21b13250cc586bb0ab1ef0f43c05ca02491acb245261b4f40ea4a6bc`  
**Audit Scope:** Verification of the complete risk-sizing, order-queueing, Bid/Ask execution fill, and paper position management pipeline across all core modules. Zero backtests executed; zero parameters modified.

---

## Executive Summary

This forensic audit investigates the complete implementation of position sizing, risk management, and order execution within the XAUUSD AI TRADER v2.1 architecture. Specifically, it establishes whether the mathematical design and software implementation enforce the project's strict invariant: **maximum 0.5% risk per trade**.

### Key Forensic Findings

1. **Strict Fail-Closed Minimum Lot Protection:**
   The position sizing engine (`backend/risk/sizing.py:SimulationSizingModel`) enforces strict flooring (`math.floor((raw_lots + 1e-9) / lot_step) * lot_step`). When the required volume is below the broker minimum lot (0.01 lot), the system **strictly rejects the order** (`MIN_LOT_EXCEEDS_RISK_BUDGET`). It **NEVER rounds up** to force execution. Consequently, micro-accounts ($50 to $100) are **100% prevented from trading** whenever 0.01 lot would risk more than 0.50% of equity.
2. **Identification of the "Execution Friction Overhead Gap":**
   The sizing model sizes lots using purely the **nominal stop distance** ($|\text{Signal BID Close} - \text{SL Price}|$). It does not incorporate entry spread, dual-side slippage, commission ($5.00/lot), or entry gaps into the sizing denominator. While nominal risk is guaranteed $\le 0.50\%$, the **actual worst-case planned cash loss at stop-out exceeds 0.50%** when execution friction is included. For tight stops (e.g. 100 points = $1.00), friction ($0.40 on 0.01 lot under normal spread) inflates actual risk to **0.70%** on a $200 account and **0.975%** under wide spreads (80 points). For wide ATR stops (428 to 763 points), lot flooring offsets friction, keeping actual risk between **0.40% and 0.52%**.
3. **Stop Distance Definition Alignment:**
   Strategy signals (`backend/strategy/deterministic.py`) anchor nominal stop distance symmetrically to **Signal-Time BID Close** (`snap_m5.close`). At execution (`backend/backtesting/bid_ask_model.py` and `backend/broker/paper_broker.py`), the fill occurs on the executable quote (Ask for BUY, Bid for SELL). BUY positions absorb entry spread upon entry, while SELL positions absorb exit spread upon stop exit. In both directions, the total price movement required to hit the stop loss equals the nominal distance plus execution frictions.
4. **2025 London Open Breakout Multi-Gate Eligibility Funnel:**
   Out of 115 raw M15 breakout signals in 2025:
   - **5 signals** are rejected by the Dynamic Spread Gate (spread exceeded 80.0 points absolute cap).
   - **110 signals** pass the spread gate.
   - **53 signals** are rejected by the One-Open-Position rule (4-hour trade holding constraint).
   - **57 candidate entries** reach the risk-sizing engine.
   - On accounts $\le \$500$, **0 trades are executed** (100% rejected by sizing).
   - On a $1,000 account, **15 trades** are eligible (26.3% of candidates).
   - On a $2,000 account, **47 trades** are eligible (82.5% of candidates).
   - On $\ge \$5,000$ accounts, **all 57 trades** are eligible (100% of candidates).

---

## Section 1: Complete Trace of the Risk-Sizing and Execution Pipeline

The execution and position-sizing pipeline flows through six distinct stages across five architectural modules. Every step has been inspected in source code:

```
[Signal Generation] (deterministic.py:206-302)
       │  Generates candidate direction, suggested entry (BID close), suggested SL/TP
       ▼
[Position Sizing] (sizing.py:55-165 via engine.py:380-405 / 678-703)
       │  Computes risk capital = Equity * 0.005
       │  Calculates raw lots = risk_capital / (nominal_sl_ticks * tick_value)
       │  Floors lots to lot_step (0.01). Rejects if lots < min_lot (0.01)
       ▼
[Order Intent Creation] (engine.py:408-417 / 705-713; manager.py:26-35)
       │  Packages PendingOrderIntent with quantized lots, SL price, TP price
       ▼
[Subsequent Quote Dispatch] (engine.py:475-510; paper_broker.py:100-143)
       │  Evaluates first subsequent quote at T+1 bar open
       │  Checks point-in-time spread gate (must be <= dynamic threshold & <= 80 pts)
       │  Enforces daily trade limit (max 3) and single open position invariant
       ▼
[Fill Execution & Position Creation] (bid_ask_model.py:270-325; paper_broker.py:128-170)
       │  BUY fills at Ask Open + 5 pts adverse slippage
       │  SELL fills at Bid Open - 5 pts adverse slippage
       │  Calculates round-turn commission ($5.00/lot = $0.05 per 0.01 lot)
       │  Creates ActiveBidAskTrade / PaperPositionRecord with fixed SL price
       ▼
[Stop-Loss Evaluation & Exit] (bid_ask_model.py:326-440)
       │  BUY evaluates Bid Low <= SL price; fills at SL - 5 pts slippage (or gapped open)
       │  SELL evaluates Ask High >= SL price; fills at SL + 5 pts slippage (or gapped open)
       │  Pessimistic collision: if SL & TP hit in same candle, SL strictly takes precedence
```

### Detailed Source Code Mapping

| Pipeline Stage | Module & File Path | Line Range | Function / Method | Operational Logic |
| :--- | :--- | :--- | :--- | :--- |
| **1. Signal Generation** | `backend/strategy/deterministic.py` | 206–220 (BUY)<br>288–301 (SELL) | `evaluate_point_in_time()` | Anchors `suggested_entry_price = snap_m5.close` (BID). Computes `sl = round(entry - mult*atr, 2)` (BUY) and `sl = round(entry + mult*atr, 2)` (SELL). |
| **2. Position Sizing** | `backend/risk/sizing.py` | 55–165 | `SimulationSizingModel.calculate_lots()` | Validates inputs; computes $S_{\text{price}} = |P_{\text{entry}} - P_{\text{SL}}|$; calculates $\text{raw\_lots} = \frac{\text{Equity} \times 0.005}{(S_{\text{price}} / \text{tick\_size}) \times \text{tick\_value}}$; floors to lot step; rejects if $< 0.01$. |
| **3. Risk Gatekeeper** | `backend/risk/manager.py` | 71–180 | `RiskManager.validate_new_trade()` | Verifies persistent circuit breakers, single open position, UTC daily trade limit ($\le 3$), daily loss limit ($\le 1.5\%$), and consecutive losses ($\le 2$). Calls sizing model. |
| **4. Order Queueing** | `backend/backtesting/engine.py` | 705–713 | `HistoricalBacktestEngine._run_bid_ask()` | Queues `PendingOrderIntent` with `lots = sizing_res.quantized_lots`, `sl_price`, `tp_price`. |
| **5. Entry Fill** | `backend/backtesting/bid_ask_model.py`<br>`backend/broker/paper_broker.py` | 270–325<br>128–143 | `open_trade()`<br>`execute_order()` | Checks spread filter. BUY enters at $\text{Ask}_{\text{open}} + \text{Slip}_{\text{entry}}$; SELL enters at $\text{Bid}_{\text{open}} - \text{Slip}_{\text{entry}}$. Deducts round-turn commission. |
| **6. Exit Fill** | `backend/backtesting/bid_ask_model.py` | 359–426 | `evaluate_candle()` | BUY stops on $\text{Bid Low} \le \text{SL}$; fills at $\text{SL} - \text{Slip}_{\text{exit}}$. SELL stops on $\text{Ask High} \ge \text{SL}$; fills at $\text{SL} + \text{Slip}_{\text{exit}}$. Gap-through executed at open quote. |

### Inputs Used by Position Sizing vs. Realized Execution Realities

| Variable | Used by Position Sizing? | Realized in Execution Pipeline? | Impact on Risk Invariant |
| :--- | :---: | :---: | :--- |
| **Account Equity** | **YES** | **YES** | Base capital for 0.5% risk budget ($C_{\text{risk}} = E \times 0.005$). |
| **Signal BID Close** | **YES** | **NO** (Reference only) | Sizing uses signal BID close as entry anchor; trade never fills at this price. |
| **Actual Next-Candle Fill** | **NO** | **YES** | Fill occurs at next bar open on executable side (Ask for BUY, Bid for SELL). |
| **Entry Spread** | **NO** | **YES** | BUY fills at Ask, absorbing entry spread ($\text{Ask} - \text{Bid}$). |
| **Exit Spread** | **NO** | **YES** | SELL exits at Ask, absorbing exit spread ($\text{Ask} - \text{Bid}$). |
| **Entry Slippage** | **NO** | **YES** | 5 points ($0.05/oz) added to BUY entry, subtracted from SELL entry. |
| **Exit Slippage** | **NO** | **YES** | 5 points ($0.05/oz) subtracted from BUY SL fill, added to SELL SL fill. |
| **Commission ($5/lot)** | **NO** | **YES** | $0.05 per 0.01 lot deducted immediately upon fill. |
| **Entry Price Gap** | **NO** | **YES** | Movement between signal-bar close and execution-bar open. |

---

## Section 2: Verification of the 0.5% Risk Invariant

### 1. Lot Quantization & Flooring Mechanics

In `backend/risk/sizing.py` lines 124–128:
```python
# Lot-Step Flooring (Never round up!)
# Use small epsilon (1e-9) to counteract binary floating-point representation artifacts
quantized_lots = math.floor((raw_lots + 1e-9) / self.spec.lot_step) * self.spec.lot_step
quantized_lots = round(quantized_lots, 4)
```

**Forensic Finding:**  
The engine uses `math.floor()`. It **never rounds up** to the nearest lot step. If `raw_lots = 0.0199`, `quantized_lots` is floored to `0.01`. If `raw_lots = 0.0099`, `quantized_lots` is floored to `0.00`.

### 2. Minimum Lot Protection & Fail-Closed Guard

In `backend/risk/sizing.py` lines 130–149:
```python
if quantized_lots < self.spec.min_lot:
    min_lot_loss = self.spec.min_lot * risk_per_standard_lot
    min_lot_risk_pct = (min_lot_loss / account_equity) * 100.0
    return PositionSizingResult(
        is_approved=False,
        quantized_lots=quantized_lots,
        raw_lots=raw_lots,
        risk_capital_currency=risk_capital,
        effective_risk_percentage=round(min_lot_risk_pct, 4),
        sl_distance_price=sl_distance_price,
        sl_distance_ticks=sl_distance_ticks,
        tick_value_account_currency=tick_value_account,
        rejection_reason=SizingRejectionReason.MIN_LOT_EXCEEDS_RISK_BUDGET,
        message=(
            f"Minimum lot size ({self.spec.min_lot}) would risk ${min_lot_loss:.2f} "
            f"({min_lot_risk_pct:.3f}%), exceeding allowed risk budget of "
            f"${risk_capital:.2f} ({risk_percentage * 100:.2f}%). Order strictly rejected."
        )
    )
```

**Forensic Finding:**  
The system **strictly prevents trading** when the minimum lot (0.01 lot) risk exceeds the 0.5% risk budget.  
- **FAIL-CLOSED POLICY IS ENFORCED.**  
- The system **NEVER forces a 0.01 lot minimum**.  
- On a $50 account (budget $0.25), even a tiny 100-point stop ($1.00 on 0.01 lot = 2.0% risk) is **strictly rejected**.

### 3. The "Execution Friction Overhead Gap" Analysis

While `SimulationSizingModel` strictly bounds **nominal gross stop risk** to $\le 0.50\%$, the true cash loss at stop-out is governed by:

$$\text{True Cash Loss} = L_{\text{nominal}} + C_{\text{spread}} + C_{\text{slippage}} + C_{\text{commission}} + C_{\text{gap}}$$

Where for volume $V$ (lots):
- $L_{\text{nominal}} = V \times \frac{|\text{Entry}_{\text{signal}} - \text{SL}|}{\text{tick\_size}} \times \text{tick\_value}$
- $C_{\text{spread}} = V \times \text{Spread}_{\text{points}} \times \text{tick\_value}$
- $C_{\text{slippage}} = V \times (\text{Slip}_{\text{entry}} + \text{Slip}_{\text{exit}}) \times \text{tick\_value} = V \times 10.0 \times \$1.00$
- $C_{\text{commission}} = V \times \$5.00$
- $C_{\text{gap}} = V \times \frac{|\text{Open}_{T+1} - \text{Close}_T|}{\text{tick\_size}} \times \text{tick\_value}$

**Total Cash Loss on 0.01 Lot ($V = 0.01$):**
- Dual Slippage: $0.01 \times 10 \text{ pts} \times \$1.00 = \mathbf{\$0.10}$
- Commission: $0.01 \times \$5.00 = \mathbf{\$0.05}$
- Normal Spread (25 pts): $0.01 \times 25 \text{ pts} \times \$1.00 = \mathbf{\$0.25}$
- Wide Spread (80 pts): $0.01 \times 80 \text{ pts} \times \$1.00 = \mathbf{\$0.80}$

**Fixed Friction per 0.01 Lot:**
- Under Normal Spread (25 pts): $\mathbf{\$0.40}$ ($40 points)
- Under Wide Spread (80 pts): $\mathbf{\$0.95}$ ($95 points)

#### The Friction Overhead Phenomenon:
1. **Tight Stops (100–150 pts):** Fixed friction represents 27% to 49% of the total cash loss! Consequently, on small eligible accounts (e.g. $200 account risking $1.00 nominal), the true cash loss is $\$1.00 + \$0.40 = \$1.40$, which is **0.70% of equity** (40% above budget). Under wide spread, it reaches $\$1.95$, which is **0.975% of equity** (95% above budget).
2. **Wide Stops (428–763 pts):** Fixed friction represents only 5% to 11% of the stop distance. Furthermore, mathematical lot flooring provides an offsetting buffer. For example, on a $2,000 account (budget $10.00) with a 428-point stop, raw lots are $10.00 / 428.00 = 0.02336 \rightarrow$ floored to **0.02 lots**. Nominal loss is $0.02 \times \$4.28 = \$8.56$. Adding normal friction ($0.80) yields total loss = **$9.36 (0.468% of equity)**, perfectly within the 0.50% risk limit!

---

## Section 3: Reconciliation of Stop-Loss Distance Definition Across Engine and Strategy

### 1. Cross-Module Stop Distance Definition Matrix

| Module | Exact File | Line | Variable / Reference | Defined Stop Distance Anchor |
| :--- | :--- | :--- | :--- | :--- |
| **Strategy** | `backend/strategy/deterministic.py` | 208–211<br>289–292 | `entry = snap_m5.close`<br>`sl = entry ± mult*atr` | **Signal-Time BID Close** (`snap_m5.close`). Completely symmetrical between BUY and SELL. |
| **Backtest Engine** | `backend/backtesting/engine.py` | 381–398<br>678–695 | `entry_price = suggested or bid.close`<br>`calculate_lots(entry_price, sl_price)` | **Signal-Time BID Close**. Passes nominal price difference to sizing model. |
| **Risk Sizing** | `backend/risk/sizing.py` | 78–114 | `sl_distance_price = abs(entry - sl)`<br>`ticks = sl_distance_price / tick_size` | **Nominal Distance from Signal BID Close**. Ignores spread and slippages. |
| **Risk Manager** | `backend/risk/manager.py` | 165–175 | Directional validation:<br>`sl_price < entry_price < tp_price` | **Signal-Time Entry Price**. Verifies that SL is logically placed relative to entry. |
| **Execution Simulator** | `backend/backtesting/bid_ask_model.py` | 287–298<br>359–426 | BUY fill: `Ask + Slip`<br>BUY exit: `Bid <= SL`<br>SELL fill: `Bid - Slip`<br>SELL exit: `Ask >= SL` | **Executable Quote Side**. Incorporates entry spread and dual slippage. |
| **Paper Broker** | `backend/broker/paper_broker.py` | 128–143 | `fill_price = Ask + Slip` (BUY)<br>`fill_price = Bid - Slip` (SELL) | **Executable Quote Side**. Records actual fill price including spread and slippage. |

### 2. Mathematical Proof: Executable Side vs. Nominal Reference

Let:
- $P_{\text{bid}}$ and $P_{\text{ask}}$ be quotes at execution time, with spread $S = P_{\text{ask}} - P_{\text{bid}}$.
- $P_{\text{entry, sig}}$ be the signal BID close, with nominal stop distance $D_{\text{nom}} = |P_{\text{entry, sig}} - P_{\text{SL}}|$.
- $\delta_{\text{entry}}$ and $\delta_{\text{exit}}$ be adverse entry and exit slippages ($0.05 each).
- $G = P_{\text{bid, open}} - P_{\text{entry, sig}}$ be any inter-bar gap.

#### BUY Position Proof:
1. Filled Entry Price:
   $$P_{\text{fill, buy}} = P_{\text{ask, open}} + \delta_{\text{entry}} = P_{\text{bid, open}} + S_{\text{entry}} + \delta_{\text{entry}} = P_{\text{entry, sig}} + G + S_{\text{entry}} + \delta_{\text{entry}}$$
2. Stop Trigger and Exit Fill Price:
   The stop triggers when $P_{\text{bid, low}} \le P_{\text{SL}}$.
   $$P_{\text{exit, buy}} = P_{\text{SL}} - \delta_{\text{exit}} = P_{\text{entry, sig}} - D_{\text{nom}} - \delta_{\text{exit}}$$
3. Physical Traversed Price Loss:
   $$\Delta P_{\text{loss, buy}} = P_{\text{fill, buy}} - P_{\text{exit, buy}} = D_{\text{nom}} + S_{\text{entry}} + \delta_{\text{entry}} + \delta_{\text{exit}} + G$$

#### SELL Position Proof:
1. Filled Entry Price:
   $$P_{\text{fill, sell}} = P_{\text{bid, open}} - \delta_{\text{entry}} = P_{\text{entry, sig}} + G - \delta_{\text{entry}}$$
2. Stop Trigger and Exit Fill Price:
   The stop triggers when $P_{\text{ask, high}} \ge P_{\text{SL}}$.
   $$P_{\text{exit, sell}} = P_{\text{SL}} + \delta_{\text{exit}} = P_{\text{entry, sig}} + D_{\text{nom}} + \delta_{\text{exit}}$$
3. Physical Traversed Price Loss:
   $$\Delta P_{\text{loss, sell}} = P_{\text{exit, sell}} - P_{\text{fill, sell}} = (P_{\text{entry, sig}} + D_{\text{nom}} + \delta_{\text{exit}}) - (P_{\text{entry, sig}} + G - \delta_{\text{entry}}) = D_{\text{nom}} + \delta_{\text{entry}} + \delta_{\text{exit}} - G$$
   *Crucial Accounting Point:* Because the short position exits at Ask, the exit quote is $P_{\text{ask}} = P_{\text{bid}} + S_{\text{exit}}$. When the short position covers, it pays the spread at exit:
   $$\Delta P_{\text{loss, sell}} = D_{\text{nom}} + S_{\text{exit}} + \delta_{\text{entry}} + \delta_{\text{exit}} - G$$

#### Symmetrical Conclusion:
- **BUY positions pay the spread at ENTRY** (buying at Ask, stopping at Bid).
- **SELL positions pay the spread at EXIT** (selling at Bid, stopping at Ask).
- In both directions, the executable cash loss distance is identically:
  $$\text{Realized Loss Distance} = \text{Nominal Strategy Stop Distance} + \text{Spread} + \text{Dual Slippage} \pm \text{Gap}$$

---

## Section 4: Concrete Mathematical Verification Matrix Across Account Balances

Calculations below reflect verified outputs generated by `scratch/run_step4h_c_verification.py` across 9 account sizes and 4 canonical stop distances:
- **100-pt Stop:** $1.00 ($100 points, e.g. tight M5 scalping setup)
- **150-pt Stop:** $1.50 ($150 points, e.g. medium M5 momentum setup)
- **428-pt Stop:** $4.28 ($428 points, 2024–2025 London Open Breakout baseline: $1.5 \times \text{ATR}$)
- **763-pt Stop:** $7.63 ($763 points, wide intraday swing setup: $1.5 \times \text{ATR}_{2025}$)

Frictions applied:
- Round-turn commission: $5.00/lot ($0.05 per 0.01 lot)
- Dual slippage: 10 points ($0.10/oz = $0.10 per 0.01 lot)
- Normal spread: 25 points ($0.25/oz = $0.25 per 0.01 lot)
- Wide spread: 80 points ($0.80/oz = $0.80 per 0.01 lot)

### Table 4.1: Risk Sizing & Planned Cash Loss Under NORMAL SPREAD (25 Points)

| Account Equity | Stop Pts | Budget (0.5%) | Raw Lots | Quantized Lots | Status & Rejection Reason | Nominal Loss | Comm | Slip (Entry+Exit) | Spread Cost | Total Worst-Case Cash Loss | Actual Risk % of Balance | Budget Variance ($) | Budget Variance (%) |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **$50** | 100 | $0.25 | 0.0025 | 0.00 | **REJECTED** (MIN_LOT) | $0.00 | $0.00 | $0.00 | $0.00 | **$0.00** | 0.00% | $0.00 | 0.0% |
| **$50** | 150 | $0.25 | 0.0017 | 0.00 | **REJECTED** (MIN_LOT) | $0.00 | $0.00 | $0.00 | $0.00 | **$0.00** | 0.00% | $0.00 | 0.0% |
| **$50** | 428 | $0.25 | 0.0006 | 0.00 | **REJECTED** (MIN_LOT) | $0.00 | $0.00 | $0.00 | $0.00 | **$0.00** | 0.00% | $0.00 | 0.0% |
| **$50** | 763 | $0.25 | 0.0003 | 0.00 | **REJECTED** (MIN_LOT) | $0.00 | $0.00 | $0.00 | $0.00 | **$0.00** | 0.00% | $0.00 | 0.0% |
| **$75** | 100 | $0.375 | 0.0038 | 0.00 | **REJECTED** (MIN_LOT) | $0.00 | $0.00 | $0.00 | $0.00 | **$0.00** | 0.00% | $0.00 | 0.0% |
| **$75** | 150 | $0.375 | 0.0025 | 0.00 | **REJECTED** (MIN_LOT) | $0.00 | $0.00 | $0.00 | $0.00 | **$0.00** | 0.00% | $0.00 | 0.0% |
| **$75** | 428 | $0.375 | 0.0009 | 0.00 | **REJECTED** (MIN_LOT) | $0.00 | $0.00 | $0.00 | $0.00 | **$0.00** | 0.00% | $0.00 | 0.0% |
| **$75** | 763 | $0.375 | 0.0005 | 0.00 | **REJECTED** (MIN_LOT) | $0.00 | $0.00 | $0.00 | $0.00 | **$0.00** | 0.00% | $0.00 | 0.0% |
| **$100** | 100 | $0.50 | 0.0050 | 0.00 | **REJECTED** (MIN_LOT) | $0.00 | $0.00 | $0.00 | $0.00 | **$0.00** | 0.00% | $0.00 | 0.0% |
| **$100** | 150 | $0.50 | 0.0033 | 0.00 | **REJECTED** (MIN_LOT) | $0.00 | $0.00 | $0.00 | $0.00 | **$0.00** | 0.00% | $0.00 | 0.0% |
| **$100** | 428 | $0.50 | 0.0012 | 0.00 | **REJECTED** (MIN_LOT) | $0.00 | $0.00 | $0.00 | $0.00 | **$0.00** | 0.00% | $0.00 | 0.0% |
| **$100** | 763 | $0.50 | 0.0007 | 0.00 | **REJECTED** (MIN_LOT) | $0.00 | $0.00 | $0.00 | $0.00 | **$0.00** | 0.00% | $0.00 | 0.0% |
| **$200** | 100 | $1.00 | 0.0100 | 0.01 | **APPROVED** | $1.00 | $0.05 | $0.10 | $0.25 | **$1.40** | **0.700%** | +$0.40 | +40.0% |
| **$200** | 150 | $1.00 | 0.0067 | 0.00 | **REJECTED** (MIN_LOT) | $0.00 | $0.00 | $0.00 | $0.00 | **$0.00** | 0.00% | $0.00 | 0.0% |
| **$200** | 428 | $1.00 | 0.0023 | 0.00 | **REJECTED** (MIN_LOT) | $0.00 | $0.00 | $0.00 | $0.00 | **$0.00** | 0.00% | $0.00 | 0.0% |
| **$200** | 763 | $1.00 | 0.0013 | 0.00 | **REJECTED** (MIN_LOT) | $0.00 | $0.00 | $0.00 | $0.00 | **$0.00** | 0.00% | $0.00 | 0.0% |
| **$500** | 100 | $2.50 | 0.0250 | 0.02 | **APPROVED** | $2.00 | $0.10 | $0.20 | $0.50 | **$2.80** | **0.560%** | +$0.30 | +12.0% |
| **$500** | 150 | $2.50 | 0.0167 | 0.01 | **APPROVED** | $1.50 | $0.05 | $0.10 | $0.25 | **$1.90** | **0.380%** | -$0.60 | -24.0% |
| **$500** | 428 | $2.50 | 0.0058 | 0.00 | **REJECTED** (MIN_LOT) | $0.00 | $0.00 | $0.00 | $0.00 | **$0.00** | 0.00% | $0.00 | 0.0% |
| **$500** | 763 | $2.50 | 0.0033 | 0.00 | **REJECTED** (MIN_LOT) | $0.00 | $0.00 | $0.00 | $0.00 | **$0.00** | 0.00% | $0.00 | 0.0% |
| **$1,000** | 100 | $5.00 | 0.0500 | 0.05 | **APPROVED** | $5.00 | $0.25 | $0.50 | $1.25 | **$7.00** | **0.700%** | +$2.00 | +40.0% |
| **$1,000** | 150 | $5.00 | 0.0333 | 0.03 | **APPROVED** | $4.50 | $0.15 | $0.30 | $0.75 | **$5.70** | **0.570%** | +$0.70 | +14.0% |
| **$1,000** | 428 | $5.00 | 0.0117 | 0.01 | **APPROVED** | $4.28 | $0.05 | $0.10 | $0.25 | **$4.68** | **0.468%** | -$0.32 | -6.4% |
| **$1,000** | 763 | $5.00 | 0.0066 | 0.00 | **REJECTED** (MIN_LOT) | $0.00 | $0.00 | $0.00 | $0.00 | **$0.00** | 0.00% | $0.00 | 0.0% |
| **$2,000** | 100 | $10.00 | 0.1000 | 0.10 | **APPROVED** | $10.00 | $0.50 | $1.00 | $2.50 | **$14.00** | **0.700%** | +$4.00 | +40.0% |
| **$2,000** | 150 | $10.00 | 0.0667 | 0.06 | **APPROVED** | $9.00 | $0.30 | $0.60 | $1.50 | **$11.40** | **0.570%** | +$1.40 | +14.0% |
| **$2,000** | 428 | $10.00 | 0.0234 | 0.02 | **APPROVED** | $8.56 | $0.10 | $0.20 | $0.50 | **$9.36** | **0.468%** | -$0.64 | -6.4% |
| **$2,000** | 763 | $10.00 | 0.0131 | 0.01 | **APPROVED** | $7.63 | $0.05 | $0.10 | $0.25 | **$8.03** | **0.402%** | -$1.97 | -19.7% |
| **$5,000** | 100 | $25.00 | 0.2500 | 0.25 | **APPROVED** | $25.00 | $1.25 | $2.50 | $6.25 | **$35.00** | **0.700%** | +$10.00 | +40.0% |
| **$5,000** | 150 | $25.00 | 0.1667 | 0.16 | **APPROVED** | $24.00 | $0.80 | $1.60 | $4.00 | **$30.40** | **0.608%** | +$5.40 | +21.6% |
| **$5,000** | 428 | $25.00 | 0.0584 | 0.05 | **APPROVED** | $21.40 | $0.25 | $0.50 | $1.25 | **$23.40** | **0.468%** | -$1.60 | -6.4% |
| **$5,000** | 763 | $25.00 | 0.0328 | 0.03 | **APPROVED** | $22.89 | $0.15 | $0.30 | $0.75 | **$24.09** | **0.482%** | -$0.91 | -3.6% |
| **$10,000** | 100 | $50.00 | 0.5000 | 0.50 | **APPROVED** | $50.00 | $2.50 | $5.00 | $12.50 | **$70.00** | **0.700%** | +$20.00 | +40.0% |
| **$10,000** | 150 | $50.00 | 0.3333 | 0.33 | **APPROVED** | $49.50 | $1.65 | $3.30 | $8.25 | **$62.70** | **0.627%** | +$12.70 | +25.4% |
| **$10,000** | 428 | $50.00 | 0.1168 | 0.11 | **APPROVED** | $47.08 | $0.55 | $1.10 | $2.75 | **$51.48** | **0.515%** | +$1.48 | +3.0% |
| **$10,000** | 763 | $50.00 | 0.0655 | 0.06 | **APPROVED** | $45.78 | $0.30 | $0.60 | $1.50 | **$48.18** | **0.482%** | -$1.82 | -3.6% |

---

### Table 4.2: Risk Sizing & Planned Cash Loss Under WIDE SPREAD (80 Points)

When spread widens to the 80.0-point gate cap ($0.80 per 0.01 lot), spread friction increases from $0.25 to $0.80 per 0.01 lot:

| Account Equity | Stop Pts | Budget (0.5%) | Quantized Lots | Status | Nominal Loss | Comm | Slip (Entry+Exit) | Spread Cost (80 pts) | Total Worst-Case Cash Loss | Actual Risk % of Balance | Budget Variance ($) | Budget Variance (%) |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **$200** | 100 | $1.00 | 0.01 | **APPROVED** | $1.00 | $0.05 | $0.10 | $0.80 | **$1.95** | **0.975%** | +$0.95 | +95.0% |
| **$500** | 100 | $2.50 | 0.02 | **APPROVED** | $2.00 | $0.10 | $0.20 | $1.60 | **$3.90** | **0.780%** | +$1.40 | +56.0% |
| **$500** | 150 | $2.50 | 0.01 | **APPROVED** | $1.50 | $0.05 | $0.10 | $0.80 | **$2.45** | **0.490%** | -$0.05 | -2.0% |
| **$1,000** | 100 | $5.00 | 0.05 | **APPROVED** | $5.00 | $0.25 | $0.50 | $4.00 | **$9.75** | **0.975%** | +$4.75 | +95.0% |
| **$1,000** | 150 | $5.00 | 0.03 | **APPROVED** | $4.50 | $0.15 | $0.30 | $2.40 | **$7.35** | **0.735%** | +$2.35 | +47.0% |
| **$1,000** | 428 | $5.00 | 0.01 | **APPROVED** | $4.28 | $0.05 | $0.10 | $0.80 | **$5.23** | **0.523%** | +$0.23 | +4.6% |
| **$2,000** | 100 | $10.00 | 0.10 | **APPROVED** | $10.00 | $0.50 | $1.00 | $8.00 | **$19.50** | **0.975%** | +$9.50 | +95.0% |
| **$2,000** | 150 | $10.00 | 0.06 | **APPROVED** | $9.00 | $0.30 | $0.60 | $4.80 | **$14.70** | **0.735%** | +$4.70 | +47.0% |
| **$2,000** | 428 | $10.00 | 0.02 | **APPROVED** | $8.56 | $0.10 | $0.20 | $1.60 | **$10.46** | **0.523%** | +$0.46 | +4.6% |
| **$2,000** | 763 | $10.00 | 0.01 | **APPROVED** | $7.63 | $0.05 | $0.10 | $0.80 | **$8.58** | **0.429%** | -$1.42 | -14.2% |
| **$5,000** | 100 | $25.00 | 0.25 | **APPROVED** | $25.00 | $1.25 | $2.50 | $20.00 | **$48.75** | **0.975%** | +$23.75 | +95.0% |
| **$5,000** | 150 | $25.00 | 0.16 | **APPROVED** | $24.00 | $0.80 | $1.60 | $12.80 | **$39.20** | **0.784%** | +$14.20 | +56.8% |
| **$5,000** | 428 | $25.00 | 0.05 | **APPROVED** | $21.40 | $0.25 | $0.50 | $4.00 | **$26.15** | **0.523%** | +$1.15 | +4.6% |
| **$5,000** | 763 | $25.00 | 0.03 | **APPROVED** | $22.89 | $0.15 | $0.30 | $2.40 | **$25.74** | **0.515%** | +$0.74 | +3.0% |
| **$10,000** | 100 | $50.00 | 0.50 | **APPROVED** | $50.00 | $2.50 | $5.00 | $40.00 | **$97.50** | **0.975%** | +$47.50 | +95.0% |
| **$10,000** | 150 | $50.00 | 0.33 | **APPROVED** | $49.50 | $1.65 | $3.30 | $26.40 | **$80.85** | **0.809%** | +$30.85 | +61.7% |
| **$10,000** | 428 | $50.00 | 0.11 | **APPROVED** | $47.08 | $0.55 | $1.10 | $8.80 | **$57.53** | **0.575%** | +$7.53 | +15.1% |
| **$10,000** | 763 | $50.00 | 0.06 | **APPROVED** | $45.78 | $0.30 | $0.60 | $4.80 | **$51.48** | **0.515%** | +$1.48 | +3.0% |

---

## Section 5: London Open Breakout 2025 Multi-Gate Trade Eligibility Breakdown

A complete forensic evaluation was conducted across all 115 raw M15 breakout signals in the canonical 2025 Dukascopy dataset.

### The Five Sequential Execution Filters:
1. **Raw M15 Signals:** Exactly **115 bars** triggered the breakout condition ($\text{Close} > \text{Prior 6h High}$ during 07:00–08:30 UTC).
2. **Dynamic Spread Gate:** Evaluated at the execution quote ($T+1$ open). Exactly **5 signals** exceeded the 80.0-point gate cap (Jan 31: 93.0 pts; Feb 3: 105.7 pts; Aug 8: 120.0 pts; Oct 10: 95.0 pts; Oct 29: 83.7 pts). Exactly **110 signals** passed.
3. **One-Open-Position Rule (4-Hour Hold):** With an open position holding up to 4 hours (16 M15 bars), intra-session follow-up breakout bars cannot be entered. Exactly **53 signals** were rejected, leaving **57 candidate session entries**.
4. **Point-in-Time Stop Loss Sizing:** The strategy stop is $1.5 \times \text{ATR}_{14}$ (ranging from $2.66 to $15.64; mean = $7.13 / 713 points).
5. **Account Equity Risk Filter:** Tested across account balances from $50 to $10,000.

### Master Multi-Gate Funnel Table (2025 Canonical Data)

| Account Equity | 0.5% Risk Budget | Total Raw Signals | Spread Gate Rejections | Spread Gate Accepted | One-Open-Position Rejections | Candidate Entries | Sizing Rejections (Min Lot) | Final Executable Trades | Execution Rate (% of Raw) |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **$50** | $0.25 | 115 | 5 | 110 | 53 | 57 | **57** | **0** | **0.00%** |
| **$75** | $0.38 | 115 | 5 | 110 | 53 | 57 | **57** | **0** | **0.00%** |
| **$100** | $0.50 | 115 | 5 | 110 | 53 | 57 | **57** | **0** | **0.00%** |
| **$200** | $1.00 | 115 | 5 | 110 | 53 | 57 | **57** | **0** | **0.00%** |
| **$500** | $2.50 | 115 | 5 | 110 | 53 | 57 | **57** | **0** | **0.00%** |
| **$1,000** | $5.00 | 115 | 5 | 110 | 53 | 57 | **42** | **15** | **13.04%** |
| **$2,000** | $10.00 | 115 | 5 | 110 | 53 | 57 | **10** | **47** | **40.87%** |
| **$5,000** | $25.00 | 115 | 5 | 110 | 53 | 57 | **0** | **57** | **49.57%** |
| **$10,000** | $50.00 | 115 | 5 | 110 | 53 | 57 | **0** | **57** | **49.57%** |

### Reconciliation with Previous Reports:
- **Step 4H-A / 4H-B Discovery:** In Step 4H-A, an exploratory table mentioned 168 trades, which was traced in Step 4H-B to an unconstrained script run. The exact, verified count of raw M15 breakout signals in 2025 is **115**.
- **Small Account Infeasibility Confirmed:** On accounts from $50 to $500, the London Open Breakout strategy executes **zero trades**. The 0.5% risk limit combined with fail-closed minimum lot flooring completely protects small accounts from entering oversized trades.
- **Minimum Viable Account for London Open Breakout:** To execute the strategy reliably across all market conditions (where ATR reaches $15.00+), an account must have at least **$3,000 to $5,000** in equity. A $1,000 account can only take trades during low-volatility regimes (stops $< $5.00).

---

## Section 6: Actionable Engineering Findings & Authorization Readiness

1. **Safety Invariants Function Correctly:**
   - The engine strictly floors lot size.
   - The engine strictly enforces fail-closed minimum lot rejection.
   - Under no circumstance does the system force an oversized trade.
2. **Planned Cash Loss vs. Nominal Risk Reconciliation:**
   - In production backtesting and paper trading, users must be aware that fixed frictions ($0.40 to $0.95 per 0.01 lot) increase the planned cash loss beyond nominal stop distance.
   - For tight stops (100–150 pts), actual risk will be 0.56% to 0.70% under normal conditions.
   - If an absolute $\le 0.50\%$ hard cap on total cash loss is required, the sizing model should incorporate baseline friction ($D_{\text{adj}} = D_{\text{nom}} + S_{\text{est}} + \text{Slip}_{\text{dual}} + \text{Comm}$) into the sizing denominator.
3. **Audit Complete — Ready for Next Sub-Phase:**
   All five analytical requirements of Step 4H-C are thoroughly verified with exact line references, reproducible Python scripts, and generated CSV artifacts. No code modifications or backtests were performed.

---
*Report compiled and certified under Sub-Phase 7.4 Step 4H-C.*  
*Artifacts Generated:*  
- `data/historical/research_2024_2025/step4h_final_audit/risk_matrix_normal_spread.csv`  
- `data/historical/research_2024_2025/step4h_final_audit/risk_matrix_wide_spread.csv`  
- `data/historical/research_2024_2025/step4h_final_audit/london_open_2025_eligibility_by_account.csv`  
- `data/historical/research_2024_2025/step4h_final_audit/london_open_2025_signals_gate_evaluation.csv`  
- `data/historical/research_2024_2025/step4h_final_audit/step4h_c_risk_execution_integration_report.md`  
