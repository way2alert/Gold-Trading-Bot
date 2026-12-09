from datetime import datetime, timezone, timedelta
import pandas as pd
import pytest

from backend.core.types import Candle, CandleTimeframe
from backend.backtesting.bid_ask_model import MatchedBidAskCandle
from backend.backtesting.run_2026_forensic_investigation import (
    classify_utc_session,
    compute_ledger_group_stats,
    analyze_streaks_and_drawdowns,
    compute_trade_excursion_from_m1,
)


def _make_pair(ts: datetime, bid_o: float, bid_h: float, bid_l: float, bid_c: float, spread_usd: float = 0.50) -> MatchedBidAskCandle:
    bid_cndl = Candle(
        symbol="XAUUSD", timeframe=CandleTimeframe.M1, timestamp_utc=ts,
        open=bid_o, high=bid_h, low=bid_l, close=bid_c, volume=10.0, is_closed=True,
    )
    ask_cndl = Candle(
        symbol="XAUUSD", timeframe=CandleTimeframe.M1, timestamp_utc=ts,
        open=bid_o + spread_usd, high=bid_h + spread_usd, low=bid_l + spread_usd, close=bid_c + spread_usd,
        volume=10.0, is_closed=True,
    )
    return MatchedBidAskCandle(
        timestamp_utc=ts,
        bid=bid_cndl,
        ask=ask_cndl,
        spread_open_usd=spread_usd,
        spread_close_usd=spread_usd,
        spread_open_points=spread_usd * 100.0,
        spread_close_points=spread_usd * 100.0,
    )


def test_session_classification():
    assert classify_utc_session(datetime(2026, 1, 5, 3, 0, tzinfo=timezone.utc)) == "ASIAN (00-07 UTC)"
    assert classify_utc_session(datetime(2026, 1, 5, 9, 0, tzinfo=timezone.utc)) == "LONDON_AM (07-12 UTC)"
    assert classify_utc_session(datetime(2026, 1, 5, 13, 0, tzinfo=timezone.utc)) == "LONDON_NY_OVERLAP (12-16 UTC)"
    assert classify_utc_session(datetime(2026, 1, 5, 18, 0, tzinfo=timezone.utc)) == "NY_PM (16-21 UTC)"
    assert classify_utc_session(datetime(2026, 1, 5, 22, 0, tzinfo=timezone.utc)) == "ROLLOVER_OFF_HOURS (21-24 UTC)"


def test_ledger_group_stats_reconciliation():
    df = pd.DataFrame([
        {
            "trade_id": "t1", "direction": "BUY", "exit_reason": "TAKE_PROFIT",
            "net_pnl": 70.0, "gross_pnl": 72.0, "total_friction": 2.0,
            "spread_cost": 1.5, "slippage_cost": 0.4, "commission": 0.1, "swap": 0.0,
            "holding_duration_minutes": 120.0, "lots": 0.01, "decision_spread_points": 60.0,
            "gap_through_sl": False,
        },
        {
            "trade_id": "t2", "direction": "BUY", "exit_reason": "STOP_LOSS",
            "net_pnl": -35.0, "gross_pnl": -33.0, "total_friction": 2.0,
            "spread_cost": 1.5, "slippage_cost": 0.4, "commission": 0.1, "swap": 0.0,
            "holding_duration_minutes": 60.0, "lots": 0.01, "decision_spread_points": 70.0,
            "gap_through_sl": False,
        },
    ])
    stats = compute_ledger_group_stats(df)
    assert stats["trades"] == 2
    assert stats["win_rate_pct"] == 50.0
    assert stats["net_pnl"] == 35.0
    assert stats["gross_pnl"] == 39.0
    assert stats["npf"] == 2.0
    assert stats["expectancy"] == 17.5
    assert stats["payoff_rr"] == 2.0
    assert stats["sl_count"] == 1
    assert stats["tp_count"] == 1


def test_streaks_and_drawdowns_detection():
    base = datetime(2026, 1, 10, 0, 0, tzinfo=timezone.utc)
    rows = []
    pnls = [100.0, -50.0, -50.0, -60.0, -40.0, 250.0]
    for i, pnl in enumerate(pnls):
        rows.append({
            "trade_id": f"t{i}",
            "direction": "BUY" if i % 2 == 0 else "SELL",
            "entry_time_utc": (base + timedelta(hours=i)).isoformat(),
            "exit_time_utc": (base + timedelta(hours=i + 1)).isoformat(),
            "net_pnl": pnl,
        })
    res = analyze_streaks_and_drawdowns(pd.DataFrame(rows), initial_equity=10000.0)
    assert res["max_loss_streak"] == 4
    assert len(res["loss_streaks_ge_3"]) == 1
    assert res["loss_streaks_ge_3"][0]["total_loss_usd"] == -200.0
    assert res["worst_drawdown"] is not None
    assert res["worst_drawdown"]["max_dd_usd"] == 200.0
    assert res["worst_drawdown"]["recovered"] is True


def test_convention_b_mfe_mae_computation():
    t0 = datetime(2026, 2, 1, 10, 0, tzinfo=timezone.utc)
    # BUY opened at Ask 4800.50, SL=4775.50 (dist=$25.00). Bid hits high 4825.50 (+1.0R) then drops to low 4775.50 (1.0R MAE)
    buy_row = pd.Series({
        "direction": "BUY",
        "raw_entry_price": 4800.50,
        "sl_price": 4775.50,
    })
    window = [
        _make_pair(t0, 4800.0, 4825.50, 4795.0, 4810.0),
        _make_pair(t0 + timedelta(minutes=1), 4810.0, 4812.0, 4775.50, 4776.0),
    ]
    exc_buy = compute_trade_excursion_from_m1(buy_row, window)
    assert exc_buy["mfe_usd"] == 25.0
    assert exc_buy["mae_usd"] == 25.0
    assert exc_buy["mfe_r"] == 1.0
    assert exc_buy["mae_r"] == 1.0

    # SELL opened at Bid 4800.00, SL=4825.00 (dist=$25.00). Ask drops to low 4775.00 (+1.0R fav), hits high 4812.50 (0.5R adv)
    sell_row = pd.Series({
        "direction": "SELL",
        "raw_entry_price": 4800.00,
        "sl_price": 4825.00,
    })
    window_sell = [
        _make_pair(t0, 4799.5, 4812.0, 4774.5, 4790.0, spread_usd=0.50),
    ]
    exc_sell = compute_trade_excursion_from_m1(sell_row, window_sell)
    assert exc_sell["mfe_usd"] == 25.0
    assert exc_sell["mae_usd"] == 12.5
    assert exc_sell["mfe_r"] == 1.0
    assert exc_sell["mae_r"] == 0.5
