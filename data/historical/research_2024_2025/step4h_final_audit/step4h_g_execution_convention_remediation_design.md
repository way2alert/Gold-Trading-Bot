# SUB-PHASE 7.4 STEP 4H-G: EXECUTION CONVENTION DECISION & REMEDIATION DESIGN
**Mode: STRICT DESIGN & AUDIT ONLY — ZERO CODE MODIFICATIONS — ZERO BACKTESTS**  
**Project:** XAUUSD AI TRADER v2.1  
**Environment:** Google Antigravity | Python 3.13.7 | Windows  
**Status:** COMPLETE FORENSIC DESIGN & ARCHITECTURAL SPECIFICATION  
**Author:** Quantitative Trading & Systems Architecture Team  
**Date:** 2026-11-27  

---

## EXECUTIVE SUMMARY

Following the forensic discovery in Step 4H-F that `backend/broker/paper_broker.py` and `backend/backtesting/bid_ask_model.py` contained optimistic fill assumptions (clamping exit fills to contractual stop loss and shielding realized losses from widened exit spreads and slippage), **Sub-Phase 7.4 Step 4H-G** establishes the definitive architectural remediation design.

This design resolves the underlying question: **How must stop-loss levels be defined, anchored, triggered, and filled across BUY and SELL orders?**

### Key Findings & Structural Dilemma:
1. **Convention A (Signal-BID-Anchored for Both Directions — Current Implementation in `deterministic.py`):**
   - BUY and SELL stops are both anchored to `snap_m5.close` (the M5 Bid close).
   - BUY orders trigger on Bid and preserve the full $1.5 \times \text{ATR}$ market breathing room, paying the spread in cash.
   - SELL orders trigger on Ask (`Ask >= Bid_sig + 1.5 * ATR`), which means the market Bid only moves $(1.5 \times \text{ATR} - \text{Spread})$ before stopping out. Under normal 25 pt spread, market room is reduced by 8.3%. Under 80 pt spread, room is reduced by 26.7%. Under 150 pt spread, room collapses by 50.0%.
   - **Strategy Impact:** 100% compatible with existing Phase 3 `deterministic.py`. Zero Phase 3 changes required.
   - **Economic Defect:** Permanent structural disadvantage for short trades (premature stop-outs).

2. **Convention B (Symmetric Executable-Side Model — BUY on Bid, SELL on Ask):**
   - BUY stop anchored to Bid close: $P_{\text{SL, BUY}} = \text{Bid}_{\text{sig}} - 1.5 \times \text{ATR}$. Triggers on Bid.
   - SELL stop anchored to Ask close: $P_{\text{SL, SELL}} = \text{Ask}_{\text{sig}} + 1.5 \times \text{ATR} = \text{Bid}_{\text{sig}} + S_{\text{sig}} + 1.5 \times \text{ATR}$. Triggers on Ask.
   - Both BUY and SELL achieve **100% identical market breathing room ($1.5 \times \text{ATR}$)** and **100% identical cash loss per lot ($D_{\text{nom}} + \text{Spread} + \text{Dual Slippage} + \text{Commission}$)**.
   - **Strategy Impact:** **Requires modifying `backend/strategy/deterministic.py:289-293`**, which constitutes a formal Phase 3 Strategy Rule modification.

3. **Convention C (Direction-Specific Executable-Side Fill Anchoring at $T+1$ Execution):**
   - Stop-loss price is not fixed at signal time $T$; it is dynamically calculated from actual fill price $P_{\text{fill}}$ at $T+1$.
   - **Architectural Disqualification:** Violates pending bracket order mechanics, invalidates point-in-time risk pre-authorization, and breaks production idempotency contracts.

### Final Outcome Statement:
**B. PHASE 3 STRATEGY CHANGE REQUIRED — USER DECISION NEEDED.**  
Adopting the mathematically and economically superior Convention B requires modifying Phase 3 strategy rules in `backend/strategy/deterministic.py`. Therefore, execution implementation is held until user authorization is granted.

---

## SECTION 1: INDEPENDENT EVALUATION OF STOP-LOSS CONVENTIONS

We evaluate the three competing stop-loss conventions across ten rigorous technical dimensions.

### Parameter Definitions:
- $P_{\text{ref}}$: Reference price used by the strategy.
- $\text{Bid}_{\text{sig}}, \text{Ask}_{\text{sig}}$: Signal-time candle quotes ($T$).
- $S_{\text{sig}}$: Signal-time spread ($\text{Ask}_{\text{sig}} - \text{Bid}_{\text{sig}}$).
- $D_{\text{nom}} = 1.5 \times \text{ATR}_{14}$: Nominal stop distance.
- $P_{\text{SL}}$: Contractual stop-loss price written to the order intent.
- $\text{Slip}_{\text{ent}}, \text{Slip}_{\text{ext}}$: Adverse entry and exit slippage ($0.05 / 5 pts each).
- $S_{\text{ext}}$: Intrabar exit spread when stop is touched.

---

### Detailed Comparison Matrix

| Evaluation Dimension | Convention A: Signal-BID Anchored (Status Quo) | Convention B: Symmetric Executable-Side | Convention C: Fill-Anchored at $T+1$ |
| :--- | :--- | :--- | :--- |
| **1. Signal Reference Price** | M5 Bid Close (`snap_m5.close`) for BUY and SELL. | M5 Bid Close for BUY; M5 Ask Close (`snap_m5_ask.close`) for SELL. | Relative distance $D_{\text{nom}}$ at $T$; Absolute price unset until $T+1$ fill. |
| **2. BUY Entry & Stop Sides** | Entry: Ask open + $\text{Slip}_{\text{ent}}$<br>Stop Trigger: Bid $\le P_{\text{SL}}$ | Entry: Ask open + $\text{Slip}_{\text{ent}}$<br>Stop Trigger: Bid $\le P_{\text{SL}}$ | Entry: Ask open + $\text{Slip}_{\text{ent}}$<br>Stop Trigger: Bid $\le P_{\text{SL}}$ |
| **3. SELL Entry & Stop Sides** | Entry: Bid open - $\text{Slip}_{\text{ent}}$<br>Stop Trigger: Ask $\ge P_{\text{SL}}$ | Entry: Bid open - $\text{Slip}_{\text{ent}}$<br>Stop Trigger: Ask $\ge P_{\text{SL}}$ | Entry: Bid open - $\text{Slip}_{\text{ent}}$<br>Stop Trigger: Ask $\ge P_{\text{SL}}$ |
| **4. Stop Placement Formula** | BUY: $\text{Bid}_{\text{sig}} - D_{\text{nom}}$<br>SELL: $\text{Bid}_{\text{sig}} + D_{\text{nom}}$ | BUY: $\text{Bid}_{\text{sig}} - D_{\text{nom}}$<br>SELL: $\text{Ask}_{\text{sig}} + D_{\text{nom}}$ ($=\text{Bid}_{\text{sig}} + S_{\text{sig}} + D_{\text{nom}}$) | BUY: $P_{\text{fill}} - D_{\text{nom}} - S_{\text{est}}$<br>SELL: $P_{\text{fill}} + D_{\text{nom}} + S_{\text{est}}$ |
| **5. ATR Distance Preservation** | **Asymmetric Failure:**<br>BUY gets full $D_{\text{nom}}$.<br>SELL gets only $D_{\text{nom}} - S_{\text{ext}}$. | **Complete Preservation:**<br>BUY gets full $D_{\text{nom}}$.<br>SELL gets full $D_{\text{nom}}$ (assuming stable spread). | **Dynamic Preservation:**<br>Preserves nominal distance relative to fill price. |
| **6. Entry Spread Impact** | BUY cash loss includes entry spread.<br>SELL cash loss excludes entry spread. | **Symmetric:** Both BUY and SELL cash loss include spread ($S_{\text{entry}}$ or $S_{\text{sig}}$). | **Symmetric:** Both cash losses include entry spread. |
| **7. Exit Spread Impact** | Exit spread expansion prematurely triggers SELL stop, reducing market breathing room. | Exit spread expansion reduces market breathing room only by $(\Delta S)$, preserving $D_{\text{nom}}$ baseline. | Complex coupling between entry spread, exit spread, and execution fill. |
| **8. Fill Price Definition** | Intrabar touch:<br>BUY fill: $P_{\text{SL}} - \text{Slip}_{\text{ext}}$<br>SELL fill: $P_{\text{SL}} + \text{Slip}_{\text{ext}}$ | Intrabar touch:<br>BUY fill: $P_{\text{SL}} - \text{Slip}_{\text{ext}}$<br>SELL fill: $P_{\text{SL}} + \text{Slip}_{\text{ext}}$ | Intrabar touch:<br>BUY fill: $P_{\text{SL}} - \text{Slip}_{\text{ext}}$<br>SELL fill: $P_{\text{SL}} + \text{Slip}_{\text{ext}}$ |
| **9. Realized R:R Impact** | BUY R:R = $2.00:1$ nominal.<br>SELL R:R degraded to $(3.0 \text{ATR} + S) / (1.5 \text{ATR} - S)$ in price space. | **Symmetric R:R:** Both BUY and SELL achieve balanced $2.00:1$ market target ratios. | Variable R:R depending on slippage and gap magnitude at fill. |
| **10. Phase 3 Compatibility** | **100% Compatible:**<br>`backend/strategy/deterministic.py` unchanged. | **Incompatible without Authorization:**<br>Requires modifying `deterministic.py:289-293`. | **Severely Incompatible:**<br>Breaks pending bracket order and risk authorization model. |

---

### Architectural Assessment:

#### Why Convention C is Disqualified:
In professional institutional architecture and production FIX protocol / MetaTrader implementations, a pending order or bracket order must specify definitive `StopLoss` and `TakeProfit` price levels prior to order submission. 
- If the stop price is floating until fill, the order is vulnerable to broker disconnects during the fill window.
- Furthermore, Stage 1 Risk Sizing requires an explicit entry price and stop price to evaluate minimum-lot constraints and account capital risk.
- Therefore, **Convention C is architecturally rejected**.

#### The Core Trade-Off: Convention A vs Convention B:
- **Convention A** prioritizes **Phase 3 Rule Immutability** over market symmetry. It accepts that SELL trades have less breathing room than BUY trades.
- **Convention B** prioritizes **Mathematical and Economic Truth** over rule immutability. It restores exact symmetry to the strategy rules, ensuring that a 1.5 ATR stop means 1.5 ATR of market movement for both longs and shorts.

---

## SECTION 2: THE CANONICAL EXECUTION CONTRACT

Regardless of whether Convention A or Convention B is authorized by the user, the execution engine, paper broker, and backtesting simulator must operate under an identical, unified **Canonical Execution Contract**.

```
+-----------------------------------------------------------------------------------+
|                           CANONICAL EXECUTION CONTRACT                            |
+===================================================================================+
|  DIMENSION          | BUY (LONG) POSITION          | SELL (SHORT) POSITION        |
+---------------------+------------------------------+------------------------------+
|  Entry Quote        | ASK Open (Bar T+1)           | BID Open (Bar T+1)           |
|  Entry Slippage     | + 5 points ($0.05 adverse)   | - 5 points ($0.05 adverse)   |
|  Entry Fill Formula | Ask_open + Entry_Slippage    | Bid_open - Entry_Slippage    |
+---------------------+------------------------------+------------------------------+
|  SL Trigger Quote   | BID Bar Low <= P_SL          | ASK Bar High >= P_SL         |
|  SL Intrabar Fill   | P_SL - Exit_Slippage (Bid)   | P_SL + Exit_Slippage (Ask)   |
|  SL Gap Fill        | Bid_open - Slip_ext - Slip_gap| Ask_open + Slip_ext + Slip_gap|
+---------------------+------------------------------+------------------------------+
|  TP Trigger Quote   | BID Bar High >= P_TP         | ASK Bar Low <= P_TP          |
|  TP Intrabar Fill   | P_TP (Limit order, 0 slip)   | P_TP (Limit order, 0 slip)   |
|  TP Gap Fill        | P_TP (Pessimistic limit fill)| P_TP (Pessimistic limit fill)|
+---------------------+------------------------------+------------------------------+
|  Timeout / Liquidation| BID Close - Exit_Slippage  | ASK Close + Exit_Slippage    |
+---------------------+------------------------------+------------------------------+
|  Collision Rule     | SL overrides TP if both touched in the same M1 candle.      |
|  Commission Model   | $5.00 / standard lot round-turn ($0.05 / 0.01 lot) at Open.  |
|  Spread Gatekeeper  | Spread <= 40 points ($0.40) at signal AND at entry fill.    |
|  Staleness Limit    | Max 5 minutes between signal generation and order fill.     |
+-----------------------------------------------------------------------------------+
```

### Detailed Contract Clauses:

1. **Clause 1 — Entry Execution:**
   - Evaluated strictly at the Open quote of the first eligible candle following signal generation ($T+1$).
   - BUY executes at $\text{Ask}_{\text{open}} + \text{Slip}_{\text{entry}}$.
   - SELL executes at $\text{Bid}_{\text{open}} - \text{Slip}_{\text{entry}}$.
   - Adverse entry slippage is fixed at 5 points ($0.05 / oz) under standard liquidity.

2. **Clause 2 — Stop-Loss Trigger & Intrabar Touch:**
   - BUY stop loss triggers if and only if $\text{Bid}_{\text{low}} \le P_{\text{SL}}$.
   - SELL stop loss triggers if and only if $\text{Ask}_{\text{high}} \ge P_{\text{SL}}$.
   - If triggered intrabar (candle opened within the bracket), the stop order converts to an aggressive market order filled at the contractual stop price plus adverse exit slippage:
     - BUY Fill: $P_{\text{fill, SL}} = \text{round}(P_{\text{SL}} - \text{Slip}_{\text{exit}}, 2)$
     - SELL Fill: $P_{\text{fill, SL}} = \text{round}(P_{\text{SL}} + \text{Slip}_{\text{exit}}, 2)$
   - Adverse exit slippage is fixed at 5 points ($0.05 / oz).

3. **Clause 3 — Stop-Loss Gap-Through:**
   - If a market candle opens beyond the stop-loss price:
     - BUY Gap: $\text{Bid}_{\text{open}} < P_{\text{SL}}$. Order fills at $\text{Bid}_{\text{open}} - \text{Slip}_{\text{exit}} - \text{Slip}_{\text{gap}}$.
     - SELL Gap: $\text{Ask}_{\text{open}} > P_{\text{SL}}$. Order fills at $\text{Ask}_{\text{open}} + \text{Slip}_{\text{exit}} + \text{Slip}_{\text{gap}}$.
   - Gap slippage penalty is fixed at 10 points ($0.10 / oz).

4. **Clause 4 — Take-Profit Execution:**
   - BUY take profit triggers when $\text{Bid}_{\text{high}} \ge P_{\text{TP}}$.
   - SELL take profit triggers when $\text{Ask}_{\text{low}} \le P_{\text{TP}}$.
   - Modeled conservatively as a resting limit order: filled exactly at $P_{\text{TP}}$ with zero positive slippage.

5. **Clause 5 — Collision Resolution Invariant:**
   - If both Stop-Loss and Take-Profit conditions are satisfied within the same M1 candle, the simulator **must strictly execute Stop-Loss**. Take-profit credit is disallowed.

6. **Clause 6 — Active Management & Timeout Liquidation:**
   - Emergency liquidations (e.g. 1.5% daily drawdown breach) or session end liquidations execute at the prevailing candle close:
     - BUY closes at $\text{Bid}_{\text{close}} - \text{Slip}_{\text{exit}}$.
     - SELL closes at $\text{Ask}_{\text{close}} + \text{Slip}_{\text{exit}}$.

7. **Clause 7 — Commission Accounting:**
   - Commission is strictly $\$5.00$ per standard round-turn lot ($\$0.05$ per $0.01$ lot).
   - Charged in full at position opening and deducted from account equity.

---

## SECTION 3: SOURCE REMEDIATION PLAN

To eliminate the defects identified in Step 4H-F and enforce the Canonical Execution Contract, code modifications are required across six modules.

We strictly partition these modifications into **Execution Engine Corrections** (which do not affect strategy rules) and **Phase 3 Strategy Modifications** (which require user authorization).

```
+--------------------------------------------------------------------------------+
|                     SYSTEM MODIFICATION DECOMPOSITION                          |
+================================================================================+
|  CATEGORY A: EXECUTION & RISK ENGINE CORRECTIONS (Zero Strategy Rule Impact)   |
|  - backend/broker/paper_broker.py          (Fix SL exit clamping & slippage)   |
|  - backend/backtesting/bid_ask_model.py    (Fix intrabar touch fill modeling)  |
|  - backend/risk/sizing.py                  (Implement Stage 1 Friction Sizing) |
|  - backend/risk/manager.py                 (Add Stage 2 Revalidation Gate)     |
|  - backend/backtesting/engine.py           (Integrate Two-Stage Sizing Flow)   |
+--------------------------------------------------------------------------------+
|  CATEGORY B: STRATEGY RULE MODIFICATION (Requires Explicit User Authorization) |
|  - backend/strategy/deterministic.py       (Convention B: Anchor SELL SL to Ask)|
+--------------------------------------------------------------------------------+
```

### Module 1: `backend/broker/paper_broker.py` (Execution Correction)
- **Defect:** Lines 243 and 251 artificially clamp `exit_price = pos.sl_price` with zero exit slippage and zero gap penalty.
- **Remediation:**
  1. Add configurable execution assumptions (`exit_slippage_points=5.0`, `gap_slippage_points=10.0`).
  2. Implement proper quote-side exit fills:
     ```python
     # Remediated Paper Broker Stop Loss Logic
     if pos.direction == "BUY":
         if quote.bid <= pos.sl_price:
             # Check for gap-through
             if quote.bid < pos.sl_price - 0.20:
                 exit_price = quote.bid - self.assumptions.GAP_SLIPPAGE_POINTS * 0.01
             else:
                 exit_price = pos.sl_price - self.assumptions.EXIT_SLIPPAGE_POINTS * 0.01
             exit_reason = ExitReason.STOP_LOSS
     elif pos.direction == "SELL":
         if quote.ask >= pos.sl_price:
             if quote.ask > pos.sl_price + 0.20:
                 exit_price = quote.ask + self.assumptions.GAP_SLIPPAGE_POINTS * 0.01
             else:
                 exit_price = pos.sl_price + self.assumptions.EXIT_SLIPPAGE_POINTS * 0.01
             exit_reason = ExitReason.STOP_LOSS
     ```

### Module 2: `backend/backtesting/bid_ask_model.py` (Execution Correction)
- **Defect:** Lines 384-385 and 418-419 clamp exit fills to `trade.sl_price +/- exit_slippage_usd`, shielding cash loss from widened exit spreads when Convention A triggers.
- **Remediation:**
  1. Standardize intrabar touch exit fill strictly as contractual stop price plus directional adverse exit slippage:
     - BUY: `fill_exit_price = round(trade.sl_price - exit_slippage_usd, 2)`
     - SELL: `fill_exit_price = round(trade.sl_price + exit_slippage_usd, 2)`
  2. Record the exact intrabar exit quote and spread metrics in telemetry:
     - BUY exit benchmark quote: `bid_bar.low`
     - SELL exit benchmark quote: `ask_bar.high`

### Module 3: `backend/risk/sizing.py` (Risk Engine Correction)
- **Defect:** `SimulationSizingModel.calculate_lots()` computes volume from nominal distance `abs(entry - sl)` only, ignoring spread, slippage, and commission.
- **Remediation:**
  1. Introduce `calculate_friction_adjusted_lots()`:
     ```python
     def calculate_friction_adjusted_lots(
         self,
         account_equity: float,
         entry_price: float,
         stop_loss_price: float,
         direction: str,
         expected_spread_usd: float = 0.25,
         entry_slippage_usd: float = 0.05,
         exit_slippage_usd: float = 0.05,
         commission_per_lot: float = 5.00,
         risk_percentage: float = 0.005,
     ) -> PositionSizingResult:
         # Cash distance per standard lot:
         d_nom = abs(entry_price - stop_loss_price)
         if direction == "BUY":
             price_risk_per_unit = d_nom + expected_spread_usd + entry_slippage_usd + exit_slippage_usd
         else:
             # Under Convention B: includes expected spread
             # Under Convention A: spread paid in breathing room, not cash
             price_risk_per_unit = d_nom + expected_spread_usd + entry_slippage_usd + exit_slippage_usd
             
         risk_per_standard_lot = (price_risk_per_unit * 100.0) + commission_per_lot
         raw_lots = (account_equity * risk_percentage) / risk_per_standard_lot
         floored_lots = math.floor((raw_lots + 1e-9) / self.spec.lot_step) * self.spec.lot_step
         floored_lots = round(floored_lots, 4)
         
         if floored_lots < self.spec.min_lot:
             return PositionSizingResult(is_approved=False, rejection_reason=SizingRejectionReason.MIN_LOT_EXCEEDS_RISK_BUDGET)
     ```

### Module 4: `backend/risk/manager.py` (Risk Engine Correction)
- **Remediation:**
  1. Update `validate_new_trade()` to invoke `calculate_friction_adjusted_lots()`.
  2. Add `validate_pre_fill_risk()` (Stage 2 Gatekeeper) to re-verify that actual candle open spread, entry slippage, and gap do not cause planned cash loss to exceed $0.5\% \times \text{Equity}$.

### Module 5: `backend/backtesting/engine.py` (Backtesting Orchestration)
- **Remediation:**
  1. Update `_evaluate_signal_candidate_bid_ask()` to pass decision spread and dual slippage to the sizing model.
  2. Implement Stage 2 gatekeeper at candle open ($T+1$) before dispatching to `bid_ask_simulator.open_trade()`.

### Module 6: `backend/strategy/deterministic.py` (Phase 3 Strategy Rule Modification)
- **Applicability:** ONLY if Convention B is authorized by the user.
- **Remediation in `backend/strategy/deterministic.py:289-293`:**
  ```python
  # Current Code (Convention A):
  entry = snap_m5.close
  atr = snap_m5.atr_14
  sl = round(entry + (atr_sl_multiplier * atr), 2)
  tp = round(entry - (atr_tp_multiplier * atr), 2)
  
  # Remediated Code (Convention B - Symmetrical Executable-Side):
  # Anchor SELL Stop Loss to Ask quote to guarantee 1.5 ATR breathing room
  ask_entry = round(snap_m5.close + snap_m5_spread_usd, 2)
  atr = snap_m5.atr_14
  sl = round(ask_entry + (atr_sl_multiplier * atr), 2)
  tp = round(snap_m5.close - (atr_tp_multiplier * atr), 2)
  ```

---

## SECTION 4: REQUIRED MATHEMATICAL EXAMPLES

We present the complete numerical comparison across the five required market conditions.

### Baseline Parameters:
- M5 Signal Quote: $\text{Bid} = 2,650.00$
- ATR(14): $\$2.00$ ($200$ points)
- Nominal Stop Distance: $D_{\text{nom}} = 1.5 \times \text{ATR} = \$3.00$ ($300$ points)
- Nominal Take Profit: $D_{\text{TP}} = 3.0 \times \text{ATR} = \$6.00$ ($600$ points)
- Entry Slippage: $\$0.05$ ($5$ points)
- Exit Slippage: $\$0.05$ ($5$ points)
- Gap Slippage: $\$0.10$ ($10$ points)
- Commission: $\$5.00$ / standard lot ($\$0.05$ / $0.01$ lot)
- Risk Budget: $0.5\%$ of equity ($\$5.00$ on $\$1,000$; $\$10.00$ on $\$2,000$; $\$25.00$ on $\$5,000$; $\$50.00$ on $\$10,000$)

---

### Scenario 1: Normal Spread (25 points / $0.25)
- Signal Quote: $\text{Bid} = 2,650.00$, $\text{Ask} = 2,650.25$
- Entry Quote: $\text{Bid} = 2,650.00$, $\text{Ask} = 2,650.25$
- Exit Quote: $\text{Spread} = 0.25$

| Direction | Convention | Signal Quote | Entry Fill | Stop Placement | Stop Trigger Quote | Exit Fill | Market Room ($) | Cash Loss / Lot ($) | $1,000 Tier (Max $5) | $2,000 Tier (Max $10) | $5,000 Tier (Max $25) | $10,000 Tier (Max $50) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **BUY** | **A & B** | 2650.00 / 2650.25 | 2650.30 | 2647.00 | Bid 2647.00 | 2646.95 | **$3.00** | **$340.00** | 0.01L ($3.40) | 0.02L ($6.80) | 0.07L ($23.80) | 0.14L ($47.60) |
| **SELL** | **Conv A** | 2650.00 / 2650.25 | 2649.95 | 2653.00 | Ask 2653.00 | 2653.05 | **$2.75** | **$315.00** | 0.01L ($3.15) | 0.03L ($9.45) | 0.07L ($22.05) | 0.15L ($47.25) |
| **SELL** | **Conv B** | 2650.00 / 2650.25 | 2649.95 | 2653.25 | Ask 2653.25 | 2653.30 | **$3.00** | **$340.00** | 0.01L ($3.40) | 0.02L ($6.80) | 0.07L ($23.80) | 0.14L ($47.60) |

*Key Takeaway:* Under Convention B, BUY and SELL have **identical** $3.00 market room and **identical** $340.00 cash loss per lot. Under Convention A, SELL loses 25 cents ($8.3\%$) of breathing room.

---

### Scenario 2: Wide Spread (80 points / $0.80)
- Signal Quote: $\text{Bid} = 2,650.00$, $\text{Ask} = 2,650.80$
- Entry Quote: $\text{Bid} = 2,650.00$, $\text{Ask} = 2,650.80$

| Direction | Convention | Signal Quote | Entry Fill | Stop Placement | Stop Trigger Quote | Exit Fill | Market Room ($) | Cash Loss / Lot ($) | $1,000 Tier (Max $5) | $2,000 Tier (Max $10) | $5,000 Tier (Max $25) | $10,000 Tier (Max $50) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **BUY** | **A & B** | 2650.00 / 2650.80 | 2650.85 | 2647.00 | Bid 2647.00 | 2646.95 | **$3.00** | **$395.00** | 0.01L ($3.95) | 0.02L ($7.90) | 0.06L ($23.70) | 0.12L ($47.40) |
| **SELL** | **Conv A** | 2650.00 / 2650.80 | 2649.95 | 2653.00 | Ask 2653.00 | 2653.05 | **$2.20** | **$315.00** | 0.01L ($3.15) | 0.03L ($9.45) | 0.07L ($22.05) | 0.15L ($47.25) |
| **SELL** | **Conv B** | 2650.00 / 2650.80 | 2649.95 | 2653.80 | Ask 2653.80 | 2653.85 | **$3.00** | **$395.00** | 0.01L ($3.95) | 0.02L ($7.90) | 0.06L ($23.70) | 0.12L ($47.40) |

*Key Takeaway:* Under Wide Spread, Convention A severely damages SELL trades: market room collapses from $3.00 down to $2.20 ($26.7\%$ reduction). Convention B fully preserves the $3.00 market room.

---

### Scenario 3: Adverse Entry Gap (15 points / $0.15)
- Signal Quote: $\text{Bid} = 2,650.00$, $\text{Ask} = 2,650.25$
- Entry Quote: Gapped adversely by $0.15 at $T+1$ open.
  - BUY opens at $\text{Bid} = 2,650.15$, $\text{Ask} = 2,650.40$
  - SELL opens at $\text{Bid} = 2,649.85$, $\text{Ask} = 2,650.10$

| Direction | Convention | Signal Quote | Entry Fill | Stop Placement | Stop Trigger Quote | Exit Fill | Market Room ($) | Cash Loss / Lot ($) | $1,000 Tier (Max $5) | $2,000 Tier (Max $10) | $5,000 Tier (Max $25) | $10,000 Tier (Max $50) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **BUY** | **A & B** | 2650.00 / 2650.25 | 2650.45 | 2647.00 | Bid 2647.00 | 2646.95 | **$3.15** | **$355.00** | 0.01L ($3.55) | 0.02L ($7.10) | 0.07L ($24.85) | 0.14L ($49.70) |
| **SELL** | **Conv A** | 2650.00 / 2650.25 | 2649.80 | 2653.00 | Ask 2653.00 | 2653.05 | **$2.90** | **$330.00** | 0.01L ($3.30) | 0.03L ($9.90) | 0.07L ($23.10) | 0.15L ($49.50) |
| **SELL** | **Conv B** | 2650.00 / 2650.25 | 2649.80 | 2653.25 | Ask 2653.25 | 2653.30 | **$3.15** | **$355.00** | 0.01L ($3.55) | 0.02L ($7.10) | 0.07L ($24.85) | 0.14L ($49.70) |

*Key Takeaway:* Adverse entry gaps increase cash loss by $\$15.00/\text{lot}$. Convention B keeps BUY and SELL cash loss identical at $\$355.00/\text{lot}$.

---

### Scenario 4: Exit Spread Expansion (25 -> 80 pts and 25 -> 150 pts)
- Signal Quote: $\text{Bid} = 2,650.00$, $\text{Ask} = 2,650.25$
- Entry Quote: $\text{Bid} = 2,650.00$, $\text{Ask} = 2,650.25$
- At Stop Touch: Spread suddenly widens to $80$ pts ($0.80) or $150$ pts ($1.50).

#### Case 4A: Exit Spread Widens to 80 points ($0.80)
| Direction | Convention | Signal Quote | Entry Fill | Stop Placement | Stop Trigger Quote | Exit Fill | Market Room ($) | Cash Loss / Lot ($) | $1,000 Tier (Max $5) | $2,000 Tier (Max $10) | $5,000 Tier (Max $25) | $10,000 Tier (Max $50) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **BUY** | **A & B** | 2650.00 / 2650.25 | 2650.30 | 2647.00 | Bid 2647.00 | 2646.95 | **$3.00** | **$340.00** | 0.01L ($3.40) | 0.02L ($6.80) | 0.07L ($23.80) | 0.14L ($47.60) |
| **SELL** | **Conv A** | 2650.00 / 2650.25 | 2649.95 | 2653.00 | Ask 2653.00 | 2653.05 | **$2.20** | **$315.00** | 0.01L ($3.15) | 0.03L ($9.45) | 0.07L ($22.05) | 0.15L ($47.25) |
| **SELL** | **Conv B** | 2650.00 / 2650.25 | 2649.95 | 2653.25 | Ask 2653.25 | 2653.30 | **$2.45** | **$340.00** | 0.01L ($3.40) | 0.02L ($6.80) | 0.07L ($23.80) | 0.14L ($47.60) |

#### Case 4B: Extreme Exit Spread Expansion to 150 points ($1.50)
| Direction | Convention | Signal Quote | Entry Fill | Stop Placement | Stop Trigger Quote | Exit Fill | Market Room ($) | Cash Loss / Lot ($) | $1,000 Tier (Max $5) | $2,000 Tier (Max $10) | $5,000 Tier (Max $25) | $10,000 Tier (Max $50) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **BUY** | **A & B** | 2650.00 / 2650.25 | 2650.30 | 2647.00 | Bid 2647.00 | 2646.95 | **$3.00** | **$340.00** | 0.01L ($3.40) | 0.02L ($6.80) | 0.07L ($23.80) | 0.14L ($47.60) |
| **SELL** | **Conv A** | 2650.00 / 2650.25 | 2649.95 | 2653.00 | Ask 2653.00 | 2653.05 | **$1.50** | **$315.00** | 0.01L ($3.15) | 0.03L ($9.45) | 0.07L ($22.05) | 0.15L ($47.25) |
| **SELL** | **Conv B** | 2650.00 / 2650.25 | 2649.95 | 2653.25 | Ask 2653.25 | 2653.30 | **$1.75** | **$340.00** | 0.01L ($3.40) | 0.02L ($6.80) | 0.07L ($23.80) | 0.14L ($47.60) |

*Key Takeaway:* Because short stops trigger on Ask, extreme exit spread expansion cuts into underlying market room. Under Convention A, market room collapses to $\$1.50$ (a $50\%$ loss of ATR breathing room!). Convention B preserves $25$ cents more room than Convention A in all expansion states.

---

### Scenario 5: Stop Loss Gap-Through (20 points / $0.20)
- Candle opens beyond the stop loss by $\$0.20$.
- Execution applies contractual open quote plus regular exit slippage ($0.05) plus gap slippage penalty ($0.10).

| Direction | Convention | Signal Quote | Entry Fill | Stop Placement | Stop Trigger Quote | Exit Fill | Market Room ($) | Cash Loss / Lot ($) | $1,000 Tier (Max $5) | $2,000 Tier (Max $10) | $5,000 Tier (Max $25) | $10,000 Tier (Max $50) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **BUY** | **A & B** | 2650.00 / 2650.25 | 2650.30 | 2647.00 | Bid 2646.80 | 2646.65 | **$3.00** | **$370.00** | 0.01L ($3.70) | 0.02L ($7.40) | 0.06L ($22.20) | 0.13L ($48.10) |
| **SELL** | **Conv A** | 2650.00 / 2650.25 | 2649.95 | 2653.00 | Ask 2653.20 | 2653.35 | **$2.75** | **$345.00** | 0.01L ($3.45) | 0.02L ($6.90) | 0.07L ($24.15) | 0.14L ($48.30) |
| **SELL** | **Conv B** | 2650.00 / 2650.25 | 2649.95 | 2653.25 | Ask 2653.45 | 2653.60 | **$3.00** | **$370.00** | 0.01L ($3.70) | 0.02L ($7.40) | 0.06L ($22.20) | 0.13L ($48.10) |

*Key Takeaway:* Under gap-through conditions, total cash loss increases by $\$30.00/\text{lot}$ ($\$20$ gap + $\$10$ gap slippage). Convention B sizes BUY and SELL identically at $\$370.00/\text{lot}$, ensuring zero risk breach across all account tiers.

---

## SECTION 5: FINAL OUTCOME STATEMENT & USER DECISION

### Formal Outcome:
**B. PHASE 3 STRATEGY CHANGE REQUIRED — USER DECISION NEEDED.**

### Engineering Justification:
1. **The Execution Model Defect is Completely Defined:**
   The root cause of the optimistic fill assumptions in `paper_broker.py` and `bid_ask_model.py` is fully diagnosed, and the Canonical Execution Contract is mathematically specified.
2. **The Asymmetry of Convention A is Forensically Documented:**
   Retaining Convention A forces SELL trades to lose $8.3\%$ to $50.0\%$ of their intended ATR breathing room due to anchoring SELL stops to Bid while triggering against Ask.
3. **Convention B Requires Modifying Phase 3 Code:**
   Eliminating this structural flaw requires changing `backend/strategy/deterministic.py:289-293` so that SELL stops are anchored to the Ask close. Under the governing project charter, Phase 3 strategy rules cannot be changed without explicit user authorization.

---

### Actionable User Options:

The user is invited to select one of two explicit implementation paths:

- **OPTION 1 (RECOMMENDED): AUTHORIZE CONVENTION B (SYMMETRIC EXECUTABLE-SIDE)**
  - Authorize updating `backend/strategy/deterministic.py` so that SELL orders anchor stop-loss to `snap_m5_ask.close + 1.5 * ATR`.
  - Authorize implementing the Canonical Execution Contract and Two-Stage Friction-Adjusted Risk Sizing across all engine modules.
  - *Result:* Exact mathematical, geometric, and economic symmetry between BUY and SELL.

- **OPTION 2: RETAIN CONVENTION A (PHASE 3 IMMUTABILITY)**
  - Keep `backend/strategy/deterministic.py` completely untouched.
  - Implement the Canonical Execution Contract and Two-Stage Friction-Adjusted Risk Sizing configured specifically for Convention A's asymmetric mechanics.
  - *Result:* Zero changes to Phase 3 code, but short trades remain subject to reduced market breathing room.

---
*Report published to canonical path `data/historical/research_2024_2025/step4h_final_audit/step4h_g_execution_convention_remediation_design.md`.*  
*Artifact mirror published to `C:\Users\DELL\.gemini\antigravity\brain\65fb5939-4799-42a6-a395-1158aba790a2/subphase_7_4_step4h_g_execution_convention_remediation_design.md`.*  
*Zero source code files were modified. Historical datasets remain immutable. Mandatory stop condition enforced.*
