import json
from pathlib import Path
import pandas as pd
import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent

df24 = pd.read_csv(PROJECT_ROOT / "data/historical/backtest_results/step7_4_friction_adjusted/2024_friction_adjusted_trades.csv")
df25 = pd.read_csv(PROJECT_ROOT / "data/historical/backtest_results/step7_4_friction_adjusted/2025_friction_adjusted_trades.csv")

df24['entry_time_utc'] = pd.to_datetime(df24['entry_time_utc'])
df25['entry_time_utc'] = pd.to_datetime(df25['entry_time_utc'])

is_mask = (df24['entry_time_utc'] >= '2024-01-15 00:00:00+00:00') & (df24['entry_time_utc'] <= '2024-08-31 23:59:59+00:00')
wf_mask = (df24['entry_time_utc'] >= '2024-09-01 00:00:00+00:00') & (df24['entry_time_utc'] <= '2024-12-31 23:59:59+00:00')

is_df = df24[is_mask]
wf_df = df24[wf_mask]

def compute_metrics(df, candidate_name, period_name, initial_equity=10000.0):
    n = len(df)
    if n == 0:
        return {}
    gross_pnl = float(df['gross_pnl'].sum())
    net_pnl = float(df['net_pnl'].sum())
    friction = float(df['total_friction'].sum())
    spread = float(df['spread_cost'].sum())
    slippage = float(df['slippage_cost'].sum())
    commission = float(df['commission'].sum())
    swap = float(df['swap'].sum())
    
    wins = df[df['net_pnl'] > 0]
    losses = df[df['net_pnl'] < 0]
    n_wins = len(wins)
    n_losses = len(losses)
    win_rate = (n_wins / n) * 100.0
    
    gw = df[df['gross_pnl'] > 0]['gross_pnl'].sum()
    gl = abs(df[df['gross_pnl'] < 0]['gross_pnl'].sum())
    gpf = float(gw / gl) if gl > 0 else 0.0
    
    nw = wins['net_pnl'].sum()
    nl = abs(losses['net_pnl'].sum())
    npf = float(nw / nl) if nl > 0 else 0.0
    
    expectancy = float(net_pnl / n)
    avg_duration = float(df['holding_duration_minutes'].mean())
    
    # Cumulative equity & drawdown approximation
    cum_net = df['net_pnl'].cumsum()
    equity_series = initial_equity + cum_net
    peak_series = equity_series.cummax()
    dd_series = (peak_series - equity_series) / peak_series * 100.0
    max_dd_pct = float(dd_series.max()) if len(dd_series) else 0.0
    final_equity = initial_equity + net_pnl
    return_pct = (final_equity / initial_equity - 1.0) * 100.0

    buy_df = df[df['direction'] == 'BUY']
    sell_df = df[df['direction'] == 'SELL']

    return {
        "candidate_id": "CANDIDATE_0_BASELINE",
        "candidate_name": candidate_name,
        "period": period_name,
        "timeframe": "M5 Trigger / H1 Confirm",
        "session": "All Sessions (24h)",
        "initial_equity": round(initial_equity, 2),
        "final_equity": round(final_equity, 2),
        "net_pnl_usd": round(net_pnl, 2),
        "return_pct": round(return_pct, 2),
        "gross_pnl_usd": round(gross_pnl, 2),
        "total_friction_usd": round(friction, 2),
        "spread_cost_usd": round(spread, 2),
        "slippage_cost_usd": round(slippage, 2),
        "commission_usd": round(commission, 2),
        "swap_usd": round(swap, 2),
        "trade_count": n,
        "win_rate_pct": round(win_rate, 2),
        "gross_profit_factor": round(gpf, 4),
        "net_profit_factor": round(npf, 4),
        "expectancy_usd_per_trade": round(expectancy, 2),
        "max_drawdown_pct": round(max_dd_pct, 2),
        "avg_holding_duration_minutes": round(avg_duration, 1),
        "buy_trade_count": len(buy_df),
        "buy_net_pnl_usd": round(float(buy_df['net_pnl'].sum()), 2) if len(buy_df) else 0.0,
        "sell_trade_count": len(sell_df),
        "sell_net_pnl_usd": round(float(sell_df['net_pnl'].sum()), 2) if len(sell_df) else 0.0,
    }

m_is = compute_metrics(is_df, "Phase 3 Baseline (M5 Signal, M15/H1 Confirm, M5 ATR)", "IN_SAMPLE_TRAIN (2024-01 to 2024-08)")
m_wf = compute_metrics(wf_df, "Phase 3 Baseline (M5 Signal, M15/H1 Confirm, M5 ATR)", "WALK_FORWARD_VAL (2024-09 to 2024-12)")
m_oos = compute_metrics(df25, "Phase 3 Baseline (M5 Signal, M15/H1 Confirm, M5 ATR)", "PURE_OUT_OF_SAMPLE (Full Year 2025)")

print("=== CANDIDATE 0 BASELINE METRICS ===")
print("IN-SAMPLE:", json.dumps(m_is, indent=2))
print("WALK-FORWARD:", json.dumps(m_wf, indent=2))
print("PURE OOS 2025:", json.dumps(m_oos, indent=2))
