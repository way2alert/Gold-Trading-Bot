# Offline `M15` High-Frequency Scalping Research Report (`2018–2025`)

> [!IMPORTANT]
> **STRICTLY OFFLINE RESEARCH — STRICT `NO-GO` VERDICT.**  
> **Zero production code, strategy logic (`C2_E4_TRAIL_25X`), risk parameters (`0.5%` / `1.5%`), or [paper_trading.db](file:///F:/Ibrahim/Xauusd_Algo-main/data/paper_trading.db) (`60`-day campaign) were modified.**  
> **`2026` out-of-sample data was hard-blocked (`assert_year_allowed_for_research`) and kept 100% untouched.**

---

## 1. Research Objective & Experimental Design

Tested whether an intraday **`M15` scalping / higher-turnover strategy** (`70–234` trades/year, holding `29–345` min median) can outperform friction under:
- **In-Sample (`IS`):** `2018–2023` (`6` years)
- **Pure Out-of-Sample (`OOS`):** `2024–2025` (`2` years, untouched during design)
- **Costs Applied:** TradeWill confirmed **`\$15.00/lot` round-trip commission**, **`-\$3.00/lot/day` BUY & SELL swap (`Friday 3×`)**, `5`-pt entry + `5`-pt exit slippage, `0.5%` friction-adjusted risk + pre-fill risk revalidation (`revalidate_risk_at_fill()`), `1.5%` daily loss halt, `2`-consecutive-loss pause, `21:45 UTC` intraday flat.
- **Two Execution Cost Tracks:**
  1. **Track A (Primary / Canonical):** Raw historical Dukascopy `M1` Bid/Ask spreads (`23` pts London/NY median in `2018` → `34` pts in `2021` → `37` pts in `2024` → `56` pts in `2025`).
  2. **Track B (Sensitivity Benchmark Only):** Historical wide spreads capped at **`20.0` pts (`\$0.20/oz`)** to gauge performance near TradeWill's measured `14`-pt live MT5 spread.

Full raw JSON results: [m15_scalping_research_report.json](file:///F:/Ibrahim/Xauusd_Algo-main/reports/m15_scalping_research/m15_scalping_research_report.json)  
Research harness: [m15_scalping_research.py](file:///F:/Ibrahim/Xauusd_Algo-main/scratch/m15_scalping_research.py)

---

## 2. Track A Results (`Raw Dukascopy Bid/Ask Spread + TradeWill \$15/lot Commission`, `2018–2025`)

| Variant | Mechanism & Time Cap | 8Y Trades (`n/yr`) | Med Hold | Gross PnL | Total Friction | Net PnL (`8Y`) | IS (`18–23`) | OOS (`24–25`) | `NPF` (`WR`) | DSR (`k=10`) / BH-FDR `q` |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---|
| `S1_VOL_COMP_BREAKOUT_60M` | Tight range + 4-bar breakout (`60m` cap) | `1,408` (`176.0`) | `59m` | -\$534.50 | \$9,808.19 | **-\$10,342.69** | -\$8,414.68 | -\$1,928.01 | `0.568` (`37.6%`) | `0.000` / `1.0000` |
| `S2_LIQ_SWEEP_RECLAIM_60M` | 8-bar sweep + reclaim (`60m` cap) | `837` (`104.6`) | `59m` | -\$625.34 | \$5,991.15 | **-\$6,616.49** | -\$5,446.79 | -\$1,169.70 | `0.575` (`41.2%`) | `0.000` / `1.0000` |
| `S3_SESSION_ORB_90M` | London + NY ORB (`90m` cap) | `1,847` (`230.9`) | `57m` | **+\$3,826.43** | \$12,602.79 | **-\$8,776.36** | -\$6,684.25 | -\$2,092.11 | `0.765` (`42.2%`) | `0.000` / `1.0000` |
| `S4_FAST_15M_IMPULSE_30M` | `15–30m` quick scalp (`1.2× SL / 1.1× TP`) | `1,015` (`126.9`) | `29m` | -\$770.67 | \$8,106.84 | **-\$8,877.51** | -\$7,140.45 | -\$1,737.06 | `0.472` (`38.2%`) | `0.000` / `1.0000` |
| `S5_EMA9_21_BE1R_180M` | `EMA9/21` pullback + `BE@1R` (`180m` cap) | `1,480` (`185.0`) | `98m` | +\$1,380.72 | \$8,851.17 | **-\$7,470.45** | -\$6,614.93 | -\$855.52 | `0.739` (`37.2%`) | `0.000` / `1.0000` |
| `S6_NY_MEAN_REV_VWAP_60M` | NY `ADX<20` mean reversion (`60m` cap) | `558` (`69.8`) | `54m` | -\$722.13 | \$3,579.61 | **-\$4,301.74** | -\$3,572.77 | -\$728.97 | `0.589` (`40.5%`) | `0.000` / `1.0000` |
| `S7_ORB_EOD_WIDE_25X` | `S3` ORB, `2.5× M15 ATR` SL, EOD flat | `1,783` (`222.9`) | `196m` | **+\$5,449.15** | \$8,343.63 | **-\$2,894.48** | -\$3,001.08 | +\$106.60 | `0.918` (`37.4%`) | `0.000` / `1.0000` |
| `S8_NY_ORB_H1ATR_EOD` | NY-only ORB, `1.8× H1 ATR` SL, EOD flat | `1,067` (`133.4`) | `345m` | **+\$3,217.22** | \$3,740.63 | **-\$523.41** | -\$511.51 | -\$11.90 | `0.969` (`43.9%`) | `0.000` / `1.0000` |
| `S9_M15_DONCHIAN_H1ATR_EOD` | `D1+H4+H1` M15 20-bar Donchian, EOD flat | `737` (`92.1`) | `227m` | +\$1,357.85 | \$3,075.08 | **-\$1,717.23** | -\$979.02 | -\$738.21 | `0.885` (`35.5%`) | `0.000` / `1.0000` |
| `S10_LON_NY_ORB_H1ATR_EOD` | London+NY ORB, `1.5× H1 ATR` SL, EOD flat | `1,704` (`213.0`) | `261m` | **+\$5,347.16** | \$7,078.96 | **-\$1,731.80** | -\$1,373.06 | -\$358.74 | `0.948` (`38.0%`) | `0.000` / `1.0000` |

**Result:** **`0 / 10`** profitable on Track A; **`0 / 10`** passed `DSR >= 0.95` or `BH-FDR q <= 0.05`. Worst single-year drawdown ranged from **`6.96%`** (`S8`) to **`20.89%`** (`S3`).

---

## 3. Track B Sensitivity (`<= 20`-pt Capped Spread + TradeWill `\$15/lot` Commission, `2018–2025`)

| Variant | 8Y Trades (`n/yr`) | Med Hold | Gross PnL | Total Friction | Net PnL (`8Y`) | IS (`18–23`) | OOS (`24–25`) | `NPF` (`WR`) | DSR (`k=10`) / BH-FDR `q` |
|---|---|---:|---:|---:|---:|---:|---:|---|---|
| `S1_VOL_COMP_BREAKOUT_60M` | `1,443` (`180.4`) | `59m` | -\$634.77 | \$8,009.47 | **-\$8,644.24** | -\$7,332.74 | -\$1,311.50 | `0.644` (`39.9%`) | `0.000` / `1.0000` |
| `S2_LIQ_SWEEP_RECLAIM_60M` | `868` (`108.5`) | `59m` | -\$855.90 | \$4,883.67 | **-\$5,739.57** | -\$4,786.22 | -\$953.35 | `0.644` (`42.7%`) | `0.000` / `1.0000` |
| `S3_SESSION_ORB_90M` | `1,875` (`234.4`) | `57m` | +\$3,518.99 | \$10,227.04 | **-\$6,708.05** | -\$4,960.69 | -\$1,747.36 | `0.825` (`43.8%`) | `0.000` / `1.0000` |
| `S4_FAST_15M_IMPULSE_30M` | `1,046` (`130.8`) | `29m` | -\$1,014.71 | \$6,643.77 | **-\$7,658.48** | -\$6,366.73 | -\$1,291.75 | `0.551` (`40.7%`) | `0.000` / `1.0000` |
| `S5_EMA9_21_BE1R_180M` | `1,514` (`189.2`) | `96m` | +\$1,436.42 | \$7,067.10 | **-\$5,630.68** | -\$5,213.45 | -\$417.23 | `0.808` (`38.4%`) | `0.000` / `1.0000` |
| `S6_NY_MEAN_REV_VWAP_60M` | `570` (`71.2`) | `53m` | -\$822.63 | \$2,942.08 | **-\$3,764.71** | -\$3,042.52 | -\$722.19 | `0.645` (`41.8%`) | `0.000` / `1.0000` |
| `S7_ORB_EOD_WIDE_25X` | `1,811` (`226.4`) | `191m` | +\$5,061.87 | \$6,463.38 | **-\$1,401.51** | -\$1,311.36 | -\$90.15 | `0.961` (`37.4%`) | `0.000` / `1.0000` |
| `S8_NY_ORB_H1ATR_EOD` | `1,080` (`135.0`) | `345m` | +\$3,146.14 | \$2,716.78 | **+\$429.36** | +\$291.84 | +\$137.52 | `1.026` (`44.4%`) | **`0.000` / `1.0000`** |
| `S9_M15_DONCHIAN_H1ATR_EOD` | `748` (`93.5`) | `226m` | +\$985.08 | \$2,334.25 | **-\$1,349.17** | -\$539.57 | -\$809.60 | `0.911` (`35.7%`) | `0.000` / `1.0000` |
| `S10_LON_NY_ORB_H1ATR_EOD` | `1,731` (`216.4`) | `256m` | +\$5,029.61 | \$5,390.79 | **-\$361.18** | -\$204.10 | -\$157.08 | `0.989` (`38.2%`) | `0.000` / `1.0000` |

Even with optimistic `<= 20`-pt capped spreads, **`9 / 10` lost money** and `S8` (`345m` hold — ~5.75 hours, not a `15m` scalper) earned just `+\$0.40/trade` (`Sharpe = 0.0104`, `DSR = 0.000`, `q = 1.0000`).

---

## 4. Quantitative Root Cause & Recommendation

1. **Quick `15–60m` Scalping (`S1, S2, S4, S6`) Has Zero Gross Edge:** Before paying a penny of spread or commission, all four lost **`-\$534.50` to `-\$770.67` gross** (`S4` `15–30m` quick exit had `PF = 0.472` Track A / `0.551` Track B). Cutting `M15` trades after `30–60` minutes chops winners short (`564` `TIME_STOP_M15` exits in `S4`) while `SL` absorbs full `-1R` hits.
2. **Turnover × Friction Law Under `0.5%` Risk & `\$15/lot` Commission:**
   - Tight `M15` stops scale up lot volume (`104–234` cumulative lots over `8` years), causing **`\$5,991–\$12,603`** in cumulative friction (`Track A`) or **`\$4,884–\$10,227`** (`Track B`) — wiping out even genuine **`+\$5,449.15`** gross session-breakout edge (`S7`).
   - By contrast, our frozen production **`C2_E4_TRAIL_25X`** (`H1` trigger + `D1/H4` trend, `~37` trades/yr, `23.23` lots over `11` years) keeps `11`-year TradeWill commission (`\$348.45`) and swap (`\$46.80–\$68.04`) small enough that net alpha compounds reliably (`+\$3,455` to `+\$3,476` across `11` years).
3. **Final Recommendation:** **Keep `C2_E4_TRAIL_25X` untouched on the 60-day live paper campaign (`2/60` days completed) and reject `M15` scalping (`NO-GO`).** Across `23` total multi-year `M15` evaluations (`8` `Candidate D` + `5` `Subphase 7.5` + `10` here), `0` passed raw Bid/Ask or multiple-testing significance (`DSR >= 0.95`).
