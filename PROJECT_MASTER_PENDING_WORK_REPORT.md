# XAUUSD Algo Trading — Master Pending Work & Project Status Audit Report

**Project Root:** `D:\Ibrahim\XAUUSD_Algo_Trading` (XAUUSD AI TRADER v2.1)  
**Audit Date:** `2026-12-03` (`IST UTC+05:30`)  
**Audit Mode:** STRICTLY READ-ONLY *(zero edits to source code, tests, configs, Candidate C, risk limits, or `data/paper_trading.db*`; zero packages installed; zero downloads triggered)*  
**Overall Project Classification:** **`OFFLINE_ENGINEERING_MATURE / STRATEGY_AND_LIVE_READINESS_BLOCKED`**  
*(Offline paper infrastructure is built and regression-tested, while strategy edge validation failed OOS and live-data / regulatory prerequisites keep all live trading and 60-day qualification halted.)*

---

## 1. Executive Status Summary

| Domain | Verified PC1 Status | Reported / Baseline Claim | Key Reality & Verdict |
| :--- | :---: | :--- | :--- |
| **Core Backend & Paper Simulation Engine** | **VERIFIED COMPLETE (Offline)** | Phase 1–6, B1–B6, 7.4, 3A–3E complete | `564/564` offline `backend/tests` pass *(excluding `5` DB-opening tests in [test_phase_b6_full_dashboard.py](file:///d:/Ibrahim/XAUUSD_Algo_Trading/backend/tests/integration/test_phase_b6_full_dashboard.py))*. Risk limits (`0.5%`, `1.5%`, `3/day`, `2` consecutive loss pause, `1` pos, `80.0`-pt spread gate) & Convention B verified intact. |
| **Canonical Historical Data (`2024–2026 YTD`)** | **VERIFIED BIT-FOR-BIT** | 2024, 2025, 2026 YTD complete | All 6 canonical BID/ASK M1 CSVs (`355,892` + `354,435` + `325,719` bar pairs) match recorded SHA-256 hashes identically. |
| **Candidate C (`CANDIDATE_C_H1_M15`) Strategy** | **FAILED / NO-GO** | Failed untouched 2026 OOS acceptance gate | 2026 untouched OOS (`134` trades): Net **`+$126.93`**, **NPF `1.0403`** (`< 1.25` required), WR `35.82%`, Expectancy `$0.95`, **DSR `0.5844`** (`< 0.95`). Locked frozen; NOT approved for live or Stage 3. |
| **Phase 2C Strategy Research (`19` Variants)** | **NO-GO PROMOTION** | `NO_GO_PROMOTION_STAY_IN_OFFLINE_RESEARCH` | `0/18` active variants beat 2024 negative edge; `0/19` survive `DSR >= 0.95` or BH-FDR `q <= 0.05`. Strategy viability requires multi-regime `2019–2023` data & fundamental redesign. |
| **Phase 2D Audit (`2019–2023` Feasibility)** | **MISSING ON DISK** | Audit baseline referenced externally | Zero Phase 2D report/artifact exists in workspace. |
| **Stage 2E (`2019–2023` Pilot & Bulk Data)** | **BLOCKED / PARTIAL** | Pilot & acquisition pipeline pending | `2019` (`6,818` pairs) & `2020` (`6,840` pairs) PASSED; `2021` hit **HTTP 429** (`BLOCKED_OR_FAILED`); `2022` & `2023` NOT RUN; `bulk_acquisition_authorized = false`. |
| **Stage 1E Live Feed (`SiftingIO Free`)** | **REPORTED FAIL (PC2)** | `FEED_DIAGNOSTIC_FAIL` | `97.10` pt avg spread (`67.23% > 80.0` pts), `32.8%` ONLINE, only `2/20` H1 bars. Permanently restricted to monitoring-only on PC1. |
| **Live Feeds on PC1 (`Massive`, `Finnhub`, `TwelveData`)** | **UNVERIFIED / BLOCKED** | Massive blocked on missing key | `.env` absent on PC1; `MASSIVE_API_KEY`, `FINNHUB_API_KEY`, `TWELVEDATA_API_KEY`, `GEMINI_API_KEY` missing; only `SIFTING_API_KEY` exists in Windows HKCU env. `Finnhub` runs `OFFLINE` (blocks entries fail-closed). |
| **Stage 2B TradeWill MT5 (`PC2` vs `PC1`)** | **PC1 PROTOTYPE ISOLATED; PC2 TERMINAL ONLY** | PC2 24h demo feed PASS; PC1 prototype ready | **PC2 claim (unverified live on PC1):** `321,493` valid ticks, `14.69` pt avg spread, `MetaTrader5==5.0.6231` on Python `3.14.4`. **PC1 fact:** `MetaTrader5` NOT installed (`Python 3.13.7`, compatible PyPI wheel verified), `NO-GO` for direct overwrite of `observation/`, isolated prototype (`10/10` staging+prototype tests pass), active `backend/` untouched. |
| **60-Day Observation Campaign (`data/paper_trading.db`)** | **INITIALIZED `0 / 60` (ON HOLD)** | Reports inconsistently claim `ABSENT` | PC1 filesystem shows `data/paper_trading.db` (`94,208 B`, initialized `2026-11-30`), `-wal`, `-shm`, stale `paper_trading.lock` (`Nov 30`), and interrupted `sifting_24h_telemetry.json` (`17m`). Zero valid observation days (`0/60`); halted. |
| **Broker Execution / Deployment / Compliance** | **LOCKED / UNIMPLEMENTED** | Intentionally disabled; India FEMA blocker | `ACTIVE_BROKER="paper"`, `ENABLE_TRADEWILL_ADAPTER=False`, `UNVERIFIED_TRADEWILL_XAUUSD_SPEC`, zero `order_send()`, zero Docker/CI/service configs, offshore CFD trading prohibited under India FEMA/RBI ETP rules. |

---

## 2. Stage-Wise Completion Status (Verified vs. Reported)

> **Legend:** **VERIFIED COMPLETE** = directly confirmed via PC1 files & tool execution; **REPORTED COMPLETE** = documented in PC2/prior reports without live PC1 reproduction; **PARTIAL / BLOCKED / FAILED / NO-GO / NOT STARTED**.

| Stage / Phase | Scope | Status | Verification Distinction & Evidence |
| :--- | :--- | :---: | :--- |
| **Phases 1–5** | Indicators, BI5 ingestion, deterministic strategy, Phase 4 risk controls, `PaperBroker` SQLite engine | **VERIFIED COMPLETE** | Active code + offline tests pass (`564/564` non-b6 `backend/tests`). Corrected counts in [CORRECTED_PHASE_COMPLETION_MATRIX.csv](file:///d:/Ibrahim/XAUUSD_Algo_Trading/reports/FINAL_PROJECT_COMPLETION/FINAL_AUDIT/CORRECTED_PHASE_COMPLETION_MATRIX.csv). |
| **Phase 6 & Phase B1–B6** | FastAPI server/routes, WS telemetry, paper sandbox DB, 6-tab frontend dashboard | **VERIFIED COMPLETE (Offline / Dev Gaps)** | [frontend/index.html](file:///d:/Ibrahim/XAUUSD_Algo_Trading/frontend/index.html), `static/js/*`, `backend/api/*` present; offline API tests pass (`test_phase_b6_full_dashboard.py` excluded here to avoid opening `data/paper_trading.db`). Hardcoded dev fallback key & minor endpoint bugs remain (Section 4). |
| **Sub-Phases 7.1–7.4 (Steps 1–4B)** | 2024 canonical pipeline, Convention B SL/fill parity, M5 2024–2025 friction backtest forensic audit | **VERIFIED COMPLETE** | 2024 CSV hashes verified; `STEP4B_FORMAL_CLOSURE.md` reconciles M5 baseline failure (`855` trades, `-$4,498.79`, NPF `0.8033`). |
| **Sub-Phase 7.5 (Live Feed Readiness & Offline Replay)** | `MassiveForexAdapter` handshake fix, `TwelveData` disqualification, `SiftingForexAdapter`, offline replay (`10/10`) | **PARTIAL (Offline Complete / Live Unverified)** | Offline/loopback tests pass ([COMPREHENSIVE_PAPER_READINESS_REPORT.md](file:///d:/Ibrahim/XAUUSD_Algo_Trading/reports/phase7_5/COMPREHENSIVE_PAPER_READINESS_REPORT.md)). [MASSIVE_LIVE_CONNECTIVITY_TEST.md](file:///d:/Ibrahim/XAUUSD_Algo_Trading/reports/phase7_5/MASSIVE_LIVE_CONNECTIVITY_TEST.md) **INCONCLUSIVE** (`MASSIVE_API_KEY` missing, weekend). |
| **Phase 10 (Offline Master Closure)** | Offline gate audit (`decision_framework.py`) | **VERIFIED COMPLETE (Superseded)** | [OFFLINE_COMPLETION_MASTER_REPORT.md](file:///d:/Ibrahim/XAUUSD_Algo_Trading/reports/phase10/OFFLINE_COMPLETION_MASTER_REPORT.md) (`2026-11-28`); predates Dec 2026 failures. |
| **Observation Phases 1–3E** | Option-A `live_massive`-only provenance, UTC rollover, `WatchdogGate`, `WarmupCacheManager` | **VERIFIED COMPLETE (Code) / `0/60` (Campaign)** | Code & offline unit tests (`test_phase1..3e`) verified passing. PC1 DB initialized `2026-11-30` as `FEED_UNAVAILABLE_DAY` ([PAPER_OBSERVATION_INITIALIZATION_REPORT.md](file:///d:/Ibrahim/XAUUSD_Algo_Trading/reports/observation/PAPER_OBSERVATION_INITIALIZATION_REPORT.md)). |
| **Phase 2 (2026 Acquisition & Untouched OOS)** | Acquire 2026 YTD (`2026-01-01`–`12-01`) + untouched OOS validation of frozen Candidate C | **VERIFIED COMPLETE — STRATEGY FAILED** | `670` BI5 files, `325,719` canonical M1 pairs verified SHA-256 ([dukascopy_2026](file:///d:/Ibrahim/XAUUSD_Algo_Trading/data/historical/dukascopy_2026/manifests/acquisition_and_validation_summary_2026.json)). Verdict: **`FAILED_OUT_OF_SAMPLE_ACCEPTANCE`** (`NPF 1.0403`, `DSR 0.5844`). |
| **Phase 2B (Candidate C Forensic Audit)** | Root-cause analysis of 2026 OOS failure vs 2024/2025 | **VERIFIED COMPLETE** | [forensic_2026_investigation_report.md](file:///d:/Ibrahim/XAUUSD_Algo_Trading/data/historical/backtest_results/phase2_2026_oos/forensic_2026_investigation_report.md): `M15 EMA200` filtered `0/2543` setups; `ADX 22–32` drag `-$424.72`; counter-trend BUY losses `-$443.42`; raw `GPF 1.0885`. |
| **Phase 2C (Strategy Research, 19 Variants)** | Isolated `2024–2025` feature/filter/exit ablation (`0` 2026 leakage) | **VERIFIED COMPLETE — NO-GO PROMOTION** | [phase2c_research_report.md](file:///d:/Ibrahim/XAUUSD_Algo_Trading/data/historical/backtest_results/phase2c_research/phase2c_research_report.md): `0/18` variants positive in 2024; `0/19` survive DSR or BH-FDR (`NO_GO_PROMOTION_STAY_IN_OFFLINE_RESEARCH`). |
| **Phase 2D (2019–2023 Feasibility Audit)** | Audit 2019–2023 Dukascopy historical readiness | **NOT FOUND / UNVERIFIED ON DISK** | Zero Phase 2D documents or scripts exist anywhere in repository. |
| **Stage 2E (2019–2023 Pilot & Acquisition Prep)** | 5-day pilots (`2019–2023`) + `run_2019_2023_acquisition.py` bulk pipeline | **PARTIAL / BLOCKED AT `2021` PILOT** | [pilot_report_2019_2023.md](file:///d:/Ibrahim/XAUUSD_Algo_Trading/data/historical/dukascopy_2019_2023_pilot/pilot_report_2019_2023.md): `2019` PASS, `2020` PASS, `2021` **HTTP 429 FAIL**, `2022–2023` NOT RUN; bulk acquisition blocked (`false`). |
| **Stage 1E (SiftingIO Free 24h Diagnostic)** | 24h live capture on PC2 (`847,253` ticks) | **REPORTED COMPLETE — FEED FAILED** | [STAGE_1E_24H_FEED_DIAGNOSTIC_REPORT.md](file:///d:/Ibrahim/XAUUSD_Algo_Trading/STAGE_1E_24H_FEED_DIAGNOSTIC_REPORT.md): `FEED_DIAGNOSTIC_FAIL` (not reproduced independently on PC1). |
| **Stage 2A / 2B PC2 (TradeWill MT5 Read-Only 24h)** | `MT5ReadOnlyQuoteAdapter` + 24h TradeWill Demo capture on PC2 (`321,518` ticks) | **REPORTED COMPLETE (PC2) / UNVERIFIED LIVE (PC1)** | [STAGE_2B_24H_DIAGNOSTIC_REPORT.md](file:///d:/Ibrahim/XAUUSD_Algo_Trading/STAGE_2B_24H_DIAGNOSTIC_REPORT.md): PC2 passed (`14.69` pt spread, `21/21` H1 bars), but `MetaTrader5` & terminal IPC are **not** verified on PC1. |
| **Stage 2B PC2→PC1 Transfer, Compatibility Review & Prototype** | Verified transfer staging, architecture review, isolated PC1 prototype | **VERIFIED COMPLETE (ISOLATED)** | `verify_transfer.py` = `PASS_ISOLATED_AND_PRESERVED` (`13/13` baselines, `17/17` payloads); [STAGE_2B_COMPATIBILITY_REVIEW.md](file:///d:/Ibrahim/XAUUSD_Algo_Trading/transfer_staging/stage2b_pc2/STAGE_2B_COMPATIBILITY_REVIEW.md) = **NO-GO direct merge**; isolated prototype (`10/10` tests pass), production wiring ON HOLD. |
| **Stage 3+ (60-Day Paper Observation, Spec Verification, Micro-Lot Live)** | Live 60d forward observation, broker contract certification, FIX/broker bridge, live trading | **NOT STARTED / ON HOLD** | Blocked by Candidate C failure, missing live feed/provenance decision, `UNVERIFIED` specs, zero broker execution adapter, and India FEMA/RBI rules. |

---

## 3. Comprehensive Inventory of Outstanding & Pending Tasks

1. **Task:** **Complete Stage 2E 2021–2023 Pilot Recovery (`2021` resume + `2022`, `2023`)**
   - **Current Status:** `BLOCKED / PARTIAL` (`2019` & `2020` passed; `2021` aborted on `2021-01-12` HTTP 429; `2022–2023` not run).
   - **Evidence / Reference:** [pilot_summary_2019_2023.json](file:///d:/Ibrahim/XAUUSD_Algo_Trading/data/historical/dukascopy_2019_2023_pilot/pilot_summary_2019_2023.json), [run_2019_2023_acquisition.py](file:///d:/Ibrahim/XAUUSD_Algo_Trading/backend/backtesting/run_2019_2023_acquisition.py).
   - **Why Incomplete:** Dukascopy HTTP 429 rate limiting interrupted the `2021` pilot after `1,380` pairs (`2021-01-11`), halting `2022–2023`.
   - **Dependency / Blocker:** Remote Dukascopy endpoint rate limits; user authorization to run `run_2019_2023_acquisition.py` pilot resume with conservative backoff.
   - **Mandatory or Optional:** **Mandatory** *(prerequisite before `2019–2023` bulk research data)*.
   - **Recommended Next Step:** Obtain explicit authorization, resume Stage 2E pilots with `>= 45s` rate-limit cooldown, verify all 5 years `>= 90` H1 bars & plausible spreads.

2. **Task:** **Execute Full `2019–2023` Canonical Dukascopy Acquisition & SHA-256 Validation**
   - **Current Status:** `NOT STARTED / HARD-BLOCKED` (`bulk_acquisition_authorized: false`).
   - **Evidence / Reference:** [pilot_report_2019_2023.md](file:///d:/Ibrahim/XAUUSD_Algo_Trading/data/historical/dukascopy_2019_2023_pilot/pilot_report_2019_2023.md); zero `dukascopy_2019`–`2023` directories in `data/historical/`.
   - **Why Incomplete:** Requires all 5 pilot years (`2019–2023`) to pass first plus explicit bulk-run approval (~`3,650` requests across 5 years).
   - **Dependency / Blocker:** Stage 2E pilot completion, Dukascopy rate limits, explicit approval.
   - **Mandatory or Optional:** **Mandatory** *(only path to out-of-2024/2025/2026 strategy R&D without overfitting)*.
   - **Recommended Next Step:** Run year-by-year resumable `--execute-bulk` acquisition and verify bit-for-bit SHA-256 manifests once pilots pass.

3. **Task:** **Recover Missing Phase 2D Documentation (or Formally Close Audit Gap)**
   - **Current Status:** `MISSING ON DISK` (referenced in Stage 2E prompt/baseline, zero files present).
   - **Evidence / Reference:** Repo-wide file & symbol search (`reports/`, `data/historical/`, `backend/backtesting/`) returned `0` Phase 2D files.
   - **Why Incomplete:** Report was never committed/copied to PC1 workspace.
   - **Dependency / Blocker:** Needs either transfer from source workstation or formal archival reconstruction from `pilot_report_2019_2023.md` / `historical_data_validation_report.md`.
   - **Mandatory or Optional:** **Optional** *(audit hygiene / traceability)*.
   - **Recommended Next Step:** Locate/import missing Phase 2D audit artifact or log its waiver when closing Stage 2E.

4. **Task:** **Fundamental Strategy Redesign & Multi-Year Walk-Forward Research (`2019–2023` -> `2024` -> `2025` -> Untouched `2026`)**
   - **Current Status:** `NOT STARTED / BLOCKED` (Candidate C & 18 Phase 2C variants failed/NO-GO).
   - **Evidence / Reference:** [candidate_c_2026_oos_validation_report.md](file:///d:/Ibrahim/XAUUSD_Algo_Trading/data/historical/backtest_results/phase2_2026_oos/candidate_c_2026_oos_validation_report.md), [phase2c_research_report.md](file:///d:/Ibrahim/XAUUSD_Algo_Trading/data/historical/backtest_results/phase2c_research/phase2c_research_report.md).
   - **Why Incomplete:** Candidate C loses across non-rally regimes (`2024`: `-$1,012.56`; `2026`: NPF `1.0403`), and simple parameter/EMA/ADX/exit tweaks failed multiple-testing survival (`0/19` DSR/FDR pass). Needs genuinely structural signal redesign developed on `2019–2023` (or non-leaked folds) before re-testing `2024`/`2025`/`2026`.
   - **Dependency / Blocker:** `2019–2023` canonical dataset acquisition (Stage 2E).
   - **Mandatory or Optional:** **Mandatory** *(cannot advance any strategy to 60d/live until positive OOS edge & DSR >= 0.95 exist)*.
   - **Recommended Next Step:** Design and test regime-robust hypothesis on `2019–2023` after Stage 2E completes, keeping `2026` sealed for final OOS gate.

5. **Task:** **Governance Decision on Official 60-Day Feed Provenance (`live_massive` vs. `MT5_READ_ONLY_TICK_FEED`)**
   - **Current Status:** `PENDING AUTHORIZATION / ARCHITECTURAL CONFLICT`.
   - **Evidence / Reference:** [STAGE_2B_COMPATIBILITY_REVIEW.md](file:///d:/Ibrahim/XAUUSD_Algo_Trading/transfer_staging/stage2b_pc2/STAGE_2B_COMPATIBILITY_REVIEW.md), [backend/observation/models.py](file:///d:/Ibrahim/XAUUSD_Algo_Trading/backend/observation/models.py#L59-L79), [backend/observation/tracker.py](file:///d:/Ibrahim/XAUUSD_Algo_Trading/backend/observation/tracker.py#L409-L415).
   - **Why Incomplete:** PC1 strictly forbids `"mt5"` from incrementing 60d valid days (`OFFICIAL_MASSIVE_ALLOWED_SOURCES = {"live_massive"}`), whereas PC2 `models.py`/`tracker.py` removed SiftingIO locks and permitted MT5 + SiftingIO. Active codebase has no authorized official alternative to `live_massive`.
   - **Dependency / Blocker:** Explicit user policy decision (subscribe to Massive Starter `$49/mo` vs. create an audited, SiftingIO-locked `MT5_READ_ONLY_TICK_FEED` official campaign option).
   - **Mandatory or Optional:** **Mandatory** *(governs whether MT5 or Massive feeds can legally increment official observation days)*.
   - **Recommended Next Step:** Approve either Massive API key provisioning OR an additive `MT5_READ_ONLY_TICK_FEED` campaign policy (preserving `SIFTINGIO_INDICATIVE_SPOT` lock).

6. **Task:** **Install Optional `MetaTrader5==5.0.6231` & Verify Live Terminal IPC on PC1 (`DEMO` Read-Only)**
   - **Current Status:** `NOT STARTED / PENDING APPROVAL` (PyPI `cp313` wheel compatibility verified offline).
   - **Evidence / Reference:** [STAGE_2B_ISOLATED_INTEGRATION_REPORT.md](file:///d:/Ibrahim/XAUUSD_Algo_Trading/transfer_staging/stage2b_pc2/STAGE_2B_ISOLATED_INTEGRATION_REPORT.md); `.venv` on PC1 reports `MetaTrader5: NOT_INSTALLED`.
   - **Why Incomplete:** Explicit restriction prohibits installing packages or connecting MT5 terminals yet.
   - **Dependency / Blocker:** User authorization + local 64-bit Windows `terminal64.exe` installed/logged into read-only/Algo-OFF DEMO server on PC1.
   - **Mandatory or Optional:** **Conditional / Mandatory if using MT5 feed on PC1** *(not needed if Massive WS is used)*.
   - **Recommended Next Step:** Upon approval, install `MetaTrader5==5.0.6231` inside `.venv` on PC1 and run an isolated read-only IPC smoke test (`order_send() = 0`).

7. **Task:** **Promote Additive MT5 Prototype from `transfer_staging/stage2b_pc2/prototype/` into `backend/`**
   - **Current Status:** `ON HOLD` (isolated prototype verified `10/10` tests; active `backend/` untouched).
   - **Evidence / Reference:** [mt5_adapter_v2.py](file:///d:/Ibrahim/XAUUSD_Algo_Trading/transfer_staging/stage2b_pc2/prototype/mt5_adapter_v2.py), [observation_isolation.py](file:///d:/Ibrahim/XAUUSD_Algo_Trading/transfer_staging/stage2b_pc2/prototype/observation_isolation.py), [daemon_wiring.py](file:///d:/Ibrahim/XAUUSD_Algo_Trading/transfer_staging/stage2b_pc2/prototype/daemon_wiring.py).
   - **Why Incomplete:** Production wiring intentionally held off pending provenance policy decision, PC1 terminal verification, and explicit approval.
   - **Dependency / Blocker:** Tasks 5 & 6 + authorization to edit active `backend/` files.
   - **Mandatory or Optional:** **Conditional / Mandatory if MT5 is chosen as paper feed**.
   - **Recommended Next Step:** Wire additive `mt5_adapter`, telemetry nested dicts, connect-before-warmup ordering, DST/backoff fixes, and isolated spread tracking without merging PC2 `observation/`.

8. **Task:** **Provision Missing Live Feed & Auxiliary API Credentials (`.env` Setup)**
   - **Current Status:** `INCOMPLETE` (`.env` absent; `MASSIVE_API_KEY`, `FINNHUB_API_KEY`, `TWELVEDATA_API_KEY`, `GEMINI_API_KEY` missing on PC1).
   - **Evidence / Reference:** [settings.py](file:///d:/Ibrahim/XAUUSD_Algo_Trading/backend/config/settings.py), [PAPER_OBSERVATION_INITIALIZATION_REPORT.md](file:///d:/Ibrahim/XAUUSD_Algo_Trading/reports/observation/PAPER_OBSERVATION_INITIALIZATION_REPORT.md); boolean env check confirmed only `SIFTING_API_KEY` exists.
   - **Why Incomplete:** Without `FINNHUB_API_KEY`, [FinnhubCalendarAdapter](file:///d:/Ibrahim/XAUUSD_Algo_Trading/backend/macro/finnhub_adapter.py) runs `OFFLINE` and [EconomicNewsFilter](file:///d:/Ibrahim/XAUUSD_Algo_Trading/backend/macro/news_filter.py) blocks all new entries fail-closed; without `MASSIVE_API_KEY`, `MassiveForexAdapter` cannot connect live.
   - **Dependency / Blocker:** External vendor subscriptions / API keys + local `.env` creation (including `DASHBOARD_API_KEY`).
   - **Mandatory or Optional:** **`FINNHUB_API_KEY` & `DASHBOARD_API_KEY` Mandatory** for paper daemon entries/security; **`MASSIVE_API_KEY` Mandatory** if using Massive; `TWELVEDATA`/`GEMINI` optional/obsolete.
   - **Recommended Next Step:** Create `.env` from corrected `.env.example`, supply non-default `DASHBOARD_API_KEY` & valid `FINNHUB_API_KEY` (+ `MASSIVE_API_KEY` if selected).

9. **Task:** **Live Connectivity Proof (`Massive` WS/REST & `Finnhub` Calendar)**
   - **Current Status:** `UNVERIFIED / FAILED CLOSED` ([MASSIVE_LIVE_CONNECTIVITY_TEST.md](file:///d:/Ibrahim/XAUUSD_Algo_Trading/reports/phase7_5/MASSIVE_LIVE_CONNECTIVITY_TEST.md) halted `INCONCLUSIVE`).
   - **Evidence / Reference:** [MASSIVE_LIVE_CONNECTIVITY_TEST.md](file:///d:/Ibrahim/XAUUSD_Algo_Trading/reports/phase7_5/MASSIVE_LIVE_CONNECTIVITY_TEST.md) (executed Saturday without API key); zero live `Finnhub` verification report exists.
   - **Why Incomplete:** Never tested against live weekday `C.XAU-USD` / `C:XAUUSD` Massive streams or live Finnhub `/calendar/economic`.
   - **Dependency / Blocker:** Weekday market open + API keys (Task 8).
   - **Mandatory or Optional:** **Mandatory** before running any real-time daemon with `Finnhub` news gating or `Massive`.
   - **Recommended Next Step:** Run controlled live weekday connectivity checks (`MassiveForexAdapter` if used + `FinnhubCalendarAdapter`).

10. **Task:** **Clean Up PC1 Operational Leftovers & Reconcile Active `data/paper_trading.db` Baseline**
    - **Current Status:** `INCONSISTENT STATE` (`data/paper_trading.db`, `-wal`, `-shm`, stale `paper_trading.lock`, interrupted `17m` `sifting_24h_telemetry.json` present on PC1 vs PC2 reports claiming `ABSENT`).
    - **Evidence / Reference:** PC1 `data/` timestamps (`Nov 30`–`Dec 3`) and [sifting_24h_telemetry.json](file:///d:/Ibrahim/XAUUSD_Algo_Trading/data/sifting_24h_telemetry.json) (`elapsed_seconds: 1020.3`, `daemon_status: "RUNNING"`); [PAPER_OBSERVATION_INITIALIZATION_REPORT.md](file:///d:/Ibrahim/XAUUSD_Algo_Trading/reports/observation/PAPER_OBSERVATION_INITIALIZATION_REPORT.md) (`0/60`, Day 1 `FEED_UNAVAILABLE_DAY`).
    - **Why Incomplete:** Prior `Nov 30` Sifting run exited without clearing `paper_trading.lock` (`pid: 25268`) or completing 24h capture, and PC2 diagnostic runs happened on an uninitialized DB copy.
    - **Dependency / Blocker:** Explicit user authorization before touching `data/paper_trading.*`.
    - **Mandatory or Optional:** **Mandatory** before starting any future paper daemon on PC1.
    - **Recommended Next Step:** With authorization, safely archive/clear stale lock & pre-campaign `FEED_UNAVAILABLE_DAY` test DB before launching any future campaign.

11. **Task:** **Fix 9 Active Backend Bugs, Dependency Gaps, Git/Documentation Drift**
    - **Current Status:** `UNRESOLVED` (code inspection verified).
    - **Evidence / Reference:** Section 4 table below (`dependencies.py`, `analytics.py`, `market.py`, `paper_runner.py`, `paper_broker.py`, `risk/manager.py`, `market_data/__init__.py`, `requirements.txt`, `commit_and_push.py`, `PHASE_COMPLETION_MATRIX.csv`).
    - **Why Incomplete:** Defects discovered during audit/review have not been patched under read-only constraints.
    - **Dependency / Blocker:** User authorization to modify active source files + regression run.
    - **Mandatory or Optional:** **Security/Config/Dependency fixes Mandatory** (`DASHBOARD_API_KEY`, `websockets` in `requirements.txt`, telemetry/equity/health query bugs); documentation sync recommended.
    - **Recommended Next Step:** Apply targeted patches in a dedicated bugfix PR once read-only phase ends.

12. **Task:** **Execute 60-Day Real-Time Forward Paper Observation Campaign (Stage 3)**
    - **Current Status:** `NOT STARTED / ON HOLD` (`0 / 60` valid days).
    - **Evidence / Reference:** Zero valid days in PC1 DB ([test_phase_b6_full_dashboard.py#L433-L449](file:///d:/Ibrahim/XAUUSD_Algo_Trading/backend/tests/integration/test_phase_b6_full_dashboard.py#L433-L449)); [STAGE_2B_24H_DIAGNOSTIC_REPORT.md](file:///d:/Ibrahim/XAUUSD_Algo_Trading/STAGE_2B_24H_DIAGNOSTIC_REPORT.md).
    - **Why Incomplete:** Candidate C failed OOS (`NO-GO`); no validated replacement strategy exists; official live data pipeline not active on PC1.
    - **Dependency / Blocker:** Passing redesigned strategy OOS (Task 4), verified live feed + Finnhub (Tasks 5–9), clean DB state (Task 10).
    - **Mandatory or Optional:** **Mandatory** before any broker spec verification or live pilot.
    - **Recommended Next Step:** Hold indefinitely until a redesigned strategy passes OOS + DSR gates.

13. **Task:** **Certify Broker Contract Specifications (`XAUUSD_SPEC_UNVERIFIED` -> `BROKER_VERIFIED`)**
    - **Current Status:** `LOCKED / UNVERIFIED`.
    - **Evidence / Reference:** [instrument_specs.py](file:///d:/Ibrahim/XAUUSD_Algo_Trading/backend/config/instrument_specs.py#L7-L68) (`SpecVerificationStatus.UNVERIFIED`); `BrokerPositionSizingEngine` raises `UnverifiedBrokerSpecificationError`.
    - **Why Incomplete:** Broker/jurisdiction not legally finalized and live contract specs/swaps/commission/margin not certified.
    - **Dependency / Blocker:** Regulatory jurisdiction clearance (Task 15) + Stage 3 paper completion (Task 12).
    - **Mandatory or Optional:** **Mandatory** prior to live sizing.
    - **Recommended Next Step:** Keep `UNVERIFIED` lockout permanently active until compliant broker is selected post-60d validation.

14. **Task:** **Operational Deployment, CI/CD & Production Service Infrastructure**
    - **Current Status:** `NOT STARTED` (zero `Dockerfile`, `docker-compose.yml`, CI workflows, Windows service/Task Scheduler wrappers, TLS/reverse-proxy setup, or alerting).
    - **Evidence / Reference:** Workspace root scan + [backend/api/server.py](file:///d:/Ibrahim/XAUUSD_Algo_Trading/backend/api/server.py) (`127.0.0.1` localhost only; `backtest_manager` in-memory job store).
    - **Why Incomplete:** System is currently a local Windows dev/research workspace (`git` outside default PATH; 29 modified + 25+ untracked workspace files; `commit_and_push.py` hardcoded to old Phase 7.5 commit message & appends duplicate `.gitignore` entries).
    - **Dependency / Blocker:** Strategy & 60-day paper validation (Tasks 4 & 12).
    - **Mandatory or Optional:** **Optional** for local R&D; **Mandatory** before unattended 60-day server operation or production.
    - **Recommended Next Step:** Clean/commit tracked baseline (adding `transfer_staging/` & `.zip` to `.gitignore` cleanly), then add supervised daemon runner + CI when entering Stage 3.

15. **Task:** **Resolve India Regulatory Compliance (`FEMA / RBI ETP / SEBI / IFSCA`) & Select Sanctioned Broker Execution Bridge**
    - **Current Status:** `HARD REGULATORY & ENGINEERING BLOCKER`.
    - **Evidence / Reference:** [STAGE_2B_24H_DIAGNOSTIC_REPORT.md](file:///d:/Ibrahim/XAUUSD_Algo_Trading/STAGE_2B_24H_DIAGNOSTIC_REPORT.md#L172-L178), [KNOWN_LIMITATIONS_AND_REMAINING_WORK.md](file:///d:/Ibrahim/XAUUSD_Algo_Trading/reports/FINAL_PROJECT_COMPLETION/KNOWN_LIMITATIONS_AND_REMAINING_WORK.md#L48-L59); zero live execution bridge exists in `backend/`.
    - **Why Incomplete:** Indian residents are prohibited under FEMA / RBI Alert List rules from remitting INR/LRS to or trading offshore leveraged XAUUSD CFDs (`TradeWill`), and zero sanctioned domestic/SEBI-compliant execution bridge (`FIX` / `REST`) is built.
    - **Dependency / Blocker:** Legal compliance review or instrument pivot (e.g., MCX Gold / regulated SEBI instrument or authorized offshore entity structure).
    - **Mandatory or Optional:** **Mandatory** before any real capital deployment.
    - **Recommended Next Step:** Restrict all activity strictly to zero-capital paper simulation / offline research until legal compliance and strategy viability are both satisfied.

---

## 4. Unresolved Technical Bugs, Compatibility Issues & Documentation Drift

| # | Area | Exact File & Line | Observed Defect / Compatibility Issue | Severity |
| :---: | :--- | :--- | :--- | :---: |
| 1 | **MT5 Direct Merge Conflict** | Staged PC2 [models.py](file:///d:/Ibrahim/XAUUSD_Algo_Trading/transfer_staging/stage2b_pc2/incoming/backend/observation/models.py) & [tracker.py](file:///d:/Ibrahim/XAUUSD_Algo_Trading/transfer_staging/stage2b_pc2/incoming/backend/observation/tracker.py) | Overwriting PC1 deletes 7 provenance constants, 2 SiftingIO validator locks, `SQLITE_BUSY_TIMEOUT_MS=5000`, `is_sunday_reopen_window`, `get_all_metadata`, `get_daily_summary`, `list_daily_summaries`, and leaks SiftingIO into 60d counting. Resolved only in isolated `prototype/`. | **CRITICAL** |
| 2 | **MT5 Startup Backfill Ordering** | Active [paper_runner.py](file:///d:/Ibrahim/XAUUSD_Algo_Trading/backend/daemon/paper_runner.py#L708-L723) | Runs `_backfill_warmup_if_needed()` BEFORE `provider.connect()`, causing IPC providers that require `connect()` (`fetch_historical_m1()` -> `[]`) to skip cold-start backfill. Fixed only in isolated [daemon_wiring.py](file:///d:/Ibrahim/XAUUSD_Algo_Trading/transfer_staging/stage2b_pc2/prototype/daemon_wiring.py). | **HIGH** |
| 3 | **MT5 Telemetry & DST Gaps** | Staged PC2 [mt5_adapter.py](file:///d:/Ibrahim/XAUUSD_Algo_Trading/transfer_staging/stage2b_pc2/incoming/backend/market_data/mt5_adapter.py#L349-L372), `L739-779` | Missing nested `spread_points`/`latency_ms` dicts expected by `paper_runner.py:826-827`; raw `_last_spread_points` updated before `80.0`-pt rejection; session offset permanently locked across EET/EEST DST changes; passive reconnect lacks `initialize()`/`symbol_select()`/backoff. Fixed only in [mt5_adapter_v2.py](file:///d:/Ibrahim/XAUUSD_Algo_Trading/transfer_staging/stage2b_pc2/prototype/mt5_adapter_v2.py). | **HIGH** |
| 4 | **Weak Control Auth Fallback** | [dependencies.py](file:///d:/Ibrahim/XAUUSD_Algo_Trading/backend/api/dependencies.py#L27), `L55` | Hardcodes fallback `DEFAULT_DEV_API_KEY = "xauusd-dev-control-key-9999"` when `DASHBOARD_API_KEY` env var is unset; skips `sync_windows_user_env()`. | **HIGH** |
| 5 | **Missing Runtime Dependency** | [requirements.txt](file:///d:/Ibrahim/XAUUSD_Algo_Trading/requirements.txt) | `websockets` is imported directly in `massive_adapter.py`, `twelvedata_adapter.py`, and `sifting_adapter.py` but omitted from `requirements.txt`. | **MEDIUM** |
| 6 | **Hardcoded `$10,000` Equity Base** | [paper_broker.py](file:///d:/Ibrahim/XAUUSD_Algo_Trading/backend/broker/paper_broker.py#L88), [risk/manager.py](file:///d:/Ibrahim/XAUUSD_Algo_Trading/backend/risk/manager.py#L288), `api/routes/*` | Uses static `$10,000` starting equity instead of compounding persisted account equity across multi-day restarts; `paper_runner.py:472,624` passes `slippage_cost=0.0` to `observation_runtime`. | **MEDIUM** |
| 7 | **API / Observation Read Bugs** | [analytics.py](file:///d:/Ibrahim/XAUUSD_Algo_Trading/backend/api/routes/analytics.py#L548-L552), `L681-704`, [market.py](file:///d:/Ibrahim/XAUUSD_Algo_Trading/backend/api/routes/market.py#L198) | `/api/system/health` selects `MIN(status)` (alphabetical min) for `day1_status`; `/api/config/readonly` ignores `sync_windows_user_env()` & omits `GEMINI_API_KEY`; `/api/market/snapshot` hardcodes `is_indicative_spot: True`; `backtest_manager` loses job history on restart. | **MEDIUM** |
| 8 | **Broken `__all__` & Field Naming** | [market_data/\_\_init\_\_.py](file:///d:/Ibrahim/XAUUSD_Algo_Trading/backend/market_data/__init__.py#L24), [candidate_c_coordinator.py](file:///d:/Ibrahim/XAUUSD_Algo_Trading/backend/strategy/candidate_c_coordinator.py#L260) | `__all__` exports unimported `"YahooBackfillAdapter"`; H1 ATR14 stored in legacy `atr_14_m5` schema field. | **LOW** |
| 9 | **Report & Git Script Drift** | [PHASE_COMPLETION_MATRIX.csv](file:///d:/Ibrahim/XAUUSD_Algo_Trading/reports/FINAL_PROJECT_COMPLETION/PHASE_COMPLETION_MATRIX.csv), [commit_and_push.py](file:///d:/Ibrahim/XAUUSD_Algo_Trading/commit_and_push.py), [.env.example](file:///d:/Ibrahim/XAUUSD_Algo_Trading/.env.example) | `PHASE_COMPLETION_MATRIX.csv` has 4 dead links & outdated 2025 "Pure OOS" claims; `commit_and_push.py` hardcodes stale commit message & duplicates `.gitignore` lines; `.env.example` omits `SIFTING_*` & `DASHBOARD_API_KEY`; `.gitignore` misses `transfer_staging/` & `STAGE_2B_PC1_TRANSFER.zip`; `29` modified & `25+` untracked files uncommitted. | **MEDIUM** |

---

## 5. Missing Data, Dependencies, Credentials & External Prerequisites

- **Missing Historical Data:**
  - `2021` pilot incomplete (`2021-01-12`..`15` missing after HTTP 429); `2022` & `2023` pilots not yet fetched.
  - Full `2019–2023` canonical annual archives (`5` full years of BID/ASK `.bi5` + CSVs) absent.
  - `2026` data covers YTD `2026-01-01` to `2026-12-01` (`Dec 2–31` not yet elapsed/fetched).
  - PC2 `data/stage1e_diag/` absent on PC1; PC2 `data/stage2b_diag/` exists only inside `transfer_staging/stage2b_pc2/incoming/data/stage2b_diag/`.
- **Missing Dependencies:**
  - `websockets` missing from [requirements.txt](file:///d:/Ibrahim/XAUUSD_Algo_Trading/requirements.txt).
  - `MetaTrader5` (`5.0.6231`) intentionally NOT installed on PC1 (`Python 3.13.7` AMD64 wheel `metatrader5-5.0.6231-cp313-cp313-win_amd64.whl` verified available on PyPI).
- **Missing Credentials & Configuration:**
  - `.env` absent on PC1; `MARKET_DATA_PROVIDER`, `ACTIVE_BROKER`, `ENABLE_TRADEWILL_ADAPTER` unset (falling back to code defaults).
  - `MASSIVE_API_KEY`, `FINNHUB_API_KEY`, `TWELVEDATA_API_KEY`, `GEMINI_API_KEY`, and `DASHBOARD_API_KEY` missing/empty on PC1 (only `SIFTING_API_KEY` exists in Windows User env).
- **External Prerequisites:**
  - Paid/entitled real-time BID/ASK feed credential (`Massive` Currencies Starter `$49/mo` or authorized read-only MT5 terminal + `Finnhub` API key).
  - Windows `terminal64.exe` installed & verified on PC1 if MT5 read-only feed is pursued.
  - Legal/FEMA compliance clearance & certified domestic/compliant broker API before any future real-money trading.

---

## 6. Failed Tests, Excluded Checks & Unverified Functionality

1. **Test Suites Executed Read-Only in This Audit:**
   - **Active Offline Backend Suite:** `pytest backend\tests --ignore=backend\tests\integration\test_phase_b6_full_dashboard.py -q` -> **`564 passed, 0 failed` (`263.00s`)** *(mocked/offline suites; zero live network calls)*.
   - **Staging & Isolated MT5 Prototype Suite:** `pytest transfer_staging\stage2b_pc2\test_transfer_staging.py transfer_staging\stage2b_pc2\prototype\tests\test_isolated_mt5_integration.py -v` -> **`10 passed, 0 failed` (`5.91s`)** *(3 staging + 7 prototype tests)*.
   - **Transfer & Baseline Integrity Verification:** `verify_transfer.py` -> **`PASS_ISOLATED_AND_PRESERVED`** (`13/13` PC1 baselines unchanged including `data/paper_trading.db*`, `17/17` staged files matched).
2. **Intentionally Excluded / Unrun Suites on PC1:**
   - [test_phase_b6_full_dashboard.py](file:///d:/Ibrahim/XAUUSD_Algo_Trading/backend/tests/integration/test_phase_b6_full_dashboard.py) (**`5` collected tests NOT run** because `test_production_observation_db_preserved_readonly` opens `data/paper_trading.db` with `sqlite3`).
   - Staged PC2 [test_mt5_readonly_adapter.py](file:///d:/Ibrahim/XAUUSD_Algo_Trading/transfer_staging/stage2b_pc2/incoming/backend/tests/unit/test_mt5_readonly_adapter.py) (**NOT merged/run on PC1**; test `test_mt5_paper_broker_daemon_and_provenance_isolation` fails against untouched PC1 `ObservationLifecycleTracker` due to `qualify_observation_day()` & MT5 provenance lock).
3. **Historically Failed Strategy / Feed Evaluations:**
   - Candidate C 2026 Untouched OOS Gate (`NPF 1.0403 < 1.25`, `DSR 0.5844 < 0.95`): **FAILED**.
   - Phase 2C 19-Variant Promotion Research (`0/19` DSR/BH-FDR pass, `0/18` 2024 positive): **FAILED / NO-GO**.
   - Stage 2E `2021` Dukascopy Pilot (`2021-01-12` HTTP 429): **FAILED / BLOCKED**.
   - Stage 1E SiftingIO Free 24h Feed (`97.10` pt spread, `2/20` H1 bars): **FAILED (PC2-reported)**.
   - Massive Live Connectivity Test (`2026-11-28` weekend, missing key): **INCONCLUSIVE / BLOCKED**.
4. **Unverified Live Functionality on PC1:**
   - Live weekday `MassiveForexAdapter` WS/REST, live `FinnhubCalendarAdapter` HTTP fetch, live `MetaTrader5` `terminal64.exe` IPC on PC1, 24h+ daemon soak on PC1, 60-day forward paper observation (`0/60`), and live broker order execution (absent).

---

## 7. Security, Financial-Risk & Regulatory Blockers

- **Strategy Edge Financial Risk:** Promoting Candidate C or any Phase 2C variant violates statistical falsification rules (`2024` loss `-$1,012.56`; `2026` NPF `1.0403`, bootstrap 95% Net PnL CI `[−$792.82, +$1,073.66]`, Bonferroni `p = 0.1674`). Trading real capital now carries negative/unproven expected value.
- **India FEMA / RBI Regulatory Blocker:** Operating from India (`IST`), trading leveraged offshore Spot Gold CFDs (`XAUUSD` on offshore brokers such as TradeWill) via LRS/INR is restricted/prohibited under **FEMA, 1999** and **RBI Electronic Trading Platform (ETP) / Alert List** directives. Live capital deployment is legally blocked without formal compliance restructuring or domestic SEBI/MCX instrument pivot.
- **Unverified Contract & Execution Risk:** `XAUUSD_SPEC_UNVERIFIED` prevents safe broker sizing (`UnverifiedBrokerSpecificationError`); no order-reconciliation / slippage-protection live broker bridge exists.
- **Local Control Auth & Git Hygiene Risk:** [dependencies.py](file:///d:/Ibrahim/XAUUSD_Algo_Trading/backend/api/dependencies.py#L27) accepts default key `"xauusd-dev-control-key-9999"` whenever `DASHBOARD_API_KEY` is unset; stale lock file `data/paper_trading.lock` sits in `data/`; `.gitignore` does not exclude `transfer_staging/` or `STAGE_2B_PC1_TRANSFER.zip`.

---

## 8. Tasks Intentionally On Hold or Marked NO-GO

- **NO-GO — Candidate C Promotion:** Frozen config `c051e124...` failed 2026 untouched OOS; must NOT enter 60d qualification or live trading as a winning candidate.
- **NO-GO — Phase 2C Minor Variant Promotion:** All 18 variations failed cross-year validation & multiple-testing survival.
- **NO-GO — SiftingIO Free for Official Observation:** Permanently locked monitoring-only (`allow_sifting_indicative_spot = False`).
- **NO-GO — Direct Merge of Staged PC2 `observation/models.py` & `tracker.py`:** Rejected per [STAGE_2B_COMPATIBILITY_REVIEW.md](file:///d:/Ibrahim/XAUUSD_Algo_Trading/transfer_staging/stage2b_pc2/STAGE_2B_COMPATIBILITY_REVIEW.md).
- **NO-GO / HARD-BLOCKED — `2019–2023` Bulk Download (`--execute-bulk`):** Locked until all 5 years (`2019–2023`) pass pilot checks.
- **ON HOLD — Stage 2B Isolated MT5 Prototype Promotion into `backend/` & PC1 IPC Probe:** Stopped per audit instructions.
- **ON HOLD — Stage 3 (60-Day Observation) & Live Execution (`ENABLE_TRADEWILL_ADAPTER = False`, `ACTIVE_BROKER = "paper"`, zero `order_send()`):** Permanently locked off.

---

## 9. Tasks That Must NOT Be Attempted Without Explicit Authorization

1. Installing `MetaTrader5`, launching `terminal64.exe`, or running any live MT5 IPC probe on PC1.
2. Merging files from `transfer_staging/stage2b_pc2/incoming/` into `backend/` or removing `@field_validator` SiftingIO/Option-A locks.
3. Enabling `TradeWill` adapter (`ENABLE_TRADEWILL_ADAPTER = True`), implementing or calling `order_send()` / live broker execution, or changing `ACTIVE_BROKER` from `"paper"`.
4. Modifying `CANDIDATE_C_FROZEN_CONFIG`, weakening `MAX_ALLOWED_SPREAD_POINTS` (`80.0`), changing Phase 4 risk limits (`0.5%` / `1.5%` / `3 trades` / `2 losses` / `1 pos`), or overriding `UNVERIFIED_TRADEWILL_XAUUSD_SPEC`.
5. Opening, resetting, deleting, or initializing `data/paper_trading.db*`, starting Stage 3 / 60-day paper trading, or downloading `2019–2023` historical data.
6. Modifying canonical `2024`, `2025`, or `2026` Dukascopy archives or running `commit_and_push.py` against the dirty repository without cleaning `.gitignore`/commit scope.

---

## 10. Prioritized Action Roadmap & Single Most Important Next Action

### Prioritized List of Genuinely Unfinished Tasks

1. **[P0 — Quantitative Gate Blocker]** Obtain authorization to **resume & complete Stage 2E `2021–2023` 5-day Dukascopy pilots** (`2021` HTTP 429 recovery + `2022` + `2023`), then execute **full `2019–2023` historical data acquisition** (`run_2019_2023_acquisition.py`) to build an independent multi-regime research foundation.
2. **[P1 — Core Viability Blocker]** Conduct **out-of-2024/2025/2026 fundamental strategy redesign** on `2019–2023` and validate sequentially against `2024`, `2025`, and untouched `2026` (requiring NPF `>= 1.25`, `DSR >= 0.95`, BH-FDR `q <= 0.05`).
3. **[P2 — Data Feed & Governance Decision]** Decide officially between provisioning `MASSIVE_API_KEY` (`$49/mo` Starter) vs. approving an audited `MT5_READ_ONLY_TICK_FEED` campaign policy + promoting the isolated [Stage 2B prototype](file:///d:/Ibrahim/XAUUSD_Algo_Trading/transfer_staging/stage2b_pc2/prototype/__init__.py) (`mt5_adapter_v2`, telemetry, connect-before-warmup, spread separation, DST/backoff) into `backend/`, alongside installing/testing `MetaTrader5==5.0.6231` (`cp313`) on PC1 if MT5 is chosen.
4. **[P3 — Security, Config & Bug Hygiene]** Fix the 9 active repo defects (`DASHBOARD_API_KEY` mandatory non-default auth, `websockets` in `requirements.txt`, `analytics.py` `day1_status`/config bugs, `paper_runner.py` slippage logging, equity chaining, stale `.gitignore` / repo commit cleanup, `.env` provisioning with valid `FINNHUB_API_KEY`).
5. **[P4 — Operational Readiness & Live Pre-Checks]** Cleanly reset/archive PC1's stale `data/paper_trading.lock` & pre-campaign `Nov 30` DB artifacts, pass weekday live connectivity tests (`Massive`/`MT5` + `Finnhub`), and add supervised service restart / job persistence before unattended runs.
6. **[P5 — Future Gate (Blocked on P0–P4)]** Run **60-day forward paper observation** on the newly validated strategy -> then **legal/FEMA compliance resolution & certified broker spec verification (`BROKER_VERIFIED`)** -> only thereafter evaluate a `0.01`-lot compliant pilot.

### Single Most Important Next Action

> **Authorize and complete the Stage 2E `2021–2023` historical data pilot & full `2019–2023` Dukascopy acquisition (`run_2019_2023_acquisition.py`).**  
> **Why:** Every downstream milestone (60-day paper campaign, live feed promotion, broker verification, and deployment) is pointless until the trading system actually possesses a statistically verified positive edge across diverse market regimes. Candidate C (`NPF 1.0403`, `DSR 0.5844`) and all 18 Phase 2C tweaks failed because we only had `2024–2025` for research while keeping `2026` sealed. Acquiring verified `2019–2023` XAUUSD BID/ASK data is the indispensable prerequisite to discovering a non-overfitted strategy before touching live feeds or paper observation.
