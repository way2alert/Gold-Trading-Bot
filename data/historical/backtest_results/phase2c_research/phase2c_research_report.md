# Phase 2C: Candidate C Strategy Research Report (Zero Modifications to Frozen Candidate C)

- **Generated (UTC):** 2026-12-03T07:18:58.282851+00:00
- **Scope & Leakage Guard:** `Phase 2C Isolated Strategy Research (2024 Exploratory/WF + 2025 Prior Selection Data; ZERO 2026 Usage)`
- **GO/NO-GO Decision:** `NO_GO_PROMOTION_STAY_IN_OFFLINE_RESEARCH`

> [!IMPORTANT]
> **Anti-Leakage & Dataset Role Disclosures:**
> - **Frozen Candidate C Preservation:** `CANDIDATE_C_FROZEN_CONFIG` (`H1` signal, `M15 EMA200`, `ADX >= 22`, `1.5x ATR SL / 3.0x ATR TP`, `All Sessions`), `htf_candidate.py`, and `htf_engine.py` remain completely unmodified.
> - **`2024` Exploratory Dataset Limitations:** Lower spot price regime (`$2,064-$2,624/oz`), tighter hourly volatility (`ATR14` mean ~`$6.21`), lower average spreads (~`40.1 pts`), and extended choppy range-bound regimes during `2024_IS`. Additionally, at `$10,000` initial equity with `0.5%` risk (`$50`), `0.01`-lot minimum quantization (`$1.00/pt`) binds on wide ATR stops (`V6B_EQUITY_50K_CONTROL` isolates this effect cleanly).
> - **`2025` Prior Selection Data Caveat:** `2025` (`+64.52%` historic gold bull trend, zero months `< -1%`) was previously used during Phase 7.5 strategy selection and CANNOT be treated as untouched validation.
> - **`2026` Untouched OOS Exclusion:** `2026` data was strictly excluded from all sweeps, walk-forward folds, sensitivity grids, and variant rankings.

## 1. Research Hypothesis Register
| Hyp ID | Variant ID | Direction | Research Question & Rationale |
| :--- | :--- | :--- | :--- |
| `H0` | `V0_FROZEN_CANDIDATE_C` | 0. Benchmark | Exact unmodified Candidate C (H1 trigger, M15 EMA200, ADX>=22, 1.5x/3.0x ATR, All Sessions). |
| `H1A` | `V1A_H4_EMA50_MACRO` | 1. HTF Regime (H4) | Requires completed H4 Close > H4 EMA50 for BUY and < H4 EMA50 for SELL (200h anchor). |
| `H1B` | `V1B_D1_EMA20_MACRO` | 1. HTF Regime (D1) | Requires completed D1 Close > D1 EMA20 for BUY and < D1 EMA20 for SELL (~20-day anchor). |
| `H2A` | `V2A_ADX_GE_28` | 2. ADX Strength | Filters weak H1 trends by raising ADX minimum from 22.0 to 28.0. |
| `H2B` | `V2B_ADX_BAND_30_42` | 2. ADX Quality Band | Rejects low-conviction chop (<30) and late exhaustion spikes (>42). |
| `H3A` | `V3A_H1_EXT_MIN_2ATR` | 3. EMA Extension | Requires abs(H1 Close - H1 EMA200) >= 2.0 * H1_ATR14 (blocks shallow chop near long EMA). |
| `H3B` | `V3B_M15_EXT_BAND_1_5_4ATR` | 3. EMA Extension | Avoids both early pullback noise (<1.5 ATR) and extreme chase (>4.0 ATR). |
| `H4` | `V4_H1_EMA200_ALIGN` | 4. Counter-Trend Reject | Blocks counter-trend entries against completed H1 EMA200 (~8.3 trading days). |
| `H5A` | `V5A_LONDON_NY_ONLY` | 5. Session Effects | Excludes low-liquidity Asian and rollover hours from new entries. |
| `H5B` | `V5B_NO_ASIAN_BUY` | 5. Session Effects | Blocks BUY entries during 21:00-07:00 UTC while leaving SELL unfiltered by session. |
| `H5C` | `V5C_WED_TO_FRI_ONLY` | 5. Weekday Effects | Tests sensitivity to skipping Monday-Tuesday early-week positioning. |
| `H6A` | `V6A_ATR_PCT_BAND` | 6. Volatility Scaling | Scale-invariant normalized H1 ATR14/Close filter avoiding dead chop and panic spikes. |
| `H6B` | `V6B_EQUITY_50K_CONTROL` | 6. Sizing Scale Control | Isolates $10k 0.01-lot quantization from underlying V0 strategy edge. |
| `H7A` | `V7A_BREAKEVEN_AT_1R` | 7. Exit Management | Keeps 3.0x ATR TP; moves SL to entry price after M1 close reaches +1.0R. |
| `H7B` | `V7B_ATR_TRAILING_STOP` | 7. Exit Management | Activates 1.5x entry ATR trailing stop once trade reaches +1.0R; removes fixed 3.0x cap. |
| `H7C` | `V7C_PARTIAL_50_AT_1R_BE` | 7. Exit Management | When lots >= 0.02, books 50% at +1.0R and moves remaining 50% SL to breakeven toward +2.0R. |
| `H8A` | `V8A_LONG_ONLY` | 8. BUY/SELL Asymmetry | Permits BUY entries only; tests whether 2024-2025 edge relies strictly on gold upward drift. |
| `H8B` | `V8B_ASYM_MACRO_GATE` | 8. BUY/SELL Asymmetry | BUY requires H4>EMA50 & ADX>=26; SELL requires H1<EMA200 & H4<EMA50 & ADX>=28. |
| `H8C` | `V8C_SYNTHESIS_H4_ADX28_BE` | 8. Parsimonious Synthesis | Pre-specified parsimonious combination without threshold optimization. |

## 2. Candidate Strategy Variants (Exact Parametric Rule Definitions)
All variants inherit base frozen Candidate C (`H1 EMA20>EMA50`, `H1 RSI14 in [45,70]` BUY / `[30,55]` SELL, `H1 MACD aligned`, `M15 Close vs M15 EMA200`, `max spread <= 80 pts`, `0.5%` equity risk, `1.5%` daily loss, `3` trades/day, `2` consec-loss pause) plus the exact additive rule gate below:

| Variant ID | Macro Gate | H1 ADX | EMA Ext Filter | H1 EMA200 Align | Session / Weekday | ATR% Band | Direction Policy | Exit Mode | Capital |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `V0_FROZEN_CANDIDATE_C` | `NONE` | `>=22` | `NONE` | `False` | `ALL/ALL` | `NONE` | `BOTH` | `FIXED` | `$10,000` |
| `V1A_H4_EMA50_MACRO` | `H4_EMA50` | `>=22` | `NONE` | `False` | `ALL/ALL` | `NONE` | `BOTH` | `FIXED` | `$10,000` |
| `V1B_D1_EMA20_MACRO` | `D1_EMA20` | `>=22` | `NONE` | `False` | `ALL/ALL` | `NONE` | `BOTH` | `FIXED` | `$10,000` |
| `V2A_ADX_GE_28` | `NONE` | `>=28` | `NONE` | `False` | `ALL/ALL` | `NONE` | `BOTH` | `FIXED` | `$10,000` |
| `V2B_ADX_BAND_30_42` | `NONE` | `30-42` | `NONE` | `False` | `ALL/ALL` | `NONE` | `BOTH` | `FIXED` | `$10,000` |
| `V3A_H1_EXT_MIN_2ATR` | `NONE` | `>=22` | `H1>=2.0ATR` | `False` | `ALL/ALL` | `NONE` | `BOTH` | `FIXED` | `$10,000` |
| `V3B_M15_EXT_BAND_1_5_4ATR` | `NONE` | `>=22` | `M15:[1.5,4.0]` | `False` | `ALL/ALL` | `NONE` | `BOTH` | `FIXED` | `$10,000` |
| `V4_H1_EMA200_ALIGN` | `NONE` | `>=22` | `NONE` | `True` | `ALL/ALL` | `NONE` | `BOTH` | `FIXED` | `$10,000` |
| `V5A_LONDON_NY_ONLY` | `NONE` | `>=22` | `NONE` | `False` | `LONDON_NY_07_21/ALL` | `NONE` | `BOTH` | `FIXED` | `$10,000` |
| `V5B_NO_ASIAN_BUY` | `NONE` | `>=22` | `NONE` | `False` | `NO_ASIAN_BUY/ALL` | `NONE` | `BOTH` | `FIXED` | `$10,000` |
| `V5C_WED_TO_FRI_ONLY` | `NONE` | `>=22` | `NONE` | `False` | `ALL/WED_TO_FRI` | `NONE` | `BOTH` | `FIXED` | `$10,000` |
| `V6A_ATR_PCT_BAND` | `NONE` | `>=22` | `NONE` | `False` | `ALL/ALL` | `[0.25%,0.65%]` | `BOTH` | `FIXED` | `$10,000` |
| `V6B_EQUITY_50K_CONTROL` | `NONE` | `>=22` | `NONE` | `False` | `ALL/ALL` | `NONE` | `BOTH` | `FIXED` | `$50,000` |
| `V7A_BREAKEVEN_AT_1R` | `NONE` | `>=22` | `NONE` | `False` | `ALL/ALL` | `NONE` | `BOTH` | `BREAKEVEN_1R` | `$10,000` |
| `V7B_ATR_TRAILING_STOP` | `NONE` | `>=22` | `NONE` | `False` | `ALL/ALL` | `NONE` | `BOTH` | `ATR_TRAIL_1R` | `$10,000` |
| `V7C_PARTIAL_50_AT_1R_BE` | `NONE` | `>=22` | `NONE` | `False` | `ALL/ALL` | `NONE` | `BOTH` | `PARTIAL_50_1R_BE` | `$10,000` |
| `V8A_LONG_ONLY` | `NONE` | `>=22` | `NONE` | `False` | `ALL/ALL` | `NONE` | `BUY_ONLY` | `FIXED` | `$10,000` |
| `V8B_ASYM_MACRO_GATE` | `NONE` | `>=22` | `NONE` | `False` | `ALL/ALL` | `NONE` | `ASYM_REGIME` | `FIXED` | `$10,000` |
| `V8C_SYNTHESIS_H4_ADX28_BE` | `H4_EMA50` | `>=28` | `NONE` | `False` | `ALL/ALL` | `NONE` | `BOTH` | `BREAKEVEN_1R` | `$10,000` |

## 3. Walk-Forward Research Results (Convention B BID/ASK Execution)
| Variant | 2024 IS | 2024 WF | 2024 FULL | 2025 H1 (Prior Sel.) | 2025 H2 (Prior Sel.) | 2025 FULL (Prior Sel.) | Combined 2024-2025 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `V0_FROZEN_CANDIDATE_C` | 99 ($-997, 0.67) | 57 ($-16, 0.99) | 156 ($-952, 0.79) | 76 ($1153, 1.63) | 82 ($631, 1.31) | 158 ($1903, 1.47) | 314 ($951, 1.11) |
| `V1A_H4_EMA50_MACRO` | 83 ($-188, 0.92) | 50 ($-59, 0.96) | 133 ($-266, 0.93) | 67 ($744, 1.43) | 69 ($679, 1.41) | 136 ($1401, 1.40) | 269 ($1134, 1.15) |
| `V1B_D1_EMA20_MACRO` | 51 ($-456, 0.72) | 32 ($382, 1.47) | 82 ($-231, 0.90) | 30 ($476, 1.72) | 51 ($636, 1.52) | 81 ($1134, 1.59) | 163 ($903, 1.21) |
| `V2A_ADX_GE_28` | 68 ($-1004, 0.55) | 35 ($-158, 0.85) | 103 ($-1138, 0.64) | 50 ($567, 1.46) | 52 ($357, 1.28) | 102 ($899, 1.35) | 205 ($-239, 0.96) |
| `V2B_ADX_BAND_30_42` | 44 ($-575, 0.60) | 23 ($102, 1.16) | 67 ($-477, 0.76) | 32 ($351, 1.46) | 35 ($210, 1.25) | 67 ($481, 1.28) | 134 ($4, 1.00) |
| `V3A_H1_EXT_MIN_2ATR` | 77 ($-570, 0.76) | 49 ($91, 1.07) | 126 ($-479, 0.87) | 61 ($914, 1.62) | 68 ($498, 1.30) | 129 ($1393, 1.42) | 255 ($914, 1.13) |
| `V3B_M15_EXT_BAND_1_5_4ATR` | 84 ($-746, 0.71) | 49 ($75, 1.05) | 133 ($-648, 0.83) | 63 ($585, 1.37) | 66 ($730, 1.48) | 129 ($1296, 1.40) | 262 ($648, 1.09) |
| `V4_H1_EMA200_ALIGN` | 82 ($-139, 0.94) | 51 ($-118, 0.92) | 133 ($-238, 0.94) | 67 ($634, 1.37) | 70 ($645, 1.39) | 137 ($1281, 1.36) | 270 ($1043, 1.14) |
| `V5A_LONDON_NY_ONLY` | 79 ($-763, 0.69) | 47 ($286, 1.23) | 126 ($-493, 0.86) | 56 ($714, 1.51) | 54 ($46, 1.03) | 110 ($705, 1.24) | 236 ($212, 1.03) |
| `V5B_NO_ASIAN_BUY` | 87 ($-973, 0.64) | 54 ($247, 1.17) | 141 ($-724, 0.82) | 64 ($850, 1.56) | 59 ($198, 1.14) | 123 ($948, 1.30) | 264 ($224, 1.03) |
| `V5C_WED_TO_FRI_ONLY` | 67 ($-715, 0.66) | 36 ($-210, 0.81) | 103 ($-907, 0.71) | 50 ($722, 1.62) | 55 ($72, 1.05) | 105 ($666, 1.24) | 208 ($-241, 0.96) |
| `V6A_ATR_PCT_BAND` | 60 ($-424, 0.77) | 33 ($-336, 0.67) | 93 ($-749, 0.74) | 52 ($396, 1.30) | 66 ($582, 1.37) | 118 ($1042, 1.36) | 211 ($293, 1.05) |
| `V6B_EQUITY_50K_CONTROL` | 99 ($-5305, 0.68) | 57 ($4, 1.00) | 156 ($-5357, 0.78) | 76 ($6638, 1.62) | 83 ($3847, 1.32) | 159 ($11021, 1.45) | 315 ($5664, 1.11) |
| `V7A_BREAKEVEN_AT_1R` | 99 ($-992, 0.61) | 56 ($215, 1.20) | 155 ($-764, 0.78) | 76 ($133, 1.09) | 86 ($549, 1.33) | 162 ($717, 1.23) | 317 ($-47, 0.99) |
| `V7B_ATR_TRAILING_STOP` | 112 ($-813, 0.70) | 67 ($8, 1.01) | 179 ($-833, 0.79) | 84 ($414, 1.26) | 92 ($441, 1.25) | 176 ($840, 1.24) | 355 ($8, 1.00) |
| `V7C_PARTIAL_50_AT_1R_BE` | 159 ($-811, 0.67) | 84 ($124, 1.11) | 243 ($-672, 0.81) | 108 ($601, 1.41) | 118 ($463, 1.28) | 227 ($1037, 1.32) | 470 ($364, 1.05) |
| `V8A_LONG_ONLY` | 66 ($-588, 0.71) | 32 ($382, 1.47) | 97 ($-351, 0.88) | 45 ($1025, 2.08) | 51 ($636, 1.52) | 96 ($1716, 1.75) | 193 ($1365, 1.27) |
| `V8B_ASYM_MACRO_GATE` | 65 ($-351, 0.82) | 32 ($-283, 0.72) | 97 ($-682, 0.77) | 51 ($909, 1.76) | 48 ($453, 1.40) | 99 ($1401, 1.57) | 196 ($718, 1.13) |
| `V8C_SYNTHESIS_H4_ADX28_BE` | 57 ($-468, 0.65) | 29 ($44, 1.08) | 86 ($-442, 0.76) | 46 ($419, 1.50) | 48 ($494, 1.64) | 94 ($948, 1.58) | 180 ($506, 1.15) |

## 4. Comparison Against Frozen Candidate C (`V0`) & BUY/SELL Breakdown
| Variant | Δ2024 PnL | Δ2024 NPF | 2024 BUY / SELL | Δ2025 PnL | Δ2025 NPF | 2025 BUY / SELL | ΔComb NPF |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `V0_FROZEN_CANDIDATE_C` | +0.00 | +0.0000 | 95 ($-352) / 61 ($-601) | +0.00 | +0.0000 | 93 ($1928) / 65 ($-25) | +0.0000 |
| `V1A_H4_EMA50_MACRO` | +686.19 | +0.1439 | 88 ($-52) / 45 ($-215) | -502.55 | -0.0651 | 89 ($1595) / 47 ($-195) | +0.0425 |
| `V1B_D1_EMA20_MACRO` | +721.45 | +0.1153 | 81 ($-183) / 1 ($-48) | -769.17 | +0.1215 | 81 ($1134) / 0 ($0) | +0.0983 |
| `V2A_ADX_GE_28` | -185.93 | -0.1496 | 63 ($-475) / 40 ($-664) | -1003.99 | -0.1195 | 56 ($1247) / 46 ($-348) | -0.1527 |
| `V2B_ADX_BAND_30_42` | +475.49 | -0.0254 | 41 ($-125) / 26 ($-352) | -1422.29 | -0.1820 | 35 ($884) / 32 ($-403) | -0.1100 |
| `V3A_H1_EXT_MIN_2ATR` | +473.61 | +0.0819 | 77 ($27) / 49 ($-506) | -510.56 | -0.0456 | 82 ($1562) / 47 ($-169) | +0.0198 |
| `V3B_M15_EXT_BAND_1_5_4ATR` | +304.94 | +0.0433 | 84 ($-153) / 49 ($-494) | -607.08 | -0.0655 | 76 ($1425) / 53 ($-129) | -0.0192 |
| `V4_H1_EMA200_ALIGN` | +714.18 | +0.1511 | 85 ($-22) / 48 ($-216) | -622.09 | -0.1024 | 90 ($1520) / 47 ($-239) | +0.0295 |
| `V5A_LONDON_NY_ONLY` | +459.09 | +0.0752 | 78 ($-189) / 48 ($-305) | -1198.03 | -0.2237 | 60 ($953) / 50 ($-248) | -0.0785 |
| `V5B_NO_ASIAN_BUY` | +228.77 | +0.0336 | 75 ($-157) / 66 ($-567) | -954.90 | -0.1691 | 59 ($918) / 64 ($30) | -0.0800 |
| `V5C_WED_TO_FRI_ONLY` | +45.40 | -0.0776 | 68 ($-532) / 35 ($-375) | -1237.08 | -0.2243 | 59 ($508) / 46 ($158) | -0.1520 |
| `V6A_ATR_PCT_BAND` | +203.67 | -0.0513 | 47 ($-255) / 46 ($-493) | -861.04 | -0.1072 | 62 ($1254) / 56 ($-212) | -0.0599 |
| `V6B_EQUITY_50K_CONTROL` | -4404.82 | -0.0047 | 95 ($-2126) / 61 ($-3231) | +9117.98 | -0.0189 | 93 ($11592) / 66 ($-571) | +0.0039 |
| `V7A_BREAKEVEN_AT_1R` | +188.68 | -0.0042 | 94 ($-367) / 61 ($-397) | -1186.02 | -0.2407 | 93 ($1340) / 69 ($-623) | -0.1180 |
| `V7B_ATR_TRAILING_STOP` | +119.69 | +0.0066 | 104 ($-199) / 75 ($-634) | -1062.78 | -0.2222 | 98 ($1444) / 78 ($-604) | -0.1100 |
| `V7C_PARTIAL_50_AT_1R_BE` | +280.16 | +0.0211 | 142 ($-209) / 101 ($-464) | -866.34 | -0.1420 | 130 ($1281) / 97 ($-244) | -0.0567 |
| `V8A_LONG_ONLY` | +601.35 | +0.0877 | 97 ($-351) / 0 ($0) | -187.29 | +0.2880 | 96 ($1716) / 0 ($0) | +0.1568 |
| `V8B_ASYM_MACRO_GATE` | +269.98 | -0.0189 | 68 ($-248) / 29 ($-434) | -502.38 | +0.1009 | 65 ($1672) / 34 ($-271) | +0.0215 |
| `V8C_SYNTHESIS_H4_ADX28_BE` | +510.70 | -0.0275 | 56 ($-260) / 30 ($-182) | -954.97 | +0.1153 | 58 ($1193) / 36 ($-245) | +0.0348 |

### Key Findings vs Frozen Candidate C (`V0`)
1. **Higher-Timeframe Trend Regime Filtering (`V1A_H4_EMA50_MACRO`, `V1B_D1_EMA20_MACRO`, `V4_H1_EMA200_ALIGN`):** Alignment with H4/D1/H1 macro EMAs cut `2024_FULL` drawdowns/losses substantially (from `-$952.48` down to `-$231.03` to `-$266.29`), lifting `2024_FULL` NPF from `0.79` to `0.90–0.94`, **but failed to achieve positive 2024 expectancy**, while trimming `2025` total PnL from `+$1,903.10` to `+$1,133.93–+$1,400.55`.
2. **ADX & Extension Filters (`V2A`, `V2B`, `V3A`, `V3B`):** Raising ADX threshold from `22` to `28` *worsened* `2024_FULL` (`-$1,138.41`, `NPF 0.64`) and halved `2025_FULL` PnL (`+$899.11`). Minimum H1 EMA200 separation (`V3A`, `>= 2.0 ATR`) turned `2024` BUY trades marginally positive (`+$27.10`) but still lost overall in `2024` (`-$478.87`).
3. **Session & Weekday Effects (`V5A`, `V5B`, `V5C`):** Removing Asian hours or Mon-Tue cut `2025` profits sharply without fixing `2024` (`NPF 0.71–0.86`).
4. **Scale Control (`V6B_EQUITY_50K_CONTROL`):** Removing `0.01`-lot quantization constraints at `$50k` yielded virtually identical scale-free ratios (`2024 NPF 0.7832` vs `0.7879`; `2025 NPF 1.4479` vs `1.4668`), ruling out lot quantization as the root cause of 2024 underperformance.
5. **Alternative Exits (`V7A`, `V7B`, `V7C`):** Moving stops to breakeven at `+1R`, trailing via `1.5x ATR`, or taking `50%` partial profits at `+1R` consistently reduced `2025` profitability (`NPF 1.23–1.32` vs `1.47`) without turning `2024` profitable (`-$672` to `-$833`).
6. **BUY/SELL Asymmetry (`V8A`, `V8B`, `V8C`):** `V8A_LONG_ONLY` achieved the highest combined `NPF` (`1.27`, `+$1,365`) solely by avoiding losing SELL trades (`-$600.82` in `2024`, `-$25.29` in `2025`), yet still lost `-$351.13` (`NPF 0.88`) across `2024_FULL`, confirming Candidate C's `2025` edge was heavily dependent on a directional gold bull market.

## 5. Multiple-Testing Correction (k=19 Variants)
- **Passed Deflated Sharpe Ratio (`DSR >= 0.95` at 5%):** `False` (`0 / 19` variants; highest was `V8A_LONG_ONLY` at `DSR=0.7350`).
- **Passed Benjamini-Hochberg FDR (`q <= 0.05` at 5%):** `False` (`0 / 19` variants; lowest `q=0.4750`).

| Variant | Trades | Sharpe | Raw p-value | BH-FDR q-value (5%) | Deflated Sharpe DSR (5%) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `V0_FROZEN_CANDIDATE_C` | 314 | 0.0496 | 0.1899 | 0.4750 (`False`) | 0.3660 (`False`) |
| `V1A_H4_EMA50_MACRO` | 269 | 0.0680 | 0.1325 | 0.4750 (`False`) | 0.4953 (`False`) |
| `V1B_D1_EMA20_MACRO` | 163 | 0.0908 | 0.1231 | 0.4750 (`False`) | 0.6130 (`False`) |
| `V2A_ADX_GE_28` | 205 | -0.0201 | 0.6131 | 0.6131 (`False`) | 0.1041 (`False`) |
| `V2B_ADX_BAND_30_42` | 134 | 0.0005 | 0.4977 | 0.5819 (`False`) | 0.2158 (`False`) |
| `V3A_H1_EXT_MIN_2ATR` | 255 | 0.0584 | 0.1755 | 0.4750 (`False`) | 0.4341 (`False`) |
| `V3B_M15_EXT_BAND_1_5_4ATR` | 262 | 0.0417 | 0.2500 | 0.4750 (`False`) | 0.3296 (`False`) |
| `V4_H1_EMA200_ALIGN` | 270 | 0.0625 | 0.1524 | 0.4750 (`False`) | 0.4589 (`False`) |
| `V5A_LONDON_NY_ONLY` | 236 | 0.0151 | 0.4080 | 0.5537 (`False`) | 0.2050 (`False`) |
| `V5B_NO_ASIAN_BUY` | 264 | 0.0144 | 0.4072 | 0.5537 (`False`) | 0.1886 (`False`) |
| `V5C_WED_TO_FRI_ONLY` | 208 | -0.0199 | 0.6127 | 0.6131 (`False`) | 0.1028 (`False`) |
| `V6A_ATR_PCT_BAND` | 211 | 0.0236 | 0.3661 | 0.5537 (`False`) | 0.2553 (`False`) |
| `V6B_EQUITY_50K_CONTROL` | 315 | 0.0513 | 0.1813 | 0.4750 (`False`) | 0.3775 (`False`) |
| `V7A_BREAKEVEN_AT_1R` | 317 | -0.0029 | 0.5206 | 0.5819 (`False`) | 0.1019 (`False`) |
| `V7B_ATR_TRAILING_STOP` | 355 | 0.0004 | 0.4969 | 0.5819 (`False`) | 0.0995 (`False`) |
| `V7C_PARTIAL_50_AT_1R_BE` | 470 | 0.0227 | 0.3111 | 0.5374 (`False`) | 0.1571 (`False`) |
| `V8A_LONG_ONLY` | 193 | 0.1131 | 0.0581 | 0.4750 (`False`) | 0.7350 (`False`) |
| `V8B_ASYM_MACRO_GATE` | 196 | 0.0590 | 0.2044 | 0.4750 (`False`) | 0.4455 (`False`) |
| `V8C_SYNTHESIS_H4_ADX28_BE` | 180 | 0.0550 | 0.2304 | 0.4750 (`False`) | 0.4260 (`False`) |

## 6. Sensitivity & Cost Friction Stress Analysis
### 6a. ADX Threshold Plateau Check (2024 vs 2025)
| Threshold | 2024 FULL | 2025 FULL |
| :--- | :--- | :--- |
| ADX >= 22 | 156 ($-952.48, NPF 0.79) | 158 ($1903.10, NPF 1.47) |
| ADX >= 24 | 137 ($-1091.23, NPF 0.73) | 140 ($1188.12, NPF 1.32) |
| ADX >= 26 | 123 ($-1136.25, NPF 0.69) | 125 ($1019.93, NPF 1.31) |
| ADX >= 28 | 103 ($-1138.41, NPF 0.64) | 102 ($899.11, NPF 1.35) |
| ADX >= 30 | 87 ($-636.52, NPF 0.75) | 91 ($456.80, NPF 1.19) |
| ADX >= 32 | 69 ($-313.51, NPF 0.85) | 74 ($449.01, NPF 1.24) |

*Observation:* No ADX plateau achieves cross-regime profitability. `2024_FULL` remains negative (`NPF 0.64–0.85`) across all thresholds `22..32`, while `2025_FULL` net profit degrades monotonically above `ADX >= 22`.

### 6b. Cost Friction Stress (1.0x / 1.5x / 2.0x Convention B)
| Variant | Cost Mult | 2024 FULL | 2025 FULL |
| :--- | :--- | :--- | :--- |
| `V0_FROZEN_CANDIDATE_C` | 1.0x | $-952.48 (NPF 0.79) | $1903.10 (NPF 1.47) |
| `V0_FROZEN_CANDIDATE_C` | 1.5x | $-1027.09 (NPF 0.77) | $1873.63 (NPF 1.46) |
| `V0_FROZEN_CANDIDATE_C` | 2.0x | $-1088.04 (NPF 0.76) | $1708.41 (NPF 1.42) |
| `V1A_H4_EMA50_MACRO` | 1.0x | $-266.29 (NPF 0.93) | $1400.55 (NPF 1.40) |
| `V1A_H4_EMA50_MACRO` | 1.5x | $-366.04 (NPF 0.91) | $1398.06 (NPF 1.40) |
| `V1A_H4_EMA50_MACRO` | 2.0x | $-414.75 (NPF 0.89) | $1403.64 (NPF 1.40) |
| `V2A_ADX_GE_28` | 1.0x | $-1138.41 (NPF 0.64) | $899.11 (NPF 1.35) |
| `V2A_ADX_GE_28` | 1.5x | $-1158.15 (NPF 0.63) | $844.95 (NPF 1.33) |
| `V2A_ADX_GE_28` | 2.0x | $-1174.04 (NPF 0.63) | $839.13 (NPF 1.33) |
| `V7A_BREAKEVEN_AT_1R` | 1.0x | $-763.80 (NPF 0.78) | $717.08 (NPF 1.23) |
| `V7A_BREAKEVEN_AT_1R` | 1.5x | $-794.05 (NPF 0.77) | $624.39 (NPF 1.20) |
| `V7A_BREAKEVEN_AT_1R` | 2.0x | $-824.66 (NPF 0.77) | $614.10 (NPF 1.19) |
| `V8C_SYNTHESIS_H4_ADX28_BE` | 1.0x | $-441.78 (NPF 0.76) | $948.13 (NPF 1.58) |
| `V8C_SYNTHESIS_H4_ADX28_BE` | 1.5x | $-480.36 (NPF 0.74) | $930.89 (NPF 1.57) |
| `V8C_SYNTHESIS_H4_ADX28_BE` | 2.0x | $-480.86 (NPF 0.74) | $914.95 (NPF 1.56) |

*Observation:* Execution friction (`1.0x` -> `2.0x`) slightly amplifies 2024 losses (`V0`: `-$952` -> `-$1,088`; `V1A`: `-$266` -> `-$415`) while leaving `2025` returns (`+$1,708` / `NPF 1.42` for `V0`) intact — confirming structural signal regime dependence rather than transaction friction is the primary driver of cross-year instability.

## 7. Proposed Genuinely Unseen Future Validation Protocol
1. **Immutable Specification Pre-Registration:** Any successor architecture must have its exact rules, sizing, and friction model committed with a git tag hash *before* inspecting unseen holdout periods.
2. **Multi-Regime Historical Out-of-Sample Expansion:** Evaluate unseen pre-2024 Dukascopy M1 BID/ASK history (e.g., `2019–2023` covering sideways, bear/rate-hike shock, and bull macro regimes) strictly once per pre-registered hypothesis.
3. **Prospective Unseen Window:** Maintain a clean post-`2026-12-02` untouched prospective market window with zero parameter tuning feedback.
4. **Statistical & Stressed Viability Gates:** Require `>= 150` trades across `>= 2` opposing macro regimes (at least 1 non-bull regime), `NPF >= 1.25` under `1.5x` stressed Convention B costs, `Max DD <= 10%`, `DSR(k) >= 0.95`, and BH-FDR `q <= 0.05`.
5. **Live Paper Shadow Requirement:** Require `>= 60` valid observation days (`ONLINE` feeds, verified broker/calendar integrity) in live paper parity prior to any capital decision.

## 8. Clear GO/NO-GO Recommendation
- **Decision:** **`NO_GO_PROMOTION_STAY_IN_OFFLINE_RESEARCH`**
- **Cross-Year Acceptance Check (`2024 NPF >= 1.15` AND `2025 NPF >= 1.25`):** `False` (`0 / 18` active strategy variants).
- **Multiple-Testing Survival (`DSR >= 0.95` AND `BH-FDR q <= 0.05`):** `False` (`0 / 19` variants).
- **Rationale:**
  1. Frozen Candidate C (`V0`) failed 2026 OOS (`NPF 1.0403`), failed `2024` (`NPF 0.79`), and derived its `2025` profitability (`NPF 1.47`) predominantly from BUY trades during a `+64.52%` directional bull market.
  2. Across 18 disciplined research variations spanning HTF macro filters (`H4`/`D1`), ADX bands, EMA extension, counter-trend rejection, session/weekday filtering, volatility/equity controls, exit management (`BE`, `ATR trail`, `Partial 50%`), and BUY/SELL asymmetry, **no variant produced positive `2024` returns**, and **no variant survived multiple-testing correction (`DSR` / `BH-FDR`)**.
  3. **Actionable Guidance:** Do **NOT** modify, tune, or promote any Candidate C variant, and do **NOT** connect any live broker. Further research should shift away from incremental indicator filtering on `H1 EMA20/50 + RSI + MACD` toward **structural regime-adaptive or multi-engine hypothesis generation** validated first on multi-year pre-2024 Dukascopy BID/ASK regimes (`2019–2023`).
