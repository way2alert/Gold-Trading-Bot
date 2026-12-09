import os
import sys
import json
import hashlib
from datetime import datetime
import numpy as np
import pandas as pd

# Create output directory
OUT_DIR = "reports/phase7_4/step4a"
os.makedirs(OUT_DIR, exist_ok=True)

print(f"Generating Step 4A deliverables into {OUT_DIR}...")

# 1. FILE CHECKSUMS & SIZES
SOURCE_DIR = "data/historical/backtest_results/step7_4_friction_adjusted"
source_files = [
    "2024_friction_adjusted_summary.json",
    "2024_friction_adjusted_trades.csv",
    "2024_friction_adjusted_equity_curve.csv",
    "2024_friction_adjusted_rejections.csv",
    "2025_friction_adjusted_summary.json",
    "2025_friction_adjusted_trades.csv",
    "2025_friction_adjusted_equity_curve.csv",
    "2025_friction_adjusted_rejections.csv",
    "combined_2024_2025_summary.json"
]

manifest = {}
for sf in source_files:
    path = os.path.join(SOURCE_DIR, sf)
    sz = os.path.getsize(path)
    with open(path, "rb") as f:
        sha = hashlib.sha256(f.read()).hexdigest()
    manifest[sf] = {"size_bytes": sz, "sha256": sha}
    print(f"File: {sf} | Size: {sz:,} bytes | SHA256: {sha[:16]}...")

# Save source file audit manifest
with open(os.path.join(OUT_DIR, "source_manifest.json"), "w") as f:
    json.dump(manifest, f, indent=2)

print("\n--- Step 1: Trade Reconciliation ---")
trades_2024 = pd.read_csv(os.path.join(SOURCE_DIR, "2024_friction_adjusted_trades.csv"))
trades_2025 = pd.read_csv(os.path.join(SOURCE_DIR, "2025_friction_adjusted_trades.csv"))

trades_2024["year"] = 2024
trades_2025["year"] = 2025
all_trades = pd.concat([trades_2024, trades_2025], ignore_index=True)

recon_rows = []
for idx, r in all_trades.iterrows():
    direction = r["direction"]
    lots = r["lots"]
    raw_entry = r["raw_entry_price"]
    entry_p = r["entry_price"]
    raw_exit = r["raw_exit_price"]
    exit_p = r["exit_price"]
    gross = r["gross_pnl"]
    net = r["net_pnl"]
    spread_c = r["spread_cost"]
    slip_c = r["slippage_cost"]
    comm = r["commission"]
    swap = r["swap"]
    tot_fric = r["total_friction"]
    
    # Internal formula verification: Gross - Spread - Slippage - Comm + Swap
    calc_tot_fric = round(spread_c + slip_c + comm - swap, 2)
    internal_net = round(gross - calc_tot_fric, 2)
    internal_diff = round(net - internal_net, 4)
    
    # Fill price direct P&L
    if direction == "BUY":
        direct_fill_net = round((exit_p - entry_p) * lots * 100.0 - comm + swap, 2)
    else:
        direct_fill_net = round((entry_p - exit_p) * lots * 100.0 - comm + swap, 2)
    fill_diff = round(net - direct_fill_net, 4)
    
    recon_rows.append({
        "trade_id": r["trade_id"],
        "year": r["year"],
        "symbol": r["symbol"],
        "direction": direction,
        "entry_time_utc": r["entry_time_utc"],
        "exit_time_utc": r["exit_time_utc"],
        "raw_entry_price": raw_entry,
        "entry_price": entry_p,
        "raw_exit_price": raw_exit,
        "exit_price": exit_p,
        "lots": lots,
        "gross_pnl": gross,
        "spread_cost": spread_c,
        "slippage_cost": slip_c,
        "commission": comm,
        "swap": swap,
        "total_friction_recorded": tot_fric,
        "total_friction_recomputed": calc_tot_fric,
        "net_pnl_recorded": net,
        "internal_net_recomputed": internal_net,
        "internal_reconciliation_diff": internal_diff,
        "direct_fill_net": direct_fill_net,
        "fill_price_discrepancy": fill_diff,
        "exit_reason": r["exit_reason"],
        "spread_points": r["spread_points"],
        "slippage_points": r["slippage_points"],
        "holding_duration_minutes": r["holding_duration_minutes"]
    })

recon_df = pd.DataFrame(recon_rows)
recon_csv_path = os.path.join(OUT_DIR, "STEP4A_TRADE_RECONCILIATION.csv")
recon_df.to_csv(recon_csv_path, index=False)
print(f"Saved {recon_csv_path} with {len(recon_df)} rows.")

# Verify internal accounting consistency
max_internal_diff = recon_df["internal_reconciliation_diff"].abs().max()
count_mismatch = (recon_df["internal_reconciliation_diff"].abs() > 0.0001).sum()
print(f"Max internal reconciliation difference: {max_internal_diff:.6f}")
print(f"Trades with internal mismatch: {count_mismatch}")
print(f"Mean fill price discrepancy: ${recon_df['fill_price_discrepancy'].mean():.4f}")
print(f"Max fill price discrepancy:  ${recon_df['fill_price_discrepancy'].abs().max():.4f}")

