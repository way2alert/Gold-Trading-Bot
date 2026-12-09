import json
import math
from pathlib import Path
import hashlib
import numpy as np
import pandas as pd

PROJECT_ROOT = Path(r"D:\Ibrahim\XAUUSD_Algo_Trading")

print("=== TASK 1: DATASET HASHES AND FILE PATHS ===")
files_to_hash = [
    PROJECT_ROOT / "data/historical/dukascopy_matched/2024_matched_bid_ask.parquet",
    PROJECT_ROOT / "data/historical/dukascopy_matched/2025_matched_bid_ask.parquet",
    PROJECT_ROOT / "data/historical/backtest_results/subphase_7_5/candidate_c_h1_m15_oos_trades.csv",
    PROJECT_ROOT / "data/historical/backtest_results/subphase_7_5/candidate_c_h1_m15_is_trades.csv",
    PROJECT_ROOT / "data/historical/backtest_results/subphase_7_5/candidate_c_h1_m15_wf_trades.csv",
]

for p in files_to_hash:
    if p.exists():
        h = hashlib.sha256()
        with open(p, "rb") as f:
            while chunk := f.read(8192 * 1024):
                h.update(chunk)
        print(f"File: {p.relative_to(PROJECT_ROOT)} | SHA256: {h.hexdigest()} | Size: {p.stat().st_size} bytes")
    else:
        print(f"File NOT FOUND: {p}")

print("\n=== TASK 1 & 2: CANDIDATE COMPARISON MATRIX ===")
df_comp = pd.read_csv(PROJECT_ROOT / "data/historical/backtest_results/subphase_7_5/subphase_7_5_candidate_comparison.csv")
c_rows = df_comp[df_comp["candidate_id"] == "CANDIDATE_C_H1_M15"]
print(c_rows[["candidate_id", "period", "trade_count", "net_pnl_usd", "net_profit_factor", "win_rate_pct", "max_drawdown_pct"]].to_string())

print("\nAll candidates in PURE_OUT_OF_SAMPLE:")
oos_rows = df_comp[df_comp["period"] == "PURE_OUT_OF_SAMPLE (Full Year 2025)"]
print(oos_rows[["candidate_id", "trade_count", "net_pnl_usd", "net_profit_factor", "win_rate_pct", "max_drawdown_pct"]].to_string())

print("\n=== TASK 3: DRAWDOWN RECONCILIATION ===")
df_c_oos = pd.read_csv(PROJECT_ROOT / "data/historical/backtest_results/subphase_7_5/candidate_c_h1_m15_oos_trades.csv")
# Closed trade equity curve
cum_net = df_c_oos["net_pnl"].cumsum()
eq_closed = 10000.0 + cum_net
peak_closed = eq_closed.cummax()
dd_closed_pct = ((peak_closed - eq_closed) / peak_closed * 100.0).max()
max_dd_closed_usd = (peak_closed - eq_closed).max()
print(f"Closed-trade equity Max DD: {dd_closed_pct:.4f}% (${max_dd_closed_usd:.2f})")

# Let's inspect where 5.35% comes from:
# Let's check candidate comparison reported 5.35% for Candidate C in 2025
row_c_oos = c_rows[c_rows["period"] == "PURE_OUT_OF_SAMPLE (Full Year 2025)"].iloc[0]
print(f"Reported in candidate comparison: {row_c_oos['max_drawdown_pct']}% (${row_c_oos['max_drawdown_usd']})")

print("\n=== TASK 4: COST STRESS RECONCILIATION ===")
gross = df_c_oos["gross_pnl"].sum()
spread = df_c_oos["spread_cost"].sum()
slip = df_c_oos["slippage_cost"].sum()
comm = df_c_oos["commission"].sum()
swap = df_c_oos["swap"].sum()
net = df_c_oos["net_pnl"].sum()
tot_fric = df_c_oos["total_friction"].sum()

print(f"Trade count: {len(df_c_oos)}")
print(f"Gross PnL: {gross:.4f}")
print(f"Spread cost: {spread:.4f}")
print(f"Slippage cost: {slip:.4f}")
print(f"Commission: {comm:.4f}")
print(f"Swap: {swap:.4f}")
print(f"Total friction sum in df: {tot_fric:.4f}")
print(f"Net PnL sum: {net:.4f}")

# Check reconciliation per trade
unreconciled = df_c_oos[abs(df_c_oos["gross_pnl"] - df_c_oos["total_friction"] - df_c_oos["net_pnl"]) > 0.0001]
print(f"Trades with Gross - Total Friction != Net PnL: {len(unreconciled)}")

# Cost stress multipliers
for mult in [1.0, 1.5, 2.0]:
    s_spread = spread * mult
    s_slip = slip * mult
    s_comm = comm * mult
    s_swap = swap # constant!
    # friction = spread + slip + comm - swap (since swap is negative, subtracting negative is adding cost)
    s_fric_swap_const = s_spread + s_slip + s_comm - s_swap
    s_fric_all_scaled = (spread + slip + comm - swap) * mult
    s_net = gross - s_fric_swap_const
    print(f"Mult {mult}x: Spread={s_spread:.2f}, Slip={s_slip:.2f}, Comm={s_comm:.2f}, Swap={s_swap:.2f} -> TotFric(swap const)={s_fric_swap_const:.2f}, If All Scaled={s_fric_all_scaled:.2f}, Net={s_net:.2f}")

print("\n=== TASK 5: PERFORMANCE & STATISTICAL METRICS (CANDIDATE C 2025) ===")
wins = df_c_oos[df_c_oos["net_pnl"] > 0]
losses = df_c_oos[df_c_oos["net_pnl"] < 0]
scratch_trades = df_c_oos[df_c_oos["net_pnl"] == 0]
n = len(df_c_oos)
n_wins = len(wins)
n_losses = len(losses)
wr = n_wins / n * 100.0
win_pnl = wins["net_pnl"].sum()
loss_pnl = abs(losses["net_pnl"].sum())
npf = win_pnl / loss_pnl
exp = net / n
avg_win = win_pnl / n_wins if n_wins > 0 else 0
avg_loss = loss_pnl / n_losses if n_losses > 0 else 0
win_loss_ratio = avg_win / avg_loss if avg_loss > 0 else 0

# Directional breakdown
buys = df_c_oos[df_c_oos["direction"] == "BUY"]
sells = df_c_oos[df_c_oos["direction"] == "SELL"]
print(f"BUY trades: {len(buys)}, Gross: {buys['gross_pnl'].sum():.2f}, Net: {buys['net_pnl'].sum():.2f}, WR: {len(buys[buys['net_pnl']>0])/len(buys)*100:.2f}%")
print(f"SELL trades: {len(sells)}, Gross: {sells['gross_pnl'].sum():.2f}, Net: {sells['net_pnl'].sum():.2f}, WR: {len(sells[sells['net_pnl']>0])/len(sells)*100:.2f}%")

# Monthly breakdown
df_c_oos["exit_dt"] = pd.to_datetime(df_c_oos["exit_time_utc"])
df_c_oos["month"] = df_c_oos["exit_dt"].dt.to_period("M")
monthly = df_c_oos.groupby("month").agg(
    trades=("trade_id", "count"),
    net_pnl=("net_pnl", "sum"),
    gross_pnl=("gross_pnl", "sum"),
    friction=("total_friction", "sum"),
    wins=("net_pnl", lambda x: (x > 0).sum())
)
monthly["wr_pct"] = (monthly["wins"] / monthly["trades"] * 100.0).round(2)
print("\nMonthly Performance 2025:")
print(monthly.to_string())

# Statistical significance / t-test of net pnl
net_returns = df_c_oos["net_pnl"].values
mean_ret = np.mean(net_returns)
std_ret = np.std(net_returns, ddof=1)
se_ret = std_ret / math.sqrt(n)
t_stat = mean_ret / se_ret
# 95% confidence interval for expectancy
ci_lower = mean_ret - 1.96 * se_ret
ci_upper = mean_ret + 1.96 * se_ret
print(f"\nExpectancy: ${mean_ret:.2f}/trade, Std: ${std_ret:.2f}, SE: ${se_ret:.2f}")
print(f"t-statistic: {t_stat:.4f}")
print(f"95% CI of Expectancy: [${ci_lower:.2f}, ${ci_upper:.2f}]")

# Wilson score interval for win rate
p_hat = n_wins / n
z = 1.96
denom = 1 + z**2 / n
center = (p_hat + z**2 / (2 * n)) / denom
half_width = z * math.sqrt((p_hat * (1 - p_hat) + z**2 / (4 * n)) / n) / denom
ci_wr_lower = (center - half_width) * 100.0
ci_wr_upper = (center + half_width) * 100.0
print(f"Win Rate: {wr:.2f}%, 95% Wilson CI: [{ci_wr_lower:.2f}%, {ci_wr_upper:.2f}%]")

# In-sample and Walk-forward examination
df_c_is = pd.read_csv(PROJECT_ROOT / "data/historical/backtest_results/subphase_7_5/candidate_c_h1_m15_is_trades.csv")
df_c_wf = pd.read_csv(PROJECT_ROOT / "data/historical/backtest_results/subphase_7_5/candidate_c_h1_m15_wf_trades.csv")
print(f"\nCandidate C IN-SAMPLE (2024-01 to 2024-08): {len(df_c_is)} trades, Gross: {df_c_is['gross_pnl'].sum():.2f}, Net: {df_c_is['net_pnl'].sum():.2f}, WR: {len(df_c_is[df_c_is['net_pnl']>0])/len(df_c_is)*100:.2f}%")
print(f"Candidate C WALK-FORWARD (2024-09 to 2024-12): {len(df_c_wf)} trades, Gross: {df_c_wf['gross_pnl'].sum():.2f}, Net: {df_c_wf['net_pnl'].sum():.2f}, WR: {len(df_c_wf[df_c_wf['net_pnl']>0])/len(df_c_wf)*100:.2f}%")
print(f"Candidate C COMBINED 2024 (IS + WF): {len(df_c_is)+len(df_c_wf)} trades, Net: {df_c_is['net_pnl'].sum()+df_c_wf['net_pnl'].sum():.2f}")
print(f"Candidate C OVERALL 2024+2025: Net: {df_c_is['net_pnl'].sum()+df_c_wf['net_pnl'].sum()+net:.2f}")
