import pandas as pd
import numpy as np

def audit_trades_file(csv_path, year):
    df = pd.read_csv(csv_path)
    print(f"\n==================== AUDITING {year} TRADES ({len(df)} rows) ====================")
    
    discrepancies = []
    
    for idx, row in df.iterrows():
        tid = row["trade_id"]
        direction = row["direction"]
        lots = row["lots"]
        raw_entry = row["raw_entry_price"]
        entry = row["entry_price"]
        sl = row["sl_price"]
        tp = row["tp_price"]
        raw_exit = row["raw_exit_price"]
        exit_p = row["exit_price"]
        reason = row["exit_reason"]
        gross = row["gross_pnl"]
        net = row["net_pnl"]
        comm = row["commission"]
        swap = row["swap"]
        slip_cost = row["slippage_cost"]
        spread_cost = row["spread_cost"]
        tot_fric = row["total_friction"]
        is_gap = row["gap_through_sl"]
        
        # 1. Entry price check
        expected_entry = round(raw_entry + 0.05, 2) if direction == "BUY" else round(raw_entry - 0.05, 2)
        if abs(entry - expected_entry) > 0.01:
            discrepancies.append((tid, "entry_price", entry, expected_entry))
            
        # 2. Exit price check
        if reason == "TAKE_PROFIT":
            expected_exit = tp
        elif reason == "STOP_LOSS":
            if is_gap:
                expected_exit = round(raw_exit - 0.05 - 0.10, 2) if direction == "BUY" else round(raw_exit + 0.05 + 0.10, 2)
            else:
                expected_exit = round(sl - 0.05, 2) if direction == "BUY" else round(sl + 0.05, 2)
        elif reason == "END_OF_BACKTEST":
            expected_exit = round(raw_exit - 0.05, 2) if direction == "BUY" else round(raw_exit + 0.05, 2)
        else:
            expected_exit = exit_p
            
        if abs(exit_p - expected_exit) > 0.01:
            discrepancies.append((tid, "exit_price", exit_p, expected_exit))
            
        # 3. Commission check: 5.00 per lot
        expected_comm = round(lots * 5.00, 2)
        if abs(comm - expected_comm) > 0.01:
            discrepancies.append((tid, "commission", comm, expected_comm))
            
        # 4. Total friction check
        expected_fric = round(comm + slip_cost + spread_cost - swap, 2)
        if abs(tot_fric - expected_fric) > 0.01:
            discrepancies.append((tid, "total_friction", tot_fric, expected_fric))
            
        # 5. Net PnL check from gross and friction
        expected_net_from_gross = round(gross - tot_fric, 2)
        if abs(net - expected_net_from_gross) > 0.02:
            discrepancies.append((tid, "net_vs_gross_fric", net, expected_net_from_gross))
            
        # 6. Direct fill Net PnL check
        dir_sign = 1.0 if direction == "BUY" else -1.0
        price_diff = (exit_p - entry) * dir_sign
        expected_net_fills = round(price_diff * 100.0 * lots - comm + swap, 2)
        if abs(net - expected_net_fills) > 0.02:
            discrepancies.append((tid, "net_vs_fills", net, expected_net_fills))
            
    print(f"Total individual trade discrepancies detected: {len(discrepancies)}")
    if discrepancies:
        for d in discrepancies[:10]:
            print(f"  {d}")
    else:
        print("  PERFECT TRADE-LEVEL RECONCILIATION: 100% of trades match all formulas exactly!")
        
    # Aggregate checks
    sum_gross = round(df["gross_pnl"].sum(), 2)
    sum_net = round(df["net_pnl"].sum(), 2)
    sum_fric = round(df["total_friction"].sum(), 2)
    sum_comm = round(df["commission"].sum(), 2)
    sum_slip = round(df["slippage_cost"].sum(), 2)
    sum_spread = round(df["spread_cost"].sum(), 2)
    sum_swap = round(df["swap"].sum(), 2)
    
    print("\nAggregate Recomputation from Trade Ledger:")
    print(f"  Sum Gross PnL:       ${sum_gross:.2f}")
    print(f"  Sum Total Friction:  ${sum_fric:.2f}")
    print(f"    - Spread Cost:     ${sum_spread:.2f}")
    print(f"    - Slippage Cost:   ${sum_slip:.2f}")
    print(f"    - Commission:      ${sum_comm:.2f}")
    print(f"    - Swap:            ${sum_swap:.2f}")
    print(f"  Sum Net PnL:         ${sum_net:.2f}")
    print(f"  Identity (Gross - Friction == Net): {sum_gross} - {sum_fric} = {round(sum_gross - sum_fric, 2)} (Diff: {round(abs(sum_net - (sum_gross - sum_fric)), 4)})")
    
    # Win rate, profit factors, expectancy
    wins = df[df["net_pnl"] > 0]
    losses = df[df["net_pnl"] < 0]
    evens = df[df["net_pnl"] == 0]
    
    n_trades = len(df)
    n_wins = len(wins)
    n_losses = len(losses)
    win_rate = round(n_wins / n_trades * 100.0, 2)
    
    net_profit = round(wins["net_pnl"].sum(), 2)
    net_loss = round(abs(losses["net_pnl"].sum()), 2)
    net_pf = round(net_profit / net_loss, 4) if net_loss > 0 else np.nan
    
    gross_wins = df[df["gross_pnl"] > 0]
    gross_losses = df[df["gross_pnl"] < 0]
    gross_profit = round(gross_wins["gross_pnl"].sum(), 2)
    gross_loss = round(abs(gross_losses["gross_pnl"].sum()), 2)
    gross_pf = round(gross_profit / gross_loss, 4) if gross_loss > 0 else np.nan
    
    avg_win = round(wins["net_pnl"].mean(), 2) if n_wins > 0 else 0.0
    avg_loss = round(abs(losses["net_pnl"].mean()), 2) if n_losses > 0 else 0.0
    realized_rr = round(avg_win / avg_loss, 4) if avg_loss > 0 else np.nan
    expectancy = round(sum_net / n_trades, 2)
    
    print("\nPerformance Statistics Recomputed:")
    print(f"  Trades: {n_trades} | Wins: {n_wins} | Losses: {n_losses} | Evens: {len(evens)}")
    print(f"  Win Rate: {win_rate}%")
    print(f"  Gross Profit: ${gross_profit:.2f} | Gross Loss: ${gross_loss:.2f} | Gross PF: {gross_pf:.4f}")
    print(f"  Net Profit:   ${net_profit:.2f} | Net Loss:   ${net_loss:.2f} | Net PF:   {net_pf:.4f}")
    print(f"  Average Win:  ${avg_win:.2f} | Average Loss: ${avg_loss:.2f} | Realized R:R: {realized_rr:.4f}")
    print(f"  Expectancy:   ${expectancy:.2f} per trade")
    
    return {
        "year": year,
        "n_trades": n_trades,
        "n_wins": n_wins,
        "n_losses": n_losses,
        "win_rate": win_rate,
        "sum_gross": sum_gross,
        "sum_friction": sum_fric,
        "sum_net": sum_net,
        "sum_spread": sum_spread,
        "sum_slip": sum_slip,
        "sum_comm": sum_comm,
        "sum_swap": sum_swap,
        "net_pf": net_pf,
        "gross_pf": gross_pf,
        "avg_win": avg_win,
        "avg_loss": avg_loss,
        "realized_rr": realized_rr,
        "expectancy": expectancy,
        "discrepancies": discrepancies
    }

r24 = audit_trades_file("data/historical/backtest_results/step7_4_friction_adjusted/2024_friction_adjusted_trades.csv", 2024)
r25 = audit_trades_file("data/historical/backtest_results/step7_4_friction_adjusted/2025_friction_adjusted_trades.csv", 2025)
