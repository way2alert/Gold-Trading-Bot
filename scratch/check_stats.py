import json
import numpy as np
import pandas as pd

with open('data/historical/backtest_results/step7_4_friction_adjusted/2024_friction_adjusted_summary.json') as f:
    s24 = json.load(f)
with open('data/historical/backtest_results/step7_4_friction_adjusted/2025_friction_adjusted_summary.json') as f:
    s25 = json.load(f)

t24 = pd.read_csv('data/historical/backtest_results/step7_4_friction_adjusted/2024_friction_adjusted_trades.csv')
t25 = pd.read_csv('data/historical/backtest_results/step7_4_friction_adjusted/2025_friction_adjusted_trades.csv')

def print_stats(s, t, year):
    m = s['metrics']
    d = s['diagnostics']
    r = s['reconciliation']
    print(f'=== {year} AUDIT ===')
    print(f"Trades: {m['total_trades']}")
    print(f"Initial Equity: ${m['initial_equity']:.2f}")
    print(f"Final Equity: ${m['final_equity']:.2f} ({((m['final_equity'] - m['initial_equity']) / m['initial_equity']) * 100:.2f}%)")
    print(f"Gross PnL: ${m['total_gross_pnl']:.2f}")
    print(f"Total Friction: ${m['total_friction_cost']:.2f}")
    print(f"  - Spread: ${m['total_spread_cost']:.2f}")
    print(f"  - Slippage: ${m['total_slippage_cost']:.2f}")
    print(f"  - Commission: ${m['total_commission_paid']:.2f}")
    print(f"  - Swap: ${m['total_swap_cost']:.2f}")
    print(f"Net PnL: ${m['total_net_pnl']:.2f}")
    print(f"Reconciled (Gross - Friction == Net): {r['friction_reconciled']}")
    print(f"Reconciled (Init + Net == Final): {r['equity_reconciled']}")
    print(f"Win Rate: {m['win_rate']:.2f}%")
    print(f"Profit Factor (Gross): {m['profit_factor_gross']:.2f}")
    print(f"Profit Factor (Net): {m['profit_factor_net']:.2f}")
    print(f"Expectancy: ${m['expectancy_per_trade']:.2f}/trade")
    print(f"Average Win: ${m['average_win']:.2f}")
    print(f"Average Loss: ${m['average_loss']:.2f}")
    print(f"Realized R:R: {m['risk_reward_ratio']:.2f}")
    print(f"Max Drawdown: ${m['max_drawdown_absolute']:.2f} ({m['max_drawdown_pct']:.2f}%)")
    print(f"Max Consecutive Losses: {m['max_consecutive_losses']}")
    print(f"Avg Duration: {d['avg_duration_minutes']} mins")
    print(f"Durbin-Watson: {d['durbin_watson']}")
    print(f"Autocorrelation Lag-1: {d['autocorrelation_lag1']}")
    print(f"Long Trades: {d['long_breakdown']['count']} (Win: {d['long_breakdown']['win_rate_pct']}%, Net: ${d['long_breakdown']['net_pnl']:.2f})")
    print(f"Short Trades: {d['short_breakdown']['count']} (Win: {d['short_breakdown']['win_rate_pct']}%, Net: ${d['short_breakdown']['net_pnl']:.2f})")

print_stats(s24, t24, 2024)
print()
print_stats(s25, t25, 2025)
