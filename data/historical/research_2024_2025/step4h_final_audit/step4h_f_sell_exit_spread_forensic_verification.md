# XAUUSD AI TRADER v2.1 — SUB-PHASE 7.4 STEP 4H-F
# SELL Stop Execution and Exit Spread Expansion Forensic Verification Report

**MODE: READ-ONLY SOURCE-CODE FORENSIC AUDIT — ZERO CODE MODIFICATIONS — NO BACKTESTS**  
**Project:** XAUUSD AI TRADER v2.1  
**Environment:** Google Antigravity, Python 3.13.7  
**Canonical Datasets Inspected (Read-Only):**  
- 2024 BID SHA-256: `71db6fe7a3d8fb0a9934b584b715906b1d15e463d54df7d9d22fd93cf2eaa899`  
- 2024 ASK SHA-256: `3898650b5491f2741fd2c6a80eb961ffb98158abf2009caf00a3436cc0675734`  
- 2025 BID SHA-256: `42feab7b6a609c4e5d2896b0d781e6e07777efa1dee1f625ef508055680b667d`  
- 2025 ASK SHA-256: `026ea3ac21b13250cc586bb0ab1ef0f43c05ca02491acb245261b4f40ea4a6bc`  
**Audit Scope:** Deep forensic inspection of the SELL stop execution pipeline across `backend/backtesting/bid_ask_model.py`, `backend/broker/paper_broker.py`, and `backend/strategy/deterministic.py`.

---

## Executive Summary

Following the derivation in Step 4H-E, this forensic audit investigates the exact mechanics of SELL stop execution under exit spread expansion. The central objective is to determine whether the simulator's fill assumptions accurately model executable market conditions, or whether optimistic fill assumptions artificially suppress reported cash losses during spread spikes.

### Key Forensic Discoveries:

1. **Artificial Fill Clamping in Backtest Engine (`bid_ask_model.py:418–419`):**  
   For any intrabar stop touch (`ask_bar.open <= trade.sl_price` and `ask_bar.high >= trade.sl_price`), the backtest engine fixes `raw_exit_price = trade.sl_price` and `fill_exit_price = trade.sl_price + exit_slippage_usd` ($0.05). Even if spread expands to 80 or 150 points, the simulator reports an identical cash loss ($115.00 on 1 standard lot for a 100-pt stop). The simulator **completely ignores exit spread expansion in the cash loss equation**, isolating spread solely as an intrabar trigger threshold.
2. **Severe Optimistic Fill Assumption in Paper Broker (`paper_broker.py:250–258`):**  
   In the live paper broker, when `quote.ask >= pos.sl_price`, the engine sets `exit_price = pos.sl_price`. It applies **zero exit slippage** and has **zero gap-through detection**. If a quote arrives with $\text{Ask} = 2705.00$ (a 400-point spike past SL $2701.00$), the paper broker artificially fills the trade at **2701.00**, awarding the paper trader an unrealistic $4.00/oz ($400/lot) subsidy!
3. **Execution Model Disconnect Between BUY and SELL:**  
   - For BUY positions, the stop triggers on Bid and fills on Bid, so traversed price loss naturally incorporates the full entry spread ($D_{\text{nom}} + S_{\text{entry}} + \Delta_{\text{slip}} = \$1.35/oz$).
   - For SELL positions, entry is at Bid and exit fill is clamped to `sl_price + slippage`, resulting in a reported cash loss of only $D_{\text{nom}} + \Delta_{\text{slip}} = \$1.10/oz$. Under true executable market conditions where a stop loss protects a Bid-relative movement, an expanded exit spread of 80 to 150 points increases the actual cash loss to **$1.90/oz and $2.60/oz** (differences of +$80.00 and +$150.00 per standard lot).

Because the current execution codebase artificially clamps stop fills to the contractual SL and fails to account for market execution realities during spread spikes, implementation is **STRICTLY BLOCKED**.

---

## Section 1: Complete Trace of the SELL Stop Execution Path

### 1. Code-Level Execution Path

The complete lifecycle of a SELL trade was traced through source code:

```
[1. SELL Signal Generation] (backend/strategy/deterministic.py:289-293)
     │  entry = snap_m5.close  <-- Note: Anchored to BID close!
     │  sl = round(entry + mult*atr, 2)  <-- Adds D_nom to BID close (e.g. 2700.00 + 1.00 = 2701.00)
     ▼
[2. Next-Bar SELL Fill] (backend/backtesting/bid_ask_model.py:295-298)
     │  raw_price = entry_candle.bid.open
     │  fill_entry = round(raw_price - entry_slippage_usd, 2)  (e.g. 2700.00 - 0.05 = 2699.95)
     ▼
[3. Intrabar Candle Arrival] (backend/backtesting/bid_ask_model.py:393-426)
     │  ask_bar = matched_candle.ask
     │  sl_hit = ask_bar.high >= trade.sl_price  (Triggers when Ask touches 2701.00)
     ▼
[4. Exit Fill Decision] (backend/backtesting/bid_ask_model.py:408-419)
     ├─ IF ask_bar.open > trade.sl_price:  (Gap-Through at Open)
     │     raw_exit_price = ask_bar.open
     │     fill_exit_price = round(ask_bar.open + exit_slippage_usd + gap_slippage_usd, 2)
     │
     └─ ELSE:  (Intrabar Touch)
           raw_exit_price = trade.sl_price  <-- ARTIFICIALLY FIXED AT CONTRACTUAL SL (2701.00)
           fill_exit_price = round(trade.sl_price + exit_slippage_usd, 2)  (2701.05)
     ▼
[5. Finalized Accounting] (backend/backtesting/bid_ask_model.py:521-525)
     │  price_diff = (fill_exit_price - trade.entry_price) * (-1.0)
     │             = (2701.05 - 2699.95) * (-1.0) = -1.10 / oz (-$110.00 / std lot)
     │  net_from_fills = ticks * tick_value * lots - commission  (-$110.00 - $5.00 = -$115.00)
```

### 2. Paper Broker Path (`backend/broker/paper_broker.py:249–258`)

In the live paper broker, the defect is even more severe:
```python
elif pos.direction == "SELL":
    # For SELL, evaluate against Ask
    if quote.ask >= pos.sl_price:
        exit_price = pos.sl_price
        exit_reason = ExitReason.STOP_LOSS
```
And in `_execute_position_close` (`paper_broker.py:306–309`):
```python
price_delta = (exit_price - pos.entry_price) * direction_sign
ticks = price_delta / self.spec.tick_size
gross_pnl = round(ticks * self.spec.tick_value * pos.lots, 2)
net_pnl = round(gross_pnl - pos.commission - pos.swap, 2)
```

**Forensic Finding:**  
`PaperBroker` sets `exit_price = pos.sl_price` unconditionally. If `quote.ask` spikes to 2705.00, it records `exit_price = 2701.00`. It applies **zero exit slippage** and **zero gap penalty**, giving paper trading a massive optimistic bias.

---

## Section 2: Verification of Exit Spread Expansion

We analyze an identical SELL position across three exit spread environments:
- **Entry Conditions:** Signal BID = 2700.00, Entry Fill = 2699.95 (Bid 2700.00 - 0.05 slippage), Contractual SL = 2701.00 ($D_{\text{nom}} = 1.00 / 100$ pts), Commission = $5.00/lot, 1.0 Standard Lot (100 oz).

We compare two execution models:
- **Model 1 (Current Simulator Fill):** Uses `fill_exit_price = trade.sl_price + exit_slippage_usd` ($2701.05$).
- **Model 2 (Executable Ask-Side Market Fill):** Evaluates actual executable market pricing where the stop loss protects a 100-point movement in the underlying market Bid ($P_{\text{bid}} = 2701.00$), requiring an Ask buy-to-cover fill at $P_{\text{ask}} = P_{\text{bid}} + S_{\text{exit}} + \delta_{\text{exit}}$.

### Table 2.1: Comparison of Stop Fill Models Under Spread Expansion

| Metric | Normal Spread (25 pts) | Expanded Spread (80 pts) | Extreme Spread (150 pts) | Source Code Reference |
| :--- | :---: | :---: | :---: | :--- |
| **Exit Spread ($)** | $0.25 | $0.80 | $1.50 | Parameter |
| **Contractual SL ($)** | 2701.00 | 2701.00 | 2701.00 | `deterministic.py:291` |
| **Ask at Simulator Trigger ($)** | 2701.00 | 2701.00 | 2701.00 | `bid_ask_model.py:396` |
| **Bid at Simulator Trigger ($)** | **2700.75** | **2700.20** | **2699.50** | $P_{\text{ask}} - S_{\text{exit}}$ |
| **Adverse Market Movement at Trigger** | +75 pts | +20 pts | **-50 pts (Favorable!)** | $\text{Bid}_{\text{trigger}} - \text{Bid}_{\text{entry}}$ |
| **Model 1: Simulated Exit Fill ($)** | 2701.05 | 2701.05 | 2701.05 | `bid_ask_model.py:419` |
| **Model 1: Cash Loss per Lot ($)** | **$115.00** | **$115.00** | **$115.00** | Direct fills + $5 comm |
| **Model 2: Executable Ask Fill ($)** | 2701.30 | 2701.85 | 2702.55 | $\text{Bid}_{\text{SL}} + S_{\text{exit}} + \delta_{\text{exit}}$ |
| **Model 2: Cash Loss per Lot ($)** | **$140.00** | **$195.00** | **$265.00** | Direct fills + $5 comm |
| **Cash Loss Difference (Model 2 - 1)** | **+$25.00** | **+$80.00** | **+$150.00** | **Unmodeled Spread Loss** |
| **PaperBroker Exit Fill ($)** | 2701.00 | 2701.00 | 2701.00 | `paper_broker.py:251` |
| **PaperBroker Cash Loss per Lot ($)** | **$110.00** | **$110.00** | **$110.00** | Zero slippage applied |

---

## Section 3: Check BUY and SELL Symmetry at Execution Level

| Execution Dimension | BUY Position | SELL Position | Symmetry Verdict | Critical Forensic Defect |
| :--- | :--- | :--- | :---: | :--- |
| **Stop Reference Anchor** | Signal BID Close (`snap_m5.close`) | Signal BID Close (`snap_m5.close`) | Asymmetric | SELL SL is anchored to Bid, but evaluated against Ask. |
| **Stop Trigger Side** | $\text{bid\_bar.low} \le P_{\text{SL}}$ | $\text{ask\_bar.high} \ge P_{\text{SL}}$ | Asymmetric | BUY triggers on Bid; SELL triggers on Ask. |
| **Fill Price Mechanics** | $P_{\text{SL}} - \delta_{\text{exit}}$ (Bid side) | $P_{\text{SL}} + \delta_{\text{exit}}$ (Ask side) | Asymmetric | Both clamp to $P_{\text{SL}} \pm 0.05$, ignoring prevailing quote spread. |
| **Spread in Realized Loss** | **Included** ($+S_{\text{entry}}$) | **Omitted** ($0.0$) | **ASYMMETRIC DEFECT** | BUY loses $140/lot; SELL loses $115/lot under identical parameters! |
| **Exit Spread Impact** | None on normal fill | Accelerates trigger | Asymmetric | In extreme spread, SELL stops out when market Bid is favorable! |
| **Paper Broker Realism** | Optimistic (no slip) | Highly Optimistic | **DEFECT** | `paper_broker.py` clamps fill to `sl_price` with zero slippage. |

### The Root Cause of the Optimistic Bias:
The simulator's SELL model creates an artificial paradox:
1. **Premature Trigger:** Because `sl_price` was set from Bid but evaluated against Ask, the trade triggers when market Bid has moved only a fraction of the intended stop distance ($0.75, 0.20$, or even $-0.50$).
2. **Artificially Suppressed Cash Loss:** Despite triggering on an Ask quote during an extreme spread widening, the simulator fills the exit at $P_{\text{SL}} + 0.05$, completely shielding the backtest from the widened spread.
3. **If Sized on True Executable Risk:** If a trader sizes for a 100-point stop, but spread widens to 80 points, an executable stop fill costs **$195.00 per lot** ($1.95 on 0.01 lot). Sizing based on the simulator's $115.00 formula results in an **under-estimation of risk by 41%**, leading to oversized positions during volatile market regimes!

---

## Section 4: Exact Source Files and Functions Requiring Remediation

Implementation must remain strictly blocked until the following three architectural defects are remediated in a future authorized sub-phase:

1. **`backend/broker/paper_broker.py`**
   - **Function:** `update_price()` (lines 240–258)
   - **Defect:** Unconditionally sets `exit_price = pos.sl_price`. Fails to apply exit slippage and fails to handle quotes that gap past SL.
   - **Remediation Required:** Set `exit_price = max(quote.ask, pos.sl_price) + slippage_usd` for SELL, and `min(quote.bid, pos.sl_price) - slippage_usd` for BUY.
2. **`backend/backtesting/bid_ask_model.py`**
   - **Function:** `evaluate_candle()` (lines 405–420)
   - **Defect:** Fixes `fill_exit_price = round(trade.sl_price + exit_slippage_usd, 2)` regardless of the exit spread or intrabar Ask distribution.
   - **Remediation Required:** Either incorporate exit spread into the contractual SL definition at strategy level, or adjust the intrabar fill price to reflect executable Ask-side market depth under wide spreads.
3. **`backend/strategy/deterministic.py`**
   - **Function:** `evaluate_point_in_time()` (lines 289–292)
   - **Defect:** Defines SELL `sl = entry + mult*atr` where `entry = snap_m5.close` (BID). This places the stop in Bid space while execution evaluates it in Ask space.
   - **Remediation Required:** For SELL setups, anchor SL to the Ask quote: `sl = snap_m5_ask.close + mult*atr` (Convention A), restoring true mathematical symmetry between BUY and SELL.

---

## Section 5: Final Explicit Outcome Statement

Based on exhaustive source-code tracing, cross-file comparisons, and mathematical proofs:

### **B. EXECUTION MODEL HAS OPTIMISTIC FILL ASSUMPTIONS — IMPLEMENTATION BLOCKED.**

**Justification:**  
1. `backend/broker/paper_broker.py` artificially clamps exit fills to `pos.sl_price` with zero slippage and zero gap penalty, creating an optimistic execution bias in live paper simulation.  
2. `backend/backtesting/bid_ask_model.py` clamps intrabar SELL stop fills to contractual SL, suppressing cash loss during spread expansion and diverging from executable market conditions by up to $150.00 per lot.  
3. Implementation of the friction-adjusted risk engine must remain blocked until the underlying execution and paper-broker fill models are corrected and aligned.

---

## STOP CONDITION

In strict accordance with instructions:
- **No code modifications were implemented.**
- **No backtests were executed.**
- **No strategy or risk parameters were changed.**
- **Canonical historical datasets remain immutable.**

Execution is stopped immediately. Awaiting user directive.
