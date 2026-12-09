# TradeWill MT5 Read-Only Symbol & Rollover Specification Report

> [!IMPORTANT]
> **STRICTLY READ-ONLY MT5 IPC PROBE — PAPER SIMULATION ONLY.**  
> Zero `order_send()`, zero trade executions, zero account mutations, and zero production/database modifications. `terminal_info.trade_allowed = False`, `ACTIVE_BROKER = "paper"`, `ENABLE_TRADEWILL_ADAPTER = False`, and [instrument_specs.py](file:///F:/Ibrahim/Xauusd_Algo-main/backend/config/instrument_specs.py) (`XAUUSD_SPEC_UNVERIFIED.is_verified == False`) remain untouched.

---

## 1. Terminal & Account Verification (`2026-12-09 07:14:26 UTC`)

| Field | Measured MT5 Value |
|---|---|
| **Terminal** | `Tradewill Global MT5 Terminal` (`Tradewill Global Limited`, build `6380`, `connected = True`) |
| **Execution Locks** | `trade_allowed = False`, `dlls_allowed = False` |
| **Account / Server** | Login `5582816` / `TradewillGlobal-Server` / `trade_mode = 0` (`DEMO`) |
| **Account Currency / Leverage** | `USD` / `1:500` (`margin_mode = 2` Retail Hedging, `margin_so_call = 100.0%`, `margin_so_so = 10.0%`) |
| **Demo Balance / Equity** | `\$10,000.00 / \$10,000.00` (`1` initial `daily_reset` deal, `0` closed trades) |
| **Server Clock Offset (Winter)** | **`+120` minutes (`UTC+02:00`, EET)** — tick server time `2026-12-09 09:14:26` vs `07:14:26 UTC` (`527.34 ms` calibrated latency) |

---

## 2. Live Gold Symbols on `TradewillGlobal-Server`

Two spot gold symbols exist: **`XAUUSD`** and **`XAUUSD.m`**. Only **`XAUUSD`** (`100.0` oz/lot) streams active quotes (`XAUUSD.m` returned `bid = 0.0 / ask = 0.0`, `20.0` oz/lot).

| Specification Field | `XAUUSD` (Primary `100` oz) | `XAUUSD.m` (Mini `20` oz, Inactive Feed) | Matches Project Spec / Strategy Assumption? |
|---|---:|---:|---|
| **`trade_contract_size`** | **`100.0` oz/lot** | `20.0` oz/lot | **`XAUUSD` matches `100.0` oz** |
| **`digits` / `point`** | `2` / `0.01` | `2` / `0.01` | Exact match (`\$0.01`) |
| **`trade_tick_size` / `trade_tick_value`** | `0.01` / **`\$1.00`** | `0.01` / `\$0.20` | **`XAUUSD` matches `\$1.00/tick/lot`** |
| **Live Quote & Spread (`07:14:26Z`)** | `3760.25 / 3760.39` (**`14` pts / `\$0.14`**) | `0.00 / 0.00` | Well inside `80.0`-pt spread gate (`spread_float = True`) |
| **`volume_min / step / max`** | `0.01 / 0.01 / 100.0` | `0.01 / 0.01 / 100.0` | Matches `min_lot = 0.01`, `lot_step = 0.01` (stricter `max_lot = 20.0` kept) |
| **`trade_stops_level` / `freeze_level`** | `0` / `0` | `0` / `0` | `0` broker minimum stop distance |
| **`trade_mode` / `trade_exemode`** | `4` (`FULL`) / `2` (`MARKET`) | `4` (`FULL`) / `2` (`MARKET`) | Standard market execution |
| **`trade_calc_mode` / `filling_mode`** | `4` (`CFDLEVERAGE`) / `1` (`FOK`) | `4` (`CFDLEVERAGE`) / `1` (`FOK`) | `bank = "GBE"`, `exchange = "XCCY"` |

---

## 3. Swap & Triple-Swap Settings (Key New Discovery)

| Swap Property (`mt5.symbol_info("XAUUSD")`) | Measured Value | Meaning |
|---|---:|---|
| **`swap_mode`** | `4` (`SYMBOL_SWAP_MODE_CURRENCY_DEPOSIT`) | Flat USD per `1.00` lot per rollover day in account deposit currency (`USD`) |
| **`swap_long` (BUY)** | **`-3.0`** | `-\$3.00` per `1.00` lot per daily rollover (matches Kabir confirmation) |
| **`swap_short` (SELL)** | **`-3.0`** | `-\$3.00` per `1.00` lot per daily rollover (matches Kabir confirmation) |
| **`swap_rollover3days`** | **`5` (`DAY_OF_WEEK_FRIDAY`)** | **Triple (`3×`) swap day is FRIDAY (`5`), NOT Wednesday (`3`)** |
| **`swap_sunday`..`swap_saturday`** | `None` | Custom per-weekday array overrides not used |

---

## 4. Actual Daily Rollover & Weekend Schedule (`20,000` M1 Bars: `2026-11-18` → `2026-12-09`)

Direct inspection of `20,000` M1 bars from `TradewillGlobal-Server` shows:

- **Mon–Thu Daily Rollover / Maintenance Break:**
  - Last M1 bar before break: **`23:58` server time (`21:58 UTC`)**
  - First M1 bar after break: **`01:00` server time (`23:00 UTC`)**
  - Gap duration: **`62` minutes** (`23:59`–`00:59` server / `21:59`–`22:59 UTC`)
- **Impact on Simulator Accounting:** Because `22:00 UTC` (`00:00` server) falls **inside** TradeWill's `62`-minute break, there is **no `22:00:00 UTC` M1 bar**, explaining why Scenario A (session-break crossing: `295` hits across 11 years) is far more accurate than [BidAskIntrabarSimulator](file:///F:/Ibrahim/Xauusd_Algo-main/backend/backtesting/bid_ask_model.py#L344)'s strict `ts.hour == 22 and ts.minute == 0` bar check (`190` hits).
- **Weekend Break (Fri → Mon):**
  - Regular Friday close → Monday open: **`23:44` Fri (`21:44 UTC`) → `01:00` Mon (`23:00 UTC` Sun)** (`2,956` minutes).
  - Thanksgiving holiday week (`2026-11-26 / 2026-11-27`): closed early at `21:30` Thu (`210` min gap) and `21:44` Fri (`3,076` min weekend gap).
- **Cross-Reference to 11-Year Audit:** Because MT5 sets **`swap_rollover3days = 5` (Friday)** rather than Wednesday (`3`), holding across the `66` Friday-to-Monday weekend gaps (`Sensitivity C2` in [swap_rollover_11yr_uncertainty.md](file:///F:/Ibrahim/Xauusd_Algo-main/reports/tradewill_11yr_cost_audit/swap_rollover_11yr_uncertainty.md)) projects **`-\$68.04` total 11-year swap** and **`+\$3,455.27` 11-year Net PnL (`PF = 1.398`)**, still solidly profitable across `10` of `11` years.

---

## 5. Remaining Items Requiring Live-Ticket or Support Confirmation

1. **Commission Rate:** `mt5.symbol_info()` does not expose broker commission; `\$15.00/lot` round-trip remains sourced from TradeWill support (Kabir), not MT5 API.
2. **Exact Friday `3×` Billing Event (`00:00` Thu→Fri vs `23:59` Fri→Mon):** Demo account `5582816` has `0` closed/rolled deals, so whether Friday `3×` is applied at end-of-Friday close (`23:58 Fri`) or Thursday midnight rollover requires either support confirmation or a single future `0.01`-lot demo deal history observation (strictly outside this read-only check).
3. **Summer DST Offset (`EEST UTC+03:00`):** Current `20,000` M1 bars only cover Nov–Dec (`UTC+02:00`); summer DST shift is handled dynamically by [MT5ReadOnlyQuoteAdapter](file:///F:/Ibrahim/Xauusd_Algo-main/backend/market_data/mt5_adapter.py).

---

## 6. Safety & Daemon Status Confirmation

- `order_send()` calls: **`0`** | MT5 positions/orders modified: **`0`**
- 60-day paper campaign DB ([paper_trading.db](file:///F:/Ibrahim/Xauusd_Algo-main/data/paper_trading.db)): **Untouched** (`2/60` valid observation days completed; Day 4 `2026-12-09` actively advancing at `109,600` `ONLINE` quotes via `MT5_READ_ONLY_TICK_FEED`)
- Spec lockout: `XAUUSD_SPEC_UNVERIFIED` in [instrument_specs.py](file:///F:/Ibrahim/Xauusd_Algo-main/backend/config/instrument_specs.py) **kept `UNVERIFIED`** (`ACTIVE_BROKER="paper"`, `ENABLE_TRADEWILL_ADAPTER=false`).
