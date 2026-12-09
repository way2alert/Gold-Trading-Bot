import pandas as pd

df = pd.read_csv('data/historical/backtest_results/step7_4_friction_adjusted/2024_friction_adjusted_trades.csv')
count = 0
for i, row in df.iterrows():
    direction = row['direction']
    lots = row['lots']
    entry = row['entry_price']
    exit_p = row['exit_price']
    comm = row['commission']
    swap = row['swap']
    net_recorded = row['net_pnl']
    if direction == 'BUY':
        net_fill = round((exit_p - entry) * lots * 100 - comm + swap, 2)
    else:
        net_fill = round((entry - exit_p) * lots * 100 - comm + swap, 2)
    diff = round(net_recorded - net_fill, 2)
    if abs(diff) > 0.05:
        count += 1
        print(f"Trade {row['trade_id']}: dir={direction}, lots={lots}, entry={entry}, exit={exit_p}")
        print(f"  raw_entry={row['raw_entry_price']}, raw_exit={row['raw_exit_price']}")
        print(f"  spread_pts={row['spread_points']}, slip_pts={row['slippage_points']}")
        print(f"  gross={row['gross_pnl']}, spread_c={row['spread_cost']}, slip_c={row['slippage_cost']}")
        print(f"  rec_net={net_recorded}, fill_net={net_fill}, diff={diff}")
        print(f"  exit_reason={row['exit_reason']}")
        if count >= 5:
            break
