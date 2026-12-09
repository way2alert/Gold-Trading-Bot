"""
Comprehensive Unit Test Suite for Sub-Phase 7.4 — Step 2 Execution Correction.
Project: XAUUSD AI TRADER v2.1
Mode: STRICTLY PAPER / HISTORICAL SIMULATION ONLY

Verifies the 15 specific execution requirements:
1. BUY intrabar stop execution (Bid <= SL -> fill = SL - 5 pts).
2. SELL intrabar stop execution (Ask >= SL -> fill = SL + 5 pts).
3. BUY gap-through stop execution (Bid open < SL -> fill = Bid open - 5 pts slip - 10 pts gap slip).
4. SELL gap-through stop execution (Ask open > SL -> fill = Ask open + 5 pts slip + 10 pts gap slip).
5. Exit slippage applied exactly once.
6. Gap slippage applied exactly once.
7. SL priority when both SL and TP occur in one candle (pessimistic collision).
8. Correct BID/ASK execution-side selection (BUY enters Ask, exits Bid; SELL enters Bid, exits Ask).
9. Spread and commission not double-counted (gross_pnl - total_friction == net_pnl).
10. PaperBroker tick-jump handling (penetration vs genuine gap).
11. Missing previous quote handling (_last_quote is None).
12. Stale feed execution lockout.
13. Emergency halt preservation (drawdown breach and circuit breakers).
14. Historical and PaperBroker execution consistency (bit-for-bit mathematical alignment).
15. Regression tests for Step 1 Convention B Ask-anchored SELL stop and friction-adjusted sizing.
"""
import pytest
import asyncio
from datetime import datetime, timezone, timedelta

from backend.config.instrument_specs import InstrumentSpec
from backend.config.simulation_assumptions import SimulationAssumptionsConfig
from backend.core.types import PriceQuote, FeedStatus, Candle, CandleTimeframe
from backend.storage.database import DatabaseManager
from backend.storage.repository import StorageRepository
from backend.storage.models import ExitReason, PositionStatus
from backend.risk.circuit_breaker import PersistentCircuitBreakerManager
from backend.risk.manager import RiskManager
from backend.broker.schemas import OrderIntent
from backend.broker.paper_broker import PaperBroker
from backend.strategy.schemas import SignalDecision, SignalDirection
from backend.strategy.deterministic import DeterministicRuleEngine
from backend.indicators.schemas import IndicatorSnapshot
from backend.risk.sizing import SimulationSizingModel
from backend.risk.schemas import SizingRejectionReason
from backend.backtesting.bid_ask_model import (
    MatchedBidAskCandle,
    MarketCostConfig,
    BidAskIntrabarSimulator,
)


@pytest.fixture
async def execution_env(tmp_path):
    """Sets up an isolated database, repository, risk manager, and PaperBroker."""
    db_file = str(tmp_path / "test_exec_step2.db")
    db = DatabaseManager(db_file)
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
    assumptions = SimulationAssumptionsConfig(
        SIMULATION_SPREAD_POINTS=30.0,
        SIMULATION_SLIPPAGE_POINTS=5.0,
        SIMULATION_EXIT_SLIPPAGE_POINTS=5.0,
        SIMULATION_GAP_SLIPPAGE_POINTS=10.0,
        SIMULATION_GAP_THRESHOLD_POINTS=20.0,
        SIMULATION_COMMISSION_PER_LOT=5.00
    )
    broker = PaperBroker(repo, rm, spec, assumptions)
    yield broker, repo, rm, spec, assumptions
    await db.disconnect()


def make_quote(
    bid: float = 2650.00,
    ask: float = 2650.30,
    ts: datetime = None,
    is_stale: bool = False,
    status: FeedStatus = FeedStatus.ONLINE
) -> PriceQuote:
    ts_utc = ts or datetime.now(timezone.utc)
    return PriceQuote(
        symbol="XAUUSD",
        bid=bid,
        ask=ask,
        timestamp_utc=ts_utc,
        provider_timestamp_utc=ts_utc,
        source="canonical_test",
        feed_status=status,
        is_stale=is_stale
    )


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
    spread_open: float = 0.30,
    spread_close: float = 0.30,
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


def make_intent(direction: str, entry: float, sl: float, tp: float, lots: float = 0.10, idemp: str = "idemp-01") -> OrderIntent:
    now_utc = datetime.now(timezone.utc)
    sig_dir = SignalDirection.BUY if direction == "BUY" else SignalDirection.SELL
    decision = SignalDecision(
        decision_id=f"dec-{idemp}",
        timestamp_utc=now_utc,
        symbol="XAUUSD",
        final_direction=sig_dir,
        candidate_direction=sig_dir,
        feed_status=FeedStatus.ONLINE,
        idempotency_key=f"sig_{idemp}"
    )
    return OrderIntent(
        signal_decision=decision,
        direction=direction,
        approved_lots=lots,
        entry_price=entry,
        sl_price=sl,
        tp_price=tp,
        idempotency_key=idemp
    )


# ==============================================================================
# REQUIREMENT 1: BUY INTRABAR STOP EXECUTION (Bid <= SL -> fill = SL - 5 pts)
# ==============================================================================
@pytest.mark.asyncio
async def test_01_buy_intrabar_stop_execution(execution_env):
    """
    1. BUY intrabar stop:
    - In simulator: low touches SL, open is inside bracket -> fill = SL - 0.05
    - In PaperBroker: quote touches SL within gap threshold -> fill = SL - 0.05
    """
    broker, _, _, _, _ = execution_env
    # 1A. PaperBroker Test
    q_entry = make_quote(bid=2650.00, ask=2650.30)
    intent = make_intent("BUY", entry=2650.30, sl=2645.00, tp=2660.00, lots=0.10, idemp="req-01")
    await broker.open_position(intent, q_entry)

    # Intrabar touch: quote bid exactly hits 2645.00
    q_exit = make_quote(bid=2645.00, ask=2645.30)
    res = await broker.update_price(q_exit)
    assert res is not None
    assert res.exit_reason == ExitReason.STOP_LOSS
    assert res.exit_price == 2644.95  # 2645.00 - 0.05 exit slippage

    # 1B. Simulator Test
    cost_cfg = MarketCostConfig(entry_slippage_points=5.0, exit_slippage_points=5.0, gap_slippage_points=10.0)
    sim = BidAskIntrabarSimulator(cost_cfg)
    t0 = datetime(2025, 1, 15, 10, 0, tzinfo=timezone.utc)
    pair0 = make_matched_pair(t0, bid_open=2650.00, spread_open=0.30)
    sim.open_trade("BUY", pair0, sl_price=2645.00, tp_price=2660.00, lots=0.10)

    t1 = datetime(2025, 1, 15, 10, 1, tzinfo=timezone.utc)
    # Candle open 2647.00 (inside bracket), low 2645.00 (touches SL)
    pair1 = make_matched_pair(t1, bid_open=2647.00, bid_high=2648.00, bid_low=2645.00, bid_close=2646.00)
    trade = sim.evaluate_candle(pair1)
    assert trade is not None
    assert trade.exit_reason == "STOP_LOSS"
    assert trade.gap_through_sl is False
    assert trade.exit_price == 2644.95  # SL 2645.00 - 0.05 exit slippage


# ==============================================================================
# REQUIREMENT 2: SELL INTRABAR STOP EXECUTION (Ask >= SL -> fill = SL + 5 pts)
# ==============================================================================
@pytest.mark.asyncio
async def test_02_sell_intrabar_stop_execution(execution_env):
    """
    2. SELL intrabar stop:
    - In simulator: high touches SL, open is inside bracket -> fill = SL + 0.05
    - In PaperBroker: quote touches SL within gap threshold -> fill = SL + 0.05
    """
    broker, _, _, _, _ = execution_env
    # 2A. PaperBroker Test
    q_entry = make_quote(bid=2650.00, ask=2650.30)
    intent = make_intent("SELL", entry=2650.00, sl=2655.00, tp=2640.00, lots=0.10, idemp="req-02")
    await broker.open_position(intent, q_entry)

    # Intrabar touch: quote ask touches 2655.00
    q_exit = make_quote(bid=2654.70, ask=2655.00)
    res = await broker.update_price(q_exit)
    assert res is not None
    assert res.exit_reason == ExitReason.STOP_LOSS
    assert res.exit_price == 2655.05  # 2655.00 + 0.05 exit slippage

    # 2B. Simulator Test
    cost_cfg = MarketCostConfig(entry_slippage_points=5.0, exit_slippage_points=5.0, gap_slippage_points=10.0)
    sim = BidAskIntrabarSimulator(cost_cfg)
    t0 = datetime(2025, 1, 15, 10, 0, tzinfo=timezone.utc)
    pair0 = make_matched_pair(t0, bid_open=2650.00, spread_open=0.30)
    sim.open_trade("SELL", pair0, sl_price=2655.00, tp_price=2640.00, lots=0.10)

    t1 = datetime(2025, 1, 15, 10, 1, tzinfo=timezone.utc)
    # Ask open 2653.00 (inside bracket), Ask high 2655.00 (touches SL)
    # Bid open = 2652.70, high = 2654.70 -> Ask open = 2653.00, high = 2655.00
    pair1 = make_matched_pair(t1, bid_open=2652.70, bid_high=2654.70, bid_low=2651.00, bid_close=2652.00, spread_open=0.30, spread_close=0.30)
    trade = sim.evaluate_candle(pair1)
    assert trade is not None
    assert trade.exit_reason == "STOP_LOSS"
    assert trade.gap_through_sl is False
    assert trade.exit_price == 2655.05  # SL 2655.00 + 0.05 exit slippage


# ==============================================================================
# REQUIREMENT 3: BUY GAP-THROUGH STOP EXECUTION (Bid open < SL -> fill = Bid open - 5 pts slip - 10 pts gap slip)
# ==============================================================================
@pytest.mark.asyncio
async def test_03_buy_gap_through_stop_execution(execution_env):
    """
    3. BUY gap-through:
    - In simulator: bar open < SL -> fill = Bid open - 0.05 - 0.10
    - In PaperBroker: quote penetration >= 0.20 -> fill = quote.bid - 0.05 - 0.10
    """
    broker, _, _, _, _ = execution_env
    # 3A. PaperBroker Test
    q_entry = make_quote(bid=2650.00, ask=2650.30)
    intent = make_intent("BUY", entry=2650.30, sl=2645.00, tp=2660.00, lots=0.10, idemp="req-03")
    await broker.open_position(intent, q_entry)

    # Price jumps through SL to 2640.00 (penetration $5.00 >= $0.20 threshold)
    q_exit = make_quote(bid=2640.00, ask=2640.30)
    res = await broker.update_price(q_exit)
    assert res is not None
    assert res.exit_reason == ExitReason.STOP_LOSS
    # 2640.00 - 0.05 (exit slip) - 0.10 (gap slip) = 2639.85
    assert res.exit_price == 2639.85

    # 3B. Simulator Test
    cost_cfg = MarketCostConfig(entry_slippage_points=5.0, exit_slippage_points=5.0, gap_slippage_points=10.0)
    sim = BidAskIntrabarSimulator(cost_cfg)
    t0 = datetime(2025, 1, 15, 10, 0, tzinfo=timezone.utc)
    pair0 = make_matched_pair(t0, bid_open=2650.00, spread_open=0.30)
    sim.open_trade("BUY", pair0, sl_price=2645.00, tp_price=2660.00, lots=0.10)

    t1 = datetime(2025, 1, 15, 10, 1, tzinfo=timezone.utc)
    # Sunday gap or sudden news: Bid open 2640.00 < SL 2645.00
    pair1 = make_matched_pair(t1, bid_open=2640.00, bid_high=2641.00, bid_low=2638.00, bid_close=2639.00)
    trade = sim.evaluate_candle(pair1)
    assert trade is not None
    assert trade.exit_reason == "STOP_LOSS"
    assert trade.gap_through_sl is True
    assert trade.exit_price == 2639.85  # 2640.00 - 0.05 - 0.10 = 2639.85


# ==============================================================================
# REQUIREMENT 4: SELL GAP-THROUGH STOP EXECUTION (Ask open > SL -> fill = Ask open + 5 pts slip + 10 pts gap slip)
# ==============================================================================
@pytest.mark.asyncio
async def test_04_sell_gap_through_stop_execution(execution_env):
    """
    4. SELL gap-through:
    - In simulator: bar Ask open > SL -> fill = Ask open + 0.05 + 0.10
    - In PaperBroker: quote penetration >= 0.20 -> fill = quote.ask + 0.05 + 0.10
    """
    broker, _, _, _, _ = execution_env
    # 4A. PaperBroker Test
    q_entry = make_quote(bid=2650.00, ask=2650.30)
    intent = make_intent("SELL", entry=2650.00, sl=2655.00, tp=2640.00, lots=0.10, idemp="req-04")
    await broker.open_position(intent, q_entry)

    # Price jumps through SL to 2660.00 (penetration $5.00 >= $0.20 threshold)
    q_exit = make_quote(bid=2659.70, ask=2660.00)
    res = await broker.update_price(q_exit)
    assert res is not None
    assert res.exit_reason == ExitReason.STOP_LOSS
    # 2660.00 + 0.05 (exit slip) + 0.10 (gap slip) = 2660.15
    assert res.exit_price == 2660.15

    # 4B. Simulator Test
    cost_cfg = MarketCostConfig(entry_slippage_points=5.0, exit_slippage_points=5.0, gap_slippage_points=10.0)
    sim = BidAskIntrabarSimulator(cost_cfg)
    t0 = datetime(2025, 1, 15, 10, 0, tzinfo=timezone.utc)
    pair0 = make_matched_pair(t0, bid_open=2650.00, spread_open=0.30)
    sim.open_trade("SELL", pair0, sl_price=2655.00, tp_price=2640.00, lots=0.10)

    t1 = datetime(2025, 1, 15, 10, 1, tzinfo=timezone.utc)
    # Ask open 2660.00 > SL 2655.00
    pair1 = make_matched_pair(t1, bid_open=2659.70, bid_high=2662.00, bid_low=2659.00, bid_close=2661.00, spread_open=0.30)
    trade = sim.evaluate_candle(pair1)
    assert trade is not None
    assert trade.exit_reason == "STOP_LOSS"
    assert trade.gap_through_sl is True
    assert trade.exit_price == 2660.15  # 2660.00 + 0.05 + 0.10 = 2660.15


# ==============================================================================
# REQUIREMENT 5: EXIT SLIPPAGE APPLIED EXACTLY ONCE
# ==============================================================================
def test_05_exit_slippage_applied_exactly_once():
    """Verify that regular exit slippage is applied exactly once in trade finalization."""
    cost_cfg = MarketCostConfig(entry_slippage_points=5.0, exit_slippage_points=5.0, gap_slippage_points=10.0)
    sim = BidAskIntrabarSimulator(cost_cfg)
    t0 = datetime(2025, 1, 15, 10, 0, tzinfo=timezone.utc)
    pair0 = make_matched_pair(t0, bid_open=2650.00, spread_open=0.30)
    sim.open_trade("BUY", pair0, sl_price=2645.00, tp_price=2660.00, lots=0.10)

    t1 = datetime(2025, 1, 15, 10, 1, tzinfo=timezone.utc)
    pair1 = make_matched_pair(t1, bid_open=2647.00, bid_high=2648.00, bid_low=2645.00, bid_close=2646.00)
    trade = sim.evaluate_candle(pair1)
    assert trade is not None
    # Round-turn slippage points: 5.0 (entry) + 5.0 (exit) = 10.0
    assert trade.slippage_points == 10.0
    # Price difference from SL must be exactly 0.05
    assert round(trade.sl_price - trade.exit_price, 2) == 0.05
    # Slippage cost must equal total slippage points * tick_value * lots
    # (5.0 entry + 5.0 exit = 10.0 points = $0.10/oz * 10 oz = $1.00)
    assert trade.slippage_cost == 1.00


# ==============================================================================
# REQUIREMENT 6: GAP SLIPPAGE APPLIED EXACTLY ONCE
# ==============================================================================
def test_06_gap_slippage_applied_exactly_once():
    """Verify that gap slippage penalty is added exactly once on gap-through."""
    cost_cfg = MarketCostConfig(entry_slippage_points=5.0, exit_slippage_points=5.0, gap_slippage_points=10.0)
    sim = BidAskIntrabarSimulator(cost_cfg)
    t0 = datetime(2025, 1, 15, 10, 0, tzinfo=timezone.utc)
    pair0 = make_matched_pair(t0, bid_open=2650.00, spread_open=0.30)
    sim.open_trade("BUY", pair0, sl_price=2645.00, tp_price=2660.00, lots=0.10)

    t1 = datetime(2025, 1, 15, 10, 1, tzinfo=timezone.utc)
    # Gapped to 2640.00
    pair1 = make_matched_pair(t1, bid_open=2640.00, bid_high=2641.00, bid_low=2638.00, bid_close=2639.00)
    trade = sim.evaluate_candle(pair1)
    assert trade is not None
    # Total round-turn slippage points = 5.0 (entry) + 5.0 (exit) + 10.0 (gap) = 20.0 points
    assert trade.slippage_points == 20.0
    # Price difference from open must be exactly 0.05 + 0.10 = 0.15
    assert round(pair1.bid.open - trade.exit_price, 2) == 0.15
    # Total slippage cost: (5.0 entry + 15.0 exit = 20.0 pts = $0.20/oz * 10 oz = $2.00)
    assert trade.slippage_cost == 2.00


# ==============================================================================
# REQUIREMENT 7: SL PRIORITY IN SAME CANDLE (PESSIMISTIC COLLISION)
# ==============================================================================
def test_07_pessimistic_sl_tp_collision():
    """Verify that when both SL and TP boundaries are reached in the same candle, SL takes precedence."""
    cost_cfg = MarketCostConfig()
    sim = BidAskIntrabarSimulator(cost_cfg)
    t0 = datetime(2025, 1, 15, 10, 0, tzinfo=timezone.utc)
    pair0 = make_matched_pair(t0, bid_open=2650.00, spread_open=0.30)
    sim.open_trade("BUY", pair0, sl_price=2645.00, tp_price=2660.00, lots=0.10)

    t1 = datetime(2025, 1, 15, 10, 1, tzinfo=timezone.utc)
    # Extreme bar: low breaches SL (2644.00 <= 2645.00) and high breaches TP (2665.00 >= 2660.00)
    extreme_pair = make_matched_pair(t1, bid_open=2650.00, bid_high=2665.00, bid_low=2644.00, bid_close=2655.00)
    trade = sim.evaluate_candle(extreme_pair)

    assert trade is not None
    assert trade.exit_reason == "STOP_LOSS"
    assert trade.pessimistic_sl_tp_collision is True
    assert trade.exit_price < 2650.00


# ==============================================================================
# REQUIREMENT 8: CORRECT BID/ASK EXECUTION-SIDE SELECTION
# ==============================================================================
def test_08_correct_bid_ask_execution_side_selection():
    """
    Verify side selection:
    - Long enters at Ask + entry slippage, exits at Bid - exit slippage.
    - Short enters at Bid - entry slippage, exits at Ask + exit slippage.
    """
    cost_cfg = MarketCostConfig(entry_slippage_points=5.0, exit_slippage_points=5.0)
    sim = BidAskIntrabarSimulator(cost_cfg)

    # Long trade
    t0 = datetime(2025, 1, 15, 10, 0, tzinfo=timezone.utc)
    pair0 = make_matched_pair(t0, bid_open=2650.00, spread_open=0.40)  # Ask open = 2650.40
    long_trade = sim.open_trade("BUY", pair0, sl_price=2645.00, tp_price=2660.00, lots=0.10)
    # Long enters at Ask open (2650.40) + slippage (0.05) = 2650.45
    assert long_trade.entry_price == 2650.45
    assert long_trade.benchmark_entry_price == 2650.40

    # Short trade
    sim_short = BidAskIntrabarSimulator(cost_cfg)
    short_trade = sim_short.open_trade("SELL", pair0, sl_price=2655.00, tp_price=2640.00, lots=0.10)
    # Short enters at Bid open (2650.00) - slippage (0.05) = 2649.95
    assert short_trade.entry_price == 2649.95
    assert short_trade.benchmark_entry_price == 2650.00


# ==============================================================================
# REQUIREMENT 9: SPREAD AND COMMISSION NOT DOUBLE-COUNTED
# ==============================================================================
def test_09_spread_and_commission_not_double_counted():
    """
    Verify mathematical reconciliation:
    Gross PnL - Total Friction == Net PnL.
    Total Friction = Spread Cost + Slippage Cost + Commission - Swap.
    """
    cost_cfg = MarketCostConfig(
        commission_per_lot_round_turn=5.00,
        entry_slippage_points=5.0,
        exit_slippage_points=5.0,
        gap_slippage_points=10.0
    )
    sim = BidAskIntrabarSimulator(cost_cfg)
    t0 = datetime(2025, 1, 15, 10, 0, tzinfo=timezone.utc)
    pair0 = make_matched_pair(t0, bid_open=2650.00, spread_open=0.30)
    sim.open_trade("BUY", pair0, sl_price=2645.00, tp_price=2660.00, lots=0.10)

    t1 = datetime(2025, 1, 15, 10, 1, tzinfo=timezone.utc)
    pair1 = make_matched_pair(t1, bid_open=2647.00, bid_high=2648.00, bid_low=2645.00, bid_close=2646.00, spread_open=0.30, spread_close=0.30)
    trade = sim.evaluate_candle(pair1)

    assert trade is not None
    # Check that gross - friction == net
    calculated_net = round(trade.gross_pnl - trade.total_friction, 2)
    assert trade.net_pnl == calculated_net
    # Commission on 0.10 lots = $0.50
    assert trade.commission == 0.50


# ==============================================================================
# REQUIREMENT 10: PAPERBROKER TICK-JUMP HANDLING (PENETRATION VS GENUINE GAP)
# ==============================================================================
@pytest.mark.asyncio
async def test_10_paper_broker_tick_jump_handling(execution_env):
    """
    Verify PaperBroker distinguishes small tick penetration from genuine gap-through:
    - Case A: Small penetration (e.g. 0.10 < 0.20 threshold) -> intrabar touch (exit slippage only)
    - Case B: Large penetration (e.g. 0.35 >= 0.20 threshold) -> gap-through (exit + gap slippage)
    - Case C: Time gap >= 10s across SL -> gap-through
    """
    broker, repo, rm, _, _ = execution_env

    # Case A: Small penetration
    q0 = make_quote(bid=2650.00, ask=2650.30)
    intent_a = make_intent("BUY", entry=2650.30, sl=2645.00, tp=2660.00, idemp="req-10-a")
    await broker.open_position(intent_a, q0)
    # Drops to 2644.90 (penetration = 0.10 < 0.20 threshold, 1 second later)
    q_small = make_quote(bid=2644.90, ask=2645.20, ts=q0.timestamp_utc + timedelta(seconds=1))
    res_a = await broker.update_price(q_small)
    assert res_a is not None
    # Option A: Executed at contractual SL (2645.00) - 0.05 exit slippage = 2644.95
    assert res_a.exit_price == 2644.95

    # Case B: Large penetration
    intent_b = make_intent("BUY", entry=2650.30, sl=2645.00, tp=2660.00, idemp="req-10-b")
    await broker.open_position(intent_b, q0)
    # Jumps to 2644.50 (penetration = 0.50 >= 0.20 threshold, 1 second later)
    q_large = make_quote(bid=2644.50, ask=2644.80, ts=q0.timestamp_utc + timedelta(seconds=1))
    res_b = await broker.update_price(q_large)
    assert res_b is not None
    # Executed at 2644.50 - 0.05 - 0.10 = 2644.35
    assert res_b.exit_price == 2644.35

    # Case C: Time gap >= 10s jumping across SL
    # Reset breakers and daily metrics before Case C so 2-consecutive-loss pause does not block
    await rm.circuit_breakers.reset_all()
    today_str = q0.timestamp_utc.strftime("%Y-%m-%d")
    m = await repo.get_or_create_daily_metrics(today_str, 10000.0)
    m.consecutive_losses = 0
    m.trades_count = 0
    m.realized_pnl = 0.0
    m.peak_drawdown_pct = 0.0
    m.is_halted = False
    await repo.save_daily_metrics(m)

    intent_c = make_intent("BUY", entry=2650.30, sl=2645.00, tp=2660.00, idemp="req-10-c")
    await broker.open_position(intent_c, q0)
    # Quote at 2644.95 (penetration 0.05 < 0.20), but timestamp is 15 seconds later!
    q_time_gap = make_quote(bid=2644.95, ask=2645.25, ts=q0.timestamp_utc + timedelta(seconds=15))
    res_c = await broker.update_price(q_time_gap)
    assert res_c is not None
    # Because of >= 10s time gap across SL, classified as gap-through: 2644.95 - 0.05 - 0.10 = 2644.80
    assert res_c.exit_price == 2644.80


# ==============================================================================
# REQUIREMENT 11: MISSING PREVIOUS QUOTE HANDLING (_last_quote is None)
# ==============================================================================
@pytest.mark.asyncio
async def test_11_missing_previous_quote_handling(execution_env):
    """Verify that incoming quote on boot when _last_quote is None processes cleanly without error."""
    broker, _, _, _, _ = execution_env
    # Directly set active position as if restored on startup
    now_utc = datetime.now(timezone.utc)
    from backend.storage.models import PaperPositionRecord
    pos = PaperPositionRecord(
        position_id="restored-pos",
        symbol="XAUUSD",
        direction="BUY",
        lots=0.10,
        entry_price=2650.35,
        sl_price=2645.00,
        tp_price=2660.00,
        spread_at_open_points=30.0,
        slippage_at_open_points=5.0,
        commission=0.50,
        swap=0.0,
        status=PositionStatus.OPEN,
        opened_at_utc=now_utc,
        idempotency_key="restored-key",
        is_simulation_only=True
    )
    broker._active_position = pos
    assert broker._last_quote is None

    # First quote arrives touching SL
    first_quote = make_quote(bid=2645.00, ask=2645.30)
    close_res = await broker.update_price(first_quote)
    assert close_res is not None
    assert close_res.exit_price == 2644.95  # 2645.00 - 0.05 exit slippage
    assert broker.active_position is None


# ==============================================================================
# REQUIREMENT 12: STALE FEED EXECUTION LOCKOUT
# ==============================================================================
@pytest.mark.asyncio
async def test_12_stale_feed_execution_lockout(execution_env):
    """Verify that stale quotes or offline feeds strictly refuse order fills and SL/TP exits."""
    broker, _, _, _, _ = execution_env

    # 1. Order open refusal on stale quote
    stale_quote = make_quote(is_stale=True, status=FeedStatus.STALE)
    intent = make_intent("BUY", entry=2650.30, sl=2645.00, tp=2660.00, idemp="req-12")
    res_open = await broker.open_position(intent, stale_quote)
    assert res_open.success is False
    assert "Cannot execute on stale quotes" in res_open.message

    # 2. SL exit refusal on stale quote
    online_quote = make_quote(bid=2650.00, ask=2650.30)
    await broker.open_position(intent, online_quote)
    assert broker.active_position is not None

    # Price drops below SL, but quote is stale!
    stale_sl_quote = make_quote(bid=2640.00, ask=2640.30, is_stale=True, status=FeedStatus.STALE)
    res_exit = await broker.update_price(stale_sl_quote)
    assert res_exit is None
    assert broker.active_position is not None  # Position protected from spurious fills on stale feed


# ==============================================================================
# REQUIREMENT 13: EMERGENCY HALT PRESERVATION
# ==============================================================================
@pytest.mark.asyncio
async def test_13_emergency_halt_preservation(execution_env):
    """
    Verify emergency halt mechanisms:
    - Equity drawdown breach triggers emergency stop with adverse exit slippage.
    - Tripped circuit breaker blocks new trade entries.
    Uses a <=0.5%-compliant per-trade risk trade (0.09 lots, $5 SL = $49.05 <= $49.33 budget on $9,865 compounded equity)
    combined with prior realized daily loss (-$135.00) so an adverse move before SL crosses the 1.5% ($150) daily limit.
    """
    broker, repo, rm, _, _ = execution_env
    now_utc = datetime.now(timezone.utc)
    today_str = now_utc.strftime("%Y-%m-%d")

    # Seed prior daily realized loss of -$135.00 (1.35% < 1.5% limit; remaining daily loss buffer = $15.00)
    # Compounded equity = $9,865.00 -> 0.5% per-trade budget = $49.325
    metrics = await repo.get_or_create_daily_metrics(today_str, starting_equity=10000.0)
    metrics.realized_pnl = -135.00
    await repo.save_daily_metrics(metrics)

    # 1. Open compliant <=0.5% trade: BUY 0.09 lots @ Ask 2650.30 (fill 2650.35), SL=2645.00 -> $49.05 risk (0.497% <= 0.5%)
    q0 = make_quote(bid=2650.00, ask=2650.30)
    intent = make_intent("BUY", entry=2650.30, sl=2645.00, tp=2700.00, lots=0.09, idemp="req-13")
    open_res = await broker.open_position(intent, q0)
    assert open_res.success is True
    assert open_res.position.lots == 0.09

    # Ingest severe drop above SL (bid 2648.00 > SL 2645.00):
    # Unrealized = (2648.00 - 2650.35) * 100 * 0.09 = -$21.15 (-$0.45 comm)
    # Combined daily = -$135.00 - $21.15 - $0.45 = -$156.60 (> $150.00 / 1.5% limit!)
    q_crash = make_quote(bid=2648.00, ask=2648.30)
    res = await broker.update_price(q_crash)
    assert res is not None
    assert res.exit_reason == ExitReason.EMERGENCY_STOP
    # Emergency liquidation includes adverse exit slippage: 2648.00 - 0.05 = 2647.95
    assert res.exit_price == 2647.95

    # 2. Verify circuit breaker automatically tripped and blocks new entry
    is_tripped, trip_reason = await rm.circuit_breakers.is_tripped()
    assert is_tripped is True
    assert "Daily loss limit" in trip_reason or "DAILY_LOSS_LIMIT" in trip_reason

    intent2 = make_intent("BUY", entry=2650.30, sl=2645.00, tp=2660.00, lots=0.09, idemp="req-13-blocked")
    res_blocked = await broker.open_position(intent2, q0)
    assert res_blocked.success is False
    assert "Safety circuit breaker active" in res_blocked.message or "is halted" in res_blocked.message


# ==============================================================================
# REQUIREMENT 14: HISTORICAL & PAPER BROKER EXECUTION CONSISTENCY
# ==============================================================================
@pytest.mark.asyncio
async def test_14_historical_and_paper_broker_consistency(execution_env):
    """
    Verify mathematical bit-for-bit alignment between Historical Simulator and PaperBroker:
    - BUY intrabar fill price matches exactly.
    - SELL intrabar fill price matches exactly.
    - BUY gap fill price matches exactly.
    - SELL gap fill price matches exactly.
    """
    broker, repo, rm, _, _ = execution_env
    cost_cfg = MarketCostConfig(entry_slippage_points=5.0, exit_slippage_points=5.0, gap_slippage_points=10.0)

    async def reset_env():
        await rm.circuit_breakers.reset_all()
        today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        m = await repo.get_or_create_daily_metrics(today_str, 10000.0)
        m.consecutive_losses = 0
        m.trades_count = 0
        m.realized_pnl = 0.0
        m.peak_drawdown_pct = 0.0
        m.is_halted = False
        await repo.save_daily_metrics(m)

    # Scenario 1: BUY Intrabar
    # PaperBroker
    q0 = make_quote(bid=2650.00, ask=2650.30)
    intent1 = make_intent("BUY", entry=2650.30, sl=2645.00, tp=2660.00, idemp="cons-1")
    await broker.open_position(intent1, q0)
    res_pb1 = await broker.update_price(make_quote(bid=2645.00, ask=2645.30))
    # Simulator
    sim1 = BidAskIntrabarSimulator(cost_cfg)
    t0 = datetime(2025, 1, 15, 10, 0, tzinfo=timezone.utc)
    sim1.open_trade("BUY", make_matched_pair(t0, bid_open=2650.00), sl_price=2645.00, tp_price=2660.00, lots=0.10)
    trade_sim1 = sim1.evaluate_candle(make_matched_pair(t0 + timedelta(minutes=1), bid_open=2647.00, bid_low=2645.00))
    assert res_pb1.exit_price == trade_sim1.exit_price == 2644.95

    # Scenario 2: SELL Intrabar
    await reset_env()
    intent2 = make_intent("SELL", entry=2650.00, sl=2655.00, tp=2640.00, idemp="cons-2")
    await broker.open_position(intent2, q0)
    res_pb2 = await broker.update_price(make_quote(bid=2654.70, ask=2655.00))
    # Simulator
    sim2 = BidAskIntrabarSimulator(cost_cfg)
    sim2.open_trade("SELL", make_matched_pair(t0, bid_open=2650.00), sl_price=2655.00, tp_price=2640.00, lots=0.10)
    trade_sim2 = sim2.evaluate_candle(make_matched_pair(t0 + timedelta(minutes=1), bid_open=2653.00, bid_high=2654.70, spread_open=0.30))
    assert res_pb2.exit_price == trade_sim2.exit_price == 2655.05

    # Scenario 3: BUY Gap-Through
    await reset_env()
    intent3 = make_intent("BUY", entry=2650.30, sl=2645.00, tp=2660.00, idemp="cons-3")
    await broker.open_position(intent3, q0)
    res_pb3 = await broker.update_price(make_quote(bid=2640.00, ask=2640.30))
    # Simulator
    sim3 = BidAskIntrabarSimulator(cost_cfg)
    sim3.open_trade("BUY", make_matched_pair(t0, bid_open=2650.00), sl_price=2645.00, tp_price=2660.00, lots=0.10)
    trade_sim3 = sim3.evaluate_candle(make_matched_pair(t0 + timedelta(minutes=1), bid_open=2640.00, bid_high=2641.00, bid_low=2638.00, bid_close=2639.00))
    assert res_pb3.exit_price == trade_sim3.exit_price == 2639.85

    # Scenario 4: SELL Gap-Through
    await reset_env()
    intent4 = make_intent("SELL", entry=2650.00, sl=2655.00, tp=2640.00, idemp="cons-4")
    await broker.open_position(intent4, q0)
    res_pb4 = await broker.update_price(make_quote(bid=2659.70, ask=2660.00))
    # Simulator
    sim4 = BidAskIntrabarSimulator(cost_cfg)
    sim4.open_trade("SELL", make_matched_pair(t0, bid_open=2650.00), sl_price=2655.00, tp_price=2640.00, lots=0.10)
    trade_sim4 = sim4.evaluate_candle(make_matched_pair(t0 + timedelta(minutes=1), bid_open=2659.70, bid_high=2662.00, bid_low=2659.00, bid_close=2661.00, spread_open=0.30))
    assert res_pb4.exit_price == trade_sim4.exit_price == 2660.15


# ==============================================================================
# REQUIREMENT 15: REGRESSION TESTS FOR STEP 1 CONVENTION B & SIZING
# ==============================================================================
def make_ind_snapshot(
    timeframe: CandleTimeframe,
    close: float,
    ema_20: float = 2650.0,
    ema_50: float = 2640.0,
    ema_200: float = 2600.0,
    rsi_14: float = 55.0,
    macd_line: float = 1.5,
    macd_signal: float = 1.0,
    macd_hist: float = 0.5,
    atr_14: float = 2.0,
    adx_14: float = 28.0,
) -> IndicatorSnapshot:
    return IndicatorSnapshot(
        symbol="XAUUSD",
        timeframe=timeframe,
        timestamp_utc=datetime(2026, 11, 23, 14, 0, 0, tzinfo=timezone.utc),
        close=close,
        ema_20=ema_20,
        ema_50=ema_50,
        ema_200=ema_200,
        rsi_14=rsi_14,
        macd_line=macd_line,
        macd_signal=macd_signal,
        macd_hist=macd_hist,
        atr_14=atr_14,
        adx_14=adx_14,
        candle_count=210,
        is_warmed_up=True
    )


def test_15_regression_step1_convention_b_and_friction_sizing():
    """
    Regression verification for Step 1:
    - Convention B SELL stop anchored to Ask: ask_close + 1.5 * atr
    - Friction-adjusted lot sizing strictly respects 0.5% risk budget ($50 on $10k equity)
    - Pre-fill risk revalidation prevents execution if cash risk exceeds budget
    """
    # 1. Verify Convention B Ask-anchored SELL stop
    h1 = make_ind_snapshot(CandleTimeframe.H1, close=2600.0, ema_200=2650.0)
    m15 = make_ind_snapshot(CandleTimeframe.M15, close=2610.0, ema_200=2640.0)
    m5 = make_ind_snapshot(
        CandleTimeframe.M5,
        close=2650.0,
        ema_20=2640.0,
        ema_50=2645.0,
        rsi_14=42.0,
        macd_line=-1.2,
        macd_signal=-0.8,
        macd_hist=-0.4,
        atr_14=2.0,
        adx_14=30.0
    )
    result = DeterministicRuleEngine.evaluate(h1, m15, m5, feed_status=FeedStatus.ONLINE, signal_spread_usd=0.25)
    assert result.candidate_direction == SignalDirection.SELL
    # Convention B Ask anchoring: Ask = 2650.00 + 0.25 = 2650.25
    # SL = 2650.25 + 1.5 * 2.0 = 2653.25
    assert result.suggested_sl_price == 2653.25
    # TP remains Bid close - 3.0 * ATR = 2650.00 - 6.00 = 2644.00
    assert result.suggested_tp_price == 2644.00

    # 2. Friction-adjusted lot sizing via SimulationSizingModel
    spec = InstrumentSpec(
        symbol="XAUUSD",
        contract_size=100.0,
        tick_size=0.01,
        tick_value=1.00,
        min_lot=0.01,
        max_lot=20.00,
        lot_step=0.01
    )
    sizing_model = SimulationSizingModel(spec)
    sizing_res = sizing_model.calculate_friction_adjusted_lots(
        account_equity=10000.0,
        entry_price=2650.00,
        stop_loss_price=2653.25,
        direction="SELL",
        signal_spread_usd=0.25,
        entry_slippage_usd=0.05,
        exit_slippage_usd=0.05,
        commission_per_lot=5.00
    )
    assert sizing_res.is_approved is True
    assert sizing_res.quantized_lots == 0.14  # Floored quantized lots
    # Planned cash risk must be strictly <= $50.00
    assert sizing_res.risk_capital_currency <= 50.00

    # 3. Pre-fill risk revalidation via SimulationSizingModel
    reval_ok = sizing_model.revalidate_risk_at_fill(
        account_equity=10000.0,
        direction="SELL",
        initial_approved_lots=sizing_res.quantized_lots,
        actual_entry_quote=2650.00,  # Prevailing Bid open
        sl_price=2653.25,
        entry_slippage_usd=0.05,
        exit_slippage_usd=0.05,
        commission_per_lot=5.00
    )
    assert reval_ok.is_approved is True

    # Dynamic downsizing behavior: Bid drops to 2645.00 before fill -> successfully downsized
    reval_downsized = sizing_model.revalidate_risk_at_fill(
        account_equity=10000.0,
        direction="SELL",
        initial_approved_lots=sizing_res.quantized_lots,
        actual_entry_quote=2645.00,  # Adverse price movement
        sl_price=2653.25,
        entry_slippage_usd=0.05,
        exit_slippage_usd=0.05,
        commission_per_lot=5.00
    )
    assert reval_downsized.is_approved is True
    assert reval_downsized.quantized_lots < sizing_res.quantized_lots
    assert "Revalidation downsized" in reval_downsized.message

    # Rejection behavior: extreme adverse move where even min_lot (0.01) exceeds budget ($50.00)
    reval_fail = sizing_model.revalidate_risk_at_fill(
        account_equity=10000.0,
        direction="SELL",
        initial_approved_lots=sizing_res.quantized_lots,
        actual_entry_quote=2100.00,  # $553.25 distance -> 0.01 lot = $553.25 > $50.00
        sl_price=2653.25,
        entry_slippage_usd=0.05,
        exit_slippage_usd=0.05,
        commission_per_lot=5.00
    )
    assert reval_fail.is_approved is False
    assert reval_fail.rejection_reason == SizingRejectionReason.MIN_LOT_EXCEEDS_RISK_BUDGET


# ==============================================================================
# REQUIREMENT 16: INTERMEDIATE PENETRATION (5, 15, 19 POINTS) CONTRACTUAL PARITY
# ==============================================================================
@pytest.mark.asyncio
async def test_16_buy_sell_intermediate_penetration_5_15_19_pts(execution_env):
    """
    Verify Option A: Under sub-threshold penetration (5, 15, 19 points),
    PaperBroker executes at contractual SL - 0.05 (BUY) and SL + 0.05 (SELL).
    """
    broker, repo, rm, _, _ = execution_env

    async def reset_env():
        await rm.circuit_breakers.reset_all()
        today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        m = await repo.get_or_create_daily_metrics(today_str, 10000.0)
        m.consecutive_losses = 0
        m.trades_count = 0
        m.realized_pnl = 0.0
        m.peak_drawdown_pct = 0.0
        m.is_halted = False
        await repo.save_daily_metrics(m)

    # --- BUY TESTS (SL = 2645.00, Threshold = 0.20) ---
    q0 = make_quote(bid=2650.00, ask=2650.30)
    for pts, bid_price in [(5, 2644.95), (15, 2644.85), (19, 2644.81)]:
        await reset_env()
        intent = make_intent("BUY", entry=2650.30, sl=2645.00, tp=2660.00, idemp=f"pen-buy-{pts}")
        await broker.open_position(intent, q0)
        q_pen = make_quote(bid=bid_price, ask=bid_price + 0.30, ts=q0.timestamp_utc + timedelta(seconds=1))
        res = await broker.update_price(q_pen)
        assert res is not None
        assert res.exit_reason == ExitReason.STOP_LOSS
        # Contractual intrabar fill under Option A: 2645.00 - 0.05 = 2644.95
        assert res.exit_price == 2644.95, f"BUY {pts} pts failed: expected 2644.95, got {res.exit_price}"

    # --- SELL TESTS (SL = 2655.00, Threshold = 0.20) ---
    for pts, ask_price in [(5, 2655.05), (15, 2655.15), (19, 2655.19)]:
        await reset_env()
        intent = make_intent("SELL", entry=2650.00, sl=2655.00, tp=2640.00, idemp=f"pen-sell-{pts}")
        await broker.open_position(intent, q0)
        q_pen = make_quote(bid=ask_price - 0.30, ask=ask_price, ts=q0.timestamp_utc + timedelta(seconds=1))
        res = await broker.update_price(q_pen)
        assert res is not None
        assert res.exit_reason == ExitReason.STOP_LOSS
        # Contractual intrabar fill under Option A: 2655.00 + 0.05 = 2655.05
        assert res.exit_price == 2655.05, f"SELL {pts} pts failed: expected 2655.05, got {res.exit_price}"


# ==============================================================================
# REQUIREMENT 17: EXACT 20-POINT PENETRATION BOUNDARY
# ==============================================================================
@pytest.mark.asyncio
async def test_17_exact_20_point_penetration_boundary(execution_env):
    """
    Verify that penetration == 20.0 points exactly triggers gap-through execution (inclusive >=).
    - BUY: Bid penetrates SL by exactly $0.20 -> fill = Bid - 0.05 - 0.10
    - SELL: Ask penetrates SL by exactly $0.20 -> fill = Ask + 0.05 + 0.10
    """
    broker, repo, rm, _, _ = execution_env

    async def reset_env():
        await rm.circuit_breakers.reset_all()
        today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        m = await repo.get_or_create_daily_metrics(today_str, 10000.0)
        m.consecutive_losses = 0
        m.trades_count = 0
        m.realized_pnl = 0.0
        m.peak_drawdown_pct = 0.0
        m.is_halted = False
        await repo.save_daily_metrics(m)

    q0 = make_quote(bid=2650.00, ask=2650.30)

    # 1. BUY: SL = 2645.00, Bid drops to 2644.80 (exactly 20.0 points penetration)
    intent_buy = make_intent("BUY", entry=2650.30, sl=2645.00, tp=2660.00, idemp="exact-20-buy")
    await broker.open_position(intent_buy, q0)
    q_buy_20 = make_quote(bid=2644.80, ask=2645.10, ts=q0.timestamp_utc + timedelta(seconds=1))
    res_buy = await broker.update_price(q_buy_20)
    assert res_buy is not None
    assert res_buy.exit_reason == ExitReason.STOP_LOSS
    # Gap-through triggered at exact threshold: 2644.80 - 0.05 - 0.10 = 2644.65
    assert res_buy.exit_price == 2644.65

    # 2. SELL: SL = 2655.00, Ask rises to 2655.20 (exactly 20.0 points penetration)
    await reset_env()
    intent_sell = make_intent("SELL", entry=2650.00, sl=2655.00, tp=2640.00, idemp="exact-20-sell")
    await broker.open_position(intent_sell, q0)
    q_sell_20 = make_quote(bid=2654.90, ask=2655.20, ts=q0.timestamp_utc + timedelta(seconds=1))
    res_sell = await broker.update_price(q_sell_20)
    assert res_sell is not None
    assert res_sell.exit_reason == ExitReason.STOP_LOSS
    # Gap-through triggered at exact threshold: 2655.20 + 0.05 + 0.10 = 2655.35
    assert res_sell.exit_price == 2655.35


# ==============================================================================
# REQUIREMENT 18: QUOTE TIME GAP BOUNDARIES (9s, 10s, 11s)
# ==============================================================================
@pytest.mark.asyncio
async def test_18_quote_time_gap_boundaries_9s_10s_11s(execution_env):
    """
    Verify quote time-gap boundary behavior when price penetrates by 5 pts (< 20 pts threshold):
    - 9.0s gap (< 10.0s threshold): intrabar touch -> SL - 0.05
    - 10.0s gap (== 10.0s threshold): gap-through triggered -> Bid - 0.05 - 0.10
    - 11.0s gap (> 10.0s threshold): gap-through triggered -> Bid - 0.05 - 0.10
    """
    broker, repo, rm, _, _ = execution_env

    async def reset_env():
        await rm.circuit_breakers.reset_all()
        today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        m = await repo.get_or_create_daily_metrics(today_str, 10000.0)
        m.consecutive_losses = 0
        m.trades_count = 0
        m.realized_pnl = 0.0
        m.peak_drawdown_pct = 0.0
        m.is_halted = False
        await repo.save_daily_metrics(m)

    t0 = datetime(2025, 1, 15, 10, 0, 0, tzinfo=timezone.utc)
    q0 = make_quote(bid=2650.00, ask=2650.30, ts=t0)

    # Case A: 9.0s gap (< 10.0s) -> Intrabar touch
    intent_9 = make_intent("BUY", entry=2650.30, sl=2645.00, tp=2660.00, idemp="time-gap-9")
    await broker.open_position(intent_9, q0)
    q_9s = make_quote(bid=2644.95, ask=2645.25, ts=t0 + timedelta(seconds=9))
    res_9 = await broker.update_price(q_9s)
    assert res_9 is not None
    # 9s < 10s: not a time gap, penetration 5 pts < 20 pts -> Intrabar touch: 2645.00 - 0.05 = 2644.95
    assert res_9.exit_price == 2644.95

    # Case B: 10.0s gap (== 10.0s) -> Gap-through
    await reset_env()
    intent_10 = make_intent("BUY", entry=2650.30, sl=2645.00, tp=2660.00, idemp="time-gap-10")
    await broker.open_position(intent_10, q0)
    q_10s = make_quote(bid=2644.95, ask=2645.25, ts=t0 + timedelta(seconds=10))
    res_10 = await broker.update_price(q_10s)
    assert res_10 is not None
    # 10s >= 10s: time gap triggered -> Gap-through: 2644.95 - 0.05 - 0.10 = 2644.80
    assert res_10.exit_price == 2644.80

    # Case C: 11.0s gap (> 10.0s) -> Gap-through
    await reset_env()
    intent_11 = make_intent("BUY", entry=2650.30, sl=2645.00, tp=2660.00, idemp="time-gap-11")
    await broker.open_position(intent_11, q0)
    q_11s = make_quote(bid=2644.95, ask=2645.25, ts=t0 + timedelta(seconds=11))
    res_11 = await broker.update_price(q_11s)
    assert res_11 is not None
    # 11s >= 10s: time gap triggered -> Gap-through: 2644.95 - 0.05 - 0.10 = 2644.80
    assert res_11.exit_price == 2644.80


# ==============================================================================
# REQUIREMENT 19: STALE FEED RECOVERY AND STATE PRESERVATION
# ==============================================================================
@pytest.mark.asyncio
async def test_19_stale_feed_recovery_and_state_preservation(execution_env):
    """
    Verify that:
    1. Stale quotes never overwrite _last_quote.
    2. When feed recovers with a valid quote, the previous valid quote is preserved.
    3. Gap detection across feed recovery correctly evaluates elapsed time from last valid quote.
    """
    broker, _, _, _, _ = execution_env

    t0 = datetime(2025, 1, 15, 10, 0, 0, tzinfo=timezone.utc)
    q0 = make_quote(bid=2650.00, ask=2650.30, ts=t0)
    intent = make_intent("BUY", entry=2650.30, sl=2645.00, tp=2660.00, idemp="stale-rec-01")
    await broker.open_position(intent, q0)

    # Initial state: _last_quote is q0
    assert broker._last_quote == q0

    # 1. Ingest stale quote 12s later with corrupted price below SL
    q_stale = make_quote(bid=2643.00, ask=2643.30, ts=t0 + timedelta(seconds=12), is_stale=True, status=FeedStatus.STALE)
    res_stale = await broker.update_price(q_stale)
    assert res_stale is None  # Blocked by stale guard
    assert broker.active_position is not None  # Position still open
    # CRITICAL: _last_quote MUST NOT be corrupted by stale quote!
    assert broker._last_quote == q0

    # 2. Feed recovers at t = 14s with a valid quote penetrating SL by only 5 pts (2644.95)
    q_recovered = make_quote(bid=2644.95, ask=2645.25, ts=t0 + timedelta(seconds=14), is_stale=False, status=FeedStatus.ONLINE)
    res_rec = await broker.update_price(q_recovered)
    assert res_rec is not None
    assert res_rec.exit_reason == ExitReason.STOP_LOSS
    # True time gap between last valid quote (t=0) and recovery (t=14) is 14s >= 10s
    # Price jumped SL from 2650.00 to 2644.95 -> Gap-through: 2644.95 - 0.05 - 0.10 = 2644.80
    assert res_rec.exit_price == 2644.80
    assert broker._last_quote == q_recovered
    assert broker.active_position is None


# ==============================================================================
# REQUIREMENT 20: CROSS-ENGINE INTERMEDIATE PENETRATION PARITY
# ==============================================================================
@pytest.mark.asyncio
async def test_20_cross_engine_intermediate_penetration_behavior(execution_env):
    """
    Verify that PaperBroker and BidAskIntrabarSimulator produce identical
    contractual intrabar fills across intermediate penetrations (5, 15, 19 pts).
    """
    broker, repo, rm, _, _ = execution_env
    cost_cfg = MarketCostConfig(entry_slippage_points=5.0, exit_slippage_points=5.0, gap_slippage_points=10.0)

    async def reset_env():
        await rm.circuit_breakers.reset_all()
        today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        m = await repo.get_or_create_daily_metrics(today_str, 10000.0)
        m.consecutive_losses = 0
        m.trades_count = 0
        m.realized_pnl = 0.0
        m.peak_drawdown_pct = 0.0
        m.is_halted = False
        await repo.save_daily_metrics(m)

    t0 = datetime(2025, 1, 15, 10, 0, tzinfo=timezone.utc)
    t1 = t0 + timedelta(minutes=1)

    # --- BUY Parity (SL = 2645.00) ---
    for pts, bid_price in [(5, 2644.95), (15, 2644.85), (19, 2644.81)]:
        await reset_env()
        # 1. PaperBroker
        q0 = make_quote(bid=2650.00, ask=2650.30, ts=t0)
        intent = make_intent("BUY", entry=2650.30, sl=2645.00, tp=2660.00, idemp=f"cross-buy-{pts}")
        await broker.open_position(intent, q0)
        q_pen = make_quote(bid=bid_price, ask=bid_price + 0.30, ts=t0 + timedelta(seconds=1))
        res_pb = await broker.update_price(q_pen)

        # 2. Simulator (Candle open inside bracket at 2647.00, low reaches bid_price)
        sim = BidAskIntrabarSimulator(cost_cfg)
        sim.open_trade("BUY", make_matched_pair(t0, bid_open=2650.00, spread_open=0.30), sl_price=2645.00, tp_price=2660.00, lots=0.10)
        pair1 = make_matched_pair(t1, bid_open=2647.00, bid_high=2648.00, bid_low=bid_price, bid_close=bid_price + 0.10)
        trade_sim = sim.evaluate_candle(pair1)

        assert res_pb.exit_price == trade_sim.exit_price == 2644.95, (
            f"Cross-engine BUY {pts} pts mismatch: PB={res_pb.exit_price}, Sim={trade_sim.exit_price}"
        )

    # --- SELL Parity (SL = 2655.00) ---
    for pts, ask_price in [(5, 2655.05), (15, 2655.15), (19, 2655.19)]:
        await reset_env()
        # 1. PaperBroker
        q0 = make_quote(bid=2650.00, ask=2650.30, ts=t0)
        intent = make_intent("SELL", entry=2650.00, sl=2655.00, tp=2640.00, idemp=f"cross-sell-{pts}")
        await broker.open_position(intent, q0)
        q_pen = make_quote(bid=ask_price - 0.30, ask=ask_price, ts=t0 + timedelta(seconds=1))
        res_pb = await broker.update_price(q_pen)

        # 2. Simulator (Candle open inside bracket at 2653.00, high reaches ask_price)
        # With spread 0.30: bid_open = 2652.70 -> ask_open = 2653.00. bid_high = ask_price - 0.30 -> ask_high = ask_price
        sim = BidAskIntrabarSimulator(cost_cfg)
        sim.open_trade("SELL", make_matched_pair(t0, bid_open=2650.00, spread_open=0.30), sl_price=2655.00, tp_price=2640.00, lots=0.10)
        pair1 = make_matched_pair(t1, bid_open=2652.70, bid_high=ask_price - 0.30, bid_low=2651.00, bid_close=2652.00, spread_open=0.30, spread_close=0.30)
        trade_sim = sim.evaluate_candle(pair1)

        assert res_pb.exit_price == trade_sim.exit_price == 2655.05, (
            f"Cross-engine SELL {pts} pts mismatch: PB={res_pb.exit_price}, Sim={trade_sim.exit_price}"
        )
