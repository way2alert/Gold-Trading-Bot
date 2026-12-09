import json
from pathlib import Path
import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent

df_c = pd.read_csv(PROJECT_ROOT / "data/historical/backtest_results/subphase_7_5/candidate_c_h1_m15_oos_trades.csv")

def evaluate_stress(df, multiplier, label):
    n = len(df)
    gross = float(df['gross_pnl'].sum())
    spread = float(df['spread_cost'].sum()) * multiplier
    slip = float(df['slippage_cost'].sum()) * multiplier
    comm = float(df['commission'].sum()) * multiplier
    swap = float(df['swap'].sum())
    tot_friction = spread + slip + comm - swap
    net = gross - tot_friction
    
    # Net trade level adjustment
    net_pnls = df['gross_pnl'] - (df['spread_cost'] * multiplier + df['slippage_cost'] * multiplier + df['commission'] * multiplier - df['swap'])
    wins = net_pnls[net_pnls > 0]
    losses = net_pnls[net_pnls < 0]
    wr = len(wins) / n * 100.0
    npf = wins.sum() / abs(losses.sum()) if abs(losses.sum()) > 0 else 999.0
    exp = net / n
    
    # Drawdown
    cum = net_pnls.cumsum()
    eq = 10000.0 + cum
    peak = eq.cummax()
    dd_pct = float(((peak - eq) / peak * 100.0).max())
    
    return {
        "candidate_id": "CANDIDATE_C_H1_M15",
        "scenario": label,
        "multiplier": multiplier,
        "trades": n,
        "gross_pnl": round(gross, 2),
        "total_friction": round(tot_friction, 2),
        "net_pnl": round(net, 2),
        "npf": round(npf, 4),
        "win_rate": round(wr, 2),
        "expectancy": round(exp, 2),
        "max_drawdown_pct": round(dd_pct, 2)
    }

base = evaluate_stress(df_c, 1.0, "Base (100% modeled friction)")
s50 = evaluate_stress(df_c, 1.5, "Stress +50% friction (150% costs)")
s100 = evaluate_stress(df_c, 2.0, "Stress +100% friction (200% costs)")

print(json.dumps([base, s50, s100], indent=2))
with open(PROJECT_ROOT / "data/historical/backtest_results/subphase_7_5/candidate_c_cost_sensitivity.json", "w") as f:
    json.dump([base, s50, s100], f, indent=2)
