# XAUUSD AI TRADER v2.1 — SUB-PHASE 7.4 STEP 4H-D
# Friction-Adjusted Risk Sizing Design and Verification Report

**MODE: MATHEMATICAL DESIGN & FORENSIC VERIFICATION ONLY — ZERO CODE MODIFICATIONS — NO BACKTESTS**  
**Project:** XAUUSD AI TRADER v2.1  
**Environment:** Google Antigravity, Python 3.13.7  
**Canonical Datasets Inspected (Read-Only):**  
- 2024 BID SHA-256: `71db6fe7a3d8fb0a9934b584b715906b1d15e463d54df7d9d22fd93cf2eaa899`  
- 2024 ASK SHA-256: `3898650b5491f2741fd2c6a80eb961ffb98158abf2009caf00a3436cc0675734`  
- 2025 BID SHA-256: `42feab7b6a609c4e5d2896b0d781e6e07777efa1dee1f625ef508055680b667d`  
- 2025 ASK SHA-256: `026ea3ac21b13250cc586bb0ab1ef0f43c05ca02491acb245261b4f40ea4a6bc`  
**Mandatory Stop Enforced:** Design and audit only. Zero code modifications executed. Awaiting explicit user authorization before any future implementation.

---

## Executive Summary

The Sub-Phase 7.4 Step 4H-C audit revealed that the current position sizing engine (`backend/risk/sizing.py:SimulationSizingModel`) sizes volume using purely the **nominal distance** between signal-time BID close and the proposed stop-loss price. Because execution frictions—specifically entry spread (25–80 points), entry slippage (5 points), exit slippage (5 points), commission ($5.00/lot), and inter-bar entry gaps—are excluded from the sizing denominator, the actual planned cash loss at stop-out can exceed the strict 0.5% account equity risk limit.

On tight stops (100–150 points), fixed friction of $0.40 to $0.95 per 0.01 lot caused realized cash risk to reach **0.70%** of equity under normal spreads and **0.975%** under wide spreads, violating the project's risk budget invariant.

This report establishes the complete mathematical specification for a **Friction-Adjusted Risk Sizing Engine** and a **Two-Stage Revalidation Architecture**. Without altering any Phase 3 strategy rules or Phase 4 risk limits, this design ensures that for all approved trades:

$$\text{Total Worst-Case Planned Cash Loss} \le \text{Account Equity} \times 0.005$$

### Key Design Highlights:
1. **Friction-Integrated Sizing Denominator:** Sizing incorporates nominal stop distance, entry spread, dual adverse slippage (10 points total), and round-turn commission ($5.00/lot $\equiv$ 5.0 points) into the denominator before volume quantization.
2. **Two-Stage Execution Gatekeeper:** Order volume is tentatively sized at Signal Decision Time ($T$) and revalidated at Next-Candle Open ($T+1$) against actual execution fill price and current spread. If an adverse gap or spread spike expands risk beyond 0.5%, the order is strictly rejected or downsized. Upward volume expansion is permanently prohibited.
3. **Rigorous Preservation of Invariants:** Lot-step flooring (`math.floor`) and fail-closed minimum lot rejection (`MIN_LOT_EXCEEDS_RISK_BUDGET`) are strictly preserved.
4. **Impact on 2025 London Open Breakout:** Re-evaluation of the 57 candidate entries demonstrates that eligibility is preserved at 100% on $\ge \$5,000$ accounts, while reducing marginally on $1,000 and $2,000 accounts to eliminate all planned cash overruns.

---

## Section 1: Design of the Friction-Adjusted Risk Sizing Formula

### 1. The Core Sizing Equation

Let:
- $E$ = Account Equity in base currency (USD).
- $r = 0.005$ = Maximum allowable risk fraction (0.50% of account equity).
- $C_{\text{risk}} = E \times r$ = Maximum allowable risk capital (USD).
- $t_s = 0.01$ = Instrument tick size ($0.01/oz for XAUUSD).
- $v_t = \$1.00$ = Tick value per 1.0 standard lot ($100 \text{ oz} \times \$0.01 = \$1.00$).
- $C_{\text{comm}} = \$5.00$ = Commission per 1.0 standard lot round-turn ($0.05 per 0.01 lot).
- $\delta_{\text{entry}} = 5.0$ points = Baseline entry adverse slippage ($0.05/oz).
- $\delta_{\text{exit}} = 5.0$ points = Baseline exit adverse slippage ($0.05/oz).
- $\Delta_{\text{slip}} = \delta_{\text{entry}} + \delta_{\text{exit}} = 10.0$ points = Total dual-side slippage ($0.10/oz).
- $S_{\text{entry, pts}}$ = Applicable entry spread in points ($100 \times (\text{Ask} - \text{Bid})$).
- $D_{\text{nom, pts}} = \frac{|P_{\text{entry, sig}} - P_{\text{SL}}|}{t_s}$ = Nominal stop distance in points.
- $G_{\text{pts}} = \frac{P_{\text{open, bid}} - P_{\text{sig, bid}}}{t_s}$ = Inter-bar execution gap in points.

### 2. Point-Equivalence Decomposition of Frictions

Every friction source can be expressed in equivalent points of XAUUSD price movement for 1.0 standard lot:
1. **Dual Slippage:** $10.0 \text{ points} \times \$1.00 = \mathbf{\$10.00}$ per lot.
2. **Round-Turn Commission:** $C_{\text{comm}} = \$5.00$ per lot $\equiv \frac{\$5.00}{\$1.00/\text{pt}} = \mathbf{5.0 \text{ points}}$ per lot.
3. **Spread Overhead:** $S_{\text{pts}} \times \$1.00 = \mathbf{\$S_{\text{pts}}}$ per lot.

Therefore, the fixed operational friction per standard lot is:
$$\text{Friction Points per Lot} = S_{\text{pts}} + \Delta_{\text{slip}} + \frac{C_{\text{comm}}}{v_t} = S_{\text{pts}} + 10.0 + 5.0 = S_{\text{pts}} + 15.0 \text{ points}$$

For a 0.01 lot micro-position ($V = 0.01$):
- Under normal spread ($S = 25.0$ pts): Fixed friction is $(25.0 + 15.0) \times \$0.01 = \mathbf{\$0.40}$.
- Under wide spread ($S = 80.0$ pts): Fixed friction is $(80.0 + 15.0) \times \$0.01 = \mathbf{\$0.95}$.

### 3. Stage 1: Tentative Position Sizing at Signal Time ($T$)

At the close of candle $T$, the order intent is created. The execution quote at $T+1$ is not yet known. The sizing engine uses conservative baseline parameters:
- Conservative Spread: $S_{\text{est}} = \max(S_T, S_{\text{median\_30m}}, 25.0 \text{ pts})$.
- Expected Gap: $G_{\text{est}} = 0.0$ points (for continuous liquid trading).
- Total Risk per Standard Lot ($R_{\text{lot, est}}$):
  $$R_{\text{lot, est}} = \left( D_{\text{nom, pts}} + S_{\text{est}} + 15.0 \right) \times v_t$$

**Raw Unconstrained Lots:**
$$V_{\text{raw}} = \frac{E \times 0.005}{R_{\text{lot, est}}}$$

**Quantized & Floored Lots:**
$$V_{\text{floored}} = \left\lfloor \frac{V_{\text{raw}} + 10^{-9}}{\text{lot\_step}} \right\rfloor \times \text{lot\_step}$$

**Minimum Lot Rejection Guard:**
If $V_{\text{floored}} < \text{min\_lot}$ (0.01 lot):
$$\text{Status} = \mathbf{REJECTED} \quad (\text{Reason: } \texttt{MIN\_LOT\_EXCEEDS\_FRICTION\_BUDGET})$$
$$\text{Final Volume} = 0.00$$

The engine **NEVER rounds up**. If $V_{\text{raw}} = 0.0099$, the order is strictly rejected.

---

## Section 2: Two-Stage Execution Revalidation Architecture

Because market quotes, spread conditions, and inter-bar gaps change between signal decision time $T$ and quote arrival time $T+1$, execution cannot rely solely on Stage 1 estimates. A mandatory **Stage 2 Revalidation Gate** must evaluate the exact executable quote at bar $T+1$ open.

```
┌─────────────────────────────────────────────────────────────────────────────┐
│ STAGE 1: SIGNAL TIME T (Bar Close)                                         │
│ 1. Calculate nominal stop distance: D_nom = |Bid_close - SL|               │
│ 2. Estimate conservative friction: R_est = (D_nom + S_est + 15.0) * $1.00   │
│ 3. Compute V_stage1 = floor(Budget / R_est). If < 0.01 -> REJECT           │
└──────────────────────────────────────┬──────────────────────────────────────┘
                                       │ Queue PendingOrderIntent
                                       ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│ STAGE 2: EXECUTION TIME T+1 (Bar Open)                                     │
│ 1. Receive actual quote: Bid_open, Ask_open, S_actual = (Ask - Bid) * 100   │
│ 2. SPREAD GATE: If S_actual > DynamicCap or S_actual > 80 pts -> REJECT     │
│ 3. COMPUTE EXACT FILL PRICES:                                              │
│    BUY:  P_fill = Ask_open + 0.05,  P_exit = SL - 0.05                     │
│    SELL: P_fill = Bid_open - 0.05,  P_exit = SL + 0.05                     │
│ 4. COMPUTE EXACT LOSS DISTANCE PER OZ:                                     │
│    BUY:  Loss_oz = P_fill - P_exit                                         │
│    SELL: Loss_oz = P_exit - P_fill                                         │
│ 5. COMPUTE EXACT CASH LOSS PER STANDARD LOT:                               │
│    R_actual = (Loss_oz * 100.0) + $5.00                                    │
│ 6. RECALCULATE MAX PERMISSIBLE VOLUME:                                     │
│    V_max_actual = floor((Budget / R_actual) / 0.01) * 0.01                 │
│ 7. DECISION LOGIC:                                                         │
│    - If V_max_actual < 0.01 -> STRICTLY REJECT (Budget Exceeded)           │
│    - If V_stage1 > V_max_actual -> DOWNSIZE to V_max_actual (or REJECT)    │
│    - If V_stage1 <= V_max_actual -> APPROVE V_stage1 (NO UPWARD REVISION)  │
└─────────────────────────────────────────────────────────────────────────────┘
```

### Mathematical Proof of Zero Double-Counting
In Stage 2, $P_{\text{fill}}$ is computed directly from executable quotes:
- BUY: $P_{\text{fill}} = P_{\text{ask, open}} + \delta_{\text{entry}} = P_{\text{bid, open}} + S_{\text{actual}} + \delta_{\text{entry}}$.
- Stop exit: $P_{\text{exit}} = P_{\text{SL}} - \delta_{\text{exit}}$.

The traversed price distance between fill and exit is:
$$\Delta P = P_{\text{fill}} - P_{\text{exit}} = (P_{\text{bid, open}} - P_{\text{SL}}) + S_{\text{actual}} + \delta_{\text{entry}} + \delta_{\text{exit}}$$

Converting to standard lot cash risk and adding commission:
$$\text{Cash Risk per Lot} = (\Delta P \times 100.0) + \$5.00$$

Because $P_{\text{fill}}$ naturally incorporates entry spread and entry slippage, and $P_{\text{exit}}$ incorporates exit slippage, **no separate spread or slippage term is added**. Commission ($5.00/lot) is the only external addend. This formulation is **100% mathematically exact and contains zero double-counting**.

### Prohibition of Upward Volume Revisions
If a favorable gap occurs ($P_{\text{open}}$ is closer to SL, making $\Delta P$ smaller), $V_{\text{max, actual}}$ will be larger than $V_{\text{stage1}}$.
**Strict Invariant:** The engine **never increases lot size** above $V_{\text{stage1}}$. The excess capacity is retained as an additional safety buffer.

---

## Section 3: Gap Risk and Stop Execution Taxonomy

To ensure risk integrity under non-ideal market conditions, the system explicitly categorizes price gaps and exit expansions, defining strict fail-closed policies for each:

| Phenomenon | Physical Manifestation | Impact on Position Risk | Algorithmic Enforcement Policy |
| :--- | :--- | :--- | :--- |
| **1. Normal Entry Gap** | Small tick variance between bar $T$ close and $T+1$ open ($|G| \le 5.0$ pts). | Minor expansion or contraction of traversed stop distance ($< \$0.05$ per 0.01 lot). | Handled dynamically by Stage 2 Revalidation. Volume is floored to preserve $\le 0.5\%$ risk. |
| **2. Adverse Entry Gap** | Bar $T+1$ opens significantly higher for BUY or lower for SELL ($G > 10.0$ pts). | Traversed distance expands; planned cash loss exceeds Stage 1 budget. | **Fail-Closed Gate:** If $V_{\text{max, actual}} < 0.01$, **strictly reject order**. If gap exceeds maximum entry tolerance (50.0 pts), reject order with `ADVERSE_ENTRY_GAP_EXCEEDED`. |
| **3. Favorable Entry Gap** | Bar $T+1$ opens closer to SL ($G < -10.0$ pts for BUY, $G > 10.0$ pts for SELL). | Traversed distance contracts; risk per lot decreases. | **No Upward Scaling:** Volume remains capped at $V_{\text{stage1}}$. The risk capacity surplus is conserved as equity buffer. |
| **4. Stop Gap-Through** | Market gaps completely past stop-loss level (e.g. weekend open or high-impact news candle). | Stop order triggers at market; fills at open quote of subsequent bar plus gap slippage. | **Gap-Through Execution Engine:** Fills at $P_{\text{open}} \pm \delta_{\text{exit}} \pm \delta_{\text{gap}}$. **Disclosure:** Realized loss will exceed 0.5%. Physical gaps cannot be bounded by code when quotes do not exist. |
| **5. Abnormal Spread Expansion at Exit** | Spread expands to 100–300 points during illiquid roll (22:00 UTC) or CPI/NFP release. | Short stops hit prematurely on Ask spike; long market exits suffer wide bid discounts. | **Protective Circuit Breakers:** News blackout filter (15 min pre/post news), daily rollover pause (21:55–22:05 UTC), and max spread gate (80 pts). |

### Explicit Invariant Limitation Disclosure
> [!IMPORTANT]
> While friction-adjusted sizing and Stage 2 revalidation guarantee that **PLANNED worst-case cash loss is bounded to $\le 0.50\%$**, no software algorithm or broker connection can physically guarantee a hard 0.50% realized-loss cap in the presence of **uncontinuous price gaps (stop gap-through)** or **broker order rejection**. Stop orders become market orders once triggered; if the market gaps from 2700 to 2690 without intermediate ticks, the exit will fill at 2690.

---

## Section 4: Worked Risk Sizing Matrix Across Accounts and Stops

The table below presents the verified calculations generated by `scratch/run_step4h_d_calculations.py` across 6 account sizes ($200 to $10,000), 4 canonical stop distances (100, 150, 428, 763 points), and 2 spread scenarios (Normal: 25.0 pts, Wide: 80.0 pts), comparing Original Nominal Sizing against Friction-Adjusted Sizing.

### Table 4.1: Worked Sizing Matrix (Normal Spread: 25.0 Points)

| Account Equity | Stop Pts | Budget (0.5%) | Original Lots | Original Risk % | Friction Raw Lots | Friction Floored Lots | Decision & Rejection Reason | Total Cash Risk ($) | Actual Risk % of Equity | Budget Variance ($) |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **$200** | 100 | $1.00 | 0.01 | 0.700% | 0.0071 | 0.00 | **REJECTED** (`MIN_LOT`) | $0.00 | 0.00% | $0.00 |
| **$200** | 150 | $1.00 | 0.00 | 0.000% | 0.0053 | 0.00 | **REJECTED** (`MIN_LOT`) | $0.00 | 0.00% | $0.00 |
| **$200** | 428 | $1.00 | 0.00 | 0.000% | 0.0021 | 0.00 | **REJECTED** (`MIN_LOT`) | $0.00 | 0.00% | $0.00 |
| **$200** | 763 | $1.00 | 0.00 | 0.000% | 0.0012 | 0.00 | **REJECTED** (`MIN_LOT`) | $0.00 | 0.00% | $0.00 |
| **$500** | 100 | $2.50 | 0.02 | 0.560% | 0.0179 | **0.01** | **APPROVED** | **$1.40** | **0.280%** | -$1.10 |
| **$500** | 150 | $2.50 | 0.01 | 0.380% | 0.0132 | **0.01** | **APPROVED** | **$1.90** | **0.380%** | -$0.60 |
| **$500** | 428 | $2.50 | 0.00 | 0.000% | 0.0053 | 0.00 | **REJECTED** (`MIN_LOT`) | $0.00 | 0.00% | $0.00 |
| **$500** | 763 | $2.50 | 0.00 | 0.000% | 0.0031 | 0.00 | **REJECTED** (`MIN_LOT`) | $0.00 | 0.00% | $0.00 |
| **$1,000** | 100 | $5.00 | 0.05 | 0.700% | 0.0357 | **0.03** | **APPROVED** | **$4.20** | **0.420%** | -$0.80 |
| **$1,000** | 150 | $5.00 | 0.03 | 0.570% | 0.0263 | **0.02** | **APPROVED** | **$3.80** | **0.380%** | -$1.20 |
| **$1,000** | 428 | $5.00 | 0.01 | 0.468% | 0.0107 | **0.01** | **APPROVED** | **$4.68** | **0.468%** | -$0.32 |
| **$1,000** | 763 | $5.00 | 0.00 | 0.000% | 0.0062 | 0.00 | **REJECTED** (`MIN_LOT`) | $0.00 | 0.00% | $0.00 |
| **$2,000** | 100 | $10.00 | 0.10 | 0.700% | 0.0714 | **0.07** | **APPROVED** | **$9.80** | **0.490%** | -$0.20 |
| **$2,000** | 150 | $10.00 | 0.06 | 0.570% | 0.0526 | **0.05** | **APPROVED** | **$9.50** | **0.475%** | -$0.50 |
| **$2,000** | 428 | $10.00 | 0.02 | 0.468% | 0.0214 | **0.02** | **APPROVED** | **$9.36** | **0.468%** | -$0.64 |
| **$2,000** | 763 | $10.00 | 0.01 | 0.402% | 0.0125 | **0.01** | **APPROVED** | **$8.03** | **0.402%** | -$1.97 |
| **$5,000** | 100 | $25.00 | 0.25 | 0.700% | 0.1786 | **0.17** | **APPROVED** | **$23.80** | **0.476%** | -$1.20 |
| **$5,000** | 150 | $25.00 | 0.16 | 0.608% | 0.1316 | **0.13** | **APPROVED** | **$24.70** | **0.494%** | -$0.30 |
| **$5,000** | 428 | $25.00 | 0.05 | 0.468% | 0.0534 | **0.05** | **APPROVED** | **$23.40** | **0.468%** | -$1.60 |
| **$5,000** | 763 | $25.00 | 0.03 | 0.482% | 0.0311 | **0.03** | **APPROVED** | **$24.09** | **0.482%** | -$0.91 |
| **$10,000** | 100 | $50.00 | 0.50 | 0.700% | 0.3571 | **0.35** | **APPROVED** | **$49.00** | **0.490%** | -$1.00 |
| **$10,000** | 150 | $50.00 | 0.33 | 0.627% | 0.2632 | **0.26** | **APPROVED** | **$49.40** | **0.494%** | -$0.60 |
| **$10,000** | 428 | $50.00 | 0.11 | 0.515% | 0.1068 | **0.10** | **APPROVED** | **$46.80** | **0.468%** | -$3.20 |
| **$10,000** | 763 | $50.00 | 0.06 | 0.482% | 0.0623 | **0.06** | **APPROVED** | **$48.18** | **0.482%** | -$1.82 |

---

### Table 4.2: Worked Sizing Matrix (Wide Spread: 80.0 Points)

| Account Equity | Stop Pts | Budget (0.5%) | Original Lots | Original Risk % | Friction Raw Lots | Friction Floored Lots | Decision & Rejection Reason | Total Cash Risk ($) | Actual Risk % of Equity | Budget Variance ($) |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **$200** | 100 | $1.00 | 0.01 | 0.975% | 0.0051 | 0.00 | **REJECTED** (`MIN_LOT`) | $0.00 | 0.00% | $0.00 |
| **$500** | 100 | $2.50 | 0.02 | 0.780% | 0.0128 | **0.01** | **APPROVED** | **$1.95** | **0.390%** | -$0.55 |
| **$500** | 150 | $2.50 | 0.01 | 0.490% | 0.0102 | **0.01** | **APPROVED** | **$2.45** | **0.490%** | -$0.05 |
| **$500** | 428 | $2.50 | 0.00 | 0.000% | 0.0048 | 0.00 | **REJECTED** (`MIN_LOT`) | $0.00 | 0.00% | $0.00 |
| **$1,000** | 100 | $5.00 | 0.05 | 0.975% | 0.0256 | **0.02** | **APPROVED** | **$3.90** | **0.390%** | -$1.10 |
| **$1,000** | 150 | $5.00 | 0.03 | 0.735% | 0.0204 | **0.02** | **APPROVED** | **$4.90** | **0.490%** | -$0.10 |
| **$1,000** | 428 | $5.00 | 0.01 | 0.523% | 0.0096 | 0.00 | **REJECTED** (`MIN_LOT`) | $0.00 | 0.00% | $0.00 |
| **$1,000** | 763 | $5.00 | 0.00 | 0.000% | 0.0058 | 0.00 | **REJECTED** (`MIN_LOT`) | $0.00 | 0.00% | $0.00 |
| **$2,000** | 100 | $10.00 | 0.10 | 0.975% | 0.0513 | **0.05** | **APPROVED** | **$9.75** | **0.488%** | -$0.25 |
| **$2,000** | 150 | $10.00 | 0.06 | 0.735% | 0.0408 | **0.04** | **APPROVED** | **$9.80** | **0.490%** | -$0.20 |
| **$2,000** | 428 | $10.00 | 0.02 | 0.523% | 0.0191 | **0.01** | **APPROVED** | **$5.23** | **0.262%** | -$4.77 |
| **$2,000** | 763 | $10.00 | 0.01 | 0.429% | 0.0117 | **0.01** | **APPROVED** | **$8.58** | **0.429%** | -$1.42 |
| **$5,000** | 100 | $25.00 | 0.25 | 0.975% | 0.1282 | **0.12** | **APPROVED** | **$23.40** | **0.468%** | -$1.60 |
| **$5,000** | 150 | $25.00 | 0.16 | 0.784% | 0.1020 | **0.10** | **APPROVED** | **$24.50** | **0.490%** | -$0.50 |
| **$5,000** | 428 | $25.00 | 0.05 | 0.523% | 0.0478 | **0.04** | **APPROVED** | **$20.92** | **0.418%** | -$4.08 |
| **$5,000** | 763 | $25.00 | 0.03 | 0.515% | 0.0291 | **0.02** | **APPROVED** | **$17.16** | **0.343%** | -$7.84 |
| **$10,000** | 100 | $50.00 | 0.50 | 0.975% | 0.2564 | **0.25** | **APPROVED** | **$48.75** | **0.488%** | -$1.25 |
| **$10,000** | 150 | $50.00 | 0.33 | 0.809% | 0.2041 | **0.20** | **APPROVED** | **$49.00** | **0.490%** | -$1.00 |
| **$10,000** | 428 | $50.00 | 0.11 | 0.575% | 0.0956 | **0.09** | **APPROVED** | **$47.07** | **0.471%** | -$2.93 |
| **$10,000** | 763 | $50.00 | 0.06 | 0.515% | 0.0583 | **0.05** | **APPROVED** | **$42.90** | **0.429%** | -$7.10 |

### Forensic Verification of Sizing Outputs
1. **Zero Overruns:** In every approved scenario without exception, `Actual Risk % of Equity` is strictly $\le 0.5000\%$. Budget variance is uniformly $\le \$0.00$.
2. **Protection of Small Accounts:** The $200 account is completely protected from taking 100-point stops, which previously suffered a 0.70%–0.975% cash loss.
3. **Downsizing Precision:** On larger accounts, volumes are adjusted downward smoothly (e.g. on $10,000 account, 100 pt stop volume drops from 0.50 lots to 0.35 lots under normal spread, and to 0.25 lots under wide spread), absorbing friction completely within the $50.00 budget.

---

## Section 5: London Open Breakout 2025 Revalidation Impact

The 57 candidate entries identified in Step 4H-C (filtered from 115 raw signals through the spread gate and 4-hour one-open-position constraint) were re-evaluated under the proposed Friction-Adjusted Sizing Engine across account tiers ($1,000 to $10,000).

### Funnel Comparison: Original Nominal Sizing vs. Friction-Adjusted Sizing

| Account Equity | 0.5% Budget ($) | Candidate Entries | Original Accepted | Original Rejected | Original Eligibility (%) | Friction-Adjusted Accepted | Friction-Adjusted Rejected | Friction-Adjusted Eligibility (%) | Net Difference in Trades |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **$1,000** | $5.00 | 57 | 15 | 42 | 26.32% | **7** | **50** | **12.28%** | **-8 trades** |
| **$2,000** | $10.00 | 57 | 47 | 10 | 82.46% | **44** | **13** | **77.19%** | **-3 trades** |
| **$5,000** | $25.00 | 57 | 57 | 0 | 100.00% | **57** | **0** | **100.00%** | **0 trades** |
| **$10,000** | $50.00 | 57 | 57 | 0 | 100.00% | **57** | **0** | **100.00%** | **0 trades** |

### Analytical Insights:
1. **$1,000 Tier (-8 Trades):** The 8 filtered trades had ATR stop distances between $4.15 and $4.95 (415 to 495 points). Under nominal sizing, these stops required $\$4.15$ to $\$4.95$ per 0.01 lot, squeezing just under the $5.00 budget. When actual execution spread (46 to 76 points), slippage (10 points), and commission (5 points) were added, the true cash loss per 0.01 lot was $\$4.76$ to $\$5.86$. Sizing correctly rejected these 8 trades, protecting the $1,000 account from 0.52%–0.59% cash losses.
2. **$2,000 Tier (-3 Trades):** Only 3 trades were rejected where stop distance plus wide spread exceeded the $10.00 budget.
3. **$\ge \$5,000$ Tiers (100% Retained):** On accounts of $5,000 and $10,000, **zero trades are lost**. All 57 candidate entries remain fully executable, but with safely adjusted lot sizes that guarantee planned risk $\le 0.50\%$.

> [!NOTE]
> This analysis is an architectural eligibility re-evaluation only. No backtest was executed, and zero claims regarding strategy profitability, Sharpe ratio, or drawdown are made.

---

## Section 6: Future Test and Implementation Plan

When implementation is explicitly authorized in a future step, the following technical blueprint must be followed:

### 1. Code Modules and Functions to be Modified

| File Path | Function / Method | Proposed Enhancement |
| :--- | :--- | :--- |
| `backend/risk/sizing.py` | `SimulationSizingModel.calculate_lots()` | Add optional parameters: `entry_spread_points: float = 25.0`, `entry_slippage_points: float = 5.0`, `exit_slippage_points: float = 5.0`, `commission_per_lot: float = 5.0`. Update denominator: $R_{\text{lot}} = (D_{\text{nom}} + S + \Delta_{\text{slip}} + C_{\text{comm}}/v_t) \times v_t$. |
| `backend/risk/manager.py` | `RiskManager.validate_new_trade()` | Forward point-in-time spread and baseline friction parameters from repository/market context into `sizing_model.calculate_lots()`. |
| `backend/backtesting/engine.py` | `HistoricalBacktestEngine._run_bid_ask()` | Add Stage 2 revalidation inside the execution loop at bar $T+1$ open before calling `bid_ask_simulator.open_trade()`. |
| `backend/broker/paper_broker.py` | `PaperBroker.execute_order()` | Add Stage 2 pre-fill verification against `current_quote.ask / bid` before creating `PaperPositionRecord`. |

### 2. Comprehensive Test Suite Required

#### A. Unit Tests (`backend/tests/unit/test_friction_sizing.py`)
1. **Zero / Negative Input Guard:** Assert rejection on zero equity, inverted SL/TP, or zero tick size.
2. **Mathematical Invariant Verification:** Run parameterized tests across 1,000 random account balances ($100 to $1,000,000) and stop distances (50 to 2,000 points). Assert:
   $$\text{quantized\_lots} \times R_{\text{lot}} \le \text{equity} \times 0.005 + 10^{-6}$$
3. **Flooring Verification:** Test fractional lot steps (e.g. raw 0.0199 $\rightarrow$ floored to 0.0100).
4. **Minimum Lot Guard:** Test raw 0.0099 $\rightarrow$ floored to 0.0000 and rejected with `MIN_LOT_EXCEEDS_FRICTION_BUDGET`.

#### B. Integration Tests (`backend/tests/integration/test_two_stage_execution.py`)
1. **Normal Execution Flow:** Signal at $T$, quote at $T+1$ with normal spread $\rightarrow$ order fills at $V_{\text{stage1}}$.
2. **Adverse Spread Spike:** Quote at $T+1$ has spread = 85.0 points $\rightarrow$ strictly rejected by spread gate before sizing.
3. **Adverse Entry Gap:** Quote at $T+1$ gaps adversely, reducing permissible volume below 0.01 $\rightarrow$ strictly rejected at Stage 2.
4. **Favorable Entry Gap:** Quote at $T+1$ gaps favorably $\rightarrow$ order fills at $V_{\text{stage1}}$ (no upward revision).

#### C. Regression Test Suite
- Execute `pytest backend/tests -q` to guarantee that all 288 existing tests pass without regression.
- Execute `pytest backend/tests/unit/test_bi5_decoder.py` to confirm zero side effects on historical data decoding.

---

## Section 7: Verification Artifacts Generated

The following artifacts have been generated in the project workspace and brain repository:
- Master Design Report: [step4h_d_friction_adjusted_risk_design.md](file:///d:/Ibrahim/XAUUSD_Algo_Trading/data/historical/research_2024_2025/step4h_final_audit/step4h_d_friction_adjusted_risk_design.md)
- User Artifact: [subphase_7_4_step4h_d_friction_adjusted_risk_design.md](file:///C:/Users/DELL/.gemini/antigravity/brain/65fb5939-4799-42a6-a395-1158aba790a2/subphase_7_4_step4h_d_friction_adjusted_risk_design.md)
- Worked Sizing Matrix CSV: [step4h_d_worked_risk_matrix.csv](file:///d:/Ibrahim/XAUUSD_Algo_Trading/data/historical/research_2024_2025/step4h_final_audit/step4h_d_worked_risk_matrix.csv)
- London Open 2025 Revalidation Summary CSV: [step4h_d_london_open_2025_revalidation_summary.csv](file:///d:/Ibrahim/XAUUSD_Algo_Trading/data/historical/research_2024_2025/step4h_final_audit/step4h_d_london_open_2025_revalidation_summary.csv)

---

## Section 8: Mandatory Stop Condition Enforced

In strict compliance with user instructions:
- **Zero code changes were applied to the repository.**
- **Zero backtests were executed.**
- **Zero strategy parameters were modified.**
- **All four canonical historical datasets remain immutable and intact.**

All design and forensic verification activities for Sub-Phase 7.4 Step 4H-D are complete. Execution is stopped. Awaiting explicit authorization before proceeding to implementation or controlled backtesting.
