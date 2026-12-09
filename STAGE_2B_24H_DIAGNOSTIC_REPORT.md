# STAGE 2B — 24-HOUR LIVE TRADEWILL MT5 DIAGNOSTIC REPORT

**Project:** `F:/Ibrahim/XAUUSD Trading Bot` (XAUUSD AI TRADER v2.1)  
**Broker / Server / Login:** `TradeWill` / `TradewillGlobal-Server` / Login `5582816` (`DEMO`, `USD`, `1:500`)  
**Symbol Audited:** `XAUUSD` (`100.0` oz/lot, `digits = 2`, `point = 0.01`)  
**Execution Mode:** STRICT PAPER SIMULATION ONLY (`order_send()` = `0`, Algo Trading = `OFF`, `ENABLE_TRADEWILL_ADAPTER = False`)  
**Capture Window (UTC):** `2026-12-02T08:17:13.708167+00:00` to `2026-12-03T08:17:13.999010+00:00` (`86,400.29 s` / `24.00 hrs`, `run_sessions = 1`)  
**Capture Window (IST):** `2026-12-02 01:47:13 PM IST` to `2026-12-03 01:47:13 PM IST`  
**Official Observation DB (`data/paper_trading.db`):** **ABSENT** (`False` — Not Initialized, `0 / 60` Official Days)  
**Final Classification:** **`STAGE_2B_FEED_DIAGNOSTIC_PASS`** *(Read-Only 24h Feed Diagnostic Passed — Stopped Pending Explicit User Approval)*

---

## 1. Executive Summary

An uninterrupted **24.00-hour (`86,400.29 s`)** strictly read-only live quote diagnostic was completed on **TradeWill (`TradewillGlobal-Server`, Login `5582816` `DEMO`, `XAUUSD`)** following the Stage 2A adapter fixes ([STAGE_2A_FIX_REPORT.md](file:///F:/Ibrahim/XAUUSD%20Trading%20Bot/STAGE_2A_FIX_REPORT.md)), writing exclusively to isolated storage under [data/stage2b_diag/](file:///F:/Ibrahim/XAUUSD%20Trading%20Bot/data/stage2b_diag) while preserving `data/paper_trading.db == False`.

Compared against the failed Stage 1E SiftingIO Free capture ([STAGE_1E_24H_FEED_DIAGNOSTIC_REPORT.md](file:///F:/Ibrahim/XAUUSD%20Trading%20Bot/STAGE_1E_24H_FEED_DIAGNOSTIC_REPORT.md)), TradeWill `XAUUSD` delivered **institutional-grade spread tightness and near-perfect bar continuity** across Asian, London, New York, and daily rollover sessions:

- **Live Ticks & Validity:** **`321,518`** unique ticks received (`3.72 Hz`), **`321,493`** accepted valid (**`99.9922%`** valid — vs. `32.77%` on SiftingIO Free), with `0` invalid quotes, `0` clock-skew leaks, `0` duplicate timestamps, `0` out-of-order ticks, and `0` system errors.
- **Spread Dominance:** **`avg = 14.6935` pts (`$0.1469`)**, **`median = 14.0` pts**, **`p90 = 16.0` pts** — **`6.6x` tighter** than SiftingIO Free (`97.1002` pts average). Over **`99.9975%`** of all ticks (`321,510 / 321,518`) were `<= 80.0` pts (`99.252% <= 20.0` pts; `99.909% <= 30.0` pts), with only `8` isolated spike ticks (`81`–`100` pts) rejected fail-closed.
- **Candle Continuity & Candidate C Viability:** **`1,379` M1**, **`274` M5**, **`90` M15**, and **`21` H1 candles** (`100%` — **`21 / 21`** — of all complete open UTC hours in the 24h window!), with **`1` gap** total (`3,660.0 s` strictly during the scheduled `21:59–23:00 UTC` daily bullion market close) and **`0` mid-session candle gaps**.
- **Feed Availability:** **`95.74%` ONLINE** over the full 24h clock (**`99.96%` ONLINE** during open market hours outside the scheduled 1-hour rollover close), with only **`15` total status transitions** (vs. `2,473` on SiftingIO Free) and automatic ~`2 s` terminal reconnect recovery.

**Decision:** Classified as **`STAGE_2B_FEED_DIAGNOSTIC_PASS`** for live market-data quality and adapter stability. **STOPPED here** — `data/paper_trading.db` remains absent (`False`), `ENABLE_TRADEWILL_ADAPTER` remains `False`, and **Stage 3 / 60-day observation has NOT started** pending your explicit approval (including engineering/compliance decisions noted in Sections 6 & 7).

---

## 2. Diagnostic Artifacts & Safety / Isolation Verification

All artifacts were written strictly to [data/stage2b_diag/](file:///F:/Ibrahim/XAUUSD%20Trading%20Bot/data/stage2b_diag) via [stage2b_mt5_24h_diagnostic.py](file:///F:/Ibrahim/XAUUSD%20Trading%20Bot/scratch/stage2b_mt5_24h_diagnostic.py):

- **Final Summary:** [stage2b_summary.json](file:///F:/Ibrahim/XAUUSD%20Trading%20Bot/data/stage2b_diag/stage2b_summary.json) (`is_final: true`, `run_sessions: 1`, `cumulative_elapsed_sec: 86400.29`, `official_db_exists: false`)
- **Checkpoints & Histogram:** [stage2b_checkpoint.json](file:///F:/Ibrahim/XAUUSD%20Trading%20Bot/data/stage2b_diag/stage2b_checkpoint.json) (final checkpoint + full spread bin histogram)
- **Live Daemon Telemetry Snapshot:** [mt5_24h_telemetry.json](file:///F:/Ibrahim/XAUUSD%20Trading%20Bot/data/stage2b_diag/mt5_24h_telemetry.json) (`daemon_status: "COMPLETED"`, `elapsed_seconds: 86400.0`, `server_utc_offset_minutes: 120`, `heartbeat_active: true`)
- **Event Logs:**
  - [candles.jsonl](file:///F:/Ibrahim/XAUUSD%20Trading%20Bot/data/stage2b_diag/candles.jsonl) (`1,764` total closed candles: `1,379` M1, `274` M5, `90` M15, `21` H1)
  - [gaps.jsonl](file:///F:/Ibrahim/XAUUSD%20Trading%20Bot/data/stage2b_diag/gaps.jsonl) (`1` entry: scheduled `21:59Z -> 23:00Z` rollover break)
  - [status_transitions.jsonl](file:///F:/Ibrahim/XAUUSD%20Trading%20Bot/data/stage2b_diag/status_transitions.jsonl) (`15` transitions)
- **Diagnostic SQLite DB:** [stage2b_verify.db](file:///F:/Ibrahim/XAUUSD%20Trading%20Bot/data/stage2b_diag/stage2b_verify.db) (lock `stage2b_verify.lock` removed cleanly on exit)
  - Exact SQLite row counts verified: `circuit_breaker_state: 0`, `circuit_breaker_events: 0`, `daily_metrics: 0`, `paper_positions: 0`, `signal_audit_log: 0`, `audit_events: 0`.
- **Preflight & Safety Checks:**
  - Terminal: `Tradewill Global MT5 Terminal` (`build 6367`, `terminal_connected: true`, `terminal_trade_allowed: false` / Algo Trading **OFF**)
  - Account: Login `5582816`, Server `TradewillGlobal-Server`, Mode `DEMO`, Currency `USD`, Leverage `500`, `MetaTrader5==5.0.6231`
  - Repo config invariant: `ENABLE_TRADEWILL_ADAPTER = False`, `ACTIVE_BROKER = "paper"` in [settings.py](file:///F:/Ibrahim/XAUUSD%20Trading%20Bot/backend/config/settings.py#L123-L131)
  - `order_send()` calls executed: **`0`**
  - Official DB check: `Path("data/paper_trading.db").exists() == False`

---

## 3. Complete 24-Hour Quantitative Metrics & Head-to-Head Comparison

Sources: [stage2b_summary.json](file:///F:/Ibrahim/XAUUSD%20Trading%20Bot/data/stage2b_diag/stage2b_summary.json), [mt5_24h_telemetry.json](file:///F:/Ibrahim/XAUUSD%20Trading%20Bot/data/stage2b_diag/mt5_24h_telemetry.json), and [STAGE_1E_24H_FEED_DIAGNOSTIC_REPORT.md](file:///F:/Ibrahim/XAUUSD%20Trading%20Bot/STAGE_1E_24H_FEED_DIAGNOSTIC_REPORT.md).

### 3.1 TradeWill 24h vs. SiftingIO Free 24h (Stage 1E Baseline)

| Metric | Stage 1E — SiftingIO Free (`SIFTINGIO_INDICATIVE_SPOT`) | Stage 2B — TradeWill MT5 Demo (`MT5_READ_ONLY_TICK_FEED`) | Change / Assessment |
| :--- | :--- | :--- | :--- |
| **Capture Duration / Sessions** | `86,400.3 s` / `1` session | **`86,400.29 s`** / **`1`** uninterrupted session | Parity (`24.00 hrs`) |
| **Total Unique Ticks** | `847,253` | `321,518` (`+ 454,480` deduplicated unchanged IPC polls) | `3.72 Hz` active deduplicated tick flow |
| **Valid Quotes (`<= 80.0` pts)** | `277,635` (**`32.77%`**) | **`321,493`** (**`99.9922%`**) | **`+67.22 pp`** higher quote acceptance |
| **Rejected Quotes Total** | `569,618` (`67.23%`) | **`25`** (**`0.0078%`**) | `99.996%` fewer rejections |
| **Rejection Breakdown** | Wide spread: `569,618`, Stale: `0`, Skew: `0` | Wide spread: **`8`**, Stale (`>3000 ms`): **`17`**, Skew/Invalid/Dup/OoO: **`0`** | Clean fail-closed filtering |
| **Feed `ONLINE` Time / Pct** | `28,337.35 s` (**`32.8%`**) | **`82,721.86 s`** (**`95.74%`** total; **`99.96%`** excl. 1h close) | **`+62.94 pp`** uptime |
| **Feed `DEGRADED` Duration** | `57,542.75 s` (`66.60%`) | **`0.0 s`** (**`0.00%`**) | Eliminated spread degradation |
| **Feed `STALE` / `DISCONNECTED`** | `519.10 s` (`0.60%`) / `1.09 s` | `3,678.27 s` (`3,649.2 s` rollover + `29.07 s` brief pauses) / `0.16 s` | Only `6` non-rollover quiet pauses (`10.1–17.1 s`) |
| **Status Transitions** | `2,473` | **`15`** | Stable continuous feed |
| **Average Spread (`pts`)** | `97.1002` (`$0.9710`) | **`14.6935`** (`$0.1469`) | **`6.61x` tighter** (`-82.41 pts`) |
| **Median (`p50`) Spread (`pts`)** | `95.2` (`$0.9520`) | **`14.0`** (`$0.1400`) | **`6.80x` tighter** |
| **Spread `p10` / `p25` / `p75` / `p90`** | `54.3` / `70.1` / `111.3` / `132.5` | **`14.0` / `14.0` / `16.0` / `16.0`** | Extremely flat across sessions |
| **Spread Max (`pts`)** | `275.93` | `100.0` (top accepted bin `<= 80.0`: `80.0`) | Only `8` spikes `> 80.0` |
| **`M1` / `M5` / `M15` Candles** | `1,106` / `121` / `19` | **`1,379`** / **`274`** / **`90`** | All active minutes captured |
| **`H1` Candles Formed** | **`2`** (`10%` of gate) | **`21`** (`105%` of gate; `21/21` possible full hours) | **Full Candidate C viability** |
| **Gaps Detected / Duration** | `171` gaps / `19,980.0 s` (`5.55 hrs`) | **`1` gap** / `3,660.0 s` (scheduled daily close only) | **`0` intraday gaps** |
| **System Errors** | `0` | **`0`** (`[]`) | Clean 24h runtime |

### 3.2 TradeWill Spread Distribution Details (`321,518` Ticks)

Derived from `spread_summary` and `spread_histogram.bins` in [stage2b_checkpoint.json](file:///F:/Ibrahim/XAUUSD%20Trading%20Bot/data/stage2b_diag/stage2b_checkpoint.json):

- **Percentile Profile (`1 pt = $0.01`):** `min = 14.0`, `p10 = 14.0`, `p25 = 14.0`, **`median = 14.0`**, **`average = 14.6935`**, `p75 = 16.0`, `p90 = 16.0`, `max = 100.0`.
- **Cumulative Acceptance Buckets:**
  - `<= 20.0` pts: **`319,112` ticks (`99.252%`)** — dominated by `14.0` pts (`211,708`), `16.0` pts (`82,206`), `15.0` pts (`22,695`), `17.0` pts (`1,486`), `18.0`–`20.0` pts (`1,017`)
  - `<= 30.0` pts: **`321,224` ticks (`99.909%`)** (matching `PaperBroker` default `SIMULATION_SPREAD_POINTS = 30.0` comfortably!)
  - `<= 50.0` pts: **`321,467` ticks (`99.984%`)**
  - **`<= 80.0` pts (`MAX_ALLOWED_SPREAD_POINTS`):** **`321,510` ticks (`99.9975%`)**
  - **`> 80.0` pts (fail-closed rejected):** **`8` ticks (`0.0025%`)** — specifically `81.0` (`1`), `85.0` (`1`), `100.0` (`6`).

---

## 4. Hourly Breakdown Across Global Sessions (`2026-12-02 08:17Z` -> `2026-12-03 08:17Z`)

Reconstructed directly from [candles.jsonl](file:///F:/Ibrahim/XAUUSD%20Trading%20Bot/data/stage2b_diag/candles.jsonl), [gaps.jsonl](file:///F:/Ibrahim/XAUUSD%20Trading%20Bot/data/stage2b_diag/gaps.jsonl), and [status_transitions.jsonl](file:///F:/Ibrahim/XAUUSD%20Trading%20Bot/data/stage2b_diag/status_transitions.jsonl):

| UTC Hour | IST Start | Window | `ONLINE` Time (%) | `M1` | `M5` | `M15` | `H1` *(open ts)* | `M1` Ticks | Gaps (Sec) | Session Observation |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| `12-02 08:00` | `13:30` | `42.8m` | `42.8m` (`100.0%`) | `43` | `8` | `2` | `0` | `8,390` | `0 (0s)` | Start `08:17:13Z` (London morning, partial start hour) |
| `12-02 09:00` | `14:30` | `60.0m` | `60.0m` (`100.0%`) | `60` | `12` | `4` | **`1`** | `10,647` | `0 (0s)` | London morning |
| `12-02 10:00` | `15:30` | `60.0m` | `60.0m` (`100.0%`) | `60` | `12` | `4` | **`1`** | `9,852` | `0 (0s)` | Late London morning |
| `12-02 11:00` | `16:30` | `60.0m` | `60.0m` (`100.0%`) | `60` | `12` | `4` | **`1`** | `8,134` | `0 (0s)` | London midday |
| `12-02 12:00` | `17:30` | `60.0m` | `60.0m` (`100.0%`) | `60` | `12` | `4` | **`1`** | `9,102` | `0 (0s)` | Pre-NY |
| `12-02 13:00` | `18:30` | `60.0m` | `60.0m` (`100.0%`) | `60` | `12` | `4` | **`1`** | `22,559` | `0 (0s)` | NY Open surge |
| `12-02 14:00` | `19:30` | `60.0m` | `60.0m` (`100.0%`) | `60` | `12` | `4` | **`1`** | `22,697` | `0 (0s)` | London/NY overlap peak volume |
| `12-02 15:00` | `20:30` | `60.0m` | `60.0m` (`100.0%`) | `60` | `12` | `4` | **`1`** | `21,114` | `0 (0s)` | NY afternoon |
| `12-02 16:00` | `21:30` | `60.0m` | `60.0m` (`100.0%`) | `60` | `12` | `4` | **`1`** | `16,164` | `0 (0s)` | NY afternoon |
| `12-02 17:00` | `22:30` | `60.0m` | `60.0m` (`100.0%`) | `60` | `12` | `4` | **`1`** | `12,340` | `0 (0s)` | NY afternoon |
| `12-02 18:00` | `23:30` | `60.0m` | `60.0m` (`100.0%`) | `60` | `12` | `4` | **`1`** | `11,261` | `0 (0s)` | Late NY |
| `12-02 19:00` | `00:30` | `60.0m` | `60.0m` (`100.0%`) | `60` | `12` | `4` | **`1`** | `10,136` | `0 (0s)` | Late NY |
| `12-02 20:00` | `01:30` | `60.0m` | `60.0m` (`100.0%`) | `60` | `12` | `4` | **`1`** | `9,672` | `0 (0s)` | Pre-rollover |
| `12-02 21:00` | `02:30` | `60.0m` | `59.0m` (`98.4%`) | `59` | `11` | `3` | `0` | `5,034` | `1 (3660s)` | Market close `21:59Z`; `4` brief `STALE` pauses (`10.7–14.2 s`) |
| `12-02 22:00` | `03:30` | `60.0m` | `0.0m` (`0.0%`) | `0` | `0` | `0` | `0` | `0` | `0 (0s)` | Scheduled daily XAUUSD bullion rollover break (`STALE`) |
| `12-02 23:00` | `04:30` | `60.0m` | `59.9m` (`99.9%`) | `60` | `12` | `4` | **`1`** | `8,788` | `0 (0s)` | Reopen `23:00:03Z` (`3` wide ticks rejected cleanly, full H1) |
| `12-03 00:00` | `05:30` | `60.0m` | `60.0m` (`100.0%`) | `60` | `12` | `4` | **`1`** | `11,257` | `0 (0s)` | Early Asia |
| `12-03 01:00` | `06:30` | `60.0m` | `59.7m` (`99.5%`) | `60` | `12` | `4` | **`1`** | `23,331` | `0 (0s)` | Asia surge (`01:06:50Z` disconnect auto-recovered in `2s`) |
| `12-03 02:00` | `07:30` | `60.0m` | `60.0m` (`100.0%`) | `60` | `12` | `4` | **`1`** | `21,928` | `0 (0s)` | Tokyo active |
| `12-03 03:00` | `08:30` | `60.0m` | `60.0m` (`100.0%`) | `60` | `12` | `4` | **`1`** | `15,005` | `0 (0s)` | Asia mid-session |
| `12-03 04:00` | `09:30` | `60.0m` | `60.0m` (`100.0%`) | `60` | `12` | `4` | **`1`** | `10,383` | `0 (0s)` | Late Asia |
| `12-03 05:00` | `10:30` | `60.0m` | `60.0m` (`100.0%`) | `60` | `12` | `4` | **`1`** | `15,437` | `0 (0s)` | Pre-London |
| `12-03 06:00` | `11:30` | `60.0m` | `60.0m` (`100.0%`) | `60` | `12` | `4` | **`1`** | `19,878` | `0 (0s)` | Pre-London (`12` stale ticks `>3000 ms` blocked fail-closed) |
| `12-03 07:00` | `12:30` | `60.0m` | `60.0m` (`100.0%`) | `60` | `12` | `4` | **`1`** | `13,678` | `0 (0s)` | London Open (`5` stale ticks `>3000 ms` blocked fail-closed) |
| `12-03 08:00` | `13:30` | `17.2m` | `17.2m` (`100.0%`) | `17` | `3` | `1` | `0` | `4,653` | `0 (0s)` | Clean until capture finished at `08:17:13.999Z` |

---

## 5. Adapter, Candle, and Fail-Closed Integrity Audit

1. **Zero Candle Corruption / Zero Gap-Stitching:**
   - Every closed bar in [candles.jsonl](file:///F:/Ibrahim/XAUUSD%20Trading%20Bot/data/stage2b_diag/candles.jsonl) across all four timeframes (`M1=1,379`, `M5=274`, `M15=90`, `H1=21`) has **`0` duplicate timestamps** and **`0` non-monotonic timestamps** (`strictly_increasing == True`).
   - Across the scheduled rollover break (`21:59:00Z -> 23:00:00Z`, `3,660.0s`), `CandleAggregator` properly emitted a `GapDetectedEvent` (`gaps.jsonl`) and discarded the incomplete `21:00Z` H1 accumulator instead of stitching broken bars.
2. **Rejection & Recovery Handling Verified:**
   - **Pre-Rollover Quiet Ticks (`21:09Z`, `21:14Z`, `21:41Z`, `21:57Z`):** `FeedMonitor` flagged `10.7s–15.0s` quiet market intervals as `STALE` and recovered to `ONLINE` cleanly (`1.0–3.7s` later) as soon as new quotes arrived.
   - **Rollover Reopen Wide Spreads (`22:59Z–23:00Z` & subsequent spikes):** `8` ticks exceeding `80.0` pts (`81.0`, `85.0`, `100.0` x6) were fail-closed rejected by `MT5ReadOnlyQuoteAdapter`. Notice at rollover reopen `23:00:00Z`, spread quickly tightened back `<= 80.0` pts, preserving the full `23:00Z` H1 candle!
   - **Brief Terminal Server Disconnect (`01:06:50Z`):** `disconnect_count` incremented to `1`; adapter recovered within `~2s` (`reconnect_count: 2`) by `01:06:53Z` without losing the `01:00Z` M1 or H1 candle.
   - **Four Short Stale Quote Bursts (`06:36:53Z`, `06:38:20Z`, `07:28:55Z`, `07:36:20Z`):** `17` delayed terminal ticks (`lag = 4,043.2 ms` to `9,822.2 ms > +3000 ms`) were fail-closed rejected at adapter level (`stale_quotes_count = 17`), so `FeedMonitor` saw `rejected_quotes_count = 0`, `clock_skew_quotes_count = 0`, and zero bad bars reached `CandleAggregator`.
3. **Diagnostic Shutdown Snapshot Distinction (Observed in Outputs):**
   - [mt5_24h_telemetry.json](file:///F:/Ibrahim/XAUUSD%20Trading%20Bot/data/stage2b_diag/mt5_24h_telemetry.json) (captured prior to `disconnect()`) shows the live steady-state values: `feed_status = "ONLINE"`, `authentication_status = "CONNECTED"`, `subscription_status = "SELECTED"`, `server_utc_offset_minutes = 120`, `heartbeat_active = true`.
   - [stage2b_summary.json](file:///F:/Ibrahim/XAUUSD%20Trading%20Bot/data/stage2b_diag/stage2b_summary.json) (built after clean `await daemon.stop()` / `disconnect()`) records post-shutdown flags (`feed_status = "DISCONNECTED"`, `is_live_provider = false`, `authenticated = false`, `subscribed = false`) because `MT5ReadOnlyQuoteAdapter.get_provenance_metadata()` checks active live IPC flags (`self._is_connected and self._terminal_connected`).
4. **Paper Strategy & Isolation Verification:**
   - [stage2b_verify.db](file:///F:/Ibrahim/XAUUSD%20Trading%20Bot/data/stage2b_diag/stage2b_verify.db) contains `0` paper trades, `0` signals (`Candidate C` properly held at `<= 21/200 H1 bars` warmup gate), and `0` circuit breakers; official `data/paper_trading.db` remains absent (`False`).

---

## 6. Daily Observation Qualification Threshold Check & Engineering Finding

Evaluating TradeWill's 24-hour capture against `ObservationConfig` ([models.py](file:///F:/Ibrahim/XAUUSD%20Trading%20Bot/backend/observation/models.py#L72-L82)) and `ObservationLifecycleTracker.evaluate_day_qualification()` ([tracker.py](file:///F:/Ibrahim/XAUUSD%20Trading%20Bot/backend/observation/tracker.py#L295-L371)):

| Daily Observation Gate | Required Threshold | Stage 2B 24h Measured | Gate Result |
| :--- | :--- | :--- | :---: |
| **Valid Quotes / Day** | `>= 5,000` | **`321,493`** (`64.3x` min) | **PASS** |
| **Valid M1 Candles / Day** | `>= 1,200` | **`1,379`** (`+179`) | **PASS** |
| **Valid H1 Candles / Day** | `>= 20` | **`21`** (`+1`, `21/21` open hrs) | **PASS** |
| **Average Spread** | `<= 80.0 pts` | **`14.6935 pts`** (`median 14.0`) | **PASS** |
| **Max Accepted Spread** | `<= 80.0 pts` | **`<= 80.0 pts`** *(8 rejected spikes: `81–100`)* | **PASS *(see note below)*** |
| **Feed `ONLINE` Availability** | Majority session / Candidate C continuity | **`95.74%`** (`99.96%` open market hrs) | **PASS** |
| **Clock-Skew Leaks / Invalid Quotes** | `0` unhandled / within `±3000 ms` | **`0`** clock-skew, **`0`** invalid (`17` stale blocked) | **PASS** |
| **System Errors** | `0` | **`0`** (`[]`) | **PASS** |

### Pre-Stage 3 Engineering Findings (Not Modified Yet)

1. **`ObservationDailySummary.max_spread_points` Scope ([tracker.py](file:///F:/Ibrahim/XAUUSD%20Trading%20Bot/backend/observation/tracker.py#L337-L345)):**
   - `evaluate_day_qualification()` enforces `if summary.max_spread_points > self.config.max_allowed_spread_points` (`80.0`), marking the entire day `INCOMPLETE_OBSERVATION_DAY`.
   - When an MT5 feed runs at `14.69` pts average (`99.9975% <= 80.0` pts) yet rejects `8` momentary rollover/micro-spike ticks of `81–100` pts fail-closed at the adapter, **passing raw rejected tick max (`100.0` pts) into `max_spread_points` would falsely reject an otherwise clean trading day**, whereas recording `max_spread_points` from **accepted valid quotes** (`<= 80.0` pts) and separately logging rejected wide-spread tick counts keeps the gate accurate without relaxing the `80.0`-point protection on trades or bars.
2. **Adapter Wiring Intentionally Held Off:**
   - `ENABLE_TRADEWILL_ADAPTER` remains `False` in [settings.py](file:///F:/Ibrahim/XAUUSD%20Trading%20Bot/backend/config/settings.py#L128-L131) and `--provider mt5_readonly` is **not yet wired** into the official daemon CLI (`paper_runner.py`). This must be explicitly discussed and approved before initializing Stage 3.
3. **EET Daylight Saving Switch (`+120 min` -> `+180 min`):**
   - During Dec 2–3, `TradewillGlobal-Server` ran steadily at `+120 min` (`UTC+02:00`). Over a multi-month 60-day campaign crossing seasonal DST changes, auto-calibration/reconnect handling for `+120 <-> +180 min` transitions should be verified.
4. **Operational Host Requirement:**
   - Running MT5 Python IPC requires `Tradewill Global MT5 Terminal` (`terminal64.exe`, Algo Trading `OFF`) running on Windows outside any IPC-restricted sandbox.

---

## 7. India Regulatory & Compliance Boundaries (`FEMA` / `RBI` / `SEBI`)

Preserving strict transparency before any future Stage 3 or post-Stage-6 decision (per Section 6 of [STAGE_2A_ADAPTER_TEST_REPORT.md](file:///F:/Ibrahim/XAUUSD%20Trading%20Bot/STAGE_2A_ADAPTER_TEST_REPORT.md#L96-L118)):

- **Current State Compliance (`100%` Paper R&D):** Zero live orders (`order_send() = 0`), Algo Trading disabled, `$0` funds deposited/remitted, and purely `DEMO` quote ingestion into local `PaperBroker` simulation.
- **Boundary Before Any Live Capital Deployment from India:** TradeWill (`TradewillGlobal-Server`) is an **offshore** broker outside SEBI/IFSCA jurisdiction. Under **FEMA, 1999** and **RBI Electronic Trading Platform (ETP) / Alert List** rules, Indian residents are prohibited from remitting INR/LRS funds to or trading leveraged offshore spot-gold/FX CFDs (`XAUUSD`). Passing this technical 24h read-only `DEMO` feed diagnostic validates **only our software pipeline and strategy paper-trading behavior** — it does **NOT** authorize funding or live trading on TradeWill from India without formal Indian legal/FEMA counsel clearance or pivoting to a compliant SEBI-regulated domestic instrument.

---

## 8. Stopped Here — Awaiting Your Explicit Approval

Per your instructions:
- **`data/paper_trading.db` was NEVER initialized (`False`, `0 / 60` official days).**
- **Stage 3 / 60-day observation has NOT been started.**
- **Zero `order_send()`, zero strategy/risk changes, Algo Trading remains `OFF`, `ENABLE_TRADEWILL_ADAPTER` remains `False`.**

### Recommended Next Actions (Pending Your Review)
1. Review this Stage 2B 24-hour diagnostic report (`321,493` valid ticks, `14.69` pt avg spread, `1,379` M1 / `21` H1 candles, `0` intraday gaps, `95.74%` total / `99.96%` open-hours ONLINE).
2. Confirm how you want to proceed before any Stage 3 preparation:
   - Approve wiring the Stage 3 read-only `--provider mt5_readonly` CLI path (`PaperBroker` only, `max_spread_points` measured on accepted valid quotes with rejected spikes logged separately, zero `order_send()`) + pre-Stage 3 verification checklist, **OR**
   - Request any additional checks/cleanup (e.g., git commit of Stage 2A/2B reports) first.
