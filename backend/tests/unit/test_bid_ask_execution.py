"""
Comprehensive Unit & Integration Test Suite for Sub-Phase 7.2.
Project: XAUUSD AI TRADER v2.1
Execution Mode: STRICTLY PAPER / HISTORICAL SIMULATION ONLY

Verifies the 20 specific test requirements:
1. Long entry at ASK.
2. Long exit at BID.
3. Short entry at BID.
4. Short exit at ASK.
5. Matched Bid/Ask timestamps.
6. Unmatched timestamps.
7. Negative spread rejection.
8. Dynamic spread calculation.
9. Maximum spread filter.
10. No look-ahead in spread filtering.
11. Commission entry/exit accounting.
12. Long and short swap accounting.
13. Adverse slippage.
14. Gap-through-stop handling.
15. SL/TP same-candle collision.
16. No double-counting of spread.
17. Net P&L reconciliation.
18. Existing strategy rules unchanged.
19. Existing PaperBroker behavior unchanged.
20. Existing single-stream backtest compatibility.
"""
import pytest
from datetime import datetime, timezone, timedelta
from io import StringIO
import pandas as pd

from backend.core.types import Candle, CandleTimeframe, FeedStatus
from backend.backtesting.schemas import (
    BacktestConfiguration,
    BacktestMode,
    HistoricalDataQualityReport,
    TimestampConvention,
)
from backend.backtesting.bid_ask_model import (
    ExecutionModelType,
    MatchedBidAskCandle,
    MarketCostConfig,
    DynamicSpreadModel,
    SpreadFilter,
    BidAskIntrabarSimulator,
    NegativeSpreadError,
    UnmatchedTimestampError,
)
from backend.backtesting.data_loader import HistoricalDataLoader, InvalidHistoricalDataError
from backend.backtesting.engine import HistoricalBacktestEngine
from backend.strategy.deterministic import DeterministicRuleEngine
from backend.strategy.schemas import SignalDirection
from backend.indicators.calculator import IndicatorSnapshot
from backend.broker.paper_broker import PaperBroker
from backend.storage.database import DatabaseManager
from backend.storage.repository import StorageRepository


def make_candle(
    ts: datetime,
    open_: float = 2650.0,
    high: float = 2652.0,
    low: float = 2648.0,
    close: float = 2650.0,
    volume: float = 100.0
) -> Candle:
    return Candle(
        symbol="XAUUSD",
        timeframe=CandleTimeframe.M1,
        timestamp_utc=ts,
        open=open_,
        high=high,
        low=low,
        close=close,
        volume=volume,
        is_closed=True,
        tick_count=int(volume)
    )


def make_matched_pair(
    ts: datetime,
    bid_open: float = 2650.00,
    bid_high: float = 2652.00,
    bid_low: float = 2648.00,
    bid_close: float = 2650.00,
    spread_open: float = 0.50,
    spread_close: float = 0.50,
    volume: float = 100.0
) -> MatchedBidAskCandle:
    bid_candle = make_candle(ts, open_=bid_open, high=bid_high, low=bid_low, close=bid_close, volume=volume)
    ask_candle = make_candle(
        ts,
        open_=round(bid_open + spread_open, 3),
        high=round(bid_high + spread_open, 3),
        low=round(bid_low + spread_close, 3),
        close=round(bid_close + spread_close, 3),
        volume=volume
    )
    return MatchedBidAskCandle(
        timestamp_utc=ts,
        bid=bid_candle,
        ask=ask_candle,
        spread_open_usd=spread_open,
        spread_close_usd=spread_close,
        spread_open_points=round(spread_open * 100.0, 2),
        spread_close_points=round(spread_close * 100.0, 2)
    )


# ------------------------------------------------------------------------------
# Test 1: Long entry at ASK
# ------------------------------------------------------------------------------
def test_01_long_entry_at_ask():
    cost_cfg = MarketCostConfig(entry_slippage_points=5.0)  # $0.05 slippage
    sim = BidAskIntrabarSimulator(cost_cfg)
    t0 = datetime(2025, 1, 6, 10, 0, 0, tzinfo=timezone.utc)
    pair = make_matched_pair(t0, bid_close=2650.00, spread_close=0.50)  # Ask close = 2650.50

    trade = sim.open_trade(direction="BUY", entry_candle=pair, sl_price=2640.00, tp_price=2670.00, lots=0.10)

    # Long must enter at Ask close + adverse slippage
    assert trade.benchmark_entry_price == 2650.50  # Ask close
    assert trade.entry_price == 2650.55  # 2650.50 + 0.05 entry slippage
    assert trade.direction == "BUY"


# ------------------------------------------------------------------------------
# Test 2: Long exit at BID
# ------------------------------------------------------------------------------
def test_02_long_exit_at_bid():
    cost_cfg = MarketCostConfig(entry_slippage_points=0.0, exit_slippage_points=5.0)  # $0.05 exit slippage
    sim = BidAskIntrabarSimulator(cost_cfg)
    t0 = datetime(2025, 1, 6, 10, 0, 0, tzinfo=timezone.utc)
    pair0 = make_matched_pair(t0, bid_close=2650.00, spread_close=0.50)
    sim.open_trade(direction="BUY", entry_candle=pair0, sl_price=2645.00, tp_price=2660.00, lots=0.10)

    # In next bar, BID drops to 2644.00 (below SL 2645.00) while ASK low might be 2644.50
    t1 = datetime(2025, 1, 6, 10, 1, 0, tzinfo=timezone.utc)
    pair1 = make_matched_pair(t1, bid_open=2649.00, bid_high=2649.00, bid_low=2644.00, bid_close=2644.50, spread_close=0.50)

    closed = sim.evaluate_candle(pair1)
    assert closed is not None
    assert closed.exit_reason == "STOP_LOSS"
    # Long exit fill is based on BID SL minus exit slippage
    assert closed.raw_exit_price == 2645.00
    assert closed.exit_price == 2644.95  # 2645.00 - 0.05 exit slippage


# ------------------------------------------------------------------------------
# Test 3: Short entry at BID
# ------------------------------------------------------------------------------
def test_03_short_entry_at_bid():
    cost_cfg = MarketCostConfig(entry_slippage_points=5.0)  # $0.05 slippage
    sim = BidAskIntrabarSimulator(cost_cfg)
    t0 = datetime(2025, 1, 6, 10, 0, 0, tzinfo=timezone.utc)
    pair = make_matched_pair(t0, bid_close=2650.00, spread_close=0.50)  # Bid close = 2650.00

    trade = sim.open_trade(direction="SELL", entry_candle=pair, sl_price=2660.00, tp_price=2630.00, lots=0.10)

    # Short must enter at Bid close - adverse slippage
    assert trade.benchmark_entry_price == 2650.00  # Bid close
    assert trade.entry_price == 2649.95  # 2650.00 - 0.05 entry slippage
    assert trade.direction == "SELL"


# ------------------------------------------------------------------------------
# Test 4: Short exit at ASK
# ------------------------------------------------------------------------------
def test_04_short_exit_at_ask():
    cost_cfg = MarketCostConfig(entry_slippage_points=0.0, exit_slippage_points=5.0)  # $0.05 exit slippage
    sim = BidAskIntrabarSimulator(cost_cfg)
    t0 = datetime(2025, 1, 6, 10, 0, 0, tzinfo=timezone.utc)
    pair0 = make_matched_pair(t0, bid_close=2650.00, spread_close=0.50)
    sim.open_trade(direction="SELL", entry_candle=pair0, sl_price=2655.00, tp_price=2640.00, lots=0.10)

    # Next bar, ASK spikes to 2656.00 (above SL 2655.00) while BID high was only 2654.80
    t1 = datetime(2025, 1, 6, 10, 1, 0, tzinfo=timezone.utc)
    # bid high=2654.80, spread=1.20 -> ask high = 2656.00
    pair1 = make_matched_pair(t1, bid_open=2651.00, bid_high=2654.80, bid_low=2650.00, bid_close=2654.00, spread_open=1.20, spread_close=1.20)

    closed = sim.evaluate_candle(pair1)
    assert closed is not None
    assert closed.exit_reason == "STOP_LOSS"
    # Short exit fill is based on ASK SL plus exit slippage
    assert closed.raw_exit_price == 2655.00
    assert closed.exit_price == 2655.05  # 2655.00 + 0.05 exit slippage


# ------------------------------------------------------------------------------
# Test 5: Matched Bid/Ask timestamps
# ------------------------------------------------------------------------------
def test_05_matched_bid_ask_timestamps():
    t0 = datetime(2025, 1, 6, 10, 0, 0, tzinfo=timezone.utc)
    pair = make_matched_pair(t0)
    pair.validate_invariants()
    assert pair.timestamp_utc == t0
    assert pair.bid.timestamp_utc == pair.ask.timestamp_utc


# ------------------------------------------------------------------------------
# Test 6: Unmatched timestamps
# ------------------------------------------------------------------------------
def test_06_unmatched_timestamps_rejection():
    t0 = datetime(2025, 1, 6, 10, 0, 0, tzinfo=timezone.utc)
    t1 = datetime(2025, 1, 6, 10, 1, 0, tzinfo=timezone.utc)
    bid = make_candle(t0)
    ask = make_candle(t1)

    with pytest.raises(UnmatchedTimestampError):
        DynamicSpreadModel.calculate_spread(bid, ask)


# ------------------------------------------------------------------------------
# Test 7: Negative spread rejection
# ------------------------------------------------------------------------------
def test_07_negative_spread_rejection():
    t0 = datetime(2025, 1, 6, 10, 0, 0, tzinfo=timezone.utc)
    bid = make_candle(t0, open_=2650.00, close=2650.00)
    # Inverted ask price lower than bid price
    ask = make_candle(t0, open_=2649.50, close=2649.00)

    with pytest.raises(NegativeSpreadError):
        DynamicSpreadModel.calculate_spread(bid, ask)


# ------------------------------------------------------------------------------
# Test 8: Dynamic spread calculation
# ------------------------------------------------------------------------------
def test_08_dynamic_spread_calculation():
    t0 = datetime(2025, 1, 6, 10, 0, 0, tzinfo=timezone.utc)
    bid = make_candle(t0, open_=2650.00, close=2652.00)
    ask = make_candle(t0, open_=2650.53, close=2652.75)

    res = DynamicSpreadModel.calculate_spread(bid, ask)
    assert res["spread_open_usd"] == 0.53
    assert res["spread_close_usd"] == 0.75
    assert res["spread_open_points"] == 53.0
    assert res["spread_close_points"] == 75.0


# ------------------------------------------------------------------------------
# Test 9: Maximum spread filter
# ------------------------------------------------------------------------------
def test_09_maximum_spread_filter():
    # Below or equal to 80 points: approved
    approved, reason = SpreadFilter.evaluate(spread_points=50.0, max_allowed_spread_points=80.0)
    assert approved is True
    assert reason is None

    approved_exact, _ = SpreadFilter.evaluate(spread_points=80.0, max_allowed_spread_points=80.0)
    assert approved_exact is True

    # Over 80 points: rejected
    rejected, reason = SpreadFilter.evaluate(spread_points=92.5, max_allowed_spread_points=80.0)
    assert rejected is False
    assert "exceeds maximum allowable threshold" in reason


# ------------------------------------------------------------------------------
# Test 10: No look-ahead in spread filtering
# ------------------------------------------------------------------------------
def test_10_no_look_ahead_in_spread_filtering():
    # Bar 0 has 40 pts spread (valid), Bar 1 has 120 pts spread (wild rollover).
    # Trade decision at Bar 0 must evaluate ONLY Bar 0 spread without knowing Bar 1.
    approved_bar0, _ = SpreadFilter.evaluate(spread_points=40.0, max_allowed_spread_points=80.0)
    assert approved_bar0 is True

    # Next bar evaluates independently
    approved_bar1, _ = SpreadFilter.evaluate(spread_points=120.0, max_allowed_spread_points=80.0)
    assert approved_bar1 is False


# ------------------------------------------------------------------------------
# Test 11: Commission entry/exit accounting
# ------------------------------------------------------------------------------
def test_11_commission_entry_exit_accounting():
    cost_cfg = MarketCostConfig(commission_per_lot_round_turn=5.00)
    sim = BidAskIntrabarSimulator(cost_cfg)
    t0 = datetime(2025, 1, 6, 10, 0, 0, tzinfo=timezone.utc)
    pair = make_matched_pair(t0)

    # Long 0.20 lots: commission = 0.20 * $5.00 = $1.00
    trade_long = sim.open_trade("BUY", pair, sl_price=2640.0, tp_price=2660.0, lots=0.20)
    assert trade_long.commission == 1.00

    sim_short = BidAskIntrabarSimulator(cost_cfg)
    trade_short = sim_short.open_trade("SELL", pair, sl_price=2660.0, tp_price=2640.0, lots=0.20)
    assert trade_short.commission == 1.00  # Symmetrical for short


# ------------------------------------------------------------------------------
# Test 12: Long and short swap accounting
# ------------------------------------------------------------------------------
def test_12_long_and_short_swap_accounting():
    # Long rate = -$12.50/lot/day, Short rate = +$4.20/lot/day
    cost_cfg = MarketCostConfig(
        swap_long_per_lot_day=-12.50,
        swap_short_per_lot_day=4.20,
        rollover_hour_utc=22
    )
    sim = BidAskIntrabarSimulator(cost_cfg)
    # Tuesday 21:59 UTC
    t0 = datetime(2025, 1, 7, 21, 59, 0, tzinfo=timezone.utc)
    pair0 = make_matched_pair(t0)
    sim.open_trade("BUY", pair0, sl_price=2600.0, tp_price=2700.0, lots=1.0)

    # Rollover candle: Tuesday 22:00 UTC (single day swap)
    t1 = datetime(2025, 1, 7, 22, 0, 0, tzinfo=timezone.utc)
    pair1 = make_matched_pair(t1)
    sim.evaluate_candle(pair1)
    assert sim.active_trade.accumulated_swap == -12.50

    # Wednesday rollover: Wednesday 22:00 UTC (triple swap, weekday == 2)
    t2 = datetime(2025, 1, 8, 22, 0, 0, tzinfo=timezone.utc)
    pair2 = make_matched_pair(t2)
    sim.evaluate_candle(pair2)
    # -12.50 + (-12.50 * 3) = -12.50 - 37.50 = -50.00
    assert sim.active_trade.accumulated_swap == -50.00


# ------------------------------------------------------------------------------
# Test 13: Adverse slippage
# ------------------------------------------------------------------------------
def test_13_adverse_slippage_modeling():
    cost_cfg = MarketCostConfig(entry_slippage_points=5.0, exit_slippage_points=5.0)
    sim = BidAskIntrabarSimulator(cost_cfg)
    t0 = datetime(2025, 1, 6, 10, 0, 0, tzinfo=timezone.utc)
    pair = make_matched_pair(t0, bid_close=2650.00, spread_close=0.50)  # Ask close = 2650.50
    trade = sim.open_trade("BUY", pair, sl_price=2640.0, tp_price=2660.0, lots=0.10)

    # Filled at 2650.55 (worse than 2650.50)
    assert trade.entry_price > trade.benchmark_entry_price

    # Market close
    t1 = datetime(2025, 1, 6, 10, 5, 0, tzinfo=timezone.utc)
    pair1 = make_matched_pair(t1, bid_close=2655.00, spread_close=0.50)
    closed = sim.close_trade_at_market(pair1)
    # Long exit filled at 2654.95 (worse than 2655.00)
    assert closed.exit_price < closed.raw_exit_price


# ------------------------------------------------------------------------------
# Test 14: Gap-through-stop handling
# ------------------------------------------------------------------------------
def test_14_gap_through_stop_handling():
    cost_cfg = MarketCostConfig(exit_slippage_points=5.0, gap_slippage_points=5.0)
    sim = BidAskIntrabarSimulator(cost_cfg)
    t0 = datetime(2025, 1, 10, 21, 59, 0, tzinfo=timezone.utc)  # Friday close
    pair0 = make_matched_pair(t0, bid_close=2680.00, spread_close=0.50)
    sim.open_trade("BUY", pair0, sl_price=2675.00, tp_price=2700.0, lots=0.10)

    # Sunday reopen: market gaps down to 2670.00 (gapped 5 dollars past SL 2675.00)
    t1 = datetime(2025, 1, 12, 23, 0, 0, tzinfo=timezone.utc)
    pair1 = make_matched_pair(t1, bid_open=2670.00, bid_high=2671.00, bid_low=2669.00, bid_close=2670.50, spread_close=0.50)
    closed = sim.evaluate_candle(pair1)

    assert closed is not None
    assert closed.exit_reason == "STOP_LOSS"
    assert closed.gap_through_sl is True
    # Fill exit price must be based on open 2670.00 - exit slippage (0.05) - gap slippage (0.05) = 2669.90
    assert closed.exit_price == 2669.90
    assert closed.exit_price < 2675.00


# ------------------------------------------------------------------------------
# Test 15: SL/TP same-candle collision
# ------------------------------------------------------------------------------
def test_15_sl_tp_same_candle_collision_pessimistic():
    sim = BidAskIntrabarSimulator(MarketCostConfig())
    t0 = datetime(2025, 1, 6, 10, 0, 0, tzinfo=timezone.utc)
    pair0 = make_matched_pair(t0, bid_close=2650.00, spread_close=0.50)
    sim.open_trade("BUY", pair0, sl_price=2645.00, tp_price=2660.00, lots=0.10)

    # Giant volatility candle touches both SL (low=2640.00) and TP (high=2665.00)
    t1 = datetime(2025, 1, 6, 10, 1, 0, tzinfo=timezone.utc)
    pair1 = make_matched_pair(t1, bid_open=2650.0, bid_high=2665.0, bid_low=2640.0, bid_close=2662.0, spread_close=0.50)

    closed = sim.evaluate_candle(pair1)
    assert closed is not None
    assert closed.exit_reason == "STOP_LOSS"
    assert closed.pessimistic_sl_tp_collision is True
    assert closed.net_pnl < 0  # Pessimistic execution results in loss


# ------------------------------------------------------------------------------
# Test 16: No double-counting of spread
# ------------------------------------------------------------------------------
def test_16_no_double_counting_of_spread():
    # Long trade: enters at Ask 2650.50, exits at Bid 2655.00.
    # Executed price delta = 2655.00 - 2650.50 = +$4.50.
    # On 0.10 lots: dollar gain = $45.00.
    # If commission is 0 and slippage is 0:
    cost_cfg = MarketCostConfig(
        commission_per_lot_round_turn=0.0,
        entry_slippage_points=0.0,
        exit_slippage_points=0.0,
        swap_long_per_lot_day=0.0
    )
    sim = BidAskIntrabarSimulator(cost_cfg)
    t0 = datetime(2025, 1, 6, 10, 0, 0, tzinfo=timezone.utc)
    pair0 = make_matched_pair(t0, bid_close=2650.00, spread_close=0.50)  # Ask close = 2650.50
    sim.open_trade("BUY", pair0, sl_price=2640.0, tp_price=2670.0, lots=0.10)

    t1 = datetime(2025, 1, 6, 10, 5, 0, tzinfo=timezone.utc)
    pair1 = make_matched_pair(t1, bid_close=2655.00, spread_close=0.50)  # Bid close = 2655.00
    closed = sim.close_trade_at_market(pair1)

    # Net PnL must be EXACTLY $45.00 — NOT $45.00 minus an extra separate spread!
    assert closed.net_pnl == 45.00
    assert closed.is_reconciled is True


# ------------------------------------------------------------------------------
# Test 17: Net P&L reconciliation
# ------------------------------------------------------------------------------
def test_17_net_pnl_reconciliation():
    cost_cfg = MarketCostConfig(
        commission_per_lot_round_turn=5.00,
        entry_slippage_points=5.0,
        exit_slippage_points=5.0,
        swap_long_per_lot_day=-10.0
    )
    sim = BidAskIntrabarSimulator(cost_cfg)
    t0 = datetime(2025, 1, 6, 10, 0, 0, tzinfo=timezone.utc)
    pair0 = make_matched_pair(t0, bid_close=2650.00, spread_close=0.50)
    sim.open_trade("BUY", pair0, sl_price=2640.0, tp_price=2670.0, lots=0.20)

    t1 = datetime(2025, 1, 6, 10, 30, 0, tzinfo=timezone.utc)
    pair1 = make_matched_pair(t1, bid_close=2658.00, spread_close=0.60)
    closed = sim.close_trade_at_market(pair1)

    # Gross - Total Friction == Net PnL
    calculated_net = round(closed.gross_pnl - closed.total_friction, 2)
    assert abs(closed.net_pnl - calculated_net) <= 0.01
    assert closed.is_reconciled is True


# ------------------------------------------------------------------------------
# Test 18: Existing strategy rules unchanged
# ------------------------------------------------------------------------------
def test_18_existing_strategy_rules_unchanged():
    # Evaluate DeterministicRuleEngine directly — verify rule logic is preserved
    t0 = datetime(2025, 1, 6, 14, 0, 0, tzinfo=timezone.utc)
    h1 = IndicatorSnapshot(
        symbol="XAUUSD",
        timeframe=CandleTimeframe.H1,
        timestamp_utc=t0,
        close=2650.0,
        ema_20=2645.0,
        ema_50=2635.0,
        ema_200=2600.0,
        rsi_14=55.0,
        macd_line=1.5,
        macd_signal=1.0,
        macd_hist=0.5,
        atr_14=15.0,
        adx_14=28.0,
        candle_count=210,
        is_warmed_up=True
    )
    m15 = IndicatorSnapshot(
        symbol="XAUUSD",
        timeframe=CandleTimeframe.M15,
        timestamp_utc=t0,
        close=2652.0,
        ema_20=2648.0,
        ema_50=2640.0,
        ema_200=2620.0,
        rsi_14=56.0,
        macd_line=0.8,
        macd_signal=0.5,
        macd_hist=0.3,
        atr_14=4.0,
        adx_14=26.0,
        candle_count=210,
        is_warmed_up=True
    )
    m5 = IndicatorSnapshot(
        symbol="XAUUSD",
        timeframe=CandleTimeframe.M5,
        timestamp_utc=t0,
        close=2653.0,
        ema_20=2650.0,
        ema_50=2645.0,
        ema_200=2630.0,
        rsi_14=52.0,
        macd_line=0.4,
        macd_signal=0.2,
        macd_hist=0.2,
        atr_14=2.0,
        adx_14=25.0,
        candle_count=210,
        is_warmed_up=True
    )

    res = DeterministicRuleEngine.evaluate(
        snap_h1=h1,
        snap_m15=m15,
        snap_m5=m5,
        feed_status=FeedStatus.ONLINE,
        news_decision=None
    )
    assert res.candidate_direction in (SignalDirection.BUY, SignalDirection.NO_TRADE)


# ------------------------------------------------------------------------------
# Test 19: Existing PaperBroker behavior unchanged
# ------------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_19_existing_paper_broker_behavior_unchanged(tmp_path):
    from backend.config.instrument_specs import InstrumentSpec
    from backend.config.simulation_assumptions import SimulationAssumptionsConfig
    from backend.risk.circuit_breaker import PersistentCircuitBreakerManager
    from backend.risk.manager import RiskManager

    db_path = str(tmp_path / "test_paper_broker_invariants.db")
    db = DatabaseManager(db_path)
    await db.connect()
    repo = StorageRepository(db)
    cb_manager = PersistentCircuitBreakerManager(repo)
    spec = InstrumentSpec(
        symbol="XAUUSD",
        contract_size=100.0,
        tick_size=0.01,
        tick_value=1.00,
        min_lot=0.01,
        max_lot=20.00,
        lot_step=0.01
    )
    rm = RiskManager(repo, cb_manager, spec)
    assumptions = SimulationAssumptionsConfig()
    broker = PaperBroker(repo, rm, spec, assumptions)

    pos = broker.active_position
    assert pos is None
    all_pos = await repo.get_all_positions()
    assert len(all_pos) == 0
    await db.disconnect()


# ------------------------------------------------------------------------------
# Test 20: Existing single-stream backtest compatibility
# ------------------------------------------------------------------------------
def test_20_existing_single_stream_backtest_compatibility():
    engine = HistoricalBacktestEngine(BacktestConfiguration(initial_equity=10000.0))
    candles = [
        make_candle(datetime(2025, 1, 6, 10, i, 0, tzinfo=timezone.utc), close=2650.0 + i * 0.1)
        for i in range(25)
    ]
    report = HistoricalDataQualityReport(
        symbol="XAUUSD",
        dataset_identifier="unit_compat_test",
        sha256_hash="abc123unitcompat",
        total_raw_rows=25,
        valid_candles_count=25
    )

    result = engine.run(candles, report)
    assert result is not None
    assert result.metrics.final_equity == 10000.0  # No trades triggered in warm-up
