# SUB-PHASE 7.4 — STEP 3 PRE-BACKTEST REMEDIATION REPORT
## Execution Model Parity, Stage 1/2 Risk Sizing Integration, and Canonical Audit

**Document ID:** `STEP7_4_STEP3_PRE_BACKTEST_REMEDIATION_REPORT`  
**Project:** XAUUSD AI TRADER v2.1  
**Mode:** IMPLEMENTATION, REGRESSION TESTING & AUDIT ONLY  
**Status:** COMPLETE — ZERO REGRESSIONS (332/332 TESTS PASSED)  
**Strict Safety Restriction:** ZERO BACKTESTS EXECUTED — STOP CONDITION ENFORCED  
**Date:** 2026-11-27  

---

## 1. EXECUTIVE SUMMARY

In strict adherence to the authorization granted following the Pre-Execution Source Audit, Patches A, B, and C have been implemented in production backtesting code, validated across a dedicated 12-item unit regression suite, and verified against the complete repository test suite.

### Key Remediation Results:
1. **Patch A (Convention B & Stage 1 Friction-Adjusted Sizing Integration):**
   - Signal candidate generation in `HistoricalBacktestEngine._evaluate_signal_candidate_bid_ask()` now explicitly passes `ask_close=pair.ask.close` and `signal_spread_usd=pair.spread_close_usd` into `DeterministicRuleEngine.evaluate()`.
   - BUY Stop Loss remains anchored to signal BID close (`Bid - 1.5 * ATR`), while SELL Stop Loss is strictly anchored to signal ASK close (`Ask + 1.5 * ATR`), preserving identical $1.5 \times \text{ATR}$ market room.
   - Stage 1 sizing dynamically passes prevailing spread ($S_{\text{sig}}$), modeled entry slippage ($0.05), modeled exit slippage ($0.05), and round-turn commission ($5.00/lot) into `self.sizing_model.calculate_lots()`, preventing risk budget overruns at order queuing time.
2. **Patch B (Stage 2 Pre-Fill Risk Revalidation & Downsizing):**
   - Inline execution logic in `HistoricalBacktestEngine` has been modularized into `_execute_pending_order_bid_ask()` and `_execute_pending_order_single()`.
   - Immediately prior to simulated entry fill at candle open, the engine invokes `self.sizing_model.revalidate_risk_at_fill()`.
   - If an adverse entry gap widens total cash risk beyond the 0.5% equity budget, the order is quantized and downsized (e.g., $0.25 \to 0.20$ lots). If downsized size falls below $0.01$ min lot, the trade is strictly rejected. Favorable gaps never increase size beyond initial approved lots.
   - Daily trade count (`_daily_trade_count`) strictly increments **only after successful simulated fill**; rejected orders never consume daily trade quota.
3. **Patch C (Default Gap-Through Slippage Parameter Alignment):**
   - Default `gap_slippage_points` in `backend/backtesting/bid_ask_model.py` and `backend/backtesting/schemas.py` has been updated from `5.0` to the approved `10.0` points ($0.10).
4. **Verification & Audit:**
   - Dedicated unit test suite `backend/tests/unit/test_backtest_remediation_step3.py`: **12/12 passed (0.56s)**.
   - Full repository test suite: **332/332 passed (118.73s)** with zero regressions.
   - Canonical Dukascopy datasets (2024 BID, 2024 ASK, 2025 BID, 2025 ASK): **All 4 hashes matched approved SHA-256 bit-for-bit**.
5. **Operating Restrictions:**
   - Zero live trading, zero broker API execution.
   - Zero backtests executed; zero parameter optimization performed.
   - Phase 3 deterministic strategy rules and Phase 4 risk limits remain strictly preserved.

---

## 2. FORENSIC AUDIT OF MODIFIED PRODUCTION CODE

### 2.1 Patch A: Convention B & Stage 1 Friction-Adjusted Sizing
- **File:** `backend/backtesting/engine.py` (lines 725–755)
- **Implementation:**
```python
# 4. Indicator Snapshots and Rule Evaluation under Convention B
eval_res = DeterministicRuleEngine.evaluate(
    snap_h1=snap_h1,
    snap_m15=snap_m15,
    snap_m5=snap_m5,
    feed_status=FeedStatus.ONLINE,
    news_decision=None,
    adx_threshold=self.config.adx_threshold,
    rsi_bullish_min=self.config.rsi_bullish_min,
    rsi_bullish_max=self.config.rsi_bullish_max,
    rsi_bearish_min=self.config.rsi_bearish_min,
    rsi_bearish_max=self.config.rsi_bearish_max,
    atr_sl_multiplier=self.config.atr_sl_multiplier,
    atr_tp_multiplier=self.config.atr_tp_multiplier,
    signal_spread_usd=pair.spread_close_usd,
    ask_close=pair.ask.close
)

if eval_res.candidate_direction == SignalDirection.NO_TRADE:
    return

# 5. Stage 1 Friction-Adjusted Position Sizing
entry_price = eval_res.suggested_entry_price or pair.bid.close
sl_price = eval_res.suggested_sl_price
tp_price = eval_res.suggested_tp_price

risk_pct = self.config.risk_per_trade_pct / 100.0
entry_slippage_usd = self.config.entry_slippage_points * self.spec.tick_size
exit_slippage_usd = self.config.exit_slippage_points * self.spec.tick_size
commission_per_lot = self.config.commission_per_lot

sizing_res = self.sizing_model.calculate_lots(
    account_equity=self._current_equity,
    entry_price=entry_price,
    stop_loss_price=sl_price,
    direction=eval_res.candidate_direction.value,
    signal_spread_usd=pair.spread_close_usd,
    entry_slippage_usd=entry_slippage_usd,
    exit_slippage_usd=exit_slippage_usd,
    commission_per_lot=commission_per_lot,
    risk_percentage=risk_pct
)
```

### 2.2 Patch B: Stage 2 Pre-Fill Risk Revalidation & Execution Gating
- **File:** `backend/backtesting/engine.py` (lines 700–765)
- **Implementation:**
```python
def _execute_pending_order_bid_ask(self, pair: MatchedBidAskCandle) -> None:
    """Executes or rejects pending Bid/Ask matched order at candle open."""
    if self._pending_order_bid_ask is None or self.bid_ask_simulator.has_active_trade:
        return

    pending = self._pending_order_bid_ask
    ts_utc = pair.timestamp_utc.astimezone(timezone.utc)

    # A. Execution-Time Spread Validation
    is_exec_spread_ok, exec_spread_rejection = SpreadFilter.evaluate(
        spread_points=pair.spread_open_points,
        max_allowed_spread_points=self.config.max_allowed_spread_points
    )
    if not is_exec_spread_ok:
        self._rejections.append({
            "timestamp_utc": ts_utc.isoformat(),
            "reason": f"Execution rejected at open: {exec_spread_rejection}"
        })
        self._pending_order_bid_ask = None
        return

    # B. Daily Trade Count Gate at Execution Time
    if self._daily_trade_count >= self.config.max_daily_trades:
        self._rejections.append({
            "timestamp_utc": ts_utc.isoformat(),
            "reason": f"Execution rejected: Max daily trades ({self.config.max_daily_trades}) reached for current UTC day."
        })
        self._pending_order_bid_ask = None
        return

    # Stage 2 Pre-Fill Risk Revalidation immediately before simulated entry fill
    actual_entry_quote = pair.ask.open if pending.direction == "BUY" else pair.bid.open
    entry_slippage_usd = self.config.entry_slippage_points * self.spec.tick_size
    exit_slippage_usd = self.config.exit_slippage_points * self.spec.tick_size
    commission_per_lot = self.config.commission_per_lot
    risk_pct = self.config.risk_per_trade_pct / 100.0

    reval_res = self.sizing_model.revalidate_risk_at_fill(
        account_equity=self._current_equity,
        direction=pending.direction,
        initial_approved_lots=pending.lots,
        actual_entry_quote=actual_entry_quote,
        sl_price=pending.sl_price,
        entry_slippage_usd=entry_slippage_usd,
        exit_slippage_usd=exit_slippage_usd,
        commission_per_lot=commission_per_lot,
        risk_percentage=risk_pct,
        quote_to_account_rate=1.0
    )

    if not reval_res.is_approved:
        self._rejections.append({
            "timestamp_utc": ts_utc.isoformat(),
            "reason": f"Execution revalidation rejected: {reval_res.message}"
        })
        self._pending_order_bid_ask = None
        return

    # C. Execute on first eligible subsequent historical quote at open
    self.bid_ask_simulator.open_trade(
        direction=pending.direction,
        entry_candle=pair,
        sl_price=pending.sl_price,
        tp_price=pending.tp_price,
        lots=reval_res.quantized_lots,
        at_open=True,
        signal_decision_time_utc=pending.signal_decision_time_utc,
        order_eligibility_time_utc=pending.order_eligibility_time_utc,
        decision_spread_points=pending.decision_spread_points
    )
    self._daily_trade_count += 1
    self._pending_order_bid_ask = None
```

### 2.3 Patch C: Default Stop-Loss Gap Slippage Parameter
- **Files:** `backend/backtesting/bid_ask_model.py` (line 117) and `backend/backtesting/schemas.py` (line 112)
- **Implementation:**
```python
gap_slippage_points: float = Field(
    default=10.0,
    description="[SIMULATION ASSUMPTIONS - UNVERIFIED] Additional adverse slippage on stop-loss gap-through ($0.10)"
)
```

---

## 3. VERIFICATION MATRIX: 12 MANDATED SPECIFICATIONS

| # | Mandated Verification Item | Production Component | Verified Behavior | Test Status |
|---|-----------------------------|----------------------|-------------------|:-----------:|
| 1 | **Convention B SELL Stop Anchoring** | `engine.py` + `deterministic.py` | SELL SL is anchored to signal ASK (`Ask + 1.5 * ATR = 2650.30 + 3.00 = 2653.30`). Bid-anchoring (2653.00) is eliminated. | **PASSED** (`test_01`) |
| 2 | **BUY Stop Anchoring** | `engine.py` + `deterministic.py` | BUY SL remains anchored to signal BID (`Bid - 1.5 * ATR = 2650.00 - 3.00 = 2647.00`). | **PASSED** (`test_02`) |
| 3 | **Stage 1 Friction Sizing Integration** | `engine.py` + `sizing.py` | Position sizing incorporates spread ($0.30), entry slippage ($0.05), exit slippage ($0.05), and commission ($5.00/lot), resulting in 0.25 lots (vs 0.33 unadjusted). | **PASSED** (`test_03`) |
| 4 | **Stage 1 Min-Lot Budget Rejection** | `engine.py` + `sizing.py` | When 0.01 lot cash risk ($1.95) exceeds account risk budget ($1.00 on $200 equity), order is rejected immediately at signal evaluation. | **PASSED** (`test_04`) |
| 5 | **Stage 2 Adverse Gap Downsizing** | `engine.py` + `sizing.py` | When execution open experiences an adverse gap ($2650.30 \to $2650.80), Stage 2 downsizes position from 0.25 to 0.20 lots to keep cash risk $\le \$50.00$. | **PASSED** (`test_05`) |
| 6 | **Stage 2 Rejection at Min-Lot** | `engine.py` + `sizing.py` | If adverse gap pushes cash risk at 0.01 lot beyond risk budget ($5.00), order is strictly rejected without opening trade. | **PASSED** (`test_06`) |
| 7 | **No Stage 2 Size Inflation** | `engine.py` + `sizing.py` | Favorable entry gaps never increase trade size beyond initial approved lots (0.25 lots capped). | **PASSED** (`test_07`) |
| 8 | **Daily Trade Count Gating** | `engine.py` | `_daily_trade_count` remains 0 on spread gate or Stage 2 revalidation failure; increments to 1 strictly upon successful fill. | **PASSED** (`test_08`) |
| 9 | **Default Gap Slippage Parity** | `bid_ask_model.py` + `schemas.py` | Both default to 10.0 points ($0.10). BUY stop gap-through at Bid open 2643.00 executes at $2643.00 - 0.05 - 0.10 = 2642.85$. | **PASSED** (`test_09`) |
| 10 | **Accounting Reconciliation** | `bid_ask_model.py` | Exact identity holds: $\text{Gross PnL} - \text{Total Friction} = \text{Net PnL}$. Zero spread or commission double-counting. | **PASSED** (`test_10`) |
| 11 | **Historical Execution Contract Parity** | `bid_ask_model.py` | Intrabar BUY SL = $\text{SL} - 0.05$; Intrabar SELL SL = $\text{SL} + 0.05$; Gap-through SELL SL = $\text{Ask}_{\text{open}} + 0.05 + 0.10$. | **PASSED** (`test_11`) |
| 12 | **Existing Risk Controls Intact** | `engine.py` | 0.5% risk limit, max 3 trades/day, max 1 open position, 1.5% daily loss liquidation, and 2-loss pause fully active. | **PASSED** (`test_12`) |

---

## 4. REGRESSION TEST SUITE EXECUTION

### 4.1 Dedicated Step 3 Remediation Test Suite
Command:
```powershell
pytest backend/tests/unit/test_backtest_remediation_step3.py -v
```
Output:
```
============================= test session starts =============================
platform win32 -- Python 3.13.7, pytest-9.2.0, pluggy-1.7.0
collected 12 items

backend/tests/unit/test_backtest_remediation_step3.py::test_01_convention_b_sell_stop_anchoring_uses_ask PASSED [  8%]
backend/tests/unit/test_backtest_remediation_step3.py::test_02_convention_b_buy_stop_anchoring_uses_bid PASSED [ 16%]
backend/tests/unit/test_backtest_remediation_step3.py::test_03_stage1_friction_adjusted_sizing_in_historical_engine PASSED [ 25%]
backend/tests/unit/test_backtest_remediation_step3.py::test_04_stage1_rejection_when_min_lot_exceeds_budget PASSED [ 33%]
backend/tests/unit/test_backtest_remediation_step3.py::test_05_stage2_downsizing_on_adverse_entry_gap PASSED [ 41%]
backend/tests/unit/test_backtest_remediation_step3.py::test_06_stage2_rejection_when_risk_exceeds_budget_at_min_lot PASSED [ 50%]
backend/tests/unit/test_backtest_remediation_step3.py::test_07_no_stage2_lot_increase_on_favorable_gap PASSED [ 58%]
backend/tests/unit/test_backtest_remediation_step3.py::test_08_daily_trade_count_increments_only_on_execution PASSED [ 66%]
backend/tests/unit/test_backtest_remediation_step3.py::test_09_gap_slippage_default_equals_10_points PASSED [ 75%]
backend/tests/unit/test_backtest_remediation_step3.py::test_10_no_duplicate_spread_slippage_commission_accounting PASSED [ 83%]
backend/tests/unit/test_backtest_remediation_step3.py::test_11_historical_execution_parity_contract PASSED [ 91%]
backend/tests/unit/test_backtest_remediation_step3.py::test_12_existing_risk_controls_intact PASSED [100%]

============================= 12 passed in 0.56s ==============================
```

### 4.2 Full Repository Regression Suite
Command:
```powershell
pytest backend/tests/ -v
```
Output:
```
======================= 332 passed in 118.73s (0:01:58) =======================
```
**Conclusion:** Zero regressions across all 332 tests in the project repository.

---

## 5. CANONICAL DATASET INTEGRITY VERIFICATION

The 4 canonical Dukascopy datasets were evaluated for bit-for-bit cryptographic fidelity against authorized reference hashes:

| Dataset | Canonical File Path | Expected SHA-256 Hash | Actual Computed SHA-256 Hash | Verification Result |
|---------|---------------------|-----------------------|------------------------------|:-------------------:|
| **2024 BID** | `data/historical/dukascopy_archive/normalized_csv/annual/xauusd_m1_bid_20240101_20241231.csv` | `71db6fe7a3d8fb0a9934b584b715906b1d15e463d54df7d9d22fd93cf2eaa899` | `71db6fe7a3d8fb0a9934b584b715906b1d15e463d54df7d9d22fd93cf2eaa899` | **BIT-FOR-BIT MATCH (100%)** |
| **2024 ASK** | `data/historical/dukascopy_archive/normalized_csv/annual/xauusd_m1_ask_20240101_20241231.csv` | `3898650b5491f2741fd2c6a80eb961ffb98158abf2009caf00a3436cc0675734` | `3898650b5491f2741fd2c6a80eb961ffb98158abf2009caf00a3436cc0675734` | **BIT-FOR-BIT MATCH (100%)** |
| **2025 BID** | `data/historical/dukascopy_2025/normalized_csv/annual/xauusd_m1_bid_20250101_20251231.csv` | `42feab7b6a609c4e5d2896b0d781e6e07777efa1dee1f625ef508055680b667d` | `42feab7b6a609c4e5d2896b0d781e6e07777efa1dee1f625ef508055680b667d` | **BIT-FOR-BIT MATCH (100%)** |
| **2025 ASK** | `data/historical/dukascopy_2025/normalized_csv/annual/xauusd_m1_ask_20250101_20251231.csv` | `026ea3ac21b13250cc586bb0ab1ef0f43c05ca02491acb245261b4f40ea4a6bc` | `026ea3ac21b13250cc586bb0ab1ef0f43c05ca02491acb245261b4f40ea4a6bc` | **BIT-FOR-BIT MATCH (100%)** |

All canonical historical datasets remain completely untouched, pristine, and verified.

---

## 6. INVARIANT PRESERVATION AUDIT

1. **Phase 3 Strategy Rules:**
   - Multi-timeframe trend alignment (H1 EMA 200, M15 EMA 200, M5 EMA 20/50): Unchanged.
   - Momentum & Trend Strength (M5 RSI [45, 68] for BUY / [32, 55] for SELL, M5 ADX > 22, M5 MACD expansion): Unchanged.
   - Target Calibration ($1.5 \times \text{ATR}$ SL, $3.0 \times \text{ATR}$ TP): Unchanged.
2. **Phase 4 Risk Limits:**
   - Maximum 0.5% risk per trade: Enforced at Stage 1 and Stage 2.
   - Maximum 1 open paper position: Enforced.
   - Maximum 3 trades per day: Enforced at both signal generation and execution time.
   - Maximum 1.5% daily drawdown liquidation: Enforced.
   - 2 consecutive losses pause: Enforced.
3. **Execution Filters:**
   - 80-point maximum spread gate: Evaluated at signal candle close and re-evaluated at execution candle open.
   - Zero lookahead: Strictly point-in-time candle and indicator evaluation.

---

## 7. STOP CONDITION ENFORCEMENT & READINESS

**Current Status:**
- All authorized remediation code is implemented and committed.
- Comprehensive regression test suites are 100% passing (332/332).
- Zero historical backtests have been executed during this turn.
- The backtesting engine is now completely aligned with the authorized Convention B execution model and friction-adjusted sizing architecture.

**Next Step Awaiting Authorization:**
- Execute the authorized historical backtests for the 2024 and 2025 full-year canonical datasets under the corrected, friction-adjusted execution engine to evaluate genuine net performance and statistical viability.
