# Candidate C — 2026 Untouched Out-of-Sample Quantitative Validation Report

- **Generated (UTC):** 2026-12-03T06:06:11.453050+00:00
- **Strategy:** Frozen Candidate C (`H1 Signal / M15 Confirm / H1 ATR 1.5x SL, 3.0x TP / ADX>=22 / Spread<=80pts / ALL_SESSIONS`)
- **Dataset Period:** 2026-01-01 00:00:00 UTC to 2026-12-01 23:59:59 UTC
- **Canonical BID SHA-256:** `0a538a619c872b72fc35e5275a787c689d12e4e607341d50d40a22f4dd3d9ff7`
- **Canonical ASK SHA-256:** `c497b5309926ee0a7c8caa2325e7e46edb927862c3389459f193933a1617ba42`
- **H1 Warmup Completion (UTC):** `2026-01-14T15:00:00+00:00`
- **Overall Classification:** `FAILED_OUT_OF_SAMPLE_ACCEPTANCE`

## 1. Base Modeled Friction Performance (1.0x Friction)
| Metric | Value |
| :--- | :--- |
| Trade Count | 134 |
| Net Profit / Loss | $126.93 (1.27%) |
| Final Equity | $10126.93 |
| Net Profit Factor (NPF) | 1.0403 |
| Gross Profit Factor (GPF) | 1.0885 |
| Expectancy ($ / trade) | $0.95 |
| Win Rate | 35.82% |
| Avg Win / Avg Loss / R:R | $68.32 / $36.66 / 1.86 |
| Max Drawdown | 5.29% ($546.50) |
| Max Consecutive Wins / Losses | 3 / 7 |
| Gross PnL / Total Friction | $270.26 / $143.33 |
| Avg Holding Duration | 974.2 min |
| BUY Trades / PnL / Win Rate | 59 (44.0%) / $-106.51 / 33.90% |
| SELL Trades / PnL / Win Rate | 75 (56.0%) / $233.44 / 37.33% |
| Accounting Reconciled (Error) | `True` (`$0.0000`) |

## 2. Acceptance Criteria Evaluation
| Criterion | Result | Passed |
| :--- | :--- | :--- |
| Complete Verified 2026 Dataset | `325,719` pairs | `True` |
| Sample Size >= 30 Trades | `134` | `True` |
| NPF >= 1.25 | `1.0403` | `False` |
| Positive Expectancy (> $0) | `$0.95` | `True` |
| Max Drawdown <= 15.0% | `5.29%` | `True` |

## 3. Cost Sensitivity Stress Scenarios
| Scenario | Multiplier | Trades | Net PnL | NPF | Expectancy | Max DD |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `STRESS_PLUS_50_PCT` | 1.5x | 134 | $85.45 | 1.0270 | $0.64 | 5.67% |
| `STRESS_PLUS_100_PCT` | 2.0x | 134 | $73.37 | 1.0232 | $0.55 | 5.76% |

## 4. Statistical Audit Summary
- **Per-Trade Sharpe / PSR / DSR (k=1):** `0.0184` / PSR `0.5844` / DSR `0.5844` (Significant @ 5%: `False`)
- **Block Bootstrap Net PnL Mean / 95% CI:** `$127.04` (`[$-792.82, $1073.66]`)
- **Block Bootstrap Max DD Mean / 95% CI:** `5.27%` (`[2.46%, 10.53%]`)
- **Block Bootstrap Per-Trade Sharpe CI:** `0.0171` (`[-0.1203, 0.1518]`)
