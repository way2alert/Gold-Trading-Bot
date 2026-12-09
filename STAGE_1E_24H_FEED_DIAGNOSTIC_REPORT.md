# STAGE 1E — 24-HOUR LIVE SIFTINGIO FEED DIAGNOSTIC REPORT

**Project:** `F:/Ibrahim/XAUUSD Trading Bot` (XAUUSD AI TRADER v2.1)  
**Execution Mode:** STRICT PAPER SIMULATION ONLY (Zero Live Broker Execution)  
**Capture Window (UTC):** `2026-11-30T15:57:58.150592+00:00` to `2026-12-01T15:57:58.317951+00:00` (`86,400.3s` / `24.00 hours`, `run_sessions = 1`)  
**Capture Window (IST):** `2026-11-30 09:27:58 PM IST` to `2026-12-01 09:27:58 PM IST`  
**Official Observation DB (`data/paper_trading.db`):** **ABSENT** (`False` — Not Initialized, `0 / 60` Official Days)  
**Final Classification:** **`FEED_DIAGNOSTIC_FAIL`**

---

## 1. Executive Summary

An uninterrupted **24.00-hour (`86,400.3s`)** controlled diagnostic live-feed capture was completed on SiftingIO Free tier (`SIFTINGIO_INDICATIVE_SPOT`) following the Windows clock sync and Stage 1D.1 precision/heartbeat fixes, using isolated diagnostic storage ([stage1e_verify.db](file:///F:/Ibrahim/XAUUSD%20Trading%20Bot/data/stage1e_diag/stage1e_verify.db)) and preserving all prior reports.

- **Engineering Reliability (PASS):** The pipeline processed **`847,253` live ticks** continuously in a single session with **`0` system errors**, **`0` clock-skew rejections**, **`0` stale-quote rejections**, **`0` duplicate/out-of-order timestamps**, **`0` Stage 1D.1 spread-validation disagreements**, and continuous adapter heartbeat updates right through shutdown.
- **SiftingIO Free-Tier Data Suitability (FAIL):** Over a full 24-hour market cycle, SiftingIO Free tier failed core daily observation qualification thresholds in [ObservationConfig](file:///F:/Ibrahim/XAUUSD%20Trading%20Bot/backend/observation/models.py#L66-L77):
  - **H1 Candles Formed:** **`2`** vs. minimum **`20` required** (`10.0%` of gate — Candidate C cannot run)
  - **M1 Candles Formed:** **`1,106`** vs. minimum **`1,200` required** (`92.2%` of gate)
  - **Average Raw Spread:** **`97.1002` points** (`$0.971`) vs. **`<= 80.0` points** allowed (`67.23%` of all ticks rejected for wide spread)
  - **Feed `ONLINE` Uptime:** **`32.8%`** (`28,337.35s` ONLINE vs. `57,542.75s` / `66.60%` DEGRADED)
  - **Gap Interruptions:** **`171` M1 gaps** (`19,980.0s` / `5.55 hours` total missed candle time) aborted partial higher-timeframe bars for 21 of the 24 hours.

**Decision:** Classified as **`FEED_DIAGNOSTIC_FAIL`**. Do **NOT** initialize `data/paper_trading.db` or start the 60-day observation campaign on SiftingIO Free tier. Proceed (upon user authorization) to **Stage 2 — Live Data Provider Readiness**.

---

## 2. Diagnostic Artifacts & Official Isolation

All artifacts were written strictly to [data/stage1e_diag/](file:///F:/Ibrahim/XAUUSD%20Trading%20Bot/data/stage1e_diag) via [stage1e_24h_diagnostic.py](file:///F:/Ibrahim/XAUUSD%20Trading%20Bot/scratch/stage1e_24h_diagnostic.py):

- Summary: [stage1e_summary.json](file:///F:/Ibrahim/XAUUSD%20Trading%20Bot/data/stage1e_diag/stage1e_summary.json) (`is_final: true`, `official_db_exists: false`)
- Checkpoints: [stage1e_checkpoint.json](file:///F:/Ibrahim/XAUUSD%20Trading%20Bot/data/stage1e_diag/stage1e_checkpoint.json)
- Daemon Telemetry Snapshot: [sifting_24h_telemetry.json](file:///F:/Ibrahim/XAUUSD%20Trading%20Bot/data/stage1e_diag/sifting_24h_telemetry.json) (`daemon_status: "COMPLETED"`)
- Event Logs: [candles.jsonl](file:///F:/Ibrahim/XAUUSD%20Trading%20Bot/data/stage1e_diag/candles.jsonl) (`1,248` candles), [gaps.jsonl](file:///F:/Ibrahim/XAUUSD%20Trading%20Bot/data/stage1e_diag/gaps.jsonl) (`171` gaps), [status_transitions.jsonl](file:///F:/Ibrahim/XAUUSD%20Trading%20Bot/data/stage1e_diag/status_transitions.jsonl) (`2,473` transitions)
- Diagnostic DB: [stage1e_verify.db](file:///F:/Ibrahim/XAUUSD%20Trading%20Bot/data/stage1e_diag/stage1e_verify.db) (lock `stage1e_verify.lock` cleanly removed on exit)
- Official DB check: `Path("data/paper_trading.db").exists() == False`

---

## 3. Complete 24-Hour Quantitative Metrics

Source: [stage1e_summary.json](file:///F:/Ibrahim/XAUUSD%20Trading%20Bot/data/stage1e_diag/stage1e_summary.json)

### 3.1 Quote, Latency & Uptime Summary

| Metric | Measured 24h Value |
| :--- | :--- |
| **Elapsed Capture Duration** | `86,400.3 sec` (`24.00 hrs`, `1` continuous session) |
| **Authentication / Subscription** | `AUTHENTICATED` / `SUBSCRIBED` (`auth_acks = 2`, `sub_acks = 2`) |
| **Provenance Source** | `SIFTINGIO_INDICATIVE_SPOT` (`is_live_provider = True`, `live_websocket`) |
| **Total Received Ticks** | `847,253` |
| **Valid Quotes (`<= 80.0` pts)** | `277,635` (`32.77%`, `effective_frequency_hz = 3.21`) |
| **Rejected Quotes (`> 80.0` pts)** | `569,618` (`67.23%` — `100%` wide-spread rejections) |
| **Invalid / Stale / Clock-Skew / Dup / OoO** | `0` / `0` / `0` / `0` / `0` |
| **Feed `ONLINE` Duration / Pct** | **`28,337.35 sec`** (**`32.8%`**) |
| **Feed `DEGRADED` Duration / Pct** | `57,542.75 sec` (`66.60%`) |
| **Feed `STALE` Duration / Pct** | `519.10 sec` (`0.60%`) |
| **Feed `DISCONNECTED` Duration / Pct** | `1.09 sec` (`0.001%`) |
| **Reconnect / Disconnect Counters** | `reconnect_count = 2` (initial + 1 reconnect), `disconnect_count = 13` (includes backoff retries during 1 outage) |
| **Timestamp Latency (`local - provider`)** | `min = -132.34 ms`, `avg = 144.02 ms`, `max = 1,344.76 ms` (`0` outside `±3000 ms`) |
| **Latency Distribution** | `-3000..0ms: 14,737` \| `<25ms: 5,163` \| `25–50ms: 6,238` \| `50–100ms: 52,461` \| `100–500ms: 768,294` \| `500–3000ms: 360` |
| **Processing Latency (`ms/tick`)** | `min = 0.0171 ms`, `avg = 0.4752 ms`, `max = 27.1251 ms` |
| **Status Transitions Logged** | `2,473` (`DEGRADED->ONLINE: 1,236`, `ONLINE->DEGRADED: 1,234`, `DISCONNECTED->DEGRADED: 1`, `ONLINE->STALE: 1`, `STALE->DEGRADED: 1`) |
| **System Errors** | `0` (`[]`) |

### 3.2 Spread Distribution (All `847,253` Live Ticks)

| Statistic | Points (`1 pt = $0.01`) | Dollar Equivalent |
| :--- | :---: | :---: |
| **Minimum** | `37.99` | `$0.3799` |
| **10th Percentile (`p10`)** | `54.3` | `$0.543` |
| **25th Percentile (`p25`)** | `70.1` | `$0.701` |
| **Median (`p50`)** | **`95.2`** | `$0.952` |
| **Average** | **`97.1002`** | `$0.9710` |
| **75th Percentile (`p75`)** | `111.3` | `$1.113` |
| **90th Percentile (`p90`)** | `132.5` | `$1.325` |
| **Maximum** | `275.93` | `$2.7593` |

Bucket counts: `<30pt: 0 (0.00%)` | `30–50pt: 45,926 (5.42%)` | `50–80pt: 231,709 (27.35%)` | `>80pt: 569,618 (67.23%)`.

### 3.3 Candle Formation & Market-Data Gap Summary

- **Closed Candles Recorded ([candles.jsonl](file:///F:/Ibrahim/XAUUSD%20Trading%20Bot/data/stage1e_diag/candles.jsonl)):**
  - `M1`: **`1,106`** (spanning `2026-11-30T15:58:00Z` to `2026-12-01T15:56:00Z`)
  - `M5`: **`121`** (`2026-11-30T16:00:00Z` to `2026-12-01T15:50:00Z`)
  - `M15`: **`19`** (`2026-11-30T16:00:00Z` to `2026-12-01T15:30:00Z`)
  - `H1`: **`2`** (`2026-12-01T13:00:00Z` with `34,436` ticks and `2026-12-01T14:00:00Z` with `34,750` ticks)
- **Gaps ([gaps.jsonl](file:///F:/Ibrahim/XAUUSD%20Trading%20Bot/data/stage1e_diag/gaps.jsonl)):** `171` gaps totaling `19,980.0 sec` (`5.55 hrs`), `min = 60.0s`, `avg = 116.84s`, `max = 3,660.0s` (`22:01Z`–`23:02Z` daily bullion rollover break/wide spread).
- **Mid-Run WebSocket Outage (`~00:58Z`–`01:07Z`):** At `2026-12-01T00:58:14.556850Z`, `FeedMonitor` detected `Feed silence for 10.9s exceeded timeout (10.0s)` (`ONLINE -> STALE`), producing a `480.0s` M1 candle gap (`max interval = 529,980.4 ms`) while the adapter cleanly executed exponential backoff and re-authenticated (`reconnect_count = 2`, `auth_acks = 2`, `sub_acks = 2`).

---

## 4. Hourly Breakdown Across Global Sessions

Derived directly from [status_transitions.jsonl](file:///F:/Ibrahim/XAUUSD%20Trading%20Bot/data/stage1e_diag/status_transitions.jsonl), [candles.jsonl](file:///F:/Ibrahim/XAUUSD%20Trading%20Bot/data/stage1e_diag/candles.jsonl), and [gaps.jsonl](file:///F:/Ibrahim/XAUUSD%20Trading%20Bot/data/stage1e_diag/gaps.jsonl):

| UTC Hour | IST Start | `ONLINE` Time (%) | `M1` | `M5` | `M15` | `H1` | Gaps (Missed Sec) | Session Observation |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| `11-30 15:00` *(2m)* | `20:30` | `1.1m` (`1.8%`) | `2` | `0` | `0` | `0` | `0 (0s)` | Run start `15:57:58Z` |
| `11-30 16:00` | `21:30` | `15.8m` (`26.4%`) | `53` | `6` | `2` | `0` | `7 (420s)` | NY afternoon, spread oscillation |
| `11-30 17:00` | `22:30` | `16.4m` (`27.3%`) | `46` | `4` | `0` | `0` | `9 (840s)` | NY afternoon |
| `11-30 18:00` | `23:30` | `14.2m` (`23.7%`) | `44` | `2` | `0` | `0` | `12 (960s)` | Late NY |
| `11-30 19:00` | `00:30` | `8.2m` (`13.7%`) | `42` | `5` | `0` | `0` | `9 (1080s)` | Thin late NY |
| `11-30 20:00` | `01:30` | `13.8m` (`23.0%`) | `50` | `4` | `0` | `0` | `6 (600s)` | Pre-rollover |
| `11-30 21:00` | `02:30` | `11.0m` (`18.4%`) | `42` | `4` | `1` | `0` | `8 (1080s)` | Rollover approach |
| `11-30 22:00` | `03:30` | `0.2m` (`0.3%`) | `1` | `0` | `0` | `0` | `1 (3660s)` | Daily rollover break (`61m` gap) |
| `11-30 23:00` | `04:30` | `18.0m` (`30.0%`) | `51` | `5` | `0` | `0` | `6 (420s)` | Asia open |
| `12-01 00:00` | `05:30` | `13.9m` (`23.2%`) | `49` | `4` | `0` | `0` | `10 (1080s)` | Asia + `00:58Z` WS silence/reconnect |
| `12-01 01:00` | `06:30` | `13.4m` (`22.4%`) | `46` | `4` | `0` | `0` | `5 (420s)` | Tokyo session |
| `12-01 02:00` | `07:30` | `16.1m` (`26.8%`) | `52` | `7` | `0` | `0` | `7 (600s)` | Asia morning |
| `12-01 03:00` | `08:30` | `13.1m` (`21.9%`) | `43` | `2` | `0` | `0` | `9 (900s)` | Asia mid-session |
| `12-01 04:00` | `09:30` | `12.2m` (`20.3%`) | `45` | `2` | `0` | `0` | `11 (900s)` | Late Asia |
| `12-01 05:00` | `10:30` | `13.0m` (`21.7%`) | `46` | `5` | `1` | `0` | `8 (840s)` | Pre-London |
| `12-01 06:00` | `11:30` | `15.9m` (`26.5%`) | `43` | `3` | `0` | `0` | `14 (1080s)` | Pre-London |
| `12-01 07:00` | `12:30` | `5.0m` (`8.3%`) | `28` | `1` | `0` | `0` | `10 (1860s)` | London open widening |
| `12-01 08:00` | `13:30` | `12.2m` (`20.3%`) | `45` | `4` | `0` | `0` | `10 (900s)` | London morning |
| `12-01 09:00` | `14:30` | `11.8m` (`19.7%`) | `48` | `4` | `0` | `0` | `10 (840s)` | London mid-morning |
| `12-01 10:00` | `15:30` | `20.2m` (`33.7%`) | `54` | `8` | `1` | `0` | `4 (240s)` | Late London morning |
| `12-01 11:00` | `16:30` | `11.9m` (`19.9%`) | `46` | `5` | `1` | `0` | `8 (840s)` | London midday |
| `12-01 12:00` | `17:30` | `36.9m` (`61.4%`) | `53` | `7` | `2` | `0` | `7 (420s)` | Pre-NY liquidity tightening |
| **`12-01 13:00`** | `18:30` | **`60.0m` (`100.0%`)** | **`60`** | **`12`** | **`4`** | **`1`** | **`0 (0s)`** | **NY Open: full zero-gap H1 bar** |
| **`12-01 14:00`** | `19:30` | **`60.0m` (`100.0%`)** | **`60`** | **`12`** | **`4`** | **`1`** | **`0 (0s)`** | **London/NY Overlap: full zero-gap H1 bar** |
| `12-01 15:00` *(58m)* | `20:30` | `57.8m` (`96.4%`) | `57` | `11` | `3` | `0` | `0 (0s)` | Clean until capture ended `15:57:58Z` |

**Key Structural Finding:** During `13:00–15:57 UTC`, when SiftingIO Free-tier spreads stayed `<= 80.0` points, the pipeline operated cleanly (`100% ONLINE`, `60/60` M1 candles/hr, `0` gaps, `2` complete H1 candles). Across the remaining **21 hours**, typical SiftingIO spreads hovered near `~95–105` points (`p50 = 95.2`, `avg = 97.1`), dropping into `<= 80.0` points intermittently while leaving `4` to `14` missing minutes per hour — each missing minute cleanly triggering `CandleAggregator` partial-bar reset so zero broken H1 candles could leak into strategy evaluation.

---

## 5. Verification of Stage 1D.1 Fixes & Data Integrity

1. **Defect A (Bid/Ask Precision) — Verified Over 24h Live:**
   - Adapter wide-spread rejections (`569,618`) `==` `FeedMonitor` rejected quotes (`569,618`) `==` `spread_summary.gt_80_count` (`569,618`).
   - Exact **0-tick divergence** across `847,253` ticks (eliminating the `118`-tick rounding mismatch observed in Stage 1D).
   - 4-decimal precision preserved cleanly (`last_valid_bid: 3608.5044`, `last_valid_ask: 3609.1751`, `last_spread_points: 67.07`).
2. **Defect B (WebSocket Heartbeat) — Verified Over 24h Live:**
   - Adapter `last_heartbeat_timestamp_utc` advanced continuously up to shutdown (`2026-12-01T15:57:58.013955+00:00`, within `0.3s` of campaign end `15:57:58.317951+00:00`), cleaned up on close (`heartbeat_active: false` in final disconnected adapter snapshot).
3. **Candle & Database Integrity:**
   - `candles.jsonl` verified across all `1,248` candles (`M1=1,106`, `M5=121`, `M15=19`, `H1=2`): **`0` duplicate timestamps**, **`strictly_increasing == True`** on every timeframe.
   - `stage1e_verify.db` verified completely isolated and clean (`paper_positions: 0`, `signal_audit_log: 0`, `daily_metrics: 0`, `circuit_breaker_events: 0`, `audit_events: 0`) — Candidate C correctly did NOT fire without sufficient valid H1 history (`>= 20`+ indicator warmup) and no wide-spread or invalid quote ever produced a fill.
   - Zero replay/mock/historical/non-XAUUSD quotes (`valid_live_quotes_received: 277,635` from `SIFTINGIO_INDICATIVE_SPOT`).
   - Official database `data/paper_trading.db` remains **absent** (`False`).

---

## 6. Daily Observation Qualification Threshold Check

Comparing 24-hour SiftingIO Free-tier telemetry against the hard gates in `ObservationConfig` ([models.py](file:///F:/Ibrahim/XAUUSD%20Trading%20Bot/backend/observation/models.py#L66-L77)):

| Daily Observation Gate | Required Threshold | Stage 1E 24h Measured | Gate Result |
| :--- | :--- | :--- | :---: |
| **Valid Quotes / Day** | `>= 5,000` | `277,635` | **PASS** |
| **Valid M1 Candles / Day** | `>= 1,200` | **`1,106`** (`-94`) | **FAIL** |
| **Valid H1 Candles / Day** | `>= 20` | **`2`** (`-18`) | **FAIL** |
| **Average Spread** | `<= 80.0 pts` | **`97.1002 pts`** (`+17.10`) | **FAIL** |
| **Feed `ONLINE` Availability** | Majority session / Candidate C continuity | **`32.8% ONLINE`** (`66.60% DEGRADED`) | **FAIL** |
| **Clock-Skew / Invalid Quotes** | `0` unhandled / within `±3000 ms` | `0` rejections | **PASS** |
| **System Errors** | `0` | `0` | **PASS** |

---

## 7. Final Classification & Next Step Recommendation

**Classification:** **`FEED_DIAGNOSTIC_FAIL`**

**Evidence-Based Conclusion:**
- The engineering pipeline (clock sync, provenance enforcement, precision fix, heartbeat watchdog, zero-gap candle integrity, and 24-hour paper daemon stability) is working reliably with zero software errors.
- However, **SiftingIO Free tier is empirically unsuitable for the 60-day observation campaign** under unchanged risk/spread/integrity rules (`MAX_ALLOWED_SPREAD_POINTS = 80.0`, no gap-stitching): its indicative spread sits at `median = 95.2` / `avg = 97.1` pts for ~21 hours/day, yielding only **`2 / 20` H1 candles** and **`1,106 / 1,200` M1 candles** over 24 hours.
- **Do NOT** relax the `80.0`-point spread guard or weaken `CandleAggregator` gap resets to force SiftingIO Free tier to pass, and **do NOT** initialize `data/paper_trading.db`.

**Recommended Next Step (Awaiting User Approval):**
1. **STOP** Stage 1E here — official `data/paper_trading.db` stays uninitialized (`0 / 60` days).
2. Proceed to **Stage 2 — Live Data Provider Readiness (`STAGE_2_PROVIDER_READINESS_REPORT.md`)** to evaluate and qualify a tighter-spread live `XAUUSD` data provider (such as `MassiveForexAdapter` / paid tier or an MT5/ECN-grade live quote feed whose typical spreads sit well below `80.0` points across Asian, London, and NY sessions) before starting Stage 3.
