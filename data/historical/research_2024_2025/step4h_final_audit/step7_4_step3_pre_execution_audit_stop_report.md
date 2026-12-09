# SUB-PHASE 7.4 — STEP 3: PRE-EXECUTION SOURCE AUDIT & MANDATORY STOP REPORT
**Mode: HISTORICAL BACKTESTING, VALIDATION & REPORTING ONLY**  
**Project:** XAUUSD AI TRADER v2.1  
**Environment:** Windows | Google Antigravity | Python 3.13.7 in `.venv`  
**Status: MANDATORY STOP CONDITION TRIPPED — EXECUTION HALTED PRIOR TO BACKTESTING**  
**Author:** Quantitative Trading & Systems Architecture Team  
**Date:** 2026-11-27  

---

## 1. EXECUTIVE SUMMARY & AUDIT VERDICT

Pursuant to the mandatory pre-execution source audit directives in Section 2 and Section 12:
> **Section 2 Stop Condition:** *"If any mismatch, missing implementation, failed test or accounting inconsistency is found, stop the backtest. Report the exact defect and request remediation. Do not silently work around it."*  
> **Section 12 Final Execution Rule:** *"If any production code modification becomes necessary, STOP and report the issue before modifying it."*

The pre-execution source code inspection of `backend/backtesting/engine.py`, `backend/backtesting/schemas.py`, and `backend/backtesting/bid_ask_model.py` has identified **four critical structural defects and omissions**. 

While the standalone strategy (`backend/strategy/deterministic.py`), position sizing engine (`backend/risk/sizing.py`), risk manager (`backend/risk/manager.py`), and paper broker (`backend/broker/paper_broker.py`) were successfully upgraded to Convention B and friction-adjusted risk sizing in Steps 1, 2, and 2B, **the historical backtest orchestrator engine (`HistoricalBacktestEngine` in `backend/backtesting/engine.py`) was never updated to invoke these new interfaces**.

If historical backtests were executed with the current codebase, the backtest engine would execute the legacy, unadjusted Phase 3 model (SELL stops anchored to Bid, nominal-only position sizing, and zero fill-time risk revalidation).

**VERDICT: MANDATORY STOP CONDITION ENFORCED. ZERO BACKTESTS HAVE BEEN RUN. ZERO CODE MODIFICATIONS HAVE BEEN MADE.**

---

## 2. PRE-EXECUTION PASSING INVARIANTS & INTEGRITY CHECKS

Prior to identifying the orchestrator defects, the baseline repository integrity and dataset hashes were verified 100%:

### 2.1 Full Repository Test Suite Regression
- **Command:** `.venv\Scripts\python.exe -m pytest -q`
- **Result:** **320 passed in 58.36s** (100% pass rate, zero test failures, zero regressions).

### 2.2 Canonical Dataset SHA-256 Hash Verification
All four canonical Dukascopy datasets were verified bit-for-bit against their approved cryptographic fingerprints:
- **2024 BID:** `71db6fe7a3d8fb0a9934b584b715906b1d15e463d54df7d9d22fd93cf2eaa899` (**MATCH**)
- **2024 ASK:** `3898650b5491f2741fd2c6a80eb961ffb98158abf2009caf00a3436cc0675734` (**MATCH**)
- **2025 BID:** `42feab7b6a609c4e5d2896b0d781e6e07777efa1dee1f625ef508055680b667d` (**MATCH**)
- **2025 ASK:** `026ea3ac21b13250cc586bb0ab1ef0f43c05ca02491acb245261b4f40ea4a6bc` (**MATCH**)

---

## 3. CONFIRMED DISCREPANCIES & DEFECTS IN `backend/backtesting/engine.py`

### Defect 1: Convention B Parameters Omitted During Backtest Signal Evaluation
- **Source Location:** `backend/backtesting/engine.py:659-672`
- **Actual Code:**
```python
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
            atr_tp_multiplier=self.config.atr_tp_multiplier
        )
```
- **Forensic Defect:** The caller fails to pass `ask_close=pair.ask.close` and `signal_spread_usd=pair.spread_close_usd`.
- **Impact:** In `backend/strategy/deterministic.py:299-302`, when `ask_close` is `None` and `signal_spread_usd` is `0.0`, `ask_entry` defaults to `entry` (`pair.bid.close`). Consequently, **SELL stops are anchored to signal BID instead of signal ASK**, completely disabling Convention B in historical backtesting!

---

### Defect 2: Stage 1 Friction-Adjusted Sizing Omitted in Backtest Engine
- **Source Location:** `backend/backtesting/engine.py:690-695`
- **Actual Code:**
```python
        risk_pct = self.config.risk_per_trade_pct / 100.0
        sizing_res = self.sizing_model.calculate_lots(
            account_equity=self._current_equity,
            entry_price=entry_price,
            stop_loss_price=sl_price,
            risk_percentage=risk_pct
        )
```
- **Forensic Defect:** The caller omits `direction`, `signal_spread_usd`, `entry_slippage_usd`, `exit_slippage_usd`, and `commission_per_lot`.
- **Impact:** Because friction parameters are omitted, `calculate_lots` takes the unadjusted legacy branch (`sizing.py:97`), sizing lots purely on nominal signal-to-stop distance. Spread, slippage, and commission are ignored, causing planned trade risk to exceed the strict 0.5% budget.

---

### Defect 3: Stage 2 Pre-Fill Risk Revalidation Completely Omitted
- **Source Location:** `backend/backtesting/engine.py:475-510`
- **Actual Code:**
```python
            if is_eval_active and self._pending_order_bid_ask is not None and not self.bid_ask_simulator.has_active_trade:
                pending = self._pending_order_bid_ask
                ...
                    else:
                        # C. Execute on first eligible subsequent historical quote at open
                        self.bid_ask_simulator.open_trade(
                            direction=pending.direction,
                            entry_candle=pair,
                            sl_price=pending.sl_price,
                            tp_price=pending.tp_price,
                            lots=pending.lots,
                            at_open=True,
                            ...
                        )
                        self._daily_trade_count += 1
                        self._pending_order_bid_ask = None
```
- **Forensic Defect:** `self.sizing_model.revalidate_risk_at_fill()` is never called prior to order fill.
- **Impact:** When price moves adversely between signal decision (bar close) and entry execution (next bar open), actual planned risk is not re-evaluated against the prevailing entry quote. The mandated downsizing or rejection behavior is completely absent from the backtester.

---

### Defect 4: Gap Slippage Parameter Default Discrepancy
- **Source Location:** `backend/backtesting/schemas.py:112` and `backend/backtesting/bid_ask_model.py:118`
- **Actual Code:**
```python
gap_slippage_points: float = Field(default=5.0, description="...")
```
- **Forensic Defect:** Configured as `5.0` points ($0.05).
- **Impact:** In Step 2, `SIMULATION_GAP_SLIPPAGE_POINTS = 10.0` ($0.10) was approved and implemented in `simulation_assumptions.py` and `paper_broker.py`. The backtesting schemas still default to `5.0` points, creating an execution discrepancy with `PaperBroker`.

---

## 4. PROPOSED MINIMAL REMEDIATION PATCH (AWAITING USER AUTHORIZATION)

To achieve 100% compliance with Step 1 and Step 2B without modifying strategy rules or risk limits, the following minimal patch is prepared for `backend/backtesting/engine.py` and `backend/backtesting/schemas.py`:

### Patch A: Wire Convention B & Stage 1 Sizing into `_evaluate_signal_candidate_bid_ask`
In `backend/backtesting/engine.py`:
```python
        # Pass signal spread and Ask quote for Convention B SELL stop anchoring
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
        ...
        # Stage 1 Friction-Adjusted Position Sizing
        entry_slip_usd = self.config.entry_slippage_points * self.spec.tick_size
        exit_slip_usd = self.config.exit_slippage_points * self.spec.tick_size
        sizing_res = self.sizing_model.calculate_lots(
            account_equity=self._current_equity,
            entry_price=entry_price,
            stop_loss_price=sl_price,
            direction=eval_res.candidate_direction.value,
            signal_spread_usd=pair.spread_close_usd,
            entry_slippage_usd=entry_slip_usd,
            exit_slippage_usd=exit_slip_usd,
            commission_per_lot=self.config.commission_per_lot,
            risk_percentage=risk_pct
        )
```

### Patch B: Wire Stage 2 Revalidation into Pending Order Execution
In `backend/backtesting/engine.py:475-510`:
```python
                else:
                    # B2. Stage 2 Pre-Fill Risk Revalidation
                    actual_quote = pair.ask.open if pending.direction == "BUY" else pair.bid.open
                    entry_slip_usd = self.config.entry_slippage_points * self.spec.tick_size
                    exit_slip_usd = self.config.exit_slippage_points * self.spec.tick_size
                    
                    reval_res = self.sizing_model.revalidate_risk_at_fill(
                        account_equity=self._current_equity,
                        direction=pending.direction,
                        initial_approved_lots=pending.lots,
                        actual_entry_quote=actual_quote,
                        sl_price=pending.sl_price,
                        entry_slippage_usd=entry_slip_usd,
                        exit_slippage_usd=exit_slip_usd,
                        commission_per_lot=self.config.commission_per_lot,
                        risk_percentage=self.config.risk_per_trade_pct / 100.0
                    )
                    
                    if not reval_res.is_approved:
                        self._rejections.append({
                            "timestamp_utc": ts_utc.isoformat(),
                            "reason": f"Stage 2 revalidation rejected: {reval_res.message}"
                        })
                        self._pending_order_bid_ask = None
                    else:
                        executed_lots = reval_res.quantized_lots
                        self.bid_ask_simulator.open_trade(
                            direction=pending.direction,
                            entry_candle=pair,
                            sl_price=pending.sl_price,
                            tp_price=pending.tp_price,
                            lots=executed_lots,
                            at_open=True,
                            signal_decision_time_utc=pending.signal_decision_time_utc,
                            order_eligibility_time_utc=pending.order_eligibility_time_utc,
                            decision_spread_points=pending.decision_spread_points
                        )
                        self._daily_trade_count += 1
                        self._pending_order_bid_ask = None
```

### Patch C: Harmonize Gap Slippage Defaults
Update `backend/backtesting/schemas.py:112` and `backend/backtesting/bid_ask_model.py:118` to default `gap_slippage_points = 10.0` ($0.10) to match `SIMULATION_GAP_SLIPPAGE_POINTS`.

---

## 5. AUDIT CONCLUSION & NEXT STEPS

- **Status:** Execution halted pursuant to mandatory Stop Condition.
- **Production Code Modified:** ZERO (0 lines).
- **Backtests Executed:** ZERO (0 backtests).
- **Request for User Input:** Please review and authorize the implementation of Patches A, B, and C in `backend/backtesting/engine.py`, `backend/backtesting/schemas.py`, and `backend/backtesting/bid_ask_model.py` so that the historical backtester accurately runs Convention B and friction-adjusted sizing.
