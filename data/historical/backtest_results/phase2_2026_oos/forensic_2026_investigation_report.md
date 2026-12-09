# Phase 2B: Candidate C 2026 Failure Forensic Investigation Report

- **Generated (UTC):** 2026-12-03T06:48:29.620611+00:00
- **Policy:** Read-Only Forensic Audit (Zero Strategy Changes, Zero Parameter Tuning)

## 1. Cross-Year Performance Comparison (2024 vs 2025 vs 2026)
| Period | Trades | Net PnL | Gross PnL | GPF | NPF | WR % | BUY (N / Net / WR) | SELL (N / Net / WR) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `2024_IS` | 99 | $-997.04 | $-727.41 | 0.7457 | 0.6740 | 27.27% | 65 ($-632.17, 27.7%) | 34 ($-364.87, 26.5%) |
| `2024_WF` | 57 | $-15.52 | $129.15 | 1.0853 | 0.9904 | 35.09% | 30 ($276.19, 43.3%) | 27 ($-291.71, 25.9%) |
| `2024_FULL` | 156 | $-1012.56 | $-598.26 | 0.8633 | 0.7832 | 30.13% | 95 ($-355.98, 32.6%) | 61 ($-656.58, 26.2%) |
| `2025_OOS` | 158 | $1903.10 | $2258.20 | 1.5846 | 1.4668 | 44.94% | 93 ($1928.39, 51.6%) | 65 ($-25.29, 35.4%) |
| `2026_OOS` | 134 | $126.93 | $270.26 | 1.0885 | 1.0403 | 35.82% | 59 ($-106.51, 33.9%) | 75 ($233.44, 37.3%) |

## 2. Underlying XAUUSD Regime & Signal Funnel Comparison
| Metric | 2024 | 2025 | 2026 YTD |
| :--- | :--- | :--- | :--- |
| Spot Open -> Close (Return %) | $2064.24 -> $2624.26 (+27.13%) | $2625.05 -> $4318.68 (+64.52%) | $4328.20 -> $3594.89 (-16.94%) |
| Underlying Max Spot Drawdown | 9.07% | 11.27% | 38.66% |
| Realized Annualized H1 Volatility | 14.21% | 18.45% | 29.29% |
| Mean H1 ATR14 ($ / % Price) | $6.21 (0.257%) | $11.92 (0.337%) | $22.77 (0.508%) |
| Mean H1 Spread (pts) / <=80pt Pass % | 40.1 (97.5%) | 65.8 (87.0%) | 75.7 (80.2%) |
| Raw H1 Setups Before M15/Spread (BUY / SELL) | 482 / 355 | 418 / 443 | 331 / 514 |
| M15 EMA200 Gate Rejections (BUY / SELL) | 0 / 0 | 0 / 0 | 0 / 0 |
| Signal Spread-Gate Rejections | 25 | 130 | 156 |
| Signal Min-Lot Sizing Rejections (BUY / SELL) | 0 / 0 | 0 / 2 | 20 / 22 |
| Signals Clamped to 0.01 Min-Lot | 0 | 140 | 489 |

## 3. 2026 Monthly & Quarterly Breakdown (with Spot Regime & BUY/SELL Split)
| Month | Spot Return | Mean H1 ATR | Trades | Net PnL | NPF | BUY (N / Net / WR) | SELL (N / Net / WR) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `2026-01` | +13.10% (UP_MONTH) | $31.29 | 7 | $64.54 | 1.42 | 7 ($64.54, 42.9%) | 0 ($0.00, 0.0%) |
| `2026-02` | +9.54% (UP_MONTH) | $37.53 | 5 | $4.26 | 1.03 | 4 ($47.10, 50.0%) | 1 ($-42.84, 0.0%) |
| `2026-03` | -11.68% (DOWN_MONTH) | $35.36 | 7 | $189.13 | 2.44 | 2 ($43.29, 50.0%) | 5 ($145.84, 60.0%) |
| `2026-04` | -1.52% (DOWN_MONTH) | $22.90 | 11 | $-195.65 | 0.42 | 5 ($-190.09, 0.0%) | 6 ($-5.56, 33.3%) |
| `2026-05` | -1.86% (DOWN_MONTH) | $19.43 | 13 | $-58.58 | 0.81 | 6 ($-18.52, 33.3%) | 7 ($-40.06, 28.6%) |
| `2026-06` | -11.74% (DOWN_MONTH) | $20.96 | 15 | $203.19 | 1.75 | 2 ($-75.10, 0.0%) | 13 ($278.29, 53.9%) |
| `2026-07` | +0.89% (FLAT_CHOP) | $16.59 | 19 | $-200.06 | 0.64 | 10 ($44.92, 40.0%) | 9 ($-244.98, 11.1%) |
| `2026-08` | +9.29% (UP_MONTH) | $18.70 | 14 | $71.64 | 1.27 | 9 ($211.84, 55.6%) | 5 ($-140.20, 0.0%) |
| `2026-09` | -6.54% (DOWN_MONTH) | $18.27 | 12 | $-34.96 | 0.87 | 4 ($-56.30, 25.0%) | 8 ($21.34, 37.5%) |
| `2026-10` | -6.71% (DOWN_MONTH) | $14.53 | 13 | $-159.25 | 0.60 | 5 ($-187.75, 0.0%) | 8 ($28.50, 37.5%) |
| `2026-11` | -6.79% (DOWN_MONTH) | $19.33 | 17 | $274.16 | 1.88 | 4 ($41.05, 50.0%) | 13 ($233.11, 53.9%) |
| `2026-12` | -0.73% (FLAT_CHOP) | $19.92 | 1 | $-31.49 | 0.00 | 1 ($-31.49, 0.0%) | 0 ($0.00, 0.0%) |

| Quarter | Trades | Net PnL | NPF | WR % | BUY (N / Net) | SELL (N / Net) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `2026-Q1` | 19 | $257.93 | 1.62 | 47.4% | 13 ($154.93) | 6 ($103.00) |
| `2026-Q2` | 39 | $-51.04 | 0.94 | 33.3% | 13 ($-283.71) | 26 ($232.67) |
| `2026-Q3` | 45 | $-163.38 | 0.85 | 31.1% | 23 ($200.46) | 22 ($-363.84) |
| `2026-Q4` | 31 | $83.42 | 1.11 | 38.7% | 10 ($-178.19) | 21 ($261.61) |

## 4. Spot Month Regime Conditioning (2026 vs 2025)
| Year | Monthly Regime | Trades | Net PnL | NPF | BUY (N / Net / WR) | SELL (N / Net / WR) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `2026` | `UP_MONTH` | 26 | $140.44 | 1.26 | 20 ($323.48, 50.0%) | 6 ($-183.04, 0.0%) |
| `2026` | `FLAT_CHOP` | 20 | $-231.55 | 0.61 | 11 ($13.43, 36.4%) | 9 ($-244.98, 11.1%) |
| `2026` | `DOWN_MONTH` | 88 | $218.04 | 1.11 | 28 ($-443.42, 21.4%) | 60 ($661.46, 45.0%) |
| `2025` | `UP_MONTH` | 111 | $1788.50 | 1.68 | 75 ($1972.22, 56.0%) | 36 ($-183.72, 33.3%) |
| `2025` | `FLAT_CHOP` | 47 | $114.60 | 1.08 | 18 ($-43.83, 33.3%) | 29 ($158.43, 37.9%) |

## 5. 2026 Session & Weekday Breakdown
| Session | Trades | Net PnL | NPF | WR % | BUY (N / Net / WR) | SELL (N / Net / WR) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `ASIAN (00-07 UTC)` | 55 | $15.41 | 1.01 | 32.7% | 23 ($-271.58, 21.7%) | 32 ($286.99, 40.6%) |
| `LONDON_AM (07-12 UTC)` | 31 | $-90.02 | 0.89 | 32.3% | 19 ($36.97, 36.8%) | 12 ($-126.99, 25.0%) |
| `LONDON_NY_OVERLAP (12-16 UTC)` | 24 | $-11.92 | 0.98 | 37.5% | 7 ($101.52, 57.1%) | 17 ($-113.44, 29.4%) |
| `NY_PM (16-21 UTC)` | 23 | $274.26 | 1.63 | 47.8% | 9 ($87.38, 44.4%) | 14 ($186.88, 50.0%) |
| `ROLLOVER_OFF_HOURS (21-24 UTC)` | 1 | $-60.80 | 0.00 | 0.0% | 1 ($-60.80, 0.0%) | 0 ($0.00, 0.0%) |

| Weekday | Trades | Net PnL | NPF | BUY (N / Net) | SELL (N / Net) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `Monday` | 19 | $-198.05 | 0.62 | 8 ($-123.48) | 11 ($-74.57) |
| `Tuesday` | 22 | $-162.59 | 0.73 | 10 ($-104.08) | 12 ($-58.51) |
| `Wednesday` | 34 | $97.08 | 1.12 | 9 ($-29.79) | 25 ($126.87) |
| `Thursday` | 31 | $211.12 | 1.34 | 15 ($-98.40) | 16 ($309.52) |
| `Friday` | 28 | $179.37 | 1.30 | 17 ($249.24) | 11 ($-69.87) |

## 6. 2026 Entry Signal Quality, Volatility & Sizing Slices
### 6a. H1 ADX14 Buckets
| Bucket | Trades | Net PnL | NPF | WR % | BUY (N / Net / WR) | SELL (N / Net / WR) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `22-26 (Weak Trend)` | 53 | $-109.68 | 0.92 | 34.0% | 24 ($-85.85, 33.3%) | 29 ($-23.83, 34.5%) |
| `26-32 (Moderate)` | 30 | $-315.04 | 0.61 | 23.3% | 19 ($-133.19, 26.3%) | 11 ($-181.85, 18.2%) |
| `32-40 (Strong)` | 27 | $523.65 | 2.20 | 55.6% | 8 ($191.35, 62.5%) | 19 ($332.30, 52.6%) |
| `40+ (Exhaustion?)` | 24 | $28.00 | 1.05 | 33.3% | 8 ($-78.82, 25.0%) | 16 ($106.82, 37.5%) |

### 6b. H1 ATR14 ($) & Min-Lot Floor Buckets
| Bucket | Trades | Net PnL | NPF | WR % | BUY (N / Net / WR) | SELL (N / Net / WR) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `<$15 (Low)` | 13 | $-164.23 | 0.61 | 23.1% | 8 ($-214.77, 12.5%) | 5 ($50.54, 40.0%) |
| `$15-25 (Mid)` | 104 | $432.40 | 1.20 | 38.5% | 43 ($234.29, 39.5%) | 61 ($198.11, 37.7%) |
| `$25-35 (High)` | 17 | $-141.24 | 0.74 | 29.4% | 8 ($-126.03, 25.0%) | 9 ($-15.21, 33.3%) |
| `0.01 lot (Min-Lot Floor)` | 104 | $420.69 | 1.20 | 38.5% | 45 ($126.36, 37.8%) | 59 ($294.33, 39.0%) |
| `>0.01 lots (Scaled)` | 30 | $-293.76 | 0.71 | 26.7% | 14 ($-232.87, 21.4%) | 16 ($-60.89, 31.2%) |

### 6c. M15 EMA200 Distance (ATR Multiples) & Decision Spread
| Bucket | Trades | Net PnL | NPF | WR % | BUY (N / Net / WR) | SELL (N / Net / WR) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `<1.0 ATR` | 12 | $-332.85 | 0.14 | 8.3% | 7 ($-148.11, 14.3%) | 5 ($-184.74, 0.0%) |
| `1.0-2.0 ATR` | 35 | $-93.93 | 0.89 | 31.4% | 16 ($-187.99, 25.0%) | 19 ($94.06, 36.8%) |
| `2.0-3.5 ATR` | 59 | $70.33 | 1.05 | 37.3% | 23 ($82.91, 39.1%) | 36 ($-12.58, 36.1%) |
| `>3.5 ATR (Extended)` | 28 | $483.38 | 1.98 | 50.0% | 13 ($146.68, 46.1%) | 15 ($336.70, 53.3%) |
| `<50 pts` | 25 | $-315.42 | 0.55 | 24.0% | 9 ($-119.30, 22.2%) | 16 ($-196.12, 25.0%) |
| `50-65 pts` | 49 | $401.25 | 1.39 | 42.9% | 19 ($-5.47, 36.8%) | 30 ($406.72, 46.7%) |
| `65-80 pts` | 60 | $41.10 | 1.03 | 35.0% | 31 ($18.26, 35.5%) | 29 ($22.84, 34.5%) |

## 7. Execution Friction Comparison (2024 vs 2025 vs 2026)
| Year | Trades | Avg Lots | Gross PnL | Total Friction | Spread | Slippage | Comm | Swap | Friction % Gross Profit |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `2024_FULL` | 156 | 0.0465 | $-598.26 | $414.30 | $303.42 | $62.10 | $36.30 | $-12.48 | 10.97% |
| `2025_OOS` | 158 | 0.0293 | $2258.20 | $355.10 | $280.56 | $36.50 | $23.15 | $-14.89 | 5.80% |
| `2026_OOS` | 134 | 0.0123 | $270.26 | $143.33 | $120.03 | $13.95 | $8.25 | $-1.10 | 4.31% |

## 8. MFE/MAE Excursions, Loss Streaks >= 3 & Drawdown Episodes (2026)
- **BUY SL Losers (39):** Mean MFE `0.486R`, Reached +1.0R before SL: `20.51%`
- **SELL SL Losers (47):** Mean MFE `0.642R`, Reached +1.0R before SL: `23.4%`
- **Max Consecutive Loss Streak:** `7` trades (`2026-07-22` to `2026-07-31`, `-$299.95`)
- **Worst Closed-Trade Drawdown:** `{'peak_equity': 10306.78, 'trough_equity': 9809.22, 'max_dd_usd': 497.56, 'max_dd_pct': 4.83, 'peak_time_utc': '2026-07-22 14:01:00+00:00', 'trough_time_utc': '2026-11-03 13:29:00+00:00', 'recovery_time_utc': None, 'recovered': False, 'trades_during_drawdown': 64, 'buy_net_pnl': -189.58, 'sell_net_pnl': 9.73}`

| Streak Len | Start Entry (UTC) | End Exit (UTC) | Loss (USD) | Direction Mix |
| :--- | :--- | :--- | :--- | :--- |
| 4 | `2026-01-27 10:00:00+00:00` | `2026-02-19 10:30:00+00:00` | $-175.82 | 3 BUY / 1 SELL |
| 6 | `2026-04-01 10:00:00+00:00` | `2026-04-20 13:29:00+00:00` | $-244.65 | 4 BUY / 2 SELL |
| 3 | `2026-04-29 15:00:00+00:00` | `2026-05-05 23:49:00+00:00` | $-94.15 | 1 BUY / 2 SELL |
| 3 | `2026-05-07 09:00:00+00:00` | `2026-05-12 03:56:00+00:00` | $-94.96 | 2 BUY / 1 SELL |
| 3 | `2026-05-19 16:00:00+00:00` | `2026-05-26 00:18:00+00:00` | $-112.11 | 2 BUY / 1 SELL |
| 3 | `2026-06-12 09:00:00+00:00` | `2026-06-22 00:52:00+00:00` | $-108.95 | 1 BUY / 2 SELL |
| 3 | `2026-07-07 12:00:00+00:00` | `2026-07-10 07:47:00+00:00` | $-123.91 | 2 BUY / 1 SELL |
| 3 | `2026-07-14 02:00:00+00:00` | `2026-07-17 03:20:00+00:00` | $-83.75 | 0 BUY / 3 SELL |
| 7 | `2026-07-22 17:00:00+00:00` | `2026-07-31 08:03:00+00:00` | $-299.95 | 4 BUY / 3 SELL |
| 5 | `2026-08-11 05:00:00+00:00` | `2026-08-20 12:01:00+00:00` | $-140.97 | 3 BUY / 2 SELL |
| 3 | `2026-08-26 17:00:00+00:00` | `2026-08-28 06:51:00+00:00` | $-85.11 | 0 BUY / 3 SELL |
| 3 | `2026-09-03 19:00:00+00:00` | `2026-09-09 05:37:00+00:00` | $-92.12 | 1 BUY / 2 SELL |
| 4 | `2026-09-14 11:00:00+00:00` | `2026-09-18 13:54:00+00:00` | $-146.42 | 2 BUY / 2 SELL |
| 5 | `2026-09-24 12:00:00+00:00` | `2026-10-13 15:28:00+00:00` | $-199.14 | 2 BUY / 3 SELL |
| 3 | `2026-10-14 19:00:00+00:00` | `2026-10-20 14:24:00+00:00` | $-132.00 | 1 BUY / 2 SELL |
| 5 | `2026-10-23 03:00:00+00:00` | `2026-11-03 13:29:00+00:00` | $-169.06 | 2 BUY / 3 SELL |

## 9. Verified Root Causes vs Hypotheses & Uncertainties
### Verified Quantitative Causes
1. **Selection-Year Bull Regime Bias (`2025` vs `2024/2026`):** Candidate C was negative in both 2024 IS (`NPF 0.6740`) and 2024 WF (`NPF 0.9904`), passing only in 2025 (`NPF 1.4668`) during an unreversed `+64.52%` gold bull trend with zero down months where BUY trades generated `101.3%` (`+$1,928.39 / $1,903.10`) of total net profit. In 2026 (`-16.94%`, `38.66%` spot drawdown), win rate reverted to `35.82%` (virtually matching 2024 WF `35.09%`), failing `NPF >= 1.25` even before friction (`GPF = 1.0885`).
2. **Counter-Trend BUY Whipsaws in Down Months (`-$443.42`):** In `2026 UP_MONTH`s, BUY achieved `50.0%` WR / `NPF 1.8939` (`+$323.48`). In `2026 DOWN_MONTH`s, SELL achieved `45.0%` WR / `NPF 1.5525` (`+$661.46`), **but counter-trend BUY bounces lost `-$443.42` (`21.43%` WR across 28 trades)** — completely erasing BUY's bull-month gains.
3. **Zero Selectivity from `M15 EMA200` Confirmation + Weak/Moderate ADX (`22–32`) Whipsaw:** Across all 3 years (`2,543` raw H1 setups), `M15 close vs EMA200` (`50h`) rejected `0` setups because `H1 EMA20 > EMA50` (`50h`) already implied M15 alignment. Meanwhile, `ADX 22–32` generated `83/134` trades (`61.9%`) and lost `-$424.72` (`NPF 0.77`), whereas `ADX 32–40` (`27` trades) delivered `NPF 2.2025` (`+$523.65`, `55.6%` WR) — a consistent pattern also observed in 2025 (`ADX 32–40`: `NPF 2.5533`).
4. **Asian Session & Early-Week Underperformance:** `ASIAN (00–07 UTC)` BUY trades went `5/23` (`21.7%` WR, `-$271.58`), and `Monday–Tuesday` combined lost `-$360.64` (`NPF 0.68`).
5. **Friction Was Secondary (`-0.048` PF Drag):** Friction consumed `4.31%` of gross profit (`$143.33`, lower than 2025's `5.80%`); zero-friction `GPF = 1.0885` confirms weak raw signal edge rather than excessive costs.

### Remaining Uncertainties (Require Separate Pre-Registered Validation if Future Research Is Authorized)
- Whether a higher-timeframe macro anchor (`H4`/`D1` EMA200) or raising ADX lower bound (`32`) generalizes prospectively or merely fits 2025–2026 cycles (cannot be tested on 2026 without contaminating OOS).
- Impact of fixed `3.0x ATR` take-profit leaving `~21–23%` of SL losers peaking above `+1.0R` unrealized profit prior to reversal.
- Impact of `0.01` min-lot risk cap rejecting `42` high-volatility signals (`ATR > ~$33`) under a `$10,000` equity / `0.5%` risk budget.
