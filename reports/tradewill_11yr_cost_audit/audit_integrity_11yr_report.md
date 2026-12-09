# 11-Year (`2016–2026`) Audit Integrity & Accounting Verification Report

## 1. Accounting Model Inspection

Verified directly against [bid_ask_model.py](file:///F:/Ibrahim/Xauusd_Algo-main/backend/backtesting/bid_ask_model.py) and [c2_e4_trail_25x_all_trades_2016_2026.csv](file:///F:/Ibrahim/Xauusd_Algo-main/data/historical/backtest_results/c2_e4_trail_25x_trade_ledger/c2_e4_trail_25x_all_trades_2016_2026.csv):

1. **Commission Basis:** Original `\$5.00/lot` (`\$116.15` across `23.23` lots) was charged round-trip once per trade (`round(lots * 5.00, 2)`) in `open_trade()` ([bid_ask_model.py#L302](file:///F:/Ibrahim/Xauusd_Algo-main/backend/backtesting/bid_ask_model.py#L302)). Replaced cleanly (`1×`, zero double-counting) with TradeWill `\$15.00/lot` RT (`\$348.45` total, `+\$232.30`).
2. **Swap Basis:** Original `BidAskIntrabarSimulator` charged `-\$12.50/lot` (BUY) and credited `+\$4.20/lot` (SELL) strictly on `22:00:00Z` M1 bars with `3×` on Wednesdays (`-\$92.93` net across `190` bars). Replaced cleanly (`1×`) under Scenario A (`-\$46.80`), Scenario B (`-\$29.13`), and Sensitivity C1–C3 (`-\$64.80` to `-\$129.60`).
3. **Technical Forensic Findings in Baseline `2016–2025` Data:**
   - **Zero Entry/Exit Price Discrepancies:** All `408` trades matched canonical CSV M1 Bid/Ask bar prices; `1` cross-year trade (`T199`: `2021-12-31 14:00Z -> 2022-01-03 03:26Z`) was verified seamlessly across the `2021–2022` boundary.
   - **2024–2025 Sub-Cent (`0.005`) Rounding Branch (`17` trades: `T289–T369`):** Because Dukascopy `2024`–`2025` M1 prices carry `3` decimal places (e.g., `2171.415`), `17` trades tripped `_finalize_trade()`'s `abs(reconciled_net - net_from_fills) > 0.02` fallback branch ([bid_ask_model.py#L548-L553](file:///F:/Ibrahim/Xauusd_Algo-main/backend/backtesting/bid_ask_model.py#L548-L553)) by `\$0.03–\$0.06` per trade. Reconstructing `base_net = Original_Net_PnL + Original_Commission - Original_Swap` preserves exact baseline parity (`\$0.00` drift).
   - **Trade #183 End-of-Year Close:** `T183` exited via end-of-segment market close rather than `STOP_LOSS` (`total_friction = \$10.24`), reconstructed cleanly via CSV swap recount.
   - **Untouched Stop-Loss Risk Check (`2016–2025`):** Checked every losing `STOP_LOSS` exit (`net_pnl < 0`) across `2016–2025` against prior compounded segment equity — **`0` trades exceeded `0.505%` risk**.

---

## 2. Section 7 Integrity Checklist

| Check | Status | Details |
|---|---|---|
| No Duplicate Commission / Swap Charges | **PASS** | Original comm (`\$116.15`) & swap (`-\$92.93`) stripped cleanly before applying TradeWill rates once. |
| Gross PnL, Entry/Exit Fill Prices, Lots, Timestamps Preserved | **PASS** | `Original_Gross_PnL` (`+\$4,932.96`), all fill prices, `23.23` lots, and UTC/MT5 timestamps untouched. |
| TradeWill Spec Flag Integrity | **PASS** | `XAUUSD_SPEC_UNVERIFIED.is_verified` remains `False`; weekend/triple-swap/rollover hour remain `UNVERIFIED`. |
| Paper Simulation & Live Daemon Preservation | **PASS** | Zero production source edits, zero DB writes, live `PID` untouched (`2/60` days ongoing), `0` live orders. |

---

## 3. Deliverables Created

Directory: [reports/tradewill_11yr_cost_audit/](file:///F:/Ibrahim/Xauusd_Algo-main/reports/tradewill_11yr_cost_audit)
1. [tradewill_11yr_all_408_trades_comparison.csv](file:///F:/Ibrahim/Xauusd_Algo-main/reports/tradewill_11yr_cost_audit/tradewill_11yr_all_408_trades_comparison.csv)
2. [revised_11yr_performance_report.md](file:///F:/Ibrahim/Xauusd_Algo-main/reports/tradewill_11yr_cost_audit/revised_11yr_performance_report.md)
3. [swap_rollover_11yr_uncertainty.md](file:///F:/Ibrahim/Xauusd_Algo-main/reports/tradewill_11yr_cost_audit/swap_rollover_11yr_uncertainty.md)
4. [audit_integrity_11yr_report.md](file:///F:/Ibrahim/Xauusd_Algo-main/reports/tradewill_11yr_cost_audit/audit_integrity_11yr_report.md)
