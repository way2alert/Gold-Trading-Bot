# SUB-PHASE 7.4 — STEP 2A: EXECUTION CONSISTENCY EDGE-CASE AUDIT
**MODE: STRICT AUDIT ONLY — ZERO CODE MODIFICATIONS — ZERO BACKTESTS — ZERO OPTIMIZATION**  
**Project:** XAUUSD AI TRADER v2.1  
**Environment:** Windows | Google Antigravity | Python 3.13.7 in `.venv`  
**Target Modules Audited:**  
- `backend/broker/paper_broker.py` (Lines 200–308)  
- `backend/backtesting/bid_ask_model.py` (Lines 360–435)  
- `backend/config/settings.py` (Lines 52–65)  
- `backend/config/simulation_assumptions.py` (Lines 20–35)  
- `backend/market_data/feed_monitor.py` (Lines 83–160)  
- `backend/tests/unit/test_execution_correction_step2.py` (Lines 1–830)  
**Author:** Quantitative Trading & Systems Architecture Team  
**Date:** 2026-11-27  

---

## 1. EXECUTIVE SUMMARY & AUDIT VERDICT

### Audit Mandate
Following the completion of Step 2 (Execution Correction & Harmonization), this audit conducts an exhaustive, line-by-line inspection of edge-case behaviors across three critical dimensions:
1. **Intrabar Fill Consistency:** Mathematical and conceptual alignment between `PaperBroker` (`min(SL, Bid) - slip` / `max(SL, Ask) + slip`) and Historical Backtester (`SL - slip` / `SL + slip`) across 6 discrete stop penetration cases.
2. **Temporal & Freshness Boundary Interactions:** Feasibility and reachability of the 10-second quote gap detection rule against the 10-second feed stale timeout (`FEED_STALE_TIMEOUT_SEC = 10.0s`).
3. **Test Suite Coverage Inventory:** Verification of boundary conditions (exact 20-point penetration, 9s/10s/11s time gaps, stale feed recovery, intermediate penetrations) in the completed test suite.

### High-Level Audit Verdict
| Investigation Area | Audit Finding | Classification | Risk Level |
| :--- | :--- | :--- | :--- |
| **Issue 1: Intrabar Fill Formula** | The two execution engines produce **identical results ONLY** when `quote == SL` (exact touch) OR when a bar open gap matches a quote gap. Under any intermediate intrabar penetration ($0 < \text{penetration} < 20\text{ pts}$), `PaperBroker` applies additional adverse price slippage equal to the penetration distance, executing strictly worse than the Historical Backtester. | **Structural Modeling Divergence** (Discrete Quotes vs Continuous M1 OHLC) | **Moderate** (Simulated Paper is more conservative than Backtest) |
| **Issue 2: Feed Stale vs Time Gap** | The 10-second gap detection rule is **reachable** during low-frequency quoting (Asian session / illiquid ticks) because `FEED_STALE_TIMEOUT_SEC` measures ingest silence while provider timestamp freshness ($\le 3000\text{ms}$) governs quote acceptance. | **Reachable Operational Path** | **Low** |
| **Issue 2 (Sub-Finding): Stale Quote State Pollution** | In `paper_broker.py:205-206`, `self._last_quote` is overwritten with the incoming quote **before** the stale quote guard check (`if quote.is_stale ...`). When a stale quote is rejected, it corrupts the baseline quote for subsequent valid quotes, neutralizing `jumped_sl` detection upon feed recovery. | **Confirmed Implementation Defect** | **High** (Corrupts state tracking on feed recovery) |
| **Issue 3: Test Coverage Gaps** | Existing unit tests (`test_execution_correction_step2.py`) test 0-point touch and 50-point gaps, but **omit** intermediate penetrations (5, 15, 19 pts), exact 20-point threshold, 9s/10s/11s time gaps, and stale-to-online feed recovery. | **Test Suite Omission** | **Low** (Coverage deficiency only) |

---

## 2. ISSUE 1: PAPERBROKER VS HISTORICAL BACKTESTER INTRABAR FILL CONSISTENCY

### 2.1 Source-Code Inspection & Formula Definitions

#### A. Historical Backtester (`backend/backtesting/bid_ask_model.py:381-385, 415-419`)
In M1 candle simulation, the bar represents aggregate price action over 60 seconds. The simulator evaluates:
```python
# BUY (Long exit at BID)
if bid_bar.open < trade.sl_price:
    # Gapped below Stop Loss at bar open: execution at open quote
    fill_exit_price = round(bid_bar.open - exit_slippage_usd - gap_slippage_usd, 2)
else:
    # Intrabar touch: conservative M1 intrabar spread approximation
    raw_exit_price = trade.sl_price
    fill_exit_price = round(trade.sl_price - exit_slippage_usd, 2)

# SELL (Short exit at ASK)
if ask_bar.open > trade.sl_price:
    # Gapped above Stop Loss at bar open: execution at open quote
    fill_exit_price = round(ask_bar.open + exit_slippage_usd + gap_slippage_usd, 2)
else:
    # Intrabar touch: conservative M1 intrabar spread approximation
    raw_exit_price = trade.sl_price
    fill_exit_price = round(trade.sl_price + exit_slippage_usd, 2)
```

#### B. PaperBroker (`backend/broker/paper_broker.py:269-275, 283-298`)
In streaming quote evaluation, discrete price ticks arrive sequentially:
```python
# BUY (Long exit at BID)
if quote.bid <= pos.sl_price:
    exit_reason = ExitReason.STOP_LOSS
    penetration = pos.sl_price - quote.bid
    is_gap = penetration >= gap_threshold_usd
    if prev_quote is not None:
        time_gap = (quote.timestamp_utc - prev_quote.timestamp_utc).total_seconds() >= 10.0
        jumped_sl = prev_quote.bid > pos.sl_price
        if time_gap and jumped_sl:
            is_gap = True

    if is_gap:
        exit_price = round(quote.bid - exit_slip_usd - gap_slip_usd, 2)
    else:
        exit_price = round(min(pos.sl_price, quote.bid) - exit_slip_usd, 2)

# SELL (Short exit at ASK)
if quote.ask >= pos.sl_price:
    exit_reason = ExitReason.STOP_LOSS
    penetration = quote.ask - pos.sl_price
    is_gap = penetration >= gap_threshold_usd
    if prev_quote is not None:
        time_gap = (quote.timestamp_utc - prev_quote.timestamp_utc).total_seconds() >= 10.0
        jumped_sl = prev_quote.ask < pos.sl_price
        if time_gap and jumped_sl:
            is_gap = True

    if is_gap:
        exit_price = round(quote.ask + exit_slip_usd + gap_slip_usd, 2)
    else:
        exit_price = round(max(pos.sl_price, quote.ask) + exit_slip_usd, 2)
```

---

### 2.2 Mathematical Parameter Baseline
For all cases below:
- Instrument: XAUUSD (Tick Size = $0.01, Tick Value = $1.00)
- Exit Slippage: $5.0\text{ points} = \$0.05$
- Gap Slippage: $10.0\text{ points} = \$0.10$
- Gap Threshold: $20.0\text{ points} = \$0.20$
- Total Gap Friction ($S_{\text{exit}} + S_{\text{gap}}$): $\$0.15$
- BUY Position: $\text{SL} = \$2650.00$
- SELL Position: $\text{SL} = \$2650.00$

---

### 2.3 BUY Position Stop-Loss Execution Matrix (Long Exit at Bid)

Under an intrabar M1 candle where $\text{Bid}_{\text{open}} = \$2652.00$ (no open gap) and the candle low reaches the designated Bid:

| Case | Scenario / Penetration | Executable Bid Quote | PaperBroker Classification | PaperBroker Exit Fill ($P_{\text{exit}}^{\text{PB}}$) | Backtester Classification | Backtester Exit Fill ($P_{\text{exit}}^{\text{BT}}$) | Discrepancy ($\Delta = P^{\text{PB}} - P^{\text{BT}}$) | Parity Status |
| :---: | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **1** | **Touch (0 pts)** | $\$2650.00$ | Intrabar Touch (`min(SL,Bid) - 0.05`) | $\min(2650, 2650) - 0.05 = \mathbf{2649.95}$ | Intrabar Touch (`SL - 0.05`) | $2650.00 - 0.05 = \mathbf{2649.95}$ | $\mathbf{\$0.00}$ (0 pts) | **PERFECT MATCH** |
| **2** | **5 pts penetration** | $\$2649.95$ | Intrabar Touch (`min(SL,Bid) - 0.05`) | $\min(2650, 2649.95) - 0.05 = \mathbf{2649.90}$ | Intrabar Touch (`SL - 0.05`) | $2650.00 - 0.05 = \mathbf{2649.95}$ | $\mathbf{-\$0.05}$ (-5 pts) | **DIVERGENCE** |
| **3** | **15 pts penetration** | $\$2649.85$ | Intrabar Touch (`min(SL,Bid) - 0.05`) | $\min(2650, 2649.85) - 0.05 = \mathbf{2649.80}$ | Intrabar Touch (`SL - 0.05`) | $2650.00 - 0.05 = \mathbf{2649.95}$ | $\mathbf{-\$0.15}$ (-15 pts) | **DIVERGENCE** |
| **4** | **19 pts penetration** | $\$2649.81$ | Intrabar Touch (`min(SL,Bid) - 0.05`) | $\min(2650, 2649.81) - 0.05 = \mathbf{2649.76}$ | Intrabar Touch (`SL - 0.05`) | $2650.00 - 0.05 = \mathbf{2649.95}$ | $\mathbf{-\$0.19}$ (-19 pts) | **DIVERGENCE** |
| **5** | **Exactly 20 pts (Threshold)** | $\$2649.80$ | **Gap-Through** (`Bid - 0.05 - 0.10`) | $2649.80 - 0.15 = \mathbf{2649.65}$ | Intrabar Touch (`SL - 0.05`)* | $2650.00 - 0.05 = \mathbf{2649.95}$ | $\mathbf{-\$0.30}$ (-30 pts) | **DIVERGENCE** |
| **6** | **25 pts penetration (> 20 pts)** | $\$2649.75$ | **Gap-Through** (`Bid - 0.05 - 0.10`) | $2649.75 - 0.15 = \mathbf{2649.60}$ | Intrabar Touch (`SL - 0.05`)* | $2650.00 - 0.05 = \mathbf{2649.95}$ | $\mathbf{-\$0.35}$ (-35 pts) | **DIVERGENCE** |

*\*Note on Cases 5 and 6 in Backtester:* If the backtest candle *opened* at the gapped price ($\text{Bid}_{\text{open}} = \$2649.80$ or $\$2649.75$), the backtester triggers `gap_through_sl = True` and fills at $\text{Bid}_{\text{open}} - 0.05 - 0.10$, yielding $\$2649.65$ (Case 5) and $\$2649.60$ (Case 6), achieving **exact parity**. However, if the candle opened above SL and traded through SL intrabar, the backtester executes at $2649.95$.

---

### 2.3 SELL Position Stop-Loss Execution Matrix (Short Exit at Ask)

Under an intrabar M1 candle where $\text{Ask}_{\text{open}} = \$2648.00$ (no open gap) and the candle high reaches the designated Ask:

| Case | Scenario / Penetration | Executable Ask Quote | PaperBroker Classification | PaperBroker Exit Fill ($P_{\text{exit}}^{\text{PB}}$) | Backtester Classification | Backtester Exit Fill ($P_{\text{exit}}^{\text{BT}}$) | Discrepancy ($\Delta = P^{\text{PB}} - P^{\text{BT}}$) | Parity Status |
| :---: | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **1** | **Touch (0 pts)** | $\$2655.00$ | Intrabar Touch (`max(SL,Ask) + 0.05`) | $\max(2655, 2655) + 0.05 = \mathbf{2655.05}$ | Intrabar Touch (`SL + 0.05`) | $2655.00 + 0.05 = \mathbf{2655.05}$ | $\mathbf{\$0.00}$ (0 pts) | **PERFECT MATCH** |
| **2** | **5 pts penetration** | $\$2655.05$ | Intrabar Touch (`max(SL,Ask) + 0.05`) | $\max(2655, 2655.05) + 0.05 = \mathbf{2655.10}$ | Intrabar Touch (`SL + 0.05`) | $2655.00 + 0.05 = \mathbf{2655.05}$ | $\mathbf{+\$0.05}$ (+5 pts) | **DIVERGENCE** |
| **3** | **15 pts penetration** | $\$2655.15$ | Intrabar Touch (`max(SL,Ask) + 0.05`) | $\max(2655, 2655.15) + 0.05 = \mathbf{2655.20}$ | Intrabar Touch (`SL + 0.05`) | $2655.00 + 0.05 = \mathbf{2655.05}$ | $\mathbf{+\$0.15}$ (+15 pts) | **DIVERGENCE** |
| **4** | **19 pts penetration** | $\$2655.19$ | Intrabar Touch (`max(SL,Ask) + 0.05`) | $\max(2655, 2655.19) + 0.05 = \mathbf{2655.24}$ | Intrabar Touch (`SL + 0.05`) | $2655.00 + 0.05 = \mathbf{2655.05}$ | $\mathbf{+\$0.19}$ (+19 pts) | **DIVERGENCE** |
| **5** | **Exactly 20 pts (Threshold)** | $\$2655.20$ | **Gap-Through** (`Ask + 0.05 + 0.10`) | $2655.20 + 0.15 = \mathbf{2655.35}$ | Intrabar Touch (`SL + 0.05`)* | $2655.00 + 0.05 = \mathbf{2655.05}$ | $\mathbf{+\$0.30}$ (+30 pts) | **DIVERGENCE** |
| **6** | **25 pts penetration (> 20 pts)** | $\$2655.25$ | **Gap-Through** (`Ask + 0.05 + 0.10`) | $2655.25 + 0.15 = \mathbf{2655.40}$ | Intrabar Touch (`SL + 0.05`)* | $2655.00 + 0.05 = \mathbf{2655.05}$ | $\mathbf{+\$0.35}$ (+35 pts) | **DIVERGENCE** |

---

### 2.5 Root-Cause Analysis of Issue 1 Divergence

1. **Why do the engines diverge?**
   - **Historical Backtester Model:** Operating on M1 OHLC bars, the backtester assumes price continuous paths. If a bar spans across the stop price (e.g. opens at 2652 and low is 2649), it assumes the stop order was triggered as soon as price touched 2650.00, executing at `SL - exit_slippage`.
   - **PaperBroker Streaming Model:** Operating on real-time discrete ticks, if the feed does not tick at exactly 2650.00 but jumps from 2650.02 directly to 2649.95, executing at `2650.00 - 0.05 = 2649.95` would mean executing *at the market Bid* with effectively 0 slippage against current market quote. To guarantee that execution is never filled at an impossible price above current market Bid, `paper_broker.py` takes $\min(\text{SL}, \text{Bid}) - S_{\text{exit}}$.
2. **Impact on Parity:**
   - Under real market conditions, `PaperBroker` imposes **greater adverse friction** than the backtester during intermediate tick skips.
   - For any penetration $d \in (0, 20\text{ pts})$, `PaperBroker` fill is worse by exactly $d$ points.
   - For penetration $\ge 20\text{ pts}$ during an active bar, `PaperBroker` triggers gap slippage ($0.15$ total friction), whereas the backtester only triggers gap slippage if the candle opened beyond the stop level.
3. **Verdict on Issue 1:**
   - The two engines **do not produce identical results** under intermediate tick penetrations.
   - `test_execution_correction_step2.py` (Test 14) passed only because it tested the singular case where `quote.bid == trade.sl_price` ($\text{penetration} = 0.0$).
   - This asymmetry is conservative for paper trading (paper results will be strictly harsher than backtest results), but represents a formal cross-engine divergence.

---

## 3. ISSUE 2: GAP DETECTION VS FEED STALE TIMEOUT BOUNDARY ANALYSIS

### 3.1 Architectural Thresholds
- `FEED_STALE_TIMEOUT_SEC = 10.0` (`backend/config/settings.py:58`)
- `MAX_FEED_LATENCY_MS = 3000` (`backend/config/settings.py:54`)
- `SIMULATION_GAP_THRESHOLD_POINTS = 20.0` ($0.20 / oz)
- Time Gap Rule: `time_gap = (quote.timestamp_utc - prev_quote.timestamp_utc).total_seconds() >= 10.0` (`paper_broker.py:288`)
- Stale Guard: `if quote.is_stale or quote.feed_status != FeedStatus.ONLINE: return None` (`paper_broker.py:211`)

---

### 3.2 Scenario-by-Scenario Forensic Walkthrough

```mermaid
flowchart TD
    A["Incoming Quote Arrives"] --> B{"Provider Latency < 3000ms & Spread <= 80 pts?"}
    B -- No --> C["Mark quote.is_stale = True<br/>FeedStatus = STALE / DEGRADED"]
    B -- Yes --> D["Mark quote.is_stale = False<br/>FeedStatus = ONLINE"]
    C --> E["PaperBroker Line 211 Guard: BLOCKED (return None)"]
    D --> F{"Time Elapsed since prev_quote >= 10.0s?"}
    F -- Yes (>= 10s) --> G{"Jumped SL between quotes?"}
    G -- Yes --> H["Trigger GAP-THROUGH Fill<br/>(Exit Slip + Gap Slip)"]
    G -- No --> I{"Penetration >= 20 pts?"}
    F -- No (< 10s) --> I
    I -- Yes --> H
    I -- No --> J["Trigger INTRABAR TOUCH Fill<br/>(Regular Exit Slip)"]
```

#### Scenario 1: Next quote arrives after 9 seconds ($t = 9.0\text{s}$)
- **Feed Status:** Elapsed silence is $9.0\text{s} < 10.0\text{s}$. Watchdog has not tripped. Incoming quote has fresh provider timestamp. Feed is `FeedStatus.ONLINE`, `is_stale = False`.
- **PaperBroker Stale Guard:** Passes line 211.
- **Time Gap Condition:** `time_gap = (9.0s >= 10.0s) -> False`.
- **Classification:** Time-gap rule does not fire. Gap status depends purely on `penetration >= 20.0 pts`.
- **Result:** If penetration < 20 pts, executes as **INTRABAR TOUCH**. If penetration $\ge$ 20 pts, executes as **GAP-THROUGH**.

#### Scenario 2: Next quote arrives after exactly 10.0 seconds ($t = 10.0\text{s}$)
- **Feed Status:** In `feed_monitor.py:134`, `silence_sec > self.stale_timeout_sec` uses strict inequality (`> 10.0`). At exactly $10.000\text{s}$, heartbeat has not tripped. Even if tripped, the incoming quote's freshness check in `process_incoming_quote` sets `quote.is_stale = False` and `quote.feed_status = FeedStatus.ONLINE`.
- **PaperBroker Stale Guard:** Passes line 211.
- **Time Gap Condition:** `time_gap = (10.0s >= 10.0s) -> True`.
- **Stop Jump Condition:** If `prev_quote.bid > pos.sl_price` and `quote.bid <= pos.sl_price`, `jumped_sl = True`.
- **Classification:** `time_gap and jumped_sl` evaluates to `True`.
- **Result:** Executes as **GAP-THROUGH** (market quote minus $0.05$ exit slippage minus $0.10$ gap slippage), regardless of whether price penetration was small (e.g. 2 points).

#### Scenario 3: Next quote arrives after 11 seconds ($t = 11.0\text{s}$)
- **Feed Status:** Between $t=10.001\text{s}$ and $t=10.999\text{s}$, the watchdog `check_heartbeat()` may have transitioned the feed monitor state to `FeedStatus.STALE`.
- **Quote Arrival at $t=11.0\text{s}$:** When the quote is delivered to `feed_monitor.process_incoming_quote(quote)`:
  - It validates provider latency: `lag_ms = (now - quote.provider_timestamp_utc)`. If the provider tick was generated freshly within 3000ms, the monitor immediately clears staleness:
    ```python
    quote.is_stale = False
    quote.feed_status = FeedStatus.ONLINE
    self._status = FeedStatus.ONLINE
    ```
- **PaperBroker Stale Guard:** The quote delivered to `update_price(quote)` is marked `ONLINE` and `is_stale = False`. It **passes** line 211.
- **Time Gap Condition:** `time_gap = (11.0s >= 10.0s) -> True`.
- **Classification:** If `jumped_sl` is True, evaluates to **GAP-THROUGH**.
- **Reachability Conclusion:** The 10-second gap detection rule is **fully reachable** and does not conflict with `FEED_STALE_TIMEOUT_SEC`. A quote arriving after 11 seconds of silence is accepted as fresh so long as its provider generation lag is $\le 3000\text{ms}$.

#### Scenario 4: Quote crosses stop during the time gap
- If `prev_quote.bid = 2650.50` (above SL 2650.00) at $t=0$, and `quote.bid = 2649.95` (5 pts below SL) at $t=10.5\text{s}$:
  - `time_gap = 10.5s >= 10.0s` is True.
  - `jumped_sl = (2650.50 > 2650.00) and (2649.95 <= 2650.00)` is True.
  - `is_gap = True`.
  - Exit fill: $2649.95 - 0.05 - 0.10 = \mathbf{2649.80}$ (executed as full gap-through).

---

### 3.3 Confirmed Implementation Defect: Stale Quote State Pollution

#### Defect Code Inspection (`backend/broker/paper_broker.py:205-212`)
```python
205:         prev_quote = self._last_quote
206:         self._last_quote = quote
207:         if self._active_position is None:
208:             return None
209: 
210:         # Guard: Never simulate fills on stale prices
211:         if quote.is_stale or quote.feed_status != FeedStatus.ONLINE:
212:             return None
```

#### Forensic Failure Sequence
1. At $t=0$, active BUY position has $\text{SL} = \$2650.00$. A valid quote $Q_0$ arrives ($\text{Bid} = \$2651.00$). `self._last_quote` is set to $Q_0$.
2. At $t=15\text{s}$, a network hiccup causes an old delayed quote $Q_{\text{stale}}$ to arrive ($\text{Bid} = \$2648.00$, provider lag = 5000ms).
   - In `feed_monitor.py:97-98`, `quote.is_stale = True`, `quote.feed_status = FeedStatus.STALE`.
   - In `paper_broker.py:205-206`:
     - `prev_quote` receives $Q_0$ ($2651.00$).
     - `self._last_quote` is overwritten with $Q_{\text{stale}}$ ($2648.00$).
   - Line 211 trips: `quote.is_stale == True` -> Returns `None`. **No fill is simulated (correct).**
3. At $t=16\text{s}$, feed recovers. A completely fresh quote $Q_{\text{fresh}}$ arrives ($\text{Bid} = \$2647.00$, lag = 100ms, `FeedStatus.ONLINE`).
   - In `paper_broker.py:205-206`:
     - `prev_quote` is assigned `self._last_quote`, which is **$Q_{\text{stale}}$ ($\text{Bid} = \$2648.00$)**!
     - `self._last_quote` is assigned $Q_{\text{fresh}}$ ($2647.00$).
   - Line 211 passes (`is_stale == False`).
   - Line 288 evaluates `time_gap`:
     - $\Delta t = Q_{\text{fresh}}.\text{timestamp} - Q_{\text{stale}}.\text{timestamp} = 16\text{s} - 15\text{s} = \mathbf{1.0\text{s}} < 10.0\text{s}$!
     - The true elapsed time since the last valid quote ($16\text{s} - 0\text{s} = 16\text{s}$) was **erased**!
   - Line 289 evaluates `jumped_sl`:
     - `jumped_sl = prev_quote.bid > pos.sl_price`
     - Evaluates $2648.00 > 2650.00 \to \mathbf{False}$!
   - **Consequence:** `is_gap` evaluates to `False` under the time-gap rule. The system fails to recognize that the stop was jumped during the outage. It only detects a gap if the single-tick penetration $Q_{\text{fresh}} - \text{SL} \ge 20\text{ pts}$.
   - If $Q_{\text{fresh}}$ had arrived at $2649.85$ (15 pts penetration), it would execute as an intrabar touch rather than a gap-through!

---

## 4. ISSUE 3: EXISTING TEST COVERAGE AUDIT

### 4.1 Detailed Review of `test_execution_correction_step2.py`
The test suite created in Step 2 contains 15 tests. Here is the exact coverage analysis against the audit requirements:

| Required Verification Case | In Current Test Suite? | Exact Test Function | Audit Findings & Coverage Gaps |
| :--- | :---: | :--- | :--- |
| **1. Intrabar penetration below gap threshold** | **NO** | `test_03_paper_broker_intrabar_touch_buy_adverse_exit_slippage`<br>`test_04_paper_broker_intrabar_touch_sell_adverse_exit_slippage` | `test_03` and `test_04` only test $\text{penetration} = 0.0$ (`quote.bid == sl_price`). Neither tests penetrations of 5, 10, 15, or 19 points. |
| **2. Exactly 20-point penetration boundary** | **NO** | `test_05_paper_broker_gap_through_buy_slippage`<br>`test_06_paper_broker_gap_through_sell_slippage` | `test_05` tests a 50-point gap ($\text{Bid} = 2644.50$ vs $\text{SL} = 2645.00$). The exact boundary $\text{penetration} == 20.0\text{ pts}$ ($\$0.20$) is **untested**. |
| **3. Quote time gaps at 9s, 10s, 11s** | **NO** | `test_12_quote_time_gap_detection_exceeding_10s` | `test_12` only tests $\Delta t = 15.0\text{s}$. The boundary intervals at $9.0\text{s}$ (sub-threshold), $10.0\text{s}$ (exact boundary), and $11.0\text{s}$ (post-timeout) are **untested**. |
| **4. Stale feed recovery** | **NO** | `test_13_paper_broker_stale_quote_rejection` | `test_13` only tests that a stale quote is rejected. It never sends a subsequent fresh quote to verify state recovery or test for `_last_quote` pollution. |
| **5. Cross-engine parity across penetrations** | **NO** | `test_14_historical_vs_paper_broker_fill_consistency` | `test_14` tests parity at $\text{penetration} = 0.0$ and for an open-bar gap. It does not test intermediate penetrations, thereby masking the formula divergence. |

---

## 5. CONFIRMED DEFECTS VS THEORETICAL CONCERNS

### Summary Table
| Finding | Severity | Type | Description |
| :--- | :---: | :---: | :--- |
| **Defect A: Stale Quote Pollution of `_last_quote`** | **HIGH** | Confirmed Defect | Line 206 updates `self._last_quote = quote` before line 211 rejects stale quotes. Unverified/stale quotes corrupt quote time delta and price trajectory history. |
| **Defect B: Formula Divergence on Intermediate Penetration** | **MODERATE** | Architectural Asymmetry | `PaperBroker` evaluates `min(SL, Bid)` / `max(SL, Ask)`, which penalizes streaming fills by the penetration distance ($0 < d < 20\text{ pts}$), whereas the backtester executes at contractual $SL \pm S_{\text{exit}}$. |
| **Concern C: 10s Time Gap vs 10s Stale Timeout Reachability** | **NONE** | Theoretical Concern (Disproven) | The 10s gap rule is fully reachable during slow market quoting because provider timestamp latency ($\le 3000\text{ms}$) governs freshness, not inter-tick arrival interval. |
| **Concern D: Exact 20-Point Boundary Condition** | **NONE** | Correct Invariant (`>=`) | Both `penetration >= gap_threshold_usd` and `time_gap >= 10.0` use inclusive `>=`. The math is conceptually sound, though unverified in automated tests. |

---

## 6. MINIMAL RECOMMENDED CORRECTIONS (DESIGN SPECIFICATIONS ONLY)

> [!IMPORTANT]
> In accordance with the STRICT AUDIT ONLY directive, **zero code edits have been made**. The specifications below document the exact, minimal remediations for future authorized execution.

### Remediation 1: Fix Stale Quote State Pollution in `PaperBroker`
In `backend/broker/paper_broker.py`, move `self._last_quote = quote` to occur **after** all validation and stale-data guards:
```python
# PROPOSED REMEDIATION (DO NOT IMPLEMENT YET)
# 1. Guard: Never simulate fills on stale prices
if quote.is_stale or quote.feed_status != FeedStatus.ONLINE:
    return None

prev_quote = self._last_quote
self._last_quote = quote
```
*Rationale:* Stale quotes must never update the broker's memory of the last valid price quote.

### Remediation 2: Harmonize Intrabar Fill Pricing (Policy Decision Required)
To achieve bit-for-bit parity between `PaperBroker` and `BidAskIntrabarSimulator`, project leadership must choose between two alignment models:

- **Option A (Pure Contractual Touch — Matches Backtester):**
  Change PaperBroker intrabar exit to:
  - BUY: `exit_price = round(pos.sl_price - exit_slip_usd, 2)`
  - SELL: `exit_price = round(pos.sl_price + exit_slip_usd, 2)`
  *Advantage:* 100% mathematical parity across all non-gap penetrations ($0 \le d < 20\text{ pts}$).  
  *Limitation:* If a streaming tick jumped to $2649.95$, filling at $2649.95$ implies zero slippage from current market quote.

- **Option B (Market-Aware Backtester — Matches PaperBroker):**
  Retain PaperBroker's `min(SL, Bid)` / `max(SL, Ask)` and update the backtester to estimate intrabar execution degradation when candle low penetrates SL deeply.  
  *Advantage:* Realistic execution conservatism.  
  *Limitation:* Requires heuristic intrabar distribution assumptions in M1 candle backtests.

*Recommendation:* **Option A** is standard in institutional paper brokers where ticks arrive within normal spread bands and slippage is modeled by the dedicated adverse slippage parameter ($0.05$).

### Remediation 3: Add Missing Edge-Case Verification Tests
Expand `backend/tests/unit/test_execution_correction_step2.py` with 5 targeted tests:
1. `test_16_buy_sell_intermediate_penetration_5_15_19_pts`
2. `test_17_exact_20_point_penetration_boundary`
3. `test_18_quote_time_gap_boundaries_9s_10s_11s`
4. `test_19_stale_feed_recovery_and_state_preservation`
5. `test_20_cross_engine_intermediate_penetration_behavior`

---

## 7. AUDIT SIGN-OFF & STOP CONDITION ENFORCEMENT

- **Production Code Modified:** NONE (0 lines modified)
- **Test Code Modified:** NONE (0 lines modified)
- **Strategy Backtests Executed:** NONE (0 backtests executed)
- **Parameter Optimization:** NONE (0 parameter sweeps)
- **Spread Gate (80 pts) / Freshness Rule (10s):** PRESERVED UNCHANGED.
- **Report Files Generated:**
  1. Primary Report: `data/historical/research_2024_2025/step4h_final_audit/step7_4_step2a_execution_consistency_audit.md`
  2. Artifact Copy: `step7_4_step2a_execution_consistency_audit.md`

**STATUS: AUDIT COMPLETE. STANDING BY FOR USER REVIEW AND AUTHORIZATION.**
