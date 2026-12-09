import json
import os
from pathlib import Path
import pandas as pd

base_dir = Path("data/historical/backtest_results/step7_4_friction_adjusted")

files = [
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

print("=== SOURCE ARTIFACT AUDIT ===")
for f in files:
    p = base_dir / f
    if not p.is_file():
        print(f"MISSING: {f}")
        continue
    size = p.stat().st_size
    if f.endswith(".json"):
        with open(p, "r", encoding="utf-8") as jf:
            data = json.load(jf)
            keys = list(data.keys())
            print(f"JSON: {f} | Size: {size:,} bytes | Keys ({len(keys)}): {keys[:5]}...")
    elif f.endswith(".csv"):
        df = pd.read_csv(p)
        print(f"CSV:  {f} | Size: {size:,} bytes | Rows: {len(df):,} | Cols ({len(df.columns)}): {list(df.columns[:6])}...")
