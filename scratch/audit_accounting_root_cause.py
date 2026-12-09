import pandas as pd

df = pd.read_parquet('data/historical/canonical/2024/XAUUSD_2024_M1_BID_ASK.parquet')
candle = df[df['timestamp_utc'] == '2024-01-17 05:35:00']
print("Parquet data for 2024-01-17 05:35:00:")
print(candle)

trades_df = pd.read_csv('data/historical/backtest_results/step7_4_friction_adjusted/2024_friction_adjusted_trades.csv')
t = trades_df[trades_df['trade_id'] == 'sim-5d4f8f3a'].iloc[0]
print("\nTrade record:")
for k, v in t.items():
    print(f"  {k}: {v}")
