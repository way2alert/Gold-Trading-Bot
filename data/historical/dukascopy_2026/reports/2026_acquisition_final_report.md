# XAUUSD AI TRADER v2.1 — Phase 2: 2026 YTD Historical Acquisition & Validation Report

- **Generated (UTC):** 2026-12-03 05:57:39 UTC
- **Symbol:** XAUUSD
- **Period:** 2026-01-01 00:00:00 UTC to 2026-12-01 23:59:59 UTC (335 days)
- **Status:** `READY_FOR_HISTORICAL_VALIDATION`
- **Execution Mode:** STRICT HISTORICAL SIMULATION ONLY (Zero Live Trading, Zero Fabrication)

## 1. Prior Canonical Integrity (2024 & 2025 Non-Overwrite Guard)
- **Preflight Verified:** `True`
- **2024 BID SHA-256:** `71db6fe7a3d8fb0a9934b584b715906b1d15e463d54df7d9d22fd93cf2eaa899`
- **2024 ASK SHA-256:** `3898650b5491f2741fd2c6a80eb961ffb98158abf2009caf00a3436cc0675734`
- **2025 BID SHA-256:** `42feab7b6a609c4e5d2896b0d781e6e07777efa1dee1f625ef508055680b667d`
- **2025 ASK SHA-256:** `026ea3ac21b13250cc586bb0ab1ef0f43c05ca02491acb245261b4f40ea4a6bc`

## 2. Request Accounting & Recovery
- **Planned Requests:** 670 (335 days x BID/ASK)
- **Completed Requests:** 670
- **SUCCESS_ACTIVE:** 670
- **EXPECTED_CLOSURE:** 0
- **ANOMALOUS_404:** 0
- **EMPTY_PAYLOAD:** 0
- **CORRUPTED_PAYLOAD:** 0
- **HTTP_OR_NETWORK_ERROR:** 0
- **Corrupt Cached Containers Re-Downloaded:** 0
- **Duplicates Removed (BID / ASK):** 0 / 0

## 3. Candle Counts, Alignment & Warmup
- **BID Clean M1 Bars:** 325,719
- **ASK Clean M1 Bars:** 325,719
- **Synchronized Pairs:** 325,719
- **Unmatched (BID / ASK):** 0 / 0
- **Out-of-Order (BID / ASK):** 0 / 0
- **Negative Spread Bars:** 0
- **First / Last Timestamp (BID):** `2026-01-01T23:00:00+00:00` -> `2026-12-01T23:59:00+00:00`
- **Total H1 Bars:** 5,281
- **H1 EMA200 Warmup Completion (UTC):** `2026-01-14T15:00:00+00:00`

## 4. Spread Statistics (pts, $0.001)
- **Min / Mean / Median:** 0.1 / 69.59 / 65.70 pts
- **P90 / P95 / P99 / Max:** 87.00 / 100.00 / 186.70 / 12607.0 pts (`2026-02-15T23:05:00+00:00`)

## 5. Gap Classification
| Gap Category | Count |
| :--- | :--- |
| `WEEKEND_CLOSURE` | 45 |
| `MARKET_HOLIDAY` | 8 |
| `DAILY_ROLLOVER` | 196 |
| `MINOR_LIQUIDITY_GAP` | 1 |
| `UNEXPECTED_WEEKDAY_GAP` | 0 |

## 6. Canonical SHA-256 Manifests
- **Canonical BID 3-dec SHA-256:** `0a538a619c872b72fc35e5275a787c689d12e4e607341d50d40a22f4dd3d9ff7`
- **Canonical ASK 3-dec SHA-256:** `c497b5309926ee0a7c8caa2325e7e46edb927862c3389459f193933a1617ba42`
- **Display BID 2-dec SHA-256:** `5d1e16dd15c5f5b5445d75f964df2fd4d1bbfe375b12b1acb2f9295499184e75`
- **Display ASK 2-dec SHA-256:** `16958cb902fbac28158de54cee3faaa2cbbd7ae4c7956c4d71d8ba79959999a2`
