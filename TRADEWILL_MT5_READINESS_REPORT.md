# STAGE 2 — TRADEWILL MT5 ACCOUNT READINESS REPORT

**Project:** `F:/Ibrahim/XAUUSD Trading Bot` (XAUUSD AI TRADER v2.1)  
**Target Broker / Server / Login:** `TradeWill` / `TradewillGlobal-Server` / Login `5582816`  
**Execution Mode:** STRICT PAPER SIMULATION ONLY (Zero `order_send()`, Zero Trade Execution, Zero Account Mutations)  
**TradeWill Adapter Setting (`ENABLE_TRADEWILL_ADAPTER`):** **`False`** (Not Enabled — Remains Paper Simulation)  
**Official Observation DB (`data/paper_trading.db`):** **ABSENT** (`False` — Not Initialized, `0 / 60` Official Days)  
**Readiness Classification:** **`TRADEWILL_DEMO_READINESS_PASS`** *(Live Read-Only Quote Verification Passed — Stopped Before Stage 2B)*

---

## 1. Executive Summary

Following user approval to install **`MetaTrader5==5.0.6231`** into `.venv` and execute the strictly read-only readiness probe against the locally logged-in **Tradewill Global MT5 Terminal**, **all 7 verification tasks succeeded cleanly**:

- **Terminal Connected:** `C:\Program Files\Tradewill Global MT5 Terminal\terminal64.exe` (`build 6367`, PID `12316`), `connected = True`, **`terminal_info.trade_allowed = False`** (Algo Trading disabled in terminal).
- **Account Verified:** Login **`5582816`**, Server **`TradewillGlobal-Server`**, Trade Mode **`0` (`DEMO`)**, Currency `USD`, Leverage `1:500`. *(Zero passwords asked, read, logged, or stored.)*
- **`XAUUSD` Contract & Spread Verified:** `digits = 2`, `point = 0.01` (`$0.01 = 1` point), `trade_contract_size = 100.0` oz/lot, floating live spread measured at **`14.0` points (`$0.14/oz`)** across captured live ticks (`3607.76/3607.90`–`3608.54/3608.68`) vs. SiftingIO Free's `97.10`-point 24h average (`>6.9x` tighter).
- **Server Timezone Offset & Accuracy Verified:** Consistently **`+120` minutes (`UTC+02:00`, EET winter)** with live calibrated tick latency **`-56.51 ms` to `+94.39 ms`** (`FeedMonitor = ONLINE`, well within `±3000 ms`).
- **Two Concrete Engineering Findings Caught Before Stage 2B:** (1) Initial stale cached tick at terminal subscribe can exceed `1500 ms` startup auto-calibration residual (`clock_skew_quotes_count = 1` fail-closed before calibrating on the next live tick `0.2s` later), and (2) `MT5ReadOnlyQuoteAdapter.fetch_historical_m1()` returned `0` bars due to `copy_rates_range` naive-datetime local-OS vs. broker-server timezone interpretation (detailed in Section 5).

---

## 2. Verification Matrix (All 7 Checks)

| # | Check | Status | Verified Result |
| :---: | :--- | :---: | :--- |
| **1** | **MT5 terminal & `.venv` binding** | **PASS** | `MetaTrader5==5.0.6231` installed in `.venv` (`Python 3.14.4`); terminal detected at `C:\Program Files\Tradewill Global MT5 Terminal\terminal64.exe` (`build 6367`, `Tradewill Global Limited`, PID `12316`). |
| **2** | **Terminal & server connection** | **PASS** | `mt5.initialize()` succeeded (`last_error = [1, "Success"]`); `terminal_info.connected = True`, `terminal_info.trade_allowed = False`, `dlls_allowed = False`. |
| **3** | **Login ID & `DEMO` trade mode** | **PASS** | `account_info.login = 5582816`, `trade_mode_code = 0` (**`DEMO`**), `currency = USD`, `leverage = 500`. |
| **4** | **Broker server verification** | **PASS** | `account_info.server = "TradewillGlobal-Server"`. |
| **5** | **`XAUUSD` specs & live Bid/Ask** | **PASS** | Symbols: `XAUUSD` (`100.0` oz) & `XAUUSD.m` (`20.0` oz); `XAUUSD` live Bid/Ask verified (`14.0` pt floating spread). |
| **6** | **Tick timestamps & UTC offset** | **PASS** | Server `time_msc` offset calibrated cleanly to **`+120` min (`UTC+02:00`)**; calibrated live latency **`-56.51 ms` to `+94.39 ms`** (`±3000 ms` PASS). |
| **7** | **Read-only quote retrieval probe** | **PASS** | [MT5ReadOnlyQuoteAdapter](file:///F:/Ibrahim/XAUUSD%20Trading%20Bot/backend/market_data/mt5_adapter.py) $\rightarrow$ `FeedMonitor` streamed live `ONLINE` quotes (`valid = 7`, `wide_spread = 0`, `heartbeat_active = True`, `ipc_unchanged_polls = 25`), attested `MT5_READ_ONLY_TICK_FEED` / `live_mt5_terminal`, disconnected cleanly. |

---

## 3. Verified `XAUUSD` Symbol Specifications (`TradewillGlobal-Server`)

Two Spot Gold symbols exist on `TradewillGlobal-Server`. For parity with our architecture (`100` oz/lot), **`XAUUSD`** (not `XAUUSD.m`) matches our specification baseline:

| Field | `XAUUSD` (Selected) | `XAUUSD.m` (Mini/Micro Alt) | Matches [InstrumentSpec](file:///F:/Ibrahim/XAUUSD%20Trading%20Bot/backend/config/instrument_specs.py)? |
| :--- | :---: | :---: | :--- |
| **`digits` / `point`** | `2` / `0.01` (`$0.01/pt`) | `2` / `0.01` | **Exact match** (`tick_size = 0.01`) |
| **`trade_contract_size`** | **`100.0` oz** | `20.0` oz | **`XAUUSD` matches `100.0`** |
| **`volume_min / max / step`** | `0.01 / 100.0 / 0.01` | `0.01 / 100.0 / 0.01` | Matches `min_lot = 0.01`, `lot_step = 0.01` (`max_lot = 20.0` stricter cap kept) |
| **`spread` / `spread_float`** | `14` pts / `True` | `14` pts / `True` | Well inside `MAX_ALLOWED_SPREAD_POINTS = 80.0` |
| **`trade_stops_level`** | `0` | `0` | Verified `0` minimum stop distance |
| **`trade_mode`** | `4` (`FULL`) | `4` (`FULL`) | Terminal `trade_allowed` remains `False` |

---

## 4. Sample Live Ticks & Broker Server UTC Offset Measurements

Captured via read-only `mt5.symbol_info_tick("XAUUSD")` (`14` ticks in Run 1, plus `MT5ReadOnlyQuoteAdapter` + `FeedMonitor` 3.5s stream in Run 2):

| Stream Source | Local UTC | Bid / Ask (`XAUUSD`) | Spread (`pts`) | Server Offset | Calibrated Lag (`local - provider`) | FeedStatus |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| Direct `mt5` | `07:25:19.888Z` | `3607.79 / 3607.93` | `14.0` | `+120 min` | `-9.09 ms` | — |
| Direct `mt5` | `07:25:20.038Z` | `3607.77 / 3607.91` | `14.0` | `+120 min` | `+91.35 ms` | — |
| Direct `mt5` | `07:25:20.347Z` | `3607.77 / 3607.91` | `14.0` | `+120 min` | `-55.35 ms` | — |
| Direct `mt5` | `07:25:23.810Z` | `3607.88 / 3608.02` | `14.0` | `+120 min` | `+41.68 ms` | — |
| `MT5ReadOnlyQuoteAdapter` | `07:26:07.944Z` | `3608.53 / 3608.67` | `14.0` | `+120 min` | `-31.97 ms` | `ONLINE` |
| `MT5ReadOnlyQuoteAdapter` | `07:26:08.576Z` | `3608.50 / 3608.64` | `14.0` | `+120 min` | `+34.73 ms` | `ONLINE` |
| `MT5ReadOnlyQuoteAdapter` | `07:26:10.012Z` | `3608.53 / 3608.67` | `14.0` | `+120 min` | `-28.13 ms` (`FeedMonitor`) | `ONLINE` |

### Adapter Telemetry Summary (3.5s Live Probe)
- `provenance_source`: `MT5_READ_ONLY_TICK_FEED` (`connection_mode = "live_mt5_terminal"`, `authenticated = True`, `subscribed = True`)
- `total_ticks_received`: `8` | `valid_quotes_count`: `7` | `rejected_quotes_count`: `1` *(first cached startup tick)*
- `wide_spread_quotes_count`: `0` | `invalid_quotes_count`: `0` | `out_of_order_quotes_count`: `0`
- `ipc_unchanged_polls_count`: `25` (confirming identical IPC polls do not inflate tick counts)
- `heartbeat_active`: `True` (`last_heartbeat_timestamp_utc = 2026-12-02T07:26:10.767923Z`)

---

## 5. Engineering Observations Found Before Stage 2B (Not Modified Yet)

1. **Initial Cached Startup Tick Rejection (`clock_skew_quotes_count = 1`):**
   - On first poll (`07:26:07.741Z`), `mt5.symbol_info_tick("XAUUSD")` returned an older cached terminal snapshot whose residual lag exceeded `auto_calibration_max_residual_ms = 1500 ms` (`fail-closed`), then calibrated cleanly to `+120 min` (`residual = 33.1 ms`) on the first fresh tick `200 ms` later.
   - **Pre-Stage 2B fix option:** Pass explicit `server_utc_offset_minutes=120` (for EET `UTC+2` winter; switchable/detectable on connect) or skip cached stale pre-subscribe ticks during initial handshake warmup so `clock_skew_quotes_count` starts at `0`.
2. **Historical Bar Fetch `copy_rates_range` (`m1_bars_fetched_15m = 0`):**
   - `MT5ReadOnlyQuoteAdapter.fetch_historical_m1()` currently constructs `(start_utc + offset).replace(tzinfo=None)`, whereas MetaTrader 5's Python binding treats naive `datetime` arguments relative to the **Windows local OS timezone (`IST UTC+05:30`)** or **aware UTC** rather than `+120 min` server time, returning `0` bars for the last 15 minutes.
   - **Pre-Stage 2B fix:** Pass timezone-aware UTC datetimes directly to `mt5.copy_rates_range()` (or use `copy_rates_from_pos("XAUUSD", mt5.TIMEFRAME_M1, 0, count)`) and verify against live TradeWill bars in an isolated test before Stage 2B.
3. **Host Sandbox Note (Operational):**
   - Antigravity's standard terminal sandbox blocks Windows named-pipe IPC to `terminal64.exe` (`-10003 IPC initialize failed`). Therefore, just like Stage 1E, running a live Stage 2B capture requires executing outside the terminal sandbox (e.g., standalone local PowerShell or explicitly approved unsandboxed runner).

---

## 6. Strict Safety Confirmation

- `order_send()` calls executed: **`0`**
- Trade executions / position modifications / account mutations: **`0`**
- `ENABLE_TRADEWILL_ADAPTER` remains **`False`** in [settings.py](file:///F:/Ibrahim/XAUUSD%20Trading%20Bot/backend/config/settings.py#L128-L131)
- Strategy (`Candidate C`), spread gate (`MAX_ALLOWED_SPREAD_POINTS = 80.0`), and risk parameters untouched
- Official database check: `Path("data/paper_trading.db").exists() == False`

---

## 7. Stopped Here — Awaiting Your Approval

Before running a Stage 2B **24-hour live spread & candle diagnostic capture (`data/stage2b_diag/`, keeping `data/paper_trading.db` absent)** on `TradewillGlobal-Server` Demo (`5582816`):
1. Confirm whether you approve fixing the two small Stage 2A adapter items identified above (startup cached-tick handling + `fetch_historical_m1` UTC/server bar timestamp alignment) and regression-testing them, **AND**
2. Confirm whether you authorize starting the **Stage 2B 24-hour non-official diagnostic capture** on `XAUUSD` (strictly read-only paper simulation, `0` `order_send()`, `paper_trading.db` stays absent).
