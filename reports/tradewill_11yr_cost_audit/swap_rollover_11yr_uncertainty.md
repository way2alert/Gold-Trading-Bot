# TradeWill XAUUSD 11-Year (`2016–2026`) Swap & Rollover Uncertainty Audit

## 1. Confirmed vs Unverified TradeWill Terms

- **Confirmed:** Round-trip commission `\$15.00/lot`; daily swap rate `-\$3.00/lot/day` for both `BUY` and `SELL`.
- **Unverified (`UNVERIFIED`):** Triple-swap weekday/multiplier (e.g. Wednesday `3×`), `Fri->Mon` weekend swap rule, exact server rollover timestamp (`00:00` MT5 server vs `22:00 UTC` vs `21:00 UTC`), and historical 2016–2026 rate stability.

---

## 2. 11-Year Rollover Bar Reconciliation (`408` Trades)

Direct inspection of all 11 canonical annual M1 Bid/Ask CSVs (`2016`–`2026`) shows:
- **Verified Daily Session-Break / MT5 Server Midnight Crossings (`Scenario A`):** **`295`** crossings across the `408` trades (`-\$46.80` total at `1×` `-\$3/lot/day`).
- **Original Simulator `22:00:00 UTC` Bar Events (`Scenario B`):** **`190`** crossings (`-\$29.13` at `1×` `-\$3/lot/day`).
- **Winter Rollover Blind Spot (`A − B`):** **`105`** winter daily rollover breaks occurred during Dukascopy's winter maintenance gap (`21:59Z -> 23:00Z`), skipping the simulator's hardcoded `ts.hour == 22 and ts.minute == 0` condition ([bid_ask_model.py#L344](file:///F:/Ibrahim/Xauusd_Algo-main/backend/backtesting/bid_ask_model.py#L344)) and creating a `\$17.67` swap gap across 11 years.
- **Wednesday Rollovers Crossed:** **`51`** (`Sensitivity C1` adds `+2×` on Wed = `-\$18.00` extra → `-\$64.80` total swap).
- **Weekend (`Fri->Mon`) Gaps Crossed:** **`66`** (`Sensitivity C2` adds `+2d` weekend charge = `-\$21.24` extra → `-\$68.04` total swap).
- **Stress Test (`Sensitivity C3`, double `-\$6/lot` rate + Wed `3×`):** `-\$129.60` total swap (`-\$36.67` vs baseline swap).

---

## 3. Why Swap Costs Shrink vs Original Simulator Assumptions (`2016–2026`)

| Year | Original Simulator Swap | Scenario A (`-\$3` / Session, `1×`) | Scenario B (`-\$3` / `22:00Z`, `1×`) | Sensitivity C1 (+Wed `3×`) | Primary Swap Driver |
|---|---:|---:|---:|---:|---|
| 2016 | -\$1.25 | -\$1.08 | -\$0.30 | -\$1.38 | Winter `Nov–Dec` trades missed by `22:00Z` |
| 2017 | -\$28.89 | **-\$9.21** | -\$5.91 | -\$13.53 | BUY swap `-\$12.50 → -\$3.00` (`+\$19.68` saved) |
| 2018 | +\$5.64 | -\$7.02 | -\$4.44 | -\$10.14 | SELL-heavy year: `+\$4.20` credit → `-\$3.00` debit |
| 2019 | -\$20.51 | **-\$5.22** | -\$3.66 | -\$6.48 | BUY swap `4.17×` cheaper (`+\$15.29` saved) |
| 2020 | -\$8.38 | -\$3.69 | -\$1.83 | -\$4.35 | Mostly BUY rally swap savings |
| 2021 | -\$5.79 | -\$4.56 | -\$2.82 | -\$5.10 | Mixed BUY/SELL chop |
| 2022 | +\$2.76 | -\$4.17 | -\$2.19 | -\$7.29 | SELL-heavy year flipped credit → debit |
| 2023 | -\$5.37 | -\$3.78 | -\$2.61 | -\$5.46 | Mixed BUY/SELL |
| 2024 | -\$17.65 | **-\$3.99** | -\$2.73 | -\$5.67 | BUY swap `4.17×` cheaper (`+\$13.66` saved) |
| 2025 | -\$12.88 | **-\$3.42** | -\$2.25 | -\$4.56 | BUY swap `4.17×` cheaper (`+\$9.46` saved) |
| 2026 | -\$0.61 | -\$0.66 | -\$0.39 | -\$0.84 | Offset between BUY savings & SELL/winter breaks |
| **11Y Total** | **-\$92.93** | **-\$46.80** | **-\$29.13** | **-\$64.80** | **Net 11Y Swap Savings: `+\$46.13` (Scenario A)** |
