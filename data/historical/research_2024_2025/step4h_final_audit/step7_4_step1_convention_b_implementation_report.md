# SUB-PHASE 7.4 STEP 1: CONVENTION B STRATEGY & FRICTION-ADJUSTED RISK SIZING IMPLEMENTATION REPORT
**Mode: IMPLEMENTATION & VERIFICATION ONLY — ZERO BACKTESTS — ZERO UNRELATED CHANGES**  
**Project:** XAUUSD AI TRADER v2.1  
**Environment:** Google Antigravity | Python 3.13.7 | Windows  
**Status:** COMPLETE & 100% REGRESSION-FREE  
**Author:** Quantitative Trading & Systems Architecture Team  
**Date:** 2026-11-27  

---

## 1. EXECUTIVE SUMMARY & OBJECTIVE

Following explicit user authorization based on the approved forensic design in **Step 4H-H**, this implementation step delivers:
1. **Convention B (Symmetric Executable-Side Stop Loss Model)** in `backend/strategy/deterministic.py`.
2. **Two-Stage Friction-Adjusted Risk Sizing** in `backend/risk/sizing.py` and `backend/risk/manager.py`.
3. **Comprehensive Test Suite** with 11 new focused unit tests, passing cleanly alongside the existing 20 risk/strategy unit tests (31 passed) and the full project test suite (299 passed).

---

## 2. SOURCE-LEVEL IMPLEMENTATION DETAILS

### 2.1. Convention B Implementation (`backend/strategy/deterministic.py`)
- **BUY Stop & Target:** Unchanged.
  - Entry: `snap_m5.close` (Bid close).
  - Stop Loss: `round(entry - (atr_sl_multiplier * atr), 2)` (Bid-anchored).
  - Take Profit: `round(entry + (atr_tp_multiplier * atr), 2)` (Bid-anchored).
- **SELL Stop & Target:**
  - Entry: `snap_m5.close` (Bid close).
  - Stop Loss: **Anchored to Ask quote** (`round(ask_entry + (atr_sl_multiplier * atr), 2)`).
    ```python
    ask_entry = ask_close if ask_close is not None else (
        round(entry + signal_spread_usd, 2) if signal_spread_usd > 0.0 else entry
    )
    sl = round(ask_entry + (atr_sl_multiplier * atr), 2)
    ```
  - Take Profit: **Unchanged** (`round(entry - (atr_tp_multiplier * atr), 2)`, Bid-anchored).
- **Point-in-Time Integrity:** Uses point-in-time `signal_spread_usd` or `ask_close` from completed M5 candle snapshots without lookahead.

---

### 2.2. Friction-Adjusted Position Sizing (`backend/risk/sizing.py`)
Implemented `calculate_friction_adjusted_lots` and enhanced `calculate_lots` to incorporate:
- Nominal stop distance ($D_{\text{nom}} = 1.5 \times \text{ATR}$).
- Signal-time spread ($S_{\text{sig}}$).
- Entry gap ($\Delta P_{\text{gap}}$).
- Entry slippage ($\text{Slip}_{\text{ent}} = \$0.05$).
- Exit slippage ($\text{Slip}_{\text{ext}} = \$0.05$).
- Round-turn commission ($C = \$5.00$ per standard lot).

#### Prevention of Double-Counting:
Under Convention B, $P_{\text{SL, SELL}} = \text{Ask}_{\text{sig}} + D_{\text{nom}} = \text{Bid}_{\text{sig}} + S_{\text{sig}} + D_{\text{nom}}$.  
The difference between Bid close entry and Ask SL already equals $D_{\text{nom}} + S_{\text{sig}}$. The engine extracts $D_{\text{nom}}$ to guarantee that spread is accounted for **exactly once** for both BUY and SELL:
$$\mathbf{\text{Cash Risk per Standard Lot} = 100 \times [D_{\text{nom}} + S_{\text{sig}} + \Delta P_{\text{gap}} + \text{Slip}_{\text{ent}} + \text{Slip}_{\text{ext}}] + \text{Commission}}$$

---

### 2.3. Stage 2 Pre-Fill Risk Revalidation (`backend/risk/sizing.py` & `backend/risk/manager.py`)
Implemented `revalidate_risk_at_fill` in `SimulationSizingModel` and exposed it via `RiskManager.revalidate_pre_fill_risk`:
1. Evaluates actual prevailing candle open quote immediately before simulated fill.
2. Computes actual estimated cash loss per lot:
   - BUY: $\text{Actual Price Loss} = (\text{Ask}_{\text{open}} + \text{Slip}_{\text{ent}}) - (P_{\text{SL}} - \text{Slip}_{\text{ext}})$
   - SELL: $\text{Actual Price Loss} = (P_{\text{SL}} + \text{Slip}_{\text{ext}}) - (\text{Bid}_{\text{open}} - \text{Slip}_{\text{ent}})$
   - Cash loss/lot = $(100 \times \text{Actual Price Loss}) + \text{Commission}$
3. **Downsizing / Rejection Guards:**
   - If planned cash risk with initial lots exceeds the 0.5% budget, volume is automatically floored down:
     $$\text{downsized\_lots} = \min\left(\text{initial\_approved\_lots}, \left\lfloor \frac{\text{Risk Budget}}{\text{Cash Loss per Lot}} \right\rfloor\right)$$
   - If downsized lots $< \text{min\_lot}$ ($0.01$), the order is strictly rejected with `MIN_LOT_EXCEEDS_RISK_BUDGET`.
   - Never increases position size beyond initial risk-approved volume.

---

## 3. AUDIT OF MODIFIED FILES

Only 3 production files and 1 new test file were touched:

| File Path | Nature of Modification | Lines Added / Modified |
| :--- | :--- | :--- |
| `backend/strategy/deterministic.py` | Convention B Ask-anchored SELL stop | Lines 13-35, 63-65, 210-222, 290-305 |
| `backend/risk/sizing.py` | Friction-adjusted sizing & Stage 2 revalidation | Lines 55-325 |
| `backend/risk/manager.py` | Friction parameter routing & revalidation gate | Lines 71-85, 193-245 |
| `backend/tests/unit/test_convention_b_and_friction_sizing.py` | Comprehensive focused test suite | 11 new tests (lines 1-285) |

---

## 4. TEST EXECUTION EVIDENCE

### 4.1. Focused Unit Tests (11 Passed)
Command:
```powershell
& "D:\Ibrahim\XAUUSD_Algo_Trading\.venv\Scripts\python.exe" -m pytest backend/tests/unit/test_convention_b_and_friction_sizing.py -v
```
Output:
```
============================= test session starts =============================
platform win32 -- Python 3.13.7, pytest-9.2.0, pluggy-1.7.0
rootdir: D:\Ibrahim\XAUUSD_Algo_Trading
configfile: pytest.ini
plugins: anyio-4.16.0, asyncio-1.5.0
collected 11 items

backend/tests/unit/test_convention_b_and_friction_sizing.py::test_convention_b_buy_stop_remains_bid_anchored PASSED [  9%]
backend/tests/unit/test_convention_b_and_friction_sizing.py::test_convention_b_sell_stop_uses_ask_anchoring PASSED [ 18%]
backend/tests/unit/test_convention_b_and_friction_sizing.py::test_convention_b_buy_sell_friction_sizing_symmetry PASSED [ 27%]
backend/tests/unit/test_convention_b_and_friction_sizing.py::test_signal_spread_included_exactly_once PASSED [ 36%]
backend/tests/unit/test_convention_b_and_friction_sizing.py::test_entry_gap_included_correctly PASSED [ 45%]
backend/tests/unit/test_convention_b_and_friction_sizing.py::test_slippage_and_commission_included_exactly_once PASSED [ 54%]
backend/tests/unit/test_convention_b_and_friction_sizing.py::test_stage2_revalidation_downsizes_on_adverse_movement PASSED [ 63%]
backend/tests/unit/test_convention_b_and_friction_sizing.py::test_stage2_revalidation_never_increases_position_size PASSED [ 72%]
backend/tests/unit/test_convention_b_and_friction_sizing.py::test_stage2_revalidation_rejects_when_min_lot_exceeds_budget PASSED [ 81%]
backend/tests/unit/test_convention_b_and_friction_sizing.py::test_risk_manager_friction_sizing_approval PASSED [ 90%]
backend/tests/unit/test_convention_b_and_friction_sizing.py::test_risk_manager_pre_fill_revalidation_integration PASSED [100%]

============================= 11 passed in 4.66s ==============================
```

### 4.2. Combined Strategy & Risk Tests (31 Passed)
Command:
```powershell
& "D:\Ibrahim\XAUUSD_Algo_Trading\.venv\Scripts\python.exe" -m pytest backend/tests/unit/test_deterministic_strategy.py backend/tests/unit/test_position_sizing.py backend/tests/unit/test_risk_manager.py backend/tests/unit/test_convention_b_and_friction_sizing.py -v
```
Output:
```
============================= 31 passed in 5.95s ==============================
```

### 4.3. Full Repository Test Suite (299 Passed)
Command:
```powershell
& "D:\Ibrahim\XAUUSD_Algo_Trading\.venv\Scripts\python.exe" -m pytest backend/tests/ -v
```
Output:
```
======================= 299 passed in 138.89s (0:02:18) =======================
```

---

## 5. SAFETY & PRESERVATION VERIFICATION

### 5.1. Preserved Strategy & Risk Invariants
- **BUY Stop / Target:** Intact (`Bid - 1.5 * ATR` / `Bid + 3.0 * ATR`).
- **SELL Target:** Intact (`Bid - 3.0 * ATR`).
- **Multipliers:** Intact ($1.5$ stop, $3.0$ target).
- **Indicators:** H1 EMA200, M15 EMA200, M5 EMA20/50, M5 RSI [32, 55]/[45, 68], M5 MACD, M5 ADX $\ge 22.0$ completely unchanged.
- **Phase 4 Limits:** 
  - Max risk per trade: $0.5\%$.
  - Max open positions: $1$.
  - Max daily trades: $3$.
  - Daily loss limit: $1.5\%$.
  - Consecutive loss pause: $2$ trades.
  - Spread gate: $80.0$ points.
  - Feed stale timeout: $10.0$ seconds.

### 5.2. Canonical Dataset Hash Verification
All 4 canonical datasets remain verified immutable:
- `2024 BID`: `71db6fe7a3d8fb0a9934b584b715906b1d15e463d54df7d9d22fd93cf2eaa899` (MATCH)
- `2024 ASK`: `3898650b5491f2741fd2c6a80eb961ffb98158abf2009caf00a3436cc0675734` (MATCH)
- `2025 BID`: `42feab7b6a609c4e5d2896b0d781e6e07777efa1dee1f625ef508055680b667d` (MATCH)
- `2025 ASK`: `026ea3ac21b13250cc586bb0ab1ef0f43c05ca02491acb245261b4f40ea4a6bc` (MATCH)

---

## 6. MANDATORY STOP CONDITION ENFORCEMENT

- `backend/broker/paper_broker.py` execution was NOT modified.
- `backend/backtesting/bid_ask_model.py` execution was NOT modified.
- No strategy backtests were executed.
- No parameter optimizations were performed.
- Implementation is complete, verified, and safely halted.

---
*Report published to canonical path `data/historical/research_2024_2025/step4h_final_audit/step7_4_step1_convention_b_implementation_report.md`.*  
*Artifact copy published to `C:\Users\DELL\.gemini\antigravity\brain\65fb5939-4799-42a6-a395-1158aba790a2/step7_4_step1_convention_b_implementation_report.md`.*  
*Awaiting user instruction for next step.*
