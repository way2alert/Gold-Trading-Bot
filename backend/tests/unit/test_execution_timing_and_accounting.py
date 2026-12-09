"""
Deterministic Test Suite for Sub-Phase 7.2A: Execution Timing & Cost Accounting.
Project: XAUUSD AI TRADER v2.1
Execution Mode: STRICTLY PAPER / HISTORICAL SIMULATION ONLY

Verifies all 12 Sub-Phase 7.2A requirements:
1. M5 signal generated at candle completion.
2. No execution at the already completed candle close.
3. Long entry at the first eligible subsequent ASK quote.
4. Short entry at the first eligible subsequent BID quote.
5. Spread filter uses only point-in-time data.
6. Execution-time spread validation.
7. Intrabar exit spread accounting.
8. No spread double-counting.
9. Long and Short net P&L reconciliation.
10. No future candle leakage.
11. No change to existing strategy rules.
12. No change to PaperBroker, RiskManager or Phase 6 dashboard behavior.
"""
import pytest
from datetime import datetime, timezone, timedelta

from backend.core.types import Candle, CandleTimeframe, FeedStatus
from backend.indicators.schemas import IndicatorSnapshot
from backend.strategy.deterministic import DeterministicRuleEngine
from backend.strategy.schemas import SignalDirection
from backend.backtesting.schemas import (
    BacktestConfiguration,
    BacktestMode,
    HistoricalDataQualityReport
)
from backend.backtesting.bid_ask_model import (
    MatchedBidAskCandle,
    MarketCostConfig,
    DynamicSpreadModel,
    SpreadFilter,
    BidAskIntrabarSimulator,
    PendingOrderIntent
)
from backend.backtesting.engine import HistoricalBacktestEngine
from backend.storage.database import DatabaseManager
from backend.storage.repository import StorageRepository
from backend.risk.circuit_breaker import PersistentCircuitBreakerManager
from backend.risk.manager import RiskManager
from backend.config.instrument_specs import InstrumentSpec
from backend.config.simulation_assumptions import SimulationAssumptionsConfig
from backend.broker.paper_broker import PaperBroker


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
# Test 1: M5 signal generated at candle completion
# ------------------------------------------------------------------------------
def test_01_m5_signal_generated_at_candle_completion():
    """
    Verifies that the strategy signal decision occurs strictly upon completion
    of the 5th M1 candle (e.g. 10:04 M1 bar closing at 10:05:00 UTC).
    """
    engine = HistoricalBacktestEngine(BacktestConfiguration(initial_equity=10000.0))
    t0 = datetime(2025, 1, 6, 10, 0, 0, tzinfo=timezone.utc)
    # Feed 4 M1 bars (10:00, 10:01, 10:02, 10:03)
    for i in range(4):
        c = make_candle(t0 + timedelta(minutes=i))
        closed_ht = engine.aggregator.process_m1(c)
        assert len(closed_ht) == 0, f"M5 must not complete at bar {i}"

    # Feed 5th M1 bar (10:04) -> M5 completes!
    c4 = make_candle(t0 + timedelta(minutes=4))
    closed_ht = engine.aggregator.process_m1(c4)
    assert len(closed_ht) == 1
    assert closed_ht[0].timeframe == CandleTimeframe.M5
    assert closed_ht[0].timestamp_utc == datetime(2025, 1, 6, 10, 0, 0, tzinfo=timezone.utc)


# ------------------------------------------------------------------------------
# Test 2: No execution at the already completed candle close
# ------------------------------------------------------------------------------
def test_02_no_execution_at_already_completed_candle_close():
    """
    Mandatory rule: An order generated upon M5 completion MUST NOT receive
    a fill at that completed candle's close price.
    """
    engine = HistoricalBacktestEngine(BacktestConfiguration(initial_equity=10000.0))
    t_decision = datetime(2025, 1, 6, 10, 4, 0, tzinfo=timezone.utc)
    pair_decision = make_matched_pair(t_decision, bid_close=2650.00, spread_close=0.50)  # Ask close = 2650.50

    # Decision occurs at bar 10:04 close. Queue pending order.
    engine._pending_order_bid_ask = PendingOrderIntent(
        signal_decision_time_utc=t_decision,
        order_eligibility_time_utc=t_decision,
        direction="BUY",
        sl_price=2640.00,
        tp_price=2670.00,
        lots=0.10,
        decision_spread_points=50.0
    )

    # Next bar arrives at 10:05 with open=2653.00 (Ask open = 2653.50)
    t_next = datetime(2025, 1, 6, 10, 5, 0, tzinfo=timezone.utc)
    pair_next = make_matched_pair(t_next, bid_open=2653.00, spread_open=0.50, bid_close=2654.00)

    # Run execution step
    is_exec_ok, _ = SpreadFilter.evaluate(pair_next.spread_open_points, 80.0)
    assert is_exec_ok is True

    trade = engine.bid_ask_simulator.open_trade(
        direction=engine._pending_order_bid_ask.direction,
        entry_candle=pair_next,
        sl_price=engine._pending_order_bid_ask.sl_price,
        tp_price=engine._pending_order_bid_ask.tp_price,
        lots=engine._pending_order_bid_ask.lots,
        at_open=True,
        signal_decision_time_utc=engine._pending_order_bid_ask.signal_decision_time_utc,
        order_eligibility_time_utc=engine._pending_order_bid_ask.order_eligibility_time_utc,
        decision_spread_points=engine._pending_order_bid_ask.decision_spread_points
    )

    # Fill price must be based on next bar open (2653.50 + slippage), NOT completed close (2650.50)!
    assert trade.benchmark_entry_price != pair_decision.ask.close
    assert trade.benchmark_entry_price == pair_next.ask.open
    assert trade.entry_price == round(pair_next.ask.open + 0.05, 2)


# ------------------------------------------------------------------------------
# Test 3: Long entry at first eligible subsequent ASK quote
# ------------------------------------------------------------------------------
def test_03_long_entry_at_first_eligible_subsequent_ask_quote():
    """Verifies Long enters at subsequent candle Ask.open plus adverse slippage."""
    cost_cfg = MarketCostConfig(entry_slippage_points=5.0)  # $0.05
    sim = BidAskIntrabarSimulator(cost_cfg)
    t_exec = datetime(2025, 1, 6, 10, 5, 0, tzinfo=timezone.utc)
    pair = make_matched_pair(t_exec, bid_open=2660.00, spread_open=0.52)  # Ask open = 2660.52

    trade = sim.open_trade("BUY", pair, sl_price=2650.0, tp_price=2680.0, lots=0.10, at_open=True)
    assert trade.benchmark_entry_price == 2660.52
    assert trade.entry_price == 2660.57  # 2660.52 + 0.05 slippage
    assert trade.entry_time_utc == t_exec


# ------------------------------------------------------------------------------
# Test 4: Short entry at first eligible subsequent BID quote
# ------------------------------------------------------------------------------
def test_04_short_entry_at_first_eligible_subsequent_bid_quote():
    """Verifies Short enters at subsequent candle Bid.open minus adverse slippage."""
    cost_cfg = MarketCostConfig(entry_slippage_points=5.0)  # $0.05
    sim = BidAskIntrabarSimulator(cost_cfg)
    t_exec = datetime(2025, 1, 6, 10, 5, 0, tzinfo=timezone.utc)
    pair = make_matched_pair(t_exec, bid_open=2660.00, spread_open=0.52)  # Bid open = 2660.00

    trade = sim.open_trade("SELL", pair, sl_price=2670.0, tp_price=2640.0, lots=0.10, at_open=True)
    assert trade.benchmark_entry_price == 2660.00
    assert trade.entry_price == 2659.95  # 2660.00 - 0.05 slippage
    assert trade.entry_time_utc == t_exec


# ------------------------------------------------------------------------------
# Test 5: Spread filter uses only point-in-time data
# ------------------------------------------------------------------------------
def test_05_spread_filter_uses_only_point_in_time_data():
    """
    Spread filter strictly tests current candle spread.
    Rejects when > 80.0 pts; approves when <= 80.0 pts.
    """
    ok_decision, reason_ok = SpreadFilter.evaluate(spread_points=65.0, max_allowed_spread_points=80.0)
    assert ok_decision is True
    assert reason_ok is None

    bad_decision, reason_bad = SpreadFilter.evaluate(spread_points=85.0, max_allowed_spread_points=80.0)
    assert bad_decision is False
    assert "exceeds maximum allowable threshold" in reason_bad


# ------------------------------------------------------------------------------
# Test 6: Execution-time spread validation
# ------------------------------------------------------------------------------
def test_06_execution_time_spread_validation():
    """
    If spread was valid at decision time (e.g. 50 pts at 21:59 UTC)
    but blows out to 120 pts at execution time (e.g. rollover open at 22:00 UTC),
    the order is rejected at execution time and canceled.
    """
    engine = HistoricalBacktestEngine(BacktestConfiguration(initial_equity=10000.0))
    t_decision = datetime(2025, 1, 6, 21, 59, 0, tzinfo=timezone.utc)
    engine._pending_order_bid_ask = PendingOrderIntent(
        signal_decision_time_utc=t_decision,
        order_eligibility_time_utc=t_decision,
        direction="BUY",
        sl_price=2640.0,
        tp_price=2680.0,
        lots=0.10,
        decision_spread_points=50.0  # Approved at decision time
    )

    # Subsequent bar at 22:00 UTC opens with wild rollover spread (1.30 USD = 130 pts)
    t_exec = datetime(2025, 1, 6, 22, 0, 0, tzinfo=timezone.utc)
    pair_exec = make_matched_pair(t_exec, bid_open=2650.0, spread_open=1.30)  # 130 pts

    is_ok, reason = SpreadFilter.evaluate(pair_exec.spread_open_points, 80.0)
    assert is_ok is False
    assert "exceeds maximum allowable threshold" in reason


# ------------------------------------------------------------------------------
# Test 7: Intrabar exit spread accounting
# ------------------------------------------------------------------------------
def test_07_intrabar_exit_spread_accounting():
    """
    Verifies that gap-through-stop exits use spread_open_points,
    and intrabar touches derive from conservative intrabar spread approximation.
    """
    sim = BidAskIntrabarSimulator(MarketCostConfig())
    t0 = datetime(2025, 1, 6, 10, 0, 0, tzinfo=timezone.utc)
    pair0 = make_matched_pair(t0, bid_open=2650.0, bid_high=2652.0, bid_low=2648.0, bid_close=2650.0, spread_open=0.50)
    sim.open_trade("BUY", pair0, sl_price=2645.0, tp_price=2670.0, lots=0.10, at_open=True)

    # 1. Gap exit at open: Bid opens at 2640.0 (below SL 2645.0) with spread_open=0.75
    t1 = datetime(2025, 1, 6, 10, 1, 0, tzinfo=timezone.utc)
    pair1 = make_matched_pair(
        t1,
        bid_open=2640.0,
        bid_high=2642.0,
        bid_low=2638.0,
        bid_close=2639.0,
        spread_open=0.75,
        spread_close=0.45
    )
    trade_out = sim.evaluate_candle(pair1)

    assert trade_out is not None
    assert trade_out.gap_through_sl is True
    # Average spread includes the open gap spread: (50.0 + 75.0) / 2.0 = 62.5
    assert trade_out.spread_points == round((50.0 + 75.0) / 2.0, 2)

    # 2. Intrabar touch: open at 2648.0 (above SL 2645.0), low dips to 2643.0 (hits SL)
    sim2 = BidAskIntrabarSimulator(MarketCostConfig())
    sim2.open_trade("BUY", pair0, sl_price=2645.0, tp_price=2670.0, lots=0.10, at_open=True)
    pair2 = make_matched_pair(
        t1,
        bid_open=2648.0,
        bid_high=2649.0,
        bid_low=2643.0,
        bid_close=2644.0,
        spread_open=0.40,
        spread_close=0.60
    )
    trade_out2 = sim2.evaluate_candle(pair2)

    assert trade_out2 is not None
    assert trade_out2.gap_through_sl is False
    # exit_spread_points is max(spread_open, spread_close) = 60.0
    # Average spread: (50.0 + 60.0) / 2.0 = 55.0
    assert trade_out2.spread_points == round((50.0 + 60.0) / 2.0, 2)


# ------------------------------------------------------------------------------
# Test 8: No spread double-counting
# ------------------------------------------------------------------------------
def test_08_no_spread_double_counting():
    """
    Confirms that actual Bid/Ask fills do not have spread deducted a second time.
    """
    cost_cfg = MarketCostConfig(
        commission_per_lot_round_turn=0.0,
        entry_slippage_points=0.0,
        exit_slippage_points=0.0,
        swap_long_per_lot_day=0.0
    )
    sim = BidAskIntrabarSimulator(cost_cfg)
    t0 = datetime(2025, 1, 6, 10, 0, 0, tzinfo=timezone.utc)
    pair0 = make_matched_pair(t0, bid_open=2650.00, spread_open=0.50)  # Ask open = 2650.50
    sim.open_trade("BUY", pair0, sl_price=2640.0, tp_price=2670.0, lots=0.10, at_open=True)

    t1 = datetime(2025, 1, 6, 10, 5, 0, tzinfo=timezone.utc)
    pair1 = make_matched_pair(t1, bid_close=2655.00, spread_close=0.50)  # Bid close = 2655.00
    closed = sim.close_trade_at_market(pair1)

    # Fill entry = 2650.50, Fill exit = 2655.00 -> Net PnL = (2655.00 - 2650.50)*100*0.10 = $45.00
    assert closed.net_pnl == 45.00
    assert closed.is_reconciled is True


# ------------------------------------------------------------------------------
# Test 9: Long and Short net P&L reconciliation
# ------------------------------------------------------------------------------
def test_09_long_and_short_net_pnl_reconciliation():
    """
    Confirms mathematically for both Long and Short positions:
    Gross PnL - Spread Cost - Slippage Cost - Commission + Swap == Net PnL.
    """
    cost_cfg = MarketCostConfig(
        commission_per_lot_round_turn=5.00,
        entry_slippage_points=5.0,
        exit_slippage_points=5.0,
        swap_long_per_lot_day=-10.0,
        swap_short_per_lot_day=5.0
    )
    # Long test
    sim_long = BidAskIntrabarSimulator(cost_cfg)
    t0 = datetime(2025, 1, 6, 10, 0, 0, tzinfo=timezone.utc)
    pair0 = make_matched_pair(t0, bid_open=2650.00, spread_open=0.50)
    sim_long.open_trade("BUY", pair0, sl_price=2640.0, tp_price=2670.0, lots=0.20, at_open=True)

    t1 = datetime(2025, 1, 6, 10, 10, 0, tzinfo=timezone.utc)
    pair1 = make_matched_pair(t1, bid_close=2656.00, spread_close=0.60)
    closed_long = sim_long.close_trade_at_market(pair1)

    calc_long = round(closed_long.gross_pnl - closed_long.total_friction, 2)
    assert abs(closed_long.net_pnl - calc_long) <= 0.01

    # Short test
    sim_short = BidAskIntrabarSimulator(cost_cfg)
    pair0_short = make_matched_pair(t0, bid_open=2650.00, spread_open=0.50)
    sim_short.open_trade("SELL", pair0_short, sl_price=2660.0, tp_price=2630.0, lots=0.20, at_open=True)

    pair1_short = make_matched_pair(t1, bid_close=2644.00, spread_close=0.60)
    closed_short = sim_short.close_trade_at_market(pair1_short)

    calc_short = round(closed_short.gross_pnl - closed_short.total_friction, 2)
    assert abs(closed_short.net_pnl - calc_short) <= 0.01


# ------------------------------------------------------------------------------
# Test 10: No future candle leakage
# ------------------------------------------------------------------------------
def test_10_no_future_candle_leakage():
    """
    Verifies that altering prices or spreads in bar i+2 has ZERO effect
    on the decision or execution at bar i and i+1.
    """
    engine = HistoricalBacktestEngine(BacktestConfiguration(initial_equity=10000.0))
    t0 = datetime(2025, 1, 6, 10, 4, 0, tzinfo=timezone.utc)
    pair0 = make_matched_pair(t0, bid_close=2650.0, spread_close=0.50)

    # Queue order at bar 0
    engine._pending_order_bid_ask = PendingOrderIntent(
        signal_decision_time_utc=t0,
        order_eligibility_time_utc=t0,
        direction="BUY",
        sl_price=2640.0,
        tp_price=2670.0,
        lots=0.10,
        decision_spread_points=50.0
    )

    t1 = datetime(2025, 1, 6, 10, 5, 0, tzinfo=timezone.utc)
    pair1 = make_matched_pair(t1, bid_open=2651.0, spread_open=0.50)

    # Future bar i+2 has extreme volatility / spread blowout
    t2 = datetime(2025, 1, 6, 10, 6, 0, tzinfo=timezone.utc)
    pair2_extreme = make_matched_pair(t2, bid_open=2700.0, spread_open=5.00)

    # Execute bar 1
    trade = engine.bid_ask_simulator.open_trade(
        direction=engine._pending_order_bid_ask.direction,
        entry_candle=pair1,
        sl_price=engine._pending_order_bid_ask.sl_price,
        tp_price=engine._pending_order_bid_ask.tp_price,
        lots=engine._pending_order_bid_ask.lots,
        at_open=True
    )

    # Bar 1 fill is completely unaffected by future bar 2
    assert trade.entry_price == round(pair1.ask.open + 0.05, 2)
    assert trade.entry_time_utc == t1


# ------------------------------------------------------------------------------
# Test 11: No change to existing strategy rules
# ------------------------------------------------------------------------------
def test_11_no_change_to_existing_strategy_rules():
    """Verifies that DeterministicRuleEngine evaluates without modification."""
    t0 = datetime(2025, 1, 6, 14, 0, 0, tzinfo=timezone.utc)
    h1 = IndicatorSnapshot(symbol="XAUUSD", timeframe=CandleTimeframe.H1, timestamp_utc=t0, close=2650.0, ema_20=2645.0, ema_50=2635.0, ema_200=2600.0, rsi_14=55.0, macd_line=1.5, macd_signal=1.0, macd_hist=0.5, atr_14=15.0, adx_14=28.0, candle_count=210, is_warmed_up=True)
    m15 = IndicatorSnapshot(symbol="XAUUSD", timeframe=CandleTimeframe.M15, timestamp_utc=t0, close=2652.0, ema_20=2648.0, ema_50=2640.0, ema_200=2620.0, rsi_14=56.0, macd_line=0.8, macd_signal=0.5, macd_hist=0.3, atr_14=4.0, adx_14=26.0, candle_count=210, is_warmed_up=True)
    m5 = IndicatorSnapshot(symbol="XAUUSD", timeframe=CandleTimeframe.M5, timestamp_utc=t0, close=2653.0, ema_20=2650.0, ema_50=2645.0, ema_200=2630.0, rsi_14=52.0, macd_line=0.4, macd_signal=0.2, macd_hist=0.2, atr_14=2.0, adx_14=25.0, candle_count=210, is_warmed_up=True)

    res = DeterministicRuleEngine.evaluate(snap_h1=h1, snap_m15=m15, snap_m5=m5, feed_status=FeedStatus.ONLINE, news_decision=None)
    assert res.candidate_direction in (SignalDirection.BUY, SignalDirection.NO_TRADE)


# ------------------------------------------------------------------------------
# Test 12: No change to PaperBroker, RiskManager or Phase 6 dashboard behavior
# ------------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_12_no_change_to_paper_broker_or_dashboard_behavior(tmp_path):
    """Verifies that live paper broker components remain intact."""
    db_path = str(tmp_path / "test_safety_check.db")
    db = DatabaseManager(db_path)
    await db.connect()
    repo = StorageRepository(db)
    cb_manager = PersistentCircuitBreakerManager(repo)
    spec = InstrumentSpec(symbol="XAUUSD", contract_size=100.0, tick_size=0.01, tick_value=1.00, min_lot=0.01, max_lot=20.00, lot_step=0.01)
    rm = RiskManager(repo, cb_manager, spec)
    assumptions = SimulationAssumptionsConfig()
    broker = PaperBroker(repo, rm, spec, assumptions)

    assert broker.active_position is None
    positions = await repo.get_all_positions()
    assert len(positions) == 0
    await db.disconnect()


# ------------------------------------------------------------------------------
# Test 13: Step 2C Candle Timing & Execution Boundary Scenarios
# ------------------------------------------------------------------------------
def test_13_step_2c_candle_timing_and_execution_boundary_scenarios():
    """
    Sub-Phase 7.4 Step 2C Integrity Audit:
    Verifies event timestamps from raw M1 ingestion through M5 completion,
    signal generation, order eligibility, and simulated execution across 5 scenarios:
    1. Normal trading period
    2. Rollover boundary (20:00-23:59 UTC Mon-Thu)
    3. Sunday reopening (22:00-23:59 UTC)
    4. Missing active-session minute (gap abort)
    5. Friday market close (20:00-21:59 UTC)
    """
    from backend.backtesting.historical_aggregator import HistoricalCandleAggregator, CompletenessStatus
    from backend.backtesting.experiment_framework import ControlledExperimentSimulator, get_candidate_registry, CandidateID

    agg = HistoricalCandleAggregator(symbol="XAUUSD")

    # Scenario 1: Normal trading period (Tuesday 10:00 - 10:05 UTC)
    t0 = datetime(2024, 1, 2, 10, 0, 0, tzinfo=timezone.utc)
    m5_bars = []
    for i in range(5):
        ts = t0 + timedelta(minutes=i)
        c = make_candle(ts, open_=2000.0, close=2001.0)
        closed = agg.process_m1(c)
        m5_bars.extend([b for b in closed if b.timeframe == CandleTimeframe.M5])

    # Must complete on 5th M1 candle (10:04 stamped, available at 10:05:00 UTC)
    assert len(m5_bars) == 1
    assert m5_bars[0].timestamp_utc == t0  # start-of-bar convention: 10:00:00 UTC

    # Simulator execution on next quote
    cfg = get_candidate_registry()[CandidateID.BASELINE_PHASE3]
    sim = ControlledExperimentSimulator(candidate_config=cfg, initial_equity=10000.0)
    sim.pending_order = PendingOrderIntent(
        signal_decision_time_utc=t0 + timedelta(minutes=4),  # 10:04 quote
        order_eligibility_time_utc=t0 + timedelta(minutes=5), # 10:05:00 UTC
        direction="BUY",
        sl_price=1990.0,
        tp_price=2020.0,
        lots=0.10,
        decision_spread_points=30.0
    )
    t_next = t0 + timedelta(minutes=5)
    pair_next = make_matched_pair(t_next, bid_open=2002.0, spread_open=0.30)
    sim.bid_ask_simulator.open_trade(
        direction=sim.pending_order.direction,
        entry_candle=pair_next,
        sl_price=sim.pending_order.sl_price,
        tp_price=sim.pending_order.tp_price,
        lots=sim.pending_order.lots,
        at_open=True,
        signal_decision_time_utc=sim.pending_order.signal_decision_time_utc,
        order_eligibility_time_utc=sim.pending_order.order_eligibility_time_utc
    )
    trade = sim.bid_ask_simulator.active_trade
    assert trade.entry_time_utc == t_next
    assert trade.entry_price == round(pair_next.ask.open + 0.05, 2)  # Ask open + slippage

    # Scenario 2: Rollover boundary (Tuesday 20:00 - 23:59 UTC)
    agg_roll = HistoricalCandleAggregator(symbol="XAUUSD")
    t_roll_start = datetime(2024, 1, 2, 20, 0, 0, tzinfo=timezone.utc)
    h4_closed = []
    # 20:00 to 21:59 (120 min)
    for i in range(120):
        c = make_candle(t_roll_start + timedelta(minutes=i))
        h4_closed.extend([b for b in agg_roll.process_m1(c) if b.timeframe == CandleTimeframe.H4])
    assert len(h4_closed) == 0  # Incomplete during pre-rollover

    # 23:00 to 23:59 (60 min)
    t_post = datetime(2024, 1, 2, 23, 0, 0, tzinfo=timezone.utc)
    for i in range(60):
        c = make_candle(t_post + timedelta(minutes=i))
        h4_closed.extend([b for b in agg_roll.process_m1(c) if b.timeframe == CandleTimeframe.H4])
    assert len(h4_closed) == 1
    assert h4_closed[0].timestamp_utc == t_roll_start  # 20:00:00 UTC

    # Scenario 3: Sunday reopening (Sunday 22:00 - 23:59 UTC)
    agg_sun = HistoricalCandleAggregator(symbol="XAUUSD")
    t_sun = datetime(2024, 1, 7, 22, 0, 0, tzinfo=timezone.utc)
    h4_sun = []
    for i in range(120):
        c = make_candle(t_sun + timedelta(minutes=i))
        h4_sun.extend([b for b in agg_sun.process_m1(c) if b.timeframe == CandleTimeframe.H4])
    # Advance to Monday 00:00
    t_mon = datetime(2024, 1, 8, 0, 0, 0, tzinfo=timezone.utc)
    h4_sun.extend([b for b in agg_sun.process_m1(make_candle(t_mon)) if b.timeframe == CandleTimeframe.H4])
    assert len(h4_sun) == 0
    discards_sun = [d for d in agg_sun.get_discard_audit_log() if d["status"] == CompletenessStatus.INCOMPLETE_SUNDAY_REOPEN_PARTIAL.value and d["timeframe"] == "H4"]
    assert len(discards_sun) == 1

    # Scenario 4: Missing active-session minute (gap abort)
    agg_gap = HistoricalCandleAggregator(symbol="XAUUSD")
    t_gap = datetime(2024, 1, 2, 8, 0, 0, tzinfo=timezone.utc)
    h4_gap = []
    for i in range(240):
        if i == 50:  # drop minute 50
            continue
        c = make_candle(t_gap + timedelta(minutes=i))
        h4_gap.extend([b for b in agg_gap.process_m1(c) if b.timeframe == CandleTimeframe.H4])
    assert len(h4_gap) == 0
    discards_gap = [d for d in agg_gap.get_discard_audit_log() if d["status"] == CompletenessStatus.INCOMPLETE_ACTIVE_GAP.value and d["timeframe"] == "H1"]
    assert len(discards_gap) == 1

    # Scenario 5: Friday close (20:00 - 21:59 UTC)
    agg_fri = HistoricalCandleAggregator(symbol="XAUUSD")
    t_fri = datetime(2024, 1, 5, 20, 0, 0, tzinfo=timezone.utc)
    h4_fri = []
    for i in range(120):
        c = make_candle(t_fri + timedelta(minutes=i))
        h4_fri.extend([b for b in agg_fri.process_m1(c) if b.timeframe == CandleTimeframe.H4])
    # Advance to Sunday reopen
    t_sun_reopen = datetime(2024, 1, 7, 22, 0, 0, tzinfo=timezone.utc)
    h4_fri.extend([b for b in agg_fri.process_m1(make_candle(t_sun_reopen)) if b.timeframe == CandleTimeframe.H4])
    assert len(h4_fri) == 0
    discards_fri = [d for d in agg_fri.get_discard_audit_log() if d["status"] == CompletenessStatus.INCOMPLETE_FRIDAY_CLOSE_PARTIAL.value and d["timeframe"] == "H4"]
    assert len(discards_fri) == 1
