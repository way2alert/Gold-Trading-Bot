# TradeWill XAUUSD 2026 Swap & Rollover Uncertainty Analysis

## 1. Confirmed vs Unverified TradeWill Swap Terms

| Parameter | Status | Details |
|---|---|---|
| BUY Swap Daily Rate | **CONFIRMED** | **-\$3.00 per 1.00 lot per day** (-\$0.03 per `0.01` lot) |
| SELL Swap Daily Rate | **CONFIRMED** | **-\$3.00 per 1.00 lot per day** (same rate as BUY) |
| Triple-Swap Day & Multiplier | **UNVERIFIED** | Support did not confirm whether TradeWill charges `3×` on Wednesday (`- \$9.00/lot`) or another day |
| Weekend (`Fri->Mon`) Swap Handling | **UNVERIFIED** | Unknown whether Sat/Sun are rolled inside Wed `3×` or billed separately over Friday/weekend |
| Exact Server Rollover Time | **UNVERIFIED** | Unknown whether TradeWill bills swap at `00:00` MT5 server (`Europe/Helsinki`), `22:00 UTC`, or `21:00 UTC` |
| Historical 2026 Rate Changes | **UNVERIFIED** | Support confirmed current rate (`\$3/lot/day`); historical Jan–Nov 2026 rate changes were not verified |

---

## 2. How the Existing Simulator Handled Rollover & Why Winter vs Summer Differed

Inspecting `BidAskIntrabarSimulator.evaluate_candle()` ([bid_ask_model.py#L341-L350](file:///F:/Ibrahim/Xauusd_Algo-main/backend/backtesting/bid_ask_model.py#L341-L350)):
```python
if ts.hour == self.config.rollover_hour_utc and ts.minute == 0 and trade.last_rollover_date != date_str:
    rate = self.config.swap_long_per_lot_day if trade.direction == "BUY" else self.config.swap_short_per_lot_day
    multiplier = 3.0 if ts.weekday() == self.config.triple_swap_day_of_week else 1.0
    swap_accrued = round(rate * trade.lots * multiplier, 2)
```
When reconciled bar-for-bar against the **325,710** M1 pairs in `xauusd_m1_bid_20260101_20261231.csv`:
- **Summer (US DST, Mar–Oct):** Dukascopy's daily maintenance break runs **`20:59 UTC -> 22:00 UTC (61 min)`**. The reopening bar at `22:00:00 UTC` **exists** in the dataset, matching `ts.hour == 22 and ts.minute == 0`. All **10 overnight summer trades (`T05, T08, T11, T13, T14, T15×3, T16, T17, T18, T21`)** triggered `12` swap events (including `3×` on Wednesday `T08` and `T15`).
- **Winter (Standard Time, Jan–early Mar & Nov–Dec):** Dukascopy's daily maintenance break runs **`21:59 UTC -> 23:00 UTC (61 min)`**. Consequently, **`22:00:00 UTC` bars are completely absent**, and all **8 overnight winter trades (`T01×2, T02, T03, T04, T22, T23, T24, T25`)** received **`\$0.00` swap** in the baseline simulation despite crossing MT5 server midnight (`Europe/Helsinki 00:00`) and the 61-minute daily rollover break!

---

## 3. Exact Rollover Inventory Across All 26 Trades

- **Intraday Trades (`0` Rollovers, `\$0.00` Under All Scenarios — 8 trades):** `T06`, `T07`, `T09`, `T10`, `T12`, `T19`, `T20`, `T26`.
- **Overnight / Weekend Trades (18 trades, `21` total verified session-break / MT5 midnight crossings):**

| # | Dir | Lot | Entry UTC (Day) -> Exit UTC (Day) | `22:00Z` Bars Hit | Session Breaks / MT5 Midnights Crossed | Wed Rollover Crossed? | Weekend `Fri->Mon` Gap? | Orig Swap | Swap A (`-\$3` / Session) | Swap B (`-\$3` / `22:00Z`) | Gap (`A - B`) |
|---:|---|---:|---|---|---:|---:|---:|---:|---:|---:|---:|
| 1 | BUY | 0.01 | 01-05 16:00 (Mon) -> 01-07 05:34 (Wed) | 0 | 2 (`Mon`, `Tue`) | No | No | \$0.00 | -\$0.06 | \$0.00 | -\$0.06 |
| 2 | BUY | 0.01 | 01-12 14:00 (Mon) -> 01-12 23:12 (Mon) | 0 | 1 (`Mon`) | No | No | \$0.00 | -\$0.03 | \$0.00 | -\$0.03 |
| 3 | BUY | 0.01 | 01-20 09:00 (Tue) -> 01-21 06:56 (Wed) | 0 | 1 (`Tue`) | No | No | \$0.00 | -\$0.03 | \$0.00 | -\$0.03 |
| 4 | BUY | 0.01 | 01-23 17:00 (Fri) -> 01-26 19:02 (Mon) | 0 | 1 (`Fri->Mon`) | No | Yes | \$0.00 | -\$0.03 | \$0.00 | -\$0.03 |
| 5 | BUY | 0.01 | 04-14 15:00 (Tue) -> 04-15 03:04 (Wed) | 1 | 1 (`Tue`) | No | No | -\$0.12 | -\$0.03 | -\$0.03 | \$0.00 |
| 8 | SELL | 0.01 | 06-10 09:00 (Wed) -> 06-11 01:00 (Thu) | 1 | 1 (`Wed`) | **Yes** | No | +\$0.13 | -\$0.03 | -\$0.03 | \$0.00 |
| 11 | SELL | 0.01 | 07-13 14:00 (Mon) -> 07-14 05:32 (Tue) | 1 | 1 (`Mon`) | No | No | +\$0.04 | -\$0.03 | -\$0.03 | \$0.00 |
| 13 | BUY | 0.01 | 08-10 19:00 (Mon) -> 08-11 05:29 (Tue) | 1 | 1 (`Mon`) | No | No | -\$0.12 | -\$0.03 | -\$0.03 | \$0.00 |
| 14 | BUY | 0.01 | 08-17 15:00 (Mon) -> 08-18 13:30 (Tue) | 1 | 1 (`Mon`) | No | No | -\$0.12 | -\$0.03 | -\$0.03 | \$0.00 |
| 15 | BUY | 0.01 | 08-19 15:00 (Wed) -> 08-24 18:09 (Mon) | 3 | 3 (`Wed`, `Thu`, `Fri->Mon`) | **Yes** | Yes | -\$0.62 | -\$0.09 | -\$0.09 | \$0.00 |
| 16 | SELL | 0.01 | 09-24 09:00 (Thu) -> 09-25 01:21 (Fri) | 1 | 1 (`Thu`) | No | No | +\$0.04 | -\$0.03 | -\$0.03 | \$0.00 |
| 17 | SELL | 0.01 | 09-28 08:00 (Mon) -> 09-29 11:01 (Tue) | 1 | 1 (`Mon`) | No | No | +\$0.04 | -\$0.03 | -\$0.03 | \$0.00 |
| 18 | SELL | 0.02 | 10-13 18:00 (Tue) -> 10-14 19:16 (Wed) | 1 | 1 (`Tue`) | No | No | +\$0.08 | -\$0.06 | -\$0.06 | \$0.00 |
| 21 | SELL | 0.01 | 10-22 14:00 (Thu) -> 10-23 12:46 (Fri) | 1 | 1 (`Thu`) | No | No | +\$0.04 | -\$0.03 | -\$0.03 | \$0.00 |
| 22 | SELL | 0.01 | 10-30 14:00 (Fri) -> 11-02 05:36 (Mon) | 0 | 1 (`Fri->Mon`) | No | Yes | \$0.00 | -\$0.03 | \$0.00 | -\$0.03 |
| 23 | SELL | 0.01 | 11-12 09:00 (Thu) -> 11-13 01:03 (Fri) | 0 | 1 (`Thu`) | No | No | \$0.00 | -\$0.03 | \$0.00 | -\$0.03 |
| 24 | SELL | 0.01 | 11-18 08:00 (Wed) -> 11-19 05:06 (Thu) | 0 | 1 (`Wed`) | **Yes** | No | \$0.00 | -\$0.03 | \$0.00 | -\$0.03 |
| 25 | SELL | 0.01 | 11-19 16:00 (Thu) -> 11-20 06:08 (Fri) | 0 | 1 (`Thu`) | No | No | \$0.00 | -\$0.03 | \$0.00 | -\$0.03 |
| **Total** | | **0.27** | | **12** | **21 (`22`×`0.01` lot-eq)** | **3 Wed** | **3 Wknd** | **-\$0.61** | **-\$0.66** | **-\$0.39** | **-\$0.27** |

---

## 4. Scenario Bounds & Remaining Broker Confirmation Checklist

- **Confirmed Daily-Rate Bounds (`0.01` / `0.02` lots):** Between **-\$0.39** (Scenario B, `22:00Z` simulator bars only) and **-\$0.66** (Scenario A, all `21` session rollovers charged `1×`).
- **Sensitivity Bounds (`UNVERIFIED` — NOT Actual Billing):**
  - **C1 (Wed 3×):** Adds `2 × \$0.03 = \$0.06` on each of the 3 Wednesday rollovers (`T08`, `T15`, `T24`) → `-\$0.84` total swap.
  - **C2 (Weekend +2d on `Fri->Mon`):** Adds `2 × \$0.03 = \$0.06` on `T04`, `T15`, `T22` → `-\$0.84` total swap.
  - **C3 (2× Rate Stress `\$6/lot` + Wed 3×):** `-\$1.68` total swap (`-\$1.07` vs baseline swap).
- **Items Still Requiring Official TradeWill Verification Before Any Future Live Use:**
  1. Exact rollover timestamp & server timezone (e.g., `00:00` EET/EEST vs `22:00 UTC` vs `21:00 UTC`).
  2. Triple-swap weekday (`Wednesday` 3× vs weekend billing).
  3. Any historical swap changes across Jan–Nov 2026.
  4. Real executable spreads, stop-level / freeze-level distance, slippage behavior, and margin stop-out level (`UNVERIFIED_TRADEWILL_XAUUSD_SPEC` remains `UNVERIFIED`).
