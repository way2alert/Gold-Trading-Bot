# TradeWill XAUUSD 11-Year (`2016–2026`) Revised-Cost Performance Report

> [!IMPORTANT]
> **STRICTLY READ-ONLY AUDIT — PAPER SIMULATION ONLY.** This report re-evaluates all **`408` trades (`23.23` total lots)** in [c2_e4_trail_25x_all_trades_2016_2026.csv](file:///F:/Ibrahim/Xauusd_Algo-main/data/historical/backtest_results/c2_e4_trail_25x_trade_ledger/c2_e4_trail_25x_all_trades_2016_2026.csv) using TradeWill's confirmed commission (**\$15/lot round-trip**) and daily swap (**-\$3/lot/day** for both BUY and SELL), while holding original prices, spreads, slippage, position sizes, strategy rules, and timestamps unchanged.

---

## 1. Executive Summary (`2016–2026`)

- **Original Baseline (`\$5/lot` RT comm, `-\$12.50` BUY / `+\$4.20` SELL simulator swap):** **`+\$3,662.68`** combined net PnL (`193W / 215L`, `47.30%` WR, `PF = 1.428`, Expectancy `+\$8.98/trade`).
- **Scenario A (Confirmed `\$15/lot` RT comm + `-\$3/lot` per verified daily market-session rollover crossing, `295` crossings, no Wed/weekend multiplier):** **`+\$3,476.51`** (**`-\$186.17`** / `-5.08%` vs baseline; `188W / 220L`, `46.08%` WR, `PF = 1.401`, Expectancy `+\$8.52/trade`).
- **Scenario B (Confirmed `\$15/lot` RT comm + `-\$3/lot` strictly on original simulator `22:00:00Z` bars only, `190` hits, no Wed 3×):** **`+\$3,494.18`** (**`-\$168.50`** / `-4.60%` vs baseline; `PF = 1.403`, Expectancy `+\$8.56/trade`; excludes `105` winter session rollovers worth `-\$17.67`).
- **Sensitivity Bounds (`C1`–`C3`, UNVERIFIED rules):** Even under worst-case `2×` rate stress (`\$6/lot` + Wed 3×, `C3`), 11-year Net PnL remains **`+\$3,393.71`** (`PF = 1.390`), with **10 of 11 calendar years staying profitable** (only `2021` chop year remains negative: `-\$260.75 → -\$280.72`).
- **Cost Offset Effect:** Commission increases by **`+\$232.30`** (`\$116.15 → \$348.45`), while Scenario A net swap **decreases** by **`\$46.13`** (`-\$92.93 → -\$46.80`) because TradeWill's BUY swap (`-\$3/lot/day`) is **4.17× cheaper** than the original simulator assumption (`-\$12.50/lot/day`).

---

## 2. Combined 11-Year Scenario Comparison (`408` Trades, `23.23` Lots)

| Metric | Original Baseline (`\$5` comm, sim swap) | Scenario A (`\$15` comm, `-\$3` / session, 1×) | Scenario B (`\$15` comm, `-\$3` / `22:00Z` bar, 1×) | Sensitivity C1 (`A` + Wed 3×) * | Sensitivity C2 (`A` + Fri→Mon +2d) * | Sensitivity C3 (`\$6/lot` + Wed 3×) * |
|---|---:|---:|---:|---:|---:|---:|
| **Trades Executed** | 408 | 408 | 408 | 408 | 408 | 408 |
| **Winners / Losers** | 193 / 215 | 188 / 220 | 188 / 220 | 188 / 220 | 188 / 220 | 186 / 222 |
| **Win Rate** | 47.30% | 46.08% | 46.08% | 46.08% | 46.08% | 45.59% |
| **Net PnL (Additive 11Y)** | **+\$3,662.68** | **+\$3,476.51** | **+\$3,494.18** | +\$3,458.51 | +\$3,455.27 | +\$3,393.71 |
| **Net Diff vs Baseline** | — | **-\$186.17** | **-\$168.50** | -\$204.17 | -\$207.41 | -\$268.97 |
| **Gross Profit / Gross Loss** | +\$12,223.45 / -\$8,560.77 | +\$12,151.81 / -\$8,675.30 | +\$12,164.26 / -\$8,670.08 | +\$12,140.05 / -\$8,681.54 | +\$12,138.97 / -\$8,683.70 | +\$12,098.98 / -\$8,705.27 |
| **Profit Factor** | 1.428 | 1.401 | 1.403 | 1.398 | 1.398 | 1.390 |
| **Expectancy / Trade** | +\$8.98 | +\$8.52 | +\$8.56 | +\$8.48 | +\$8.47 | +\$8.32 |
| **Avg Win / Avg Loss** | +\$63.33 / -\$39.82 | +\$64.64 / -\$39.43 | +\$64.70 / -\$39.41 | +\$64.57 / -\$39.46 | +\$64.57 / -\$39.47 | +\$65.05 / -\$39.21 |
| **Max Consec Wins / Losses** | 6 / 8 | 6 / 8 | 6 / 8 | 6 / 8 | 6 / 8 | 6 / 8 |
| **Closed Max DD (Combined)** | \$720.94 (6.46%) | \$733.99 (6.63%) | \$732.79 (6.62%) | \$734.41 (6.64%) | \$735.55 (6.66%) | \$738.04 (6.70%) |
| **Total Commission** | \$116.15 | \$348.45 | \$348.45 | \$348.45 | \$348.45 | \$348.45 |
| **Total Net Swap** | -\$92.93 | -\$46.80 | -\$29.13 | -\$64.80 | -\$68.04 | -\$129.60 |

*\*Scenarios C1, C2, and C3 are mathematical sensitivity bounds only and do **not** represent actual TradeWill billing.*

---

## 3. Ledger Segment Breakdown (`\$10,000` Start per Segment)

| Segment | Trades (Lots) | Baseline Net (Eq / PF / DD) | Scenario A Net (Eq / PF / DD) | Scenario B Net (Eq) | Sensitivity C1 Net |
|---|---:|---:|---:|---:|---:|
| **`2016` (Nov–Dec post-warmup)** | 10 (`0.67`) | +\$75.11 (`\$10,075.11` / 1.387 / 1.86%) | **+\$68.58** (`\$10,068.58` / 1.346 / 1.90%) | +\$69.36 (`\$10,069.36`) | +\$68.28 |
| **`2017–2025` (9-Yr Continuous)** | 372 (`22.29`) | +\$3,049.50 (`\$13,049.50` / 1.377 / 6.50%) | **+\$2,872.61** (`\$12,872.61` / 1.350 / 6.68%) | +\$2,889.23 (`\$12,889.23`) | +\$2,855.09 |
| **`2026` (Jan–Dec 1 OOS)** | 26 (`0.27`) | +\$538.07 (`\$10,538.07` / 2.987 / 0.56%) | **+\$535.32** (`\$10,535.32` / 2.970 / 0.56%) | +\$535.59 (`\$10,535.59`) | +\$535.14 |

---

## 4. Year-by-Year Comparison (`2016–2026`)

| Entry Year | Trades (Lots) | Orig Net (W/L) | Orig Comm / Swap | Scenario A Net (W/L) | Scenario A Comm / Swap | Diff (`A − Orig`) | Scenario B Net | Sensitivity C1 Net |
|---|---:|---:|---|---:|---|---:|---:|---:|
| 2016 | 10 (`0.67`) | +\$75.11 (`5/5`) | \$3.35 / -\$1.25 | **+\$68.58** (`5/5`) | \$10.05 / -\$1.08 | -\$6.53 | +\$69.36 | +\$68.28 |
| 2017 | 38 (`3.73`) | +\$417.36 (`18/20`) | \$18.65 / -\$28.89 | **+\$399.74** (`18/20`) | \$55.95 / -\$9.21 | -\$17.62 | +\$403.04 | +\$395.42 |
| 2018 | 35 (`3.46`) | +\$163.51 (`16/19`) | \$17.30 / +\$5.64 | **+\$116.25** (`14/21`) | \$51.90 / -\$7.02 | -\$47.26 | +\$118.83 | +\$113.13 |
| 2019 | 32 (`2.61`) | +\$253.36 (`15/17`) | \$13.05 / -\$20.51 | **+\$242.55** (`15/17`) | \$39.15 / -\$5.22 | -\$10.81 | +\$244.11 | +\$241.29 |
| 2020 | 42 (`2.30`) | +\$73.23 (`18/24`) | \$11.50 / -\$8.38 | **+\$54.92** (`17/25`) | \$34.50 / -\$3.69 | -\$18.31 | +\$56.78 | +\$54.26 |
| 2021 | 42 (`2.12`) | -\$260.75 (`9/33`) | \$10.60 / -\$5.79 | **-\$280.72** (`9/33`) | \$31.80 / -\$4.56 | -\$19.97 | -\$278.98 | -\$281.26 |
| 2022 | 52 (`2.60`) | +\$226.25 (`23/29`) | \$13.00 / +\$2.76 | **+\$193.32** (`22/30`) | \$39.00 / -\$4.17 | -\$32.93 | +\$195.30 | +\$190.20 |
| 2023 | 37 (`2.04`) | +\$469.29 (`16/21`) | \$10.20 / -\$5.37 | **+\$450.48** (`16/21`) | \$30.60 / -\$3.78 | -\$18.81 | +\$451.65 | +\$448.80 |
| 2024 | 50 (`2.23`) | +\$485.58 (`26/24`) | \$11.15 / -\$17.65 | **+\$476.94** (`26/24`) | \$33.45 / -\$3.99 | -\$8.64 | +\$478.20 | +\$475.26 |
| 2025 | 44 (`1.20`) | +\$1,221.67 (`30/14`) | \$6.00 / -\$12.88 | **+\$1,219.13** (`30/14`) | \$18.00 / -\$3.42 | -\$2.54 | +\$1,220.30 | +\$1,217.99 |
| 2026 | 26 (`0.27`) | +\$538.07 (`17/9`) | \$1.35 / -\$0.61 | **+\$535.32** (`16/10`) | \$4.05 / -\$0.66 | -\$2.75 | +\$535.59 | +\$535.14 |

---

## 5. Sign-Flip Trades (`5` Trades Flipped `WIN -> LOSS` Under Revised Costs)

| Trade ID | Entry UTC | Dir | Lot | Orig Net PnL | Orig Comm -> Rev Comm | Orig Swap -> Swap A | Scenario A Net PnL |
|---:|---|---|---:|---:|---|---|---:|
| 67 | 2018-07-11 16:00 | SELL | 0.10 | +\$0.26 | \$0.50 -> \$1.50 | +\$1.26 -> -\$0.30 | **-\$2.30** |
| 74 | 2018-08-13 12:00 | SELL | 0.08 | +\$0.02 | \$0.40 -> \$1.20 | +\$0.34 -> -\$0.24 | **-\$1.36** |
| 125 | 2020-02-18 08:00 | BUY | 0.13 | +\$0.52 | \$0.65 -> \$1.95 | \$0.00 -> \$0.00 | **-\$0.78** |
| 242 | 2022-10-19 11:00 | SELL | 0.05 | +\$0.13 | \$0.25 -> \$0.75 | +\$0.63 -> -\$0.15 | **-\$1.15** |
| 399 (`2026 T17`) | 2026-09-28 08:00 | SELL | 0.01 | +\$0.01 | \$0.05 -> \$0.15 | +\$0.04 -> -\$0.03 | **-\$0.16** |

Full 408-row comparison ledger saved at [tradewill_11yr_all_408_trades_comparison.csv](file:///F:/Ibrahim/Xauusd_Algo-main/reports/tradewill_11yr_cost_audit/tradewill_11yr_all_408_trades_comparison.csv).
