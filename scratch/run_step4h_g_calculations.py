"""
Scratch script to compute exact numerical comparisons between Convention A and Convention B
across 5 market conditions for BUY and SELL trades in Sub-Phase 7.4 Step 4H-G.
"""
import sys
import math
from pathlib import Path
import pandas as pd

def run_calculations():
    # Base parameters
    bid_sig = 2650.00
    atr = 2.00
    d_nom = 3.00 # 1.5 * ATR = 300 pts ($3.00)
    slip_entry = 0.05 # 5 pts
    slip_exit = 0.05 # 5 pts
    slip_gap = 0.10 # 10 pts
    commission_per_lot = 5.00 # $5.00 / lot

    account_tiers = [1000.0, 2000.0, 5000.0, 10000.0]
    risk_pct = 0.005 # 0.5%
    min_lot = 0.01
    lot_step = 0.01

    scenarios = [
        {
            "name": "1. Normal Spread (25 pts)",
            "spread_sig": 0.25,
            "spread_entry": 0.25,
            "entry_gap": 0.00,
            "spread_exit": 0.25,
            "gap_through": 0.00
        },
        {
            "name": "2. Wide Spread (80 pts)",
            "spread_sig": 0.80,
            "spread_entry": 0.80,
            "entry_gap": 0.00,
            "spread_exit": 0.80,
            "gap_through": 0.00
        },
        {
            "name": "3. Entry Gap (15 pts adverse)",
            "spread_sig": 0.25,
            "spread_entry": 0.25,
            "entry_gap": 0.15,
            "spread_exit": 0.25,
            "gap_through": 0.00
        },
        {
            "name": "4a. Exit Spread Expansion (25 -> 80 pts)",
            "spread_sig": 0.25,
            "spread_entry": 0.25,
            "entry_gap": 0.00,
            "spread_exit": 0.80,
            "gap_through": 0.00
        },
        {
            "name": "4b. Exit Spread Expansion (25 -> 150 pts)",
            "spread_sig": 0.25,
            "spread_entry": 0.25,
            "entry_gap": 0.00,
            "spread_exit": 1.50,
            "gap_through": 0.00
        },
        {
            "name": "5. Stop Gap-Through (20 pts adverse)",
            "spread_sig": 0.25,
            "spread_entry": 0.25,
            "entry_gap": 0.00,
            "spread_exit": 0.25,
            "gap_through": 0.20
        }
    ]

    records = []

    for sc in scenarios:
        s_sig = sc["spread_sig"]
        s_ent = sc["spread_entry"]
        e_gap = sc["entry_gap"]
        s_ext = sc["spread_exit"]
        g_thru = sc["gap_through"]

        ask_sig = bid_sig + s_sig

        # -------------------------------------------------------------
        # BUY TRADE
        # -------------------------------------------------------------
        # In both conventions, BUY is anchored to Bid close
        # Entry: Ask open + entry_slippage
        # Bid entry open = bid_sig + e_gap
        bid_entry_open = bid_sig + e_gap
        ask_entry_open = bid_entry_open + s_ent
        buy_fill_entry = ask_entry_open + slip_entry

        # BUY Stop Loss placement: Bid_sig - d_nom
        buy_sl_price = bid_sig - d_nom # 2647.00
        # Trigger condition: Bid <= buy_sl_price
        buy_trigger_price = buy_sl_price
        # Exit fill price:
        if g_thru > 0:
            # Gapped below SL at bar open: bid open is buy_sl_price - g_thru
            # fill is bid open - slip_exit - slip_gap
            buy_fill_exit = (buy_sl_price - g_thru) - slip_exit - slip_gap
        else:
            buy_fill_exit = buy_sl_price - slip_exit

        # Cash loss per lot for BUY:
        # Long loss = Entry Fill - Exit Fill + commission
        buy_loss_per_lot = (buy_fill_entry - buy_fill_exit) * 100.0 + commission_per_lot
        # Market room (Bid movement):
        buy_market_room = bid_entry_open - buy_trigger_price

        # -------------------------------------------------------------
        # SELL TRADE - CONVENTION A (Signal-BID Anchored)
        # -------------------------------------------------------------
        # Entry: Bid open - entry_slippage
        # For SELL, adverse entry gap means Bid drops: bid_entry_open = bid_sig - e_gap
        sell_bid_entry_open = bid_sig - e_gap
        sell_fill_entry = sell_bid_entry_open - slip_entry

        # Conv A Stop Loss placement: Bid_sig + d_nom = 2653.00
        conv_a_sl_price = bid_sig + d_nom
        # Trigger condition: Ask >= conv_a_sl_price
        conv_a_trigger_ask = conv_a_sl_price
        # At trigger, what is Bid? Bid = Ask - s_ext = conv_a_sl_price - s_ext
        conv_a_market_room = (conv_a_trigger_ask - s_ext) - sell_bid_entry_open
        # Exit fill:
        # If intrabar touch, what is the fill price?
        # In real market, buying back at Ask: Ask = conv_a_sl_price + slip_exit (+ gap if gapped)
        if g_thru > 0:
            conv_a_fill_exit = (conv_a_sl_price + g_thru) + slip_exit + slip_gap
        else:
            conv_a_fill_exit = conv_a_sl_price + slip_exit

        # Short loss = Exit Fill - Entry Fill + commission
        conv_a_loss_per_lot = (conv_a_fill_exit - sell_fill_entry) * 100.0 + commission_per_lot

        # -------------------------------------------------------------
        # SELL TRADE - CONVENTION B (Symmetric Executable-Side / ASK Anchored)
        # -------------------------------------------------------------
        # Conv B Stop Loss placement: Ask_sig + d_nom = bid_sig + s_sig + d_nom
        conv_b_sl_price = ask_sig + d_nom # e.g. 2650.25 + 3.00 = 2653.25
        # Trigger condition: Ask >= conv_b_sl_price
        conv_b_trigger_ask = conv_b_sl_price
        # At trigger, what is Bid? Bid = Ask - s_ext = conv_b_sl_price - s_ext
        conv_b_market_room = (conv_b_trigger_ask - s_ext) - sell_bid_entry_open
        # Exit fill:
        if g_thru > 0:
            conv_b_fill_exit = (conv_b_sl_price + g_thru) + slip_exit + slip_gap
        else:
            conv_b_fill_exit = conv_b_sl_price + slip_exit

        conv_b_loss_per_lot = (conv_b_fill_exit - sell_fill_entry) * 100.0 + commission_per_lot

        # Sizing function
        def calc_lots(loss_per_lot, equity):
            budget = equity * risk_pct
            if loss_per_lot <= 0:
                return 0.0, "INVALID"
            raw = budget / loss_per_lot
            lots = math.floor((raw + 1e-9) / lot_step) * lot_step
            lots = round(lots, 2)
            if lots < min_lot:
                return 0.0, "REJECTED (Budget Exceeded)"
            effective_risk = round(lots * loss_per_lot, 2)
            return lots, f"{lots:.2f}L (${effective_risk:.2f})"

        for direction, convention, sl_p, trig_p, fill_ent, fill_ext, loss_lot, mkt_room in [
            ("BUY", "A & B Identical", buy_sl_price, buy_trigger_price, buy_fill_entry, buy_fill_exit, buy_loss_per_lot, buy_market_room),
            ("SELL", "Convention A (Bid-Anchored)", conv_a_sl_price, conv_a_trigger_ask, sell_fill_entry, conv_a_fill_exit, conv_a_loss_per_lot, conv_a_market_room),
            ("SELL", "Convention B (Ask-Anchored)", conv_b_sl_price, conv_b_trigger_ask, sell_fill_entry, conv_b_fill_exit, conv_b_loss_per_lot, conv_b_market_room)
        ]:
            rec = {
                "Scenario": sc["name"],
                "Direction": direction,
                "Convention": convention,
                "Signal Price": f"Bid {bid_sig:.2f} / Ask {ask_sig:.2f}",
                "Entry Fill": f"{fill_ent:.2f}",
                "SL Placement": f"{sl_p:.2f}",
                "Trigger Quote": f"{trig_p:.2f}",
                "Exit Fill": f"{fill_ext:.2f}",
                "Market Room ($)": f"{mkt_room:.2f}",
                "Cash Loss / Lot ($)": f"{loss_lot:.2f}"
            }
            for eq in account_tiers:
                lots, status = calc_lots(loss_lot, eq)
                rec[f"${int(eq):,} Tier"] = status
            records.append(rec)

    df = pd.DataFrame(records)
    out_dir = Path("data/historical/research_2024_2025/step4h_final_audit")
    out_dir.mkdir(parents=True, exist_ok=True)
    df.to_csv(out_dir / "step4h_g_convention_comparison_matrix.csv", index=False)
    print("Calculations completed successfully. Output preview:")
    print(df[["Scenario", "Direction", "Convention", "Market Room ($)", "Cash Loss / Lot ($)", "$1,000 Tier", "$2,000 Tier", "$10,000 Tier"]].to_string())

if __name__ == "__main__":
    run_calculations()
