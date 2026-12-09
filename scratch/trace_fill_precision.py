import pandas as pd
import numpy as np

# Load trade ledgers
t24 = pd.read_csv('data/historical/backtest_results/step7_4_friction_adjusted/2024_friction_adjusted_trades.csv')
t25 = pd.read_csv('data/historical/backtest_results/step7_4_friction_adjusted/2025_friction_adjusted_trades.csv')
t24['year'] = 2024
t25['year'] = 2025
all_trades = pd.concat([t24, t25], ignore_index=True)

# Analyze trade by trade
results = []
for idx, r in all_trades.iterrows():
    direction = r['direction']
    lots = r['lots']
    entry_fill = r['entry_price']
    raw_entry = r['raw_entry_price']
    exit_fill = r['exit_price']
    raw_exit = r['raw_exit_price']
    comm = r['commission']
    swap = r['swap']
    net_recorded = r['net_pnl']
    gross_recorded = r['gross_pnl']
    spread_cost = r['spread_cost']
    slip_cost = r['slippage_cost']
    tot_fric = r['total_friction']
    exit_reason = r['exit_reason']
    
    # Direct fill PnL:
    if direction == 'BUY':
        net_from_fills = round((exit_fill - entry_fill) * lots * 100.0 - comm + swap, 2)
        raw_entry_slip_captured = round(entry_fill - raw_entry, 2)
        raw_exit_slip_captured = round(raw_exit - exit_fill, 2)
    else: # SELL
        net_from_fills = round((entry_fill - exit_fill) * lots * 100.0 - comm + swap, 2)
        raw_entry_slip_captured = round(raw_entry - entry_fill, 2)
        raw_exit_slip_captured = round(exit_fill - raw_exit, 2)
        
    diff = round(net_recorded - net_from_fills, 2)
    
    # Modeled slippage points in USD
    modeled_slip_pts = r['slippage_points']
    modeled_slip_usd = round(modeled_slip_pts * 0.01, 2) # e.g. 5 pts = 0.05, 10 pts = 0.10, 15 pts = 0.15
    captured_slip_usd = round(raw_entry_slip_captured + raw_exit_slip_captured, 2)
    slip_gap_usd = round(modeled_slip_usd - captured_slip_usd, 2)
    
    results.append({
        'trade_id': r['trade_id'],
        'year': r['year'],
        'direction': direction,
        'lots': lots,
        'raw_entry': raw_entry,
        'entry_fill': entry_fill,
        'raw_entry_slip_captured': raw_entry_slip_captured,
        'raw_exit': raw_exit,
        'exit_fill': exit_fill,
        'raw_exit_slip_captured': raw_exit_slip_captured,
        'captured_slip_usd': captured_slip_usd,
        'modeled_slip_usd': modeled_slip_usd,
        'slip_gap_usd': slip_gap_usd,
        'exit_reason': exit_reason,
        'gross_recorded': gross_recorded,
        'spread_cost': spread_cost,
        'slip_cost': slip_cost,
        'comm': comm,
        'swap': swap,
        'tot_fric': tot_fric,
        'net_recorded': net_recorded,
        'net_from_fills': net_from_fills,
        'diff_recorded_minus_fills': diff
    })

res_df = pd.DataFrame(results)

print("=== Discrepancy Summary ===")
print("Total trades:", len(res_df))
print(f"2024 Sum Diff: ${res_df[res_df['year'] == 2024]['diff_recorded_minus_fills'].sum():.2f}")
print(f"2025 Sum Diff: ${res_df[res_df['year'] == 2025]['diff_recorded_minus_fills'].sum():.2f}")
print(f"Combined Sum Diff: ${res_df['diff_recorded_minus_fills'].sum():.2f}")
print(f"Mean Diff: ${res_df['diff_recorded_minus_fills'].mean():.4f}")
print(f"Min Diff:  ${res_df['diff_recorded_minus_fills'].min():.2f}")
print(f"Max Diff:  ${res_df['diff_recorded_minus_fills'].max():.2f}")

print("\n=== Discrepancy Breakdown by Exit Reason ===")
print(res_df.groupby('exit_reason')[['diff_recorded_minus_fills', 'slip_gap_usd']].describe())

print("\n=== Trades where recorded != fill net ===")
mismatch = res_df[res_df['diff_recorded_minus_fills'] != 0]
print(f"Trades with difference: {len(mismatch)} / {len(res_df)} ({len(mismatch)/len(res_df)*100:.1f}%)")
print(mismatch['diff_recorded_minus_fills'].value_counts().head(10))
