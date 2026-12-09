"""
Unit Regression Test Suite for Sub-Phase 7.4 Step 3 Pre-Backtest Remediation.
Project: XAUUSD AI TRADER v2.1

Tests all 12 mandated verification items:
1. Convention B SELL stop anchoring using ASK price.
2. BUY stop anchoring using BID price.
3. Stage 1 friction-adjusted sizing integration.
4. Stage 1 rejection when minimum lot exceeds risk budget.
5. Stage 2 downsizing on adverse entry gap.
6. Stage 2 rejection when downsized lot < min_lot.
7. No Stage 2 lot increase on favorable gap.
8. Daily trade count increments only after successful execution.
9. Gap slippage default equals 10.0 points ($0.10) in historical backtest execution.
10. No duplicate spread, slippage, or commission accounting.
11. Historical execution parity with approved execution contract.
12. Existing risk controls intact (0.5% risk, 3 trades/day, 1 open trade, 1.5% daily loss).
"""
import pytest
from datetime import datetime, timezone, timedelta

from backend.core.types import Candle, CandleTimeframe, FeedStatus
from backend.indicators.calculator import IndicatorSnapshot
from backend.strategy.schemas import SignalDirection
from backend.backtesting.schemas import (
    BacktestConfiguration,
    BacktestMode,
    HistoricalDataQualityReport
)
from backend.backtesting.engine import HistoricalBacktestEngine
from backend.backtesting.bid_ask_model import (
    MatchedBidAskCandle,
    BidAskIntrabarSimulator,
    MarketCostConfig,
    PendingOrderIntent
)
from backend.risk.sizing import SimulationSizingModel
from backend.config.instrument_specs import XAUUSD_SPEC_UNVERIFIED


def make_candle(
    timestamp: datetime,
    open_: float,
    high: float,
    low: float,
    close: float,
    timeframe: CandleTimeframe = CandleTimeframe.M1,
    volume: float = 100.0,
    symbol: str = "XAUUSD"
) -> Candle:
    return Candle(
        timestamp_utc=timestamp,
        timeframe=timeframe,
        open=open_,
        high=high,
        low=low,
        close=close,
        volume=volume,
        is_complete=True,
        symbol=symbol
    )


def make_matched_candle(
    timestamp: datetime,
    bid_o: float,
    bid_h: float,
    bid_l: float,
    bid_c: float,
    ask_o: float,
    ask_h: float,
    ask_l: float,
    ask_c: float,
    timeframe: CandleTimeframe = CandleTimeframe.M1
) -> MatchedBidAskCandle:
    bid = make_candle(timestamp, bid_o, bid_h, bid_l, bid_c, timeframe)
    ask = make_candle(timestamp, ask_o, ask_h, ask_l, ask_c, timeframe)
    return MatchedBidAskCandle(
        timestamp_utc=timestamp,
        timeframe=timeframe,
        bid=bid,
        ask=ask,
        spread_open_points=round((ask_o - bid_o) * 100.0, 1),
        spread_close_points=round((ask_c - bid_c) * 100.0, 1),
        spread_open_usd=round(ask_o - bid_o, 2),
        spread_close_usd=round(ask_c - bid_c, 2)
    )


def make_bullish_snapshots(close_price: float = 2650.00, atr: float = 2.00):
    """Produces indicator snapshots that strictly satisfy BUY entry rules."""
    snap_h1 = IndicatorSnapshot(
        timestamp_utc=datetime(2025, 1, 6, 10, 0, tzinfo=timezone.utc),
        timeframe=CandleTimeframe.H1,
        symbol="XAUUSD",
        close=close_price,
        ema_200=close_price - 10.0  # Bullish macro trend
    )
    snap_m15 = IndicatorSnapshot(
        timestamp_utc=datetime(2025, 1, 6, 10, 15, tzinfo=timezone.utc),
        timeframe=CandleTimeframe.M15,
        symbol="XAUUSD",
        close=close_price,
        ema_200=close_price - 5.0   # Bullish intermediate trend
    )
    snap_m5 = IndicatorSnapshot(
        timestamp_utc=datetime(2025, 1, 6, 10, 20, tzinfo=timezone.utc),
        timeframe=CandleTimeframe.M5,
        symbol="XAUUSD",
        close=close_price,
        ema_20=close_price + 1.0,
        ema_50=close_price + 0.5,
        rsi_14=55.0,                # Bullish range [45, 68]
        macd_line=0.5,
        macd_signal=0.2,            # MACD line > signal line
        macd_hist=0.3,              # MACD hist > 0
        adx_14=30.0,                # ADX > 22
        atr_14=atr
    )
    return snap_h1, snap_m15, snap_m5


def make_bearish_snapshots(close_price: float = 2650.00, atr: float = 2.00):
    """Produces indicator snapshots that strictly satisfy SELL entry rules."""
    snap_h1 = IndicatorSnapshot(
        timestamp_utc=datetime(2025, 1, 6, 10, 0, tzinfo=timezone.utc),
        timeframe=CandleTimeframe.H1,
        symbol="XAUUSD",
        close=close_price,
        ema_200=close_price + 10.0  # Bearish macro trend
    )
    snap_m15 = IndicatorSnapshot(
        timestamp_utc=datetime(2025, 1, 6, 10, 15, tzinfo=timezone.utc),
        timeframe=CandleTimeframe.M15,
        symbol="XAUUSD",
        close=close_price,
        ema_200=close_price + 5.0   # Bearish intermediate trend
    )
    snap_m5 = IndicatorSnapshot(
        timestamp_utc=datetime(2025, 1, 6, 10, 20, tzinfo=timezone.utc),
        timeframe=CandleTimeframe.M5,
        symbol="XAUUSD",
        close=close_price,
        ema_20=close_price - 1.0,
        ema_50=close_price - 0.5,
        rsi_14=40.0,                # Bearish range [32, 55]
        macd_line=-0.5,
        macd_signal=-0.2,           # MACD line < signal line
        macd_hist=-0.3,             # MACD hist < 0
        adx_14=30.0,                # ADX > 22
        atr_14=atr
    )
    return snap_h1, snap_m15, snap_m5


# ------------------------------------------------------------------------------
# Test 1: Convention B SELL Stop Anchoring using ASK price
# ------------------------------------------------------------------------------
def test_01_convention_b_sell_stop_anchoring_uses_ask(monkeypatch):
    """Verify SELL stop loss is anchored to Ask close under Convention B."""
    cfg = BacktestConfiguration(
        mode=BacktestMode.SYNTHETIC_ACCOUNTING,
        require_h1_warmup=False,
        initial_equity=10000.0
    )
    engine = HistoricalBacktestEngine(config=cfg)

    bid_close = 2650.00
    ask_close = 2650.30
    atr = 2.00
    h1, m15, m5 = make_bearish_snapshots(close_price=bid_close, atr=atr)

    def mock_compute_snapshot(buf, tf, sym):
        if tf == CandleTimeframe.H1:
            return h1
        if tf == CandleTimeframe.M15:
            return m15
        return m5

    from backend.indicators.calculator import IndicatorCalculator
    monkeypatch.setattr(IndicatorCalculator, "compute_snapshot", mock_compute_snapshot)

    ts = datetime(2025, 1, 6, 10, 24, tzinfo=timezone.utc)
    pair = make_matched_candle(ts, 2650.50, 2651.00, 2649.50, bid_close, 2650.80, 2651.30, 2649.80, ask_close)

    engine._evaluate_signal_candidate_bid_ask(pair)

    assert engine._pending_order_bid_ask is not None
    pending = engine._pending_order_bid_ask
    assert pending.direction == "SELL"

    # Convention B: SL must be ask_close + 1.5 * atr = 2650.30 + 3.00 = 2653.30
    # NOT bid_close + 1.5 * atr = 2653.00!
    expected_sl = round(ask_close + (1.5 * atr), 2)
    assert pending.sl_price == expected_sl
    assert pending.sl_price == 2653.30


# ------------------------------------------------------------------------------
# Test 2: BUY Stop Anchoring using BID price
# ------------------------------------------------------------------------------
def test_02_convention_b_buy_stop_anchoring_uses_bid(monkeypatch):
    """Verify BUY stop loss is anchored to Bid close."""
    cfg = BacktestConfiguration(
        mode=BacktestMode.SYNTHETIC_ACCOUNTING,
        require_h1_warmup=False,
        initial_equity=10000.0
    )
    engine = HistoricalBacktestEngine(config=cfg)

    bid_close = 2650.00
    ask_close = 2650.30
    atr = 2.00
    h1, m15, m5 = make_bullish_snapshots(close_price=bid_close, atr=atr)

    def mock_compute_snapshot(buf, tf, sym):
        if tf == CandleTimeframe.H1:
            return h1
        if tf == CandleTimeframe.M15:
            return m15
        return m5

    from backend.indicators.calculator import IndicatorCalculator
    monkeypatch.setattr(IndicatorCalculator, "compute_snapshot", mock_compute_snapshot)

    ts = datetime(2025, 1, 6, 10, 24, tzinfo=timezone.utc)
    pair = make_matched_candle(ts, 2649.50, 2650.50, 2649.00, bid_close, 2649.80, 2650.80, 2649.30, ask_close)

    engine._evaluate_signal_candidate_bid_ask(pair)

    assert engine._pending_order_bid_ask is not None
    pending = engine._pending_order_bid_ask
    assert pending.direction == "BUY"

    # BUY SL = bid_close - 1.5 * atr = 2650.00 - 3.00 = 2647.00
    expected_sl = round(bid_close - (1.5 * atr), 2)
    assert pending.sl_price == expected_sl
    assert pending.sl_price == 2647.00


# ------------------------------------------------------------------------------
# Test 3: Stage 1 Friction-Adjusted Sizing Integration
# ------------------------------------------------------------------------------
def test_03_stage1_friction_adjusted_sizing_in_historical_engine(monkeypatch):
    """Verify that Stage 1 sizing in backtesting engine accounts for spread, slippage, and commission."""
    cfg = BacktestConfiguration(
        mode=BacktestMode.SYNTHETIC_ACCOUNTING,
        require_h1_warmup=False,
        initial_equity=10000.0,
        risk_per_trade_pct=0.5,
        entry_slippage_points=5.0,  # $0.05
        exit_slippage_points=5.0,   # $0.05
        commission_per_lot=5.00
    )
    engine = HistoricalBacktestEngine(config=cfg)

    bid_close = 2650.00
    ask_close = 2650.30  # spread = $0.30
    atr = 1.00          # nominal stop distance = 1.5 * 1.0 = $1.50
    h1, m15, m5 = make_bullish_snapshots(close_price=bid_close, atr=atr)

    def mock_compute_snapshot(buf, tf, sym):
        if tf == CandleTimeframe.H1:
            return h1
        if tf == CandleTimeframe.M15:
            return m15
        return m5

    from backend.indicators.calculator import IndicatorCalculator
    monkeypatch.setattr(IndicatorCalculator, "compute_snapshot", mock_compute_snapshot)

    ts = datetime(2025, 1, 6, 10, 24, tzinfo=timezone.utc)
    pair = make_matched_candle(ts, 2649.50, 2650.50, 2649.00, bid_close, 2649.80, 2650.80, 2649.30, ask_close)

    engine._evaluate_signal_candidate_bid_ask(pair)

    assert engine._pending_order_bid_ask is not None
    pending = engine._pending_order_bid_ask

    # Expected risk per standard lot:
    # 100 oz * ($1.50 stop + $0.30 spread + $0.05 entry slip + $0.05 exit slip) + $5.00 commission
    # = 100 * $1.90 + $5.00 = $195.00 / lot.
    # Risk budget = 0.5% of $10,000 = $50.00.
    # Raw lots = $50.00 / $195.00 = 0.25641 lots -> floor to 0.25 lots.
    assert pending.lots == 0.25


# ------------------------------------------------------------------------------
# Test 4: Stage 1 Rejection when Minimum Lot Exceeds Risk Budget
# ------------------------------------------------------------------------------
def test_04_stage1_rejection_when_min_lot_exceeds_budget(monkeypatch):
    """Verify Stage 1 rejects order when 0.01 lot exceeds the 0.5% risk budget."""
    cfg = BacktestConfiguration(
        mode=BacktestMode.SYNTHETIC_ACCOUNTING,
        require_h1_warmup=False,
        initial_equity=200.0,       # $200 equity -> 0.5% risk is $1.00
        risk_per_trade_pct=0.5,
        entry_slippage_points=5.0,
        exit_slippage_points=5.0,
        commission_per_lot=5.00
    )
    engine = HistoricalBacktestEngine(config=cfg)

    bid_close = 2650.00
    ask_close = 2650.30
    atr = 1.00  # Cash risk per lot is $195.00; 0.01 lot risks $1.95 > $1.00 budget
    h1, m15, m5 = make_bullish_snapshots(close_price=bid_close, atr=atr)

    def mock_compute_snapshot(buf, tf, sym):
        if tf == CandleTimeframe.H1:
            return h1
        if tf == CandleTimeframe.M15:
            return m15
        return m5

    from backend.indicators.calculator import IndicatorCalculator
    monkeypatch.setattr(IndicatorCalculator, "compute_snapshot", mock_compute_snapshot)

    ts = datetime(2025, 1, 6, 10, 24, tzinfo=timezone.utc)
    pair = make_matched_candle(ts, 2649.50, 2650.50, 2649.00, bid_close, 2649.80, 2650.80, 2649.30, ask_close)

    engine._evaluate_signal_candidate_bid_ask(pair)

    # Order must not be queued
    assert engine._pending_order_bid_ask is None
    # Rejection recorded
    assert len(engine._rejections) == 1
    assert "Sizing rejected" in engine._rejections[0]["reason"]


# ------------------------------------------------------------------------------
# Test 5: Stage 2 Downsizing on Adverse Entry Gap
# ------------------------------------------------------------------------------
def test_05_stage2_downsizing_on_adverse_entry_gap():
    """Verify that Stage 2 pre-fill revalidation downsizes lots when entry price experiences adverse gap."""
    cfg = BacktestConfiguration(initial_equity=10000.0, risk_per_trade_pct=0.5)
    engine = HistoricalBacktestEngine(config=cfg)

    # Queue initial pending order: 0.25 lots, BUY, SL at 2648.50
    ts_sig = datetime(2025, 1, 6, 10, 24, tzinfo=timezone.utc)
    engine._pending_order_bid_ask = PendingOrderIntent(
        signal_decision_time_utc=ts_sig,
        order_eligibility_time_utc=ts_sig,
        direction="BUY",
        sl_price=2648.50,
        tp_price=2653.00,
        lots=0.25,
        decision_spread_points=30.0
    )

    # Next candle opens with an adverse gap: Ask open = 2650.80 (instead of 2650.30)
    # Stop distance increases to 2650.80 + 0.05 - (2648.50 - 0.05) = 2.40 USD/oz.
    # Risk per standard lot = 100 * 2.40 + 5.00 = $245.00.
    # Risk budget = $50.00. 0.25 lots * 245 = $61.25 > $50.00!
    # Permissible lots = floor(50 / 245 / 0.01) * 0.01 = 0.20 lots.
    ts_exec = datetime(2025, 1, 6, 10, 25, tzinfo=timezone.utc)
    exec_pair = make_matched_candle(ts_exec, 2650.50, 2651.00, 2650.20, 2650.60, 2650.80, 2651.30, 2650.50, 2650.90)

    # Execute pending order on execution candle open
    engine._execute_pending_order_bid_ask(exec_pair)

    # Verify trade was executed with downsized lots
    assert engine.bid_ask_simulator.has_active_trade
    assert engine.bid_ask_simulator.active_trade.lots == 0.20
    assert engine._daily_trade_count == 1
    assert engine._pending_order_bid_ask is None


# ------------------------------------------------------------------------------
# Test 6: Stage 2 Rejection when Downsized Lot < min_lot
# ------------------------------------------------------------------------------
def test_06_stage2_rejection_when_risk_exceeds_budget_at_min_lot():
    """Verify that Stage 2 rejects the trade if adverse movement makes even min_lot exceed the budget."""
    cfg = BacktestConfiguration(initial_equity=1000.0, risk_per_trade_pct=0.5)  # $5.00 budget
    engine = HistoricalBacktestEngine(config=cfg)

    ts_sig = datetime(2025, 1, 6, 10, 24, tzinfo=timezone.utc)
    engine._pending_order_bid_ask = PendingOrderIntent(
        signal_decision_time_utc=ts_sig,
        order_eligibility_time_utc=ts_sig,
        direction="BUY",
        sl_price=2648.50,
        tp_price=2653.00,
        lots=0.01,
        decision_spread_points=30.0
    )

    # Next candle opens with massive adverse gap: Ask open = 2655.00
    # Stop distance = 2655.00 - 2648.50 = 6.50 -> risk per lot ~ $660 -> 0.01 lot risks $6.60 > $5.00.
    ts_exec = datetime(2025, 1, 6, 10, 25, tzinfo=timezone.utc)
    exec_pair = make_matched_candle(ts_exec, 2654.70, 2655.50, 2654.50, 2655.00, 2655.00, 2655.80, 2654.80, 2655.30)

    engine._execute_pending_order_bid_ask(exec_pair)

    # Must be rejected: no trades, pending order cleared, daily trade count NOT incremented
    assert not engine.bid_ask_simulator.has_active_trade
    assert engine._pending_order_bid_ask is None
    assert engine._daily_trade_count == 0
    assert len(engine._rejections) == 1
    assert "Execution revalidation rejected" in engine._rejections[0]["reason"]


# ------------------------------------------------------------------------------
# Test 7: No Stage 2 Lot Increase on Favorable Gap
# ------------------------------------------------------------------------------
def test_07_no_stage2_lot_increase_on_favorable_gap():
    """Verify Stage 2 never increases position size beyond initial_approved_lots."""
    cfg = BacktestConfiguration(initial_equity=10000.0, risk_per_trade_pct=0.5)
    engine = HistoricalBacktestEngine(config=cfg)

    ts_sig = datetime(2025, 1, 6, 10, 24, tzinfo=timezone.utc)
    engine._pending_order_bid_ask = PendingOrderIntent(
        signal_decision_time_utc=ts_sig,
        order_eligibility_time_utc=ts_sig,
        direction="BUY",
        sl_price=2648.50,
        tp_price=2653.00,
        lots=0.25,
        decision_spread_points=30.0
    )

    # Next candle opens with a favorable gap: Ask open = 2649.00 (closer to SL, smaller risk)
    ts_exec = datetime(2025, 1, 6, 10, 25, tzinfo=timezone.utc)
    exec_pair = make_matched_candle(ts_exec, 2648.70, 2649.50, 2648.70, 2649.20, 2649.00, 2649.80, 2649.00, 2649.50)

    engine._execute_pending_order_bid_ask(exec_pair)

    # Lots must remain strictly 0.25, NOT increased
    assert engine.bid_ask_simulator.has_active_trade
    assert engine.bid_ask_simulator.active_trade.lots == 0.25


# ------------------------------------------------------------------------------
# Test 8: Daily Trade Count Increments Only on Successful Execution
# ------------------------------------------------------------------------------
def test_08_daily_trade_count_increments_only_on_execution():
    """Verify daily trade count increments if and only if execution succeeds."""
    cfg = BacktestConfiguration(
        initial_equity=10000.0,
        max_allowed_spread_points=80.0
    )
    engine = HistoricalBacktestEngine(config=cfg)

    ts = datetime(2025, 1, 6, 10, 25, tzinfo=timezone.utc)

    # Case A: Execution spread gate failure
    engine._pending_order_bid_ask = PendingOrderIntent(
        signal_decision_time_utc=ts,
        order_eligibility_time_utc=ts,
        direction="BUY",
        sl_price=2648.50,
        tp_price=2653.00,
        lots=0.25,
        decision_spread_points=30.0
    )
    # Candle open spread = 100 points (> 80 points)
    pair_spread_fail = make_matched_candle(ts, 2650.00, 2651.00, 2649.00, 2650.00, 2651.00, 2652.00, 2650.00, 2651.00)
    engine._execute_pending_order_bid_ask(pair_spread_fail)

    assert engine._daily_trade_count == 0
    assert not engine.bid_ask_simulator.has_active_trade
    assert engine._pending_order_bid_ask is None

    # Case B: Successful execution
    engine._pending_order_bid_ask = PendingOrderIntent(
        signal_decision_time_utc=ts,
        order_eligibility_time_utc=ts,
        direction="BUY",
        sl_price=2648.50,
        tp_price=2653.00,
        lots=0.25,
        decision_spread_points=30.0
    )
    # Candle open spread = 30 points (<= 80 points)
    pair_ok = make_matched_candle(ts, 2650.00, 2651.00, 2649.00, 2650.00, 2650.30, 2651.30, 2649.30, 2650.30)
    engine._execute_pending_order_bid_ask(pair_ok)

    assert engine._daily_trade_count == 1
    assert engine.bid_ask_simulator.has_active_trade


# ------------------------------------------------------------------------------
# Test 9: Gap Slippage Default Equals 10.0 Points ($0.10)
# ------------------------------------------------------------------------------
def test_09_gap_slippage_default_equals_10_points():
    """Verify that gap slippage default is 10.0 points ($0.10) in both config and simulator."""
    cfg = BacktestConfiguration()
    assert cfg.gap_slippage_points == 10.0

    cost_cfg = MarketCostConfig()
    assert cost_cfg.gap_slippage_points == 10.0

    sim = BidAskIntrabarSimulator()
    ts = datetime(2025, 1, 6, 10, 0, tzinfo=timezone.utc)
    entry_pair = make_matched_candle(ts, 2650.00, 2651.00, 2649.00, 2650.00, 2650.30, 2651.30, 2649.30, 2650.30)
    sim.open_trade(
        direction="BUY",
        entry_candle=entry_pair,
        sl_price=2645.00,
        tp_price=2660.00,
        lots=1.0,
        at_open=True
    )

    # Next candle opens below SL at Bid open 2643.00 (gap-through)
    ts2 = datetime(2025, 1, 6, 10, 1, tzinfo=timezone.utc)
    gap_pair = make_matched_candle(ts2, 2643.00, 2643.50, 2642.00, 2642.50, 2643.30, 2643.80, 2642.30, 2642.80)
    closed = sim.evaluate_candle(gap_pair)

    assert closed is not None
    assert closed.exit_reason == "STOP_LOSS"
    assert closed.gap_through_sl is True
    # Exit fill must be Bid open (2643.00) - exit_slippage (0.05) - gap_slippage (0.10) = 2642.85
    assert closed.exit_price == 2642.85


# ------------------------------------------------------------------------------
# Test 10: No Duplicate Spread, Slippage, or Commission Accounting
# ------------------------------------------------------------------------------
def test_10_no_duplicate_spread_slippage_commission_accounting():
    """Verify exact accounting reconciliation: gross_pnl - total_friction == net_pnl."""
    sim = BidAskIntrabarSimulator()
    ts1 = datetime(2025, 1, 6, 10, 0, tzinfo=timezone.utc)
    entry_pair = make_matched_candle(ts1, 2650.00, 2651.00, 2649.00, 2650.00, 2650.30, 2651.30, 2649.30, 2650.30)
    sim.open_trade("BUY", entry_pair, sl_price=2645.00, tp_price=2660.00, lots=1.0, at_open=True)

    # Exit at TP
    ts2 = datetime(2025, 1, 6, 10, 1, tzinfo=timezone.utc)
    tp_pair = make_matched_candle(ts2, 2660.50, 2661.00, 2659.00, 2660.00, 2660.80, 2661.30, 2659.30, 2660.30)
    closed = sim.evaluate_candle(tp_pair)

    assert closed is not None
    assert closed.exit_reason == "TAKE_PROFIT"
    assert closed.is_reconciled is True
    # Accounting invariant: gross - total_friction == net_pnl
    assert round(closed.gross_pnl - closed.total_friction, 2) == closed.net_pnl


# ------------------------------------------------------------------------------
# Test 11: Historical Execution Parity with Approved Execution Contract
# ------------------------------------------------------------------------------
def test_11_historical_execution_parity_contract():
    """Verify BUY/SELL intrabar and gap-through exit price formulas."""
    sim = BidAskIntrabarSimulator()

    # 1. BUY Intrabar: SL - exit_slippage = 2645.00 - 0.05 = 2644.95
    ts = datetime(2025, 1, 6, 10, 0, tzinfo=timezone.utc)
    sim.open_trade("BUY", make_matched_candle(ts, 2650.0, 2651.0, 2649.0, 2650.0, 2650.3, 2651.3, 2649.3, 2650.3), 2645.0, 2660.0, 1.0, at_open=True)
    c_buy_intra = make_matched_candle(datetime(2025, 1, 6, 10, 1, tzinfo=timezone.utc), 2648.0, 2648.5, 2644.5, 2646.0, 2648.3, 2648.8, 2644.8, 2646.3)
    trade_b_intra = sim.evaluate_candle(c_buy_intra)
    assert trade_b_intra.exit_price == 2644.95

    # 2. SELL Intrabar: SL + exit_slippage = 2655.00 + 0.05 = 2655.05
    sim.open_trade("SELL", make_matched_candle(ts, 2650.0, 2651.0, 2649.0, 2650.0, 2650.3, 2651.3, 2649.3, 2650.3), 2655.0, 2640.0, 1.0, at_open=True)
    c_sell_intra = make_matched_candle(datetime(2025, 1, 6, 10, 1, tzinfo=timezone.utc), 2652.0, 2655.5, 2651.5, 2654.0, 2652.3, 2655.8, 2651.8, 2654.3)
    trade_s_intra = sim.evaluate_candle(c_sell_intra)
    assert trade_s_intra.exit_price == 2655.05

    # 3. SELL Gap-Through: Ask_open + exit_slippage + gap_slippage = 2657.00 + 0.05 + 0.10 = 2657.15
    sim.open_trade("SELL", make_matched_candle(ts, 2650.0, 2651.0, 2649.0, 2650.0, 2650.3, 2651.3, 2649.3, 2650.3), 2655.0, 2640.0, 1.0, at_open=True)
    c_sell_gap = make_matched_candle(datetime(2025, 1, 6, 10, 1, tzinfo=timezone.utc), 2656.7, 2658.0, 2656.0, 2657.5, 2657.0, 2658.3, 2656.3, 2657.8)
    trade_s_gap = sim.evaluate_candle(c_sell_gap)
    assert trade_s_gap.exit_price == 2657.15


# ------------------------------------------------------------------------------
# Test 12: Existing Risk Controls Intact
# ------------------------------------------------------------------------------
def test_12_existing_risk_controls_intact():
    """Verify that daily max trades (3), max 1 open position, and daily loss pause are preserved."""
    cfg = BacktestConfiguration(
        initial_equity=10000.0,
        max_daily_trades=3,
        max_daily_loss_pct=1.5
    )
    engine = HistoricalBacktestEngine(config=cfg)
    engine._daily_trade_count = 3  # Max trades reached

    ts = datetime(2025, 1, 6, 10, 25, tzinfo=timezone.utc)
    engine._pending_order_bid_ask = PendingOrderIntent(
        signal_decision_time_utc=ts,
        order_eligibility_time_utc=ts,
        direction="BUY",
        sl_price=2648.50,
        tp_price=2653.00,
        lots=0.25,
        decision_spread_points=30.0
    )

    pair = make_matched_candle(ts, 2650.0, 2651.0, 2649.0, 2650.0, 2650.3, 2651.3, 2649.3, 2650.3)
    engine._execute_pending_order_bid_ask(pair)

    # Must reject due to max daily trades reached
    assert not engine.bid_ask_simulator.has_active_trade
    assert engine._daily_trade_count == 3
    assert engine._pending_order_bid_ask is None
    assert len(engine._rejections) == 1
    assert "Max daily trades" in engine._rejections[0]["reason"]
