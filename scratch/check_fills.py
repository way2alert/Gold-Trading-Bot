import pandas as pd
import numpy as np

for year, path in [(2024, 'data/historical/backtest_results/step7_4_friction_adjusted/2024_friction_adjusted_trades.csv'),
                   (2025, 'data/historical/backtest_results/step7_4_friction_adjusted/2025_friction_adjusted_trades.csv')]:
    df = pd.read_csv(path)
    
    # 1. Check Gross - Friction == Net
    recon_diff = np.abs(df['net_pnl'] - (df['gross_pnl'] - df['total_friction']))
    max_recon_diff = recon_diff.max()
    
    # 2. Check Net vs Direct Fills
    dir_sign = np.where(df['direction'] == 'BUY', 1.0, -1.0)
    fill_diff = (df['exit_price'] - df['entry_price']) * dir_sign
    net_fills = np.round(fill_diff * 100.0 * df['lots'] - df['commission'] + df['swap'], 2)
    diff_vs_fills = np.round(df['net_pnl'] - net_fills, 2)
    
    print(f"=== {year} ({len(df)} trades) ===")
    print(f"Max |Net - (Gross - Friction)|: {max_recon_diff:.6f}")
    print(f"Number of trades where Gross - Friction != Net: {(recon_diff > 0.001).sum()}")
    print(f"Sum Net PnL (recorded):      ${df['net_pnl'].sum():.2f}")
    print(f"Sum Net PnL (from fills):    ${net_fills.sum():.2f}")
    print(f"Total Aggregate Discrepancy: ${df['net_pnl'].sum() - net_fills.sum():.2f}")
    print(f"Mean trade diff vs fills:    ${diff_vs_fills.mean():.4f}")
    print(f"Max trade diff vs fills:     ${diff_vs_fills.abs().max():.4f}")
