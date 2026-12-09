# XAUUSD AI TRADER v2.1 — Master Project Briefing & Context Document for Claude AI

## 1. PROJECT OVERVIEW & AIM
- **Project Name:** XAUUSD AI TRADER v2.1
- **Instrument / Market:** Gold vs. US Dollar (`XAUUSD`), Spot Gold / CME Bullion Proxy
- **Base Currency / Account Size:** USD ($10,000 initial capital per experiment/fold)
- **Primary Aim:** Build, rigorously backtest, statistically certify, and execute an institutional-grade, fully automated quantitative trading system for XAUUSD. The system combines multi-timeframe technical structure (M1 execution, M5, M15, H1, H4 aggregation), dynamic volatility-based risk targets (ATR), strict multi-layer circuit breakers, and institutional statistical false-discovery validation (Walk-Forward Analysis, Deflated Sharpe Ratio / DSR, White's Reality Check).
- **Core Engineering Philosophy:** 
  - **STRICT ZERO-FABRICATION / ZERO-HALLUCINATION:** Historical data must never be synthetic, forward-filled, or interpolated. 
  - **DUAL-STREAM BID/ASK MODELING:** BID and ASK candles are maintained separately to ensure accurate spread and execution modeling.
  - **STRICT RISK FIRST:** Capital preservation takes absolute priority over trade frequency or aggressive returns.
  - **PAPER SIMULATION ONLY:** No live broker execution, no API credential requests, no TradeWill/MT4/MT5 integrations until the strategy passes all statistical acceptance gates.

---

## 2. TECH STACK & SYSTEM ENVIRONMENT
- **Operating System:** Windows 10/11
- **Python Version:** Python 3.13.7 (Virtual Environment: `.venv` in project root)
- **Core Libraries:**
  - `FastAPI`, `Uvicorn`, `WebSockets`: Real-time backend server and trade streaming
  - `Pydantic v2`: Strict schema validation and data models
  - `NumPy`, `Pandas`, `SciPy`: High-performance quantitative computations and statistical distributions
  - `pytest`, `pytest-asyncio`: Automated unit, integration, and regression test suite (288+ passing tests)
- **Directory Layout:**
  ```text
  XAUUSD_Algo_Trading/
  ├── backend/
  │   ├── backtesting/           # Data downloaders, validators, loaders, WF runners
  │   │   ├── dukascopy_downloader.py   # Dukascopy BI5 LZMA downloader & parser
  │   │   ├── dataset_validator.py     # Independent OHLC & gap validator
  │   │   ├── data_loader.py           # Synchronized BID/ASK dual-stream loader
  │   │   ├── historical_aggregator.py # M1 -> M5/M15/H1/H4 candle aggregator
  │   │   ├── run_subphase_7_4_experiments.py # 8-fold, 6-candidate WF runner
  │   │   └── run_2025_acquisition.py  # 2025 Historical acquisition runner
  │   ├── core/                  # Core configurations, logger, and types
  │   ├── engine/                # Trade simulation, execution, order book logic
  │   ├── risk/                  # Phase 4 Circuit Breakers and Risk Manager
  │   ├── strategies/            # Candidate strategy implementations (C0, C1A, C1B, C2, C3, C5)
  │   └── tests/                 # 288+ Unit and Integration test suite
  ├── data/
  │   └── historical/
  │       ├── dukascopy_archive/ # Calendar Year 2024 canonical baseline (frozen)
  │       └── dukascopy_2025/    # Calendar Year 2025 dataset (in-progress)
  └── frontend/                  # Web dashboard UI for monitoring & visualization
  ```

---

## 3. CORE STRATEGY & CANDIDATE MODELS (PHASE 3 & 7.4)
The system trades on **M1 execution** with higher timeframe multi-structure filters:

### Baseline Trading Rules (C0):
1. **Trend Definition:** H1 EMA 200 defines macro trend.
2. **Session Gate:** London Session (07:00–16:00 UTC) and New York overlap (12:00–21:00 UTC). Outside these hours, no entries are taken.
3. **Entry Signal:** Price pullbacks into dynamic support/resistance (EMA / swing levels) with momentum confirmation.
4. **Exit Structure:** Dynamic Take-Profit (TP) and Stop-Loss (SL) calculated at order time.

### The 6 Frozen Candidate Variations (Evaluated in Phase 7.4):
- **C0 (Frozen Baseline):** Standard Phase 3 baseline strategy.
- **C1A (M15 ATR Targets):** Replaces fixed targets with dynamic targets based on M15 ATR.
- **C1B (H1 ATR Targets):** Dynamic targets based on H1 ATR (wider volatility band).
- **C2 (H4 Macro Filter):** Adds H4 EMA 200 macro trend filter; trades only in direction of H4 EMA.
- **C3 (Dynamic Spread Filter):** Dynamic spread filter: entry permitted only if current spread $\le \min(45\text{ pts}, 1.25 \times \text{rolling 60-min median spread})$.
- **C5 (Combined Structural Model):** Combines H4 Macro Trend filter + M15/H1 volatility targets + London/NY session + dynamic median spread filter.

---

## 4. PHASE 4 MANDATORY RISK CONTROLS & CIRCUIT BREAKERS
Every candidate model must operate strictly under the Phase 4 Risk Rules. No trade is permitted if any check fails:
1. **0.5% Risk per Trade:** Position size calculated dynamically so maximum loss at Stop Loss equals exactly 0.5% of account balance ($50 on $10,000 capital).
2. **1.5% Daily Loss Limit:** If realized + unrealized daily loss reaches 1.5% ($150 on $10,000), trading halts immediately until the next UTC day.
3. **Max 3 Trades per Day:** A maximum of 3 trades can be executed within any single UTC day.
4. **Pause After 2 Consecutive Losses:** If 2 consecutive trades hit stop loss, the system pauses trading for the remainder of that session.
5. **Strictly 1 Open Position:** No concurrent positions, no averaging down, no martingale, no grid stacking.

---

## 5. INSTITUTIONAL EXECUTION & TRANSACTION COSTS (PHASE 7.2)
All backtesting applies realistic friction:
- **Broker Commission:** Strictly **$5.00 per standard lot round turn** ($0.05 per 0.01 lot).
- **Dynamic Spread:** Real-time BID and ASK prices from canonical tick archives; unrounded prices used for spread calculation.
- **Slippage Modeling:** Modeled based on candle volatility and tick density.
- **Accounting Discrepancy Tolerance:** Gross P&L $-$ Net P&L $-$ (Commission + Slippage + Spread) must reconcile within $\pm \$0.01$.

---

## 6. PROJECT ROADMAP & HISTORICAL PHASES COMPLETED
- **Phase 1 to 5:** Core architecture, candle aggregators, strategy baseline, risk circuit breakers, and paper simulation engine.
- **Phase 6:** Real-time frontend dashboard and telemetry.
- **Phase 7.1:** Dukascopy institutional data pipeline. Direct binary unpacking of 24-byte big-endian BI5 records (`>IIIIIf` $\to$ `[time_offset, open, close, low, high, volume]`).
- **Phase 7.2:** Friction & commission audit ($5.00/lot verified).
- **Phase 7.3:** Full 2024 Calendar Year Baseline Backtest (366 days, 732 requests, 100% matched BID/ASK pairs).
- **Phase 7.4 Steps 1–3:** 8-fold Walk-Forward Analysis (April–November 2024) across all 6 candidates (48 evaluations). All 6 failed the stringent acceptance gates (Sharpe, WFE, DSR), showing that 2024 alone was overfitted or non-promotable.
- **Phase 7.4 Steps 4A–4C:** Forensic reconciliation audit. Fixed DSR interpretations (Extreme Value Theory under Bailey & López de Prado), certified the BI5 decoder bit-for-bit against raw binary bytes, and locked 2024 baseline hashes.
- **Phase 7.4 Step 4D (CURRENT PHASE):** Calendar Year 2025 Historical Data Acquisition & Validation.

---

## 7. CURRENT STATUS & IMMEDIATE NEXT TASK
### Current State (Sub-Phase 7.4 Step 4D):
- Target: Acquire calendar year 2025 M1 BID and ASK data (365 days, 730 total requests).
- **Status:** **PAUSED_SAFE** at Day 50 (100 / 730 requests completed).
- **Completed Data on Disk:**
  - 100 verified `.bi5` containers (50 BID, 50 ASK) covering `2025-01-01` to `2025-02-19` UTC.
  - Exactly 48,039 BID and 48,039 ASK clean M1 candles.
  - Zero empty files, zero corrupted files, zero synthetic interpolations.
  - Paused cleanly after handling temporary Dukascopy rate-limiting (HTTP 429) with exponential backoff.
  - Checkpoint saved at: `data/historical/dukascopy_2025/manifests/dukascopy_2025_pause_checkpoint.json`
- **Canonical 2024 Baseline Hashes (Frozen & Immutable):**
  - BID: `71db6fe7a3d8fb0a9934b584b715906b1d15e463d54df7d9d22fd93cf2eaa899`
  - ASK: `3898650b5491f2741fd2c6a80eb961ffb98158abf2009caf00a3436cc0675734`

### What Needs to Be Done Next:
1. **Resume 2025 Acquisition:**
   - Execute `backend/backtesting/run_2025_acquisition.py`.
   - The runner detects existing 100 cached files and resumes seamlessly from **Request #101 (`2025-02-20 BID`)** through Day 365 (`2025-12-31`).
   - Maintains 2.5s inter-request delay and exponential backoff on 429/503.
2. **Generate Canonical 2025 CSVs:**
   - Canonical 3-decimal simulation CSVs ($0.001 precision).
   - Display 2-decimal CSVs.
3. **Dataset Validation:**
   - Verify OHLC invariants, timestamps, volume, gaps (weekend, holiday, rollover, liquidity).
   - Verify BID/ASK pairing, zero negative spreads, spread distribution stats (mean, median, std, P90, P95, P99, max).
4. **Compile Deliverable Report:**
   - Generate `data/historical/dukascopy_2025/reports/2025_acquisition_final_report.md` with all 18 standard reporting sections.
5. **Run Backend Regression Suite:**
   - Execute `pytest backend/tests -v` and record passing counts (288 tests).
6. **Strict Stop:**
   - Await user approval before starting Sub-Phase 7.4 Step 5 (Independent 2025 Out-Of-Sample Validation of the 6 candidates).

---

## 8. INVARIANTS & STRICT SAFETY RULES FOR CLAUDE
1. **NO LIVE TRADING:** Strictly historical simulation and data acquisition. No broker APIs, TradeWill, MT4, or MT5.
2. **ZERO DATA FABRICATION:** Never interpolate, forward-fill, or synthesize missing candles.
3. **PRESERVE 2024 BASELINE:** Never overwrite or alter canonical 2024 CSV files or their SHA-256 hashes.
4. **DO NOT MODIFY STRATEGY OR RISK LIMITS:** Do not alter Phase 3 candidate parameters or Phase 4 risk controls unless instructed.
5. **VERIFY BEFORE PROCEEDING:** Always verify existing files and run regression tests before and after code modifications.
