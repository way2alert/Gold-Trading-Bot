# Audit Integrity & Accounting Validation Report

## 1. Objective A — Existing Accounting Model Inspection

Direct read-only code inspection confirms how costs were modeled in the baseline 2026 run ([run_2026_updated_trades.py](file:///C:/Users/AC%20I/.gemini/antigravity/brain/9181b789-95fb-405b-864c-311778dc8612/scratch/run_2026_updated_trades.py)):

1. **Commission Basis (`\$5.00/lot` Round-Trip):**
   - Configured in `MarketCostConfig.commission_per_lot_round_turn = 5.00` ([bid_ask_model.py#L97-L100](file:///F:/Ibrahim/Xauusd_Algo-main/backend/backtesting/bid_ask_model.py#L97-L100)) matching `SimulationAssumptionsConfig.SIMULATION_COMMISSION_PER_LOT = 5.00` ([simulation_assumptions.py#L32-L35](file:///F:/Ibrahim/Xauusd_Algo-main/backend/config/simulation_assumptions.py#L32-L35)).
   - Charged **once per completed trade (round-trip)** inside `BidAskIntrabarSimulator.open_trade()` ([bid_ask_model.py#L302](file:///F:/Ibrahim/Xauusd_Algo-main/backend/backtesting/bid_ask_model.py#L302)): `commission = round(lots * 5.00, 2)` and subtracted once in `_finalize_trade()` ([bid_ask_model.py#L524,L541](file:///F:/Ibrahim/Xauusd_Algo-main/backend/backtesting/bid_ask_model.py#L524)), **not** per side.
2. **Swap Calculation (`-\$12.50` Long / `+\$4.20` Short):**
   - Defined in `MarketCostConfig` (`swap_long_per_lot_day = -12.50`, `swap_short_per_lot_day = +4.20`, `rollover_hour_utc = 22`, `triple_swap_day_of_week = 2`) ([bid_ask_model.py#L101-L122](file:///F:/Ibrahim/Xauusd_Algo-main/backend/backtesting/bid_ask_model.py#L101-L122)).
   - Evaluated inside `evaluate_candle()` ([bid_ask_model.py#L341-L350](file:///F:/Ibrahim/Xauusd_Algo-main/backend/backtesting/bid_ask_model.py#L341-L350)) strictly on **`22:00:00 UTC`** M1 bar events (`1×` Mon/Tue/Thu/Fri/Sun, `3×` Wednesday), **not** calendar days. Because Dukascopy omits `22:00–22:59 UTC` bars in winter, winter rollovers returned `\$0.00` swap in the baseline.
3. **Broker Specifications Flag:**
   - All runs used `XAUUSD_SPEC_UNVERIFIED` ([instrument_specs.py](file:///F:/Ibrahim/Xauusd_Algo-main/backend/config/instrument_specs.py)) (`is_verified = False`) and `MarketCostConfig.is_broker_verified = False` (`SIMULATION_ASSUMPTIONS_UNVERIFIED`). No historical TradeWill rates were assumed in code.

---

## 2. Independent Section 7 Validation Checklist

| Validation Check | Status | Verification Evidence |
|---|---|---|
| **No Duplicate Commission Charges** | **PASS** | Original `\$5/lot` (`\$1.35` total) was stripped cleanly (`fill_pnl_raw = net_pnl + orig_comm - orig_swap`) and replaced once with `round(lots * 15.0, 2)` (`\$4.05` total across `0.27` lots). |
| **No Duplicate Swap Charges** | **PASS** | Original `orig_swap` (`-\$0.61`) was stripped cleanly and replaced once per scenario (`-\$0.66` A / `-\$0.39` B). |
| **Zero Change to Gross PnL & Fill Prices** | **PASS** | All `26` `Original_Gross_PnL` (sum `+\$559.31`), `entry_price`, `exit_price`, `initial_sl`, `final_trail_sl`, preserved `spread + slippage` (`\$16.58 + \$2.70 = \$19.28`), and timestamps were kept identical to the baseline. |
| **All 26 Trades Bit-for-Bit Reconciled** | **PASS** | Independently verified `(exit - entry) * sign * 100 * lots - comm + swap == net_pnl` for every trade against the `325,710` M1 Bid/Ask CSV bars (`0` discrepancies, sum `+\$538.07` baseline, `+\$535.32` Scenario A, `+\$535.59` Scenario B). |
| **All 5 Rejected Signals Preserved** | **PASS** | Verified signals (`2026-01-22`, `2026-01-28 ×2`, `2026-02-23`, `2026-03-02`) stay rejected; even with `\$15/lot` commission, `0.01` lot risk increases by `+\$0.10` (`\$51.26–\$58.65` vs `\$50.46–\$50.82` budget), still strictly rejected. |
| **Compounded Risk Sizing Invariant (`<= 0.50%`) Under `\$15/lot`** | **PASS** | Verified that even adding `+\$0.10` per `0.01` lot (or `+\$0.20` on `T18` `0.02` lot) to executable risk keeps **all 26 filled trades strictly `<= 0.50%`** (`max = T08: \$48.24 / \$10,136.12 = 0.476%`), so exact lot sizes (`0.01` × 25, `0.02` × 1) remain valid without re-optimization. |
| **Zero Look-Ahead Bias** | **PASS** | `HistoricalCandleAggregator` emits completed HTF bars only on bar close; `_compute_tf_snaps` uses causal numpy indicators; signals fire at `H1` close (`:59`) and fill at the **next** `M1` bar open (`:00`). |
| **Baseline Reproducibility** | **PASS** | Independent reconstruction matched `2026_updated_trades_ledger.json` (`+\$538.07`) with `0` discrepancies across all 26 trades. |

---

## 3. Verification of Missing Simulation Scope (Labeled `UNVERIFIED`)

The following items remain **UNVERIFIED** for real TradeWill live conditions:
- Weekend & triple-swap multiplier rules (`Wednesday 3×` vs weekend rollover).
- Exact server rollover time (`22:00 UTC` vs `00:00` MT5 server vs `21:00 UTC`).
- Historical 2026 swap rate stability.
- Broker spread distribution, stop-level (`SYMBOL_TRADE_STOPS_LEVEL`), freeze-level, execution slippage, and live macro news blackout filtering (not included in 2026 historical CSV backtest).

---

## 4. Non-Modification & Safety Confirmation

- **Production Source Files:** Zero modified.
- **Strategy / Risk / Sizing Config:** Zero modified (`ACTIVE_BROKER="paper"`, `ENABLE_TRADEWILL_ADAPTER=false`, `XAUUSD_SPEC_UNVERIFIED.is_verified=False`).
- **Original Datasets & 2026 Ledger:** Untouched (`2026_updated_trades_ledger.json` and `ANNUAL_2026` CSVs read-only).
- **Live Paper Daemon & DB:** `PID 7064` and `data/paper_trading.db` (`60-day` campaign) untouched (`0` interference).
- **New Audit Directory Only:** Created `reports/tradewill_2026_cost_audit/` with only the 4 requested report files.
