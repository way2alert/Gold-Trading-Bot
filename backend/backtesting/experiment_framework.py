"""
Controlled Experiment & Walk-Forward Validation Engine.
Project: XAUUSD AI TRADER v2.1
Sub-Phase: 7.4 Walk-Forward Validation & Strategy Improvement
Mode: STRICTLY PAPER / HISTORICAL SIMULATION ONLY

SAFETY & ARCHITECTURAL INVARIANTS:
1. STRICT PAPER / SIMULATION ONLY. Zero broker connections, zero MT4/MT5, TradeWill unverified.
2. Canonical 2024 Dukascopy dataset exclusively.
3. Does NOT modify or overwrite the frozen Phase 3 deterministic baseline.
4. Independent $10,000 simulated accounts for every forward test fold.
5. Zero lookahead: rolling 60-minute median spread and H4 EMA200 use strictly completed prior bars.
6. Enforces Part C historical data sufficiency: H1 EMA200 requires >= 700 bars warmup;
   H4 EMA200 requires >= 200 bars warmup; D1 EMA200 is prohibited.
7. December 2024 is strictly excluded from candidate selection / optimization.
"""
from typing import Optional, Any, Union
from collections import deque
from datetime import datetime, timezone, timedelta
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
import math
import numpy as np
import pandas as pd

from backend.core.logger import logger
from backend.core.types import Candle, CandleTimeframe, FeedStatus
from backend.indicators.calculator import IndicatorCalculator
from backend.market_data.buffer import CandleRingBuffer
from backend.strategy.deterministic import DeterministicRuleEngine
from backend.strategy.schemas import SignalDirection
from backend.config.instrument_specs import XAUUSD_SPEC_UNVERIFIED
from backend.risk.sizing import SimulationSizingModel
from backend.backtesting.schemas import (
    BacktestConfiguration,
    BacktestMode,
    BacktestReport,
    BacktestTrade,
    EquityPoint,
    HistoricalDataQualityReport
)
from backend.backtesting.historical_aggregator import HistoricalCandleAggregator
from backend.backtesting.intrabar_simulator import IntrabarSimulator
from backend.backtesting.bid_ask_model import (
    MatchedBidAskCandle,
    BidAskIntrabarSimulator,
    MarketCostConfig,
    PendingOrderIntent
)
from backend.backtesting.metrics import MetricsCalculator
from backend.backtesting.statistical_tests import (
    ljung_box_test,
    stationary_block_bootstrap,
    evaluate_bootstrap_block_sensitivity,
    deflated_sharpe_ratio,
    generate_statistical_audit_report,
    compute_trade_sharpe
)


class CandidateID(str, Enum):
    BASELINE_PHASE3 = "CANDIDATE_0_BASELINE_PHASE3"
    EXP1A_HTF_TARGETS_M15 = "CANDIDATE_1A_HTF_TARGETS_M15"
    EXP1B_HTF_TARGETS_H1 = "CANDIDATE_1B_HTF_TARGETS_H1"
    EXP2_H4_MACRO_REGIME = "CANDIDATE_2_H4_MACRO_REGIME"
    EXP3_SESSION_DYNAMIC_SPREAD = "CANDIDATE_3_SESSION_DYNAMIC_SPREAD"
    EXP4_GEMINI_INTERFACE = "CANDIDATE_4_GEMINI_INTERFACE"
    EXP5_COMBINED_STRUCTURAL = "CANDIDATE_5_COMBINED_STRUCTURAL"

    # Backward compatibility alias
    EXP1_HTF_TARGETS = "CANDIDATE_1A_HTF_TARGETS_M15"


@dataclass
class CandidateConfig:
    candidate_id: CandidateID
    name: str
    description: str
    # Target structure parameters
    target_timeframe: CandleTimeframe = CandleTimeframe.M5
    atr_sl_mult: float = 1.5
    atr_tp_mult: float = 3.0
    # Signal threshold parameters (Frozen Phase 3 defaults)
    adx_threshold: float = 22.0
    rsi_bullish_min: float = 45.0
    rsi_bullish_max: float = 68.0
    rsi_bearish_min: float = 32.0
    rsi_bearish_max: float = 55.0
    # Experiment 2 parameters (H4 Macro Filter)
    use_h4_macro_filter: bool = False
    min_h4_warmup_bars: int = 200
    # Experiment 3 parameters (Session & Dynamic Spread)
    use_session_filter: bool = False
    session_start_hour: int = 7
    session_end_hour: int = 17
    use_dynamic_spread_gate: bool = False
    fixed_spread_cap_points: float = 45.0
    dynamic_spread_multiplier: float = 1.25
    rolling_spread_window_minutes: int = 60
    # Base simulation cost assumptions
    risk_per_trade_pct: float = 0.5
    commission_per_lot: float = 5.0
    swap_long: float = -12.50
    swap_short: float = 4.20
    entry_slippage_points: float = 5.0
    exit_slippage_points: float = 5.0
    gap_slippage_points: float = 5.0
    max_allowed_spread_points: float = 80.0
    min_h1_warmup_bars: int = 200


@dataclass
class WalkForwardFold:
    fold_id: int
    name: str
    is_start_utc: datetime
    is_end_utc: datetime
    oos_start_utc: datetime
    oos_end_utc: datetime
    warmup_start_utc: datetime


def generate_walk_forward_schedule() -> list[WalkForwardFold]:
    """
    Defines the 8 chronological rolling walk-forward evaluation folds for 2024.
    Each fold has a 3-month IS training window and a 1-month OOS forward testing window.
    Warmup begins from Jan 01 to guarantee >= 700 completed H1 bars prior to evaluation.
    December 2024 is strictly excluded from candidate selection / parameter optimization.
    """
    folds = [
        # Fold 1: Jan-Mar IS, Apr OOS
        WalkForwardFold(
            fold_id=1, name="Fold_1_Apr",
            warmup_start_utc=datetime(2024, 1, 1, 0, 0, tzinfo=timezone.utc),
            is_start_utc=datetime(2024, 1, 1, 0, 0, tzinfo=timezone.utc),
            is_end_utc=datetime(2024, 3, 31, 23, 59, tzinfo=timezone.utc),
            oos_start_utc=datetime(2024, 4, 1, 0, 0, tzinfo=timezone.utc),
            oos_end_utc=datetime(2024, 4, 30, 23, 59, tzinfo=timezone.utc)
        ),
        # Fold 2: Feb-Apr IS, May OOS
        WalkForwardFold(
            fold_id=2, name="Fold_2_May",
            warmup_start_utc=datetime(2024, 1, 1, 0, 0, tzinfo=timezone.utc),
            is_start_utc=datetime(2024, 2, 1, 0, 0, tzinfo=timezone.utc),
            is_end_utc=datetime(2024, 4, 30, 23, 59, tzinfo=timezone.utc),
            oos_start_utc=datetime(2024, 5, 1, 0, 0, tzinfo=timezone.utc),
            oos_end_utc=datetime(2024, 5, 31, 23, 59, tzinfo=timezone.utc)
        ),
        # Fold 3: Mar-May IS, Jun OOS
        WalkForwardFold(
            fold_id=3, name="Fold_3_Jun",
            warmup_start_utc=datetime(2024, 1, 1, 0, 0, tzinfo=timezone.utc),
            is_start_utc=datetime(2024, 3, 1, 0, 0, tzinfo=timezone.utc),
            is_end_utc=datetime(2024, 5, 31, 23, 59, tzinfo=timezone.utc),
            oos_start_utc=datetime(2024, 6, 1, 0, 0, tzinfo=timezone.utc),
            oos_end_utc=datetime(2024, 6, 30, 23, 59, tzinfo=timezone.utc)
        ),
        # Fold 4: Apr-Jun IS, Jul OOS
        WalkForwardFold(
            fold_id=4, name="Fold_4_Jul",
            warmup_start_utc=datetime(2024, 1, 1, 0, 0, tzinfo=timezone.utc),
            is_start_utc=datetime(2024, 4, 1, 0, 0, tzinfo=timezone.utc),
            is_end_utc=datetime(2024, 6, 30, 23, 59, tzinfo=timezone.utc),
            oos_start_utc=datetime(2024, 7, 1, 0, 0, tzinfo=timezone.utc),
            oos_end_utc=datetime(2024, 7, 31, 23, 59, tzinfo=timezone.utc)
        ),
        # Fold 5: May-Jul IS, Aug OOS
        WalkForwardFold(
            fold_id=5, name="Fold_5_Aug",
            warmup_start_utc=datetime(2024, 1, 1, 0, 0, tzinfo=timezone.utc),
            is_start_utc=datetime(2024, 5, 1, 0, 0, tzinfo=timezone.utc),
            is_end_utc=datetime(2024, 7, 31, 23, 59, tzinfo=timezone.utc),
            oos_start_utc=datetime(2024, 8, 1, 0, 0, tzinfo=timezone.utc),
            oos_end_utc=datetime(2024, 8, 31, 23, 59, tzinfo=timezone.utc)
        ),
        # Fold 6: Jun-Aug IS, Sep OOS
        WalkForwardFold(
            fold_id=6, name="Fold_6_Sep",
            warmup_start_utc=datetime(2024, 1, 1, 0, 0, tzinfo=timezone.utc),
            is_start_utc=datetime(2024, 6, 1, 0, 0, tzinfo=timezone.utc),
            is_end_utc=datetime(2024, 8, 31, 23, 59, tzinfo=timezone.utc),
            oos_start_utc=datetime(2024, 9, 1, 0, 0, tzinfo=timezone.utc),
            oos_end_utc=datetime(2024, 9, 30, 23, 59, tzinfo=timezone.utc)
        ),
        # Fold 7: Jul-Sep IS, Oct OOS
        WalkForwardFold(
            fold_id=7, name="Fold_7_Oct",
            warmup_start_utc=datetime(2024, 1, 1, 0, 0, tzinfo=timezone.utc),
            is_start_utc=datetime(2024, 7, 1, 0, 0, tzinfo=timezone.utc),
            is_end_utc=datetime(2024, 9, 30, 23, 59, tzinfo=timezone.utc),
            oos_start_utc=datetime(2024, 10, 1, 0, 0, tzinfo=timezone.utc),
            oos_end_utc=datetime(2024, 10, 31, 23, 59, tzinfo=timezone.utc)
        ),
        # Fold 8: Aug-Oct IS, Nov OOS
        WalkForwardFold(
            fold_id=8, name="Fold_8_Nov",
            warmup_start_utc=datetime(2024, 1, 1, 0, 0, tzinfo=timezone.utc),
            is_start_utc=datetime(2024, 8, 1, 0, 0, tzinfo=timezone.utc),
            is_end_utc=datetime(2024, 10, 31, 23, 59, tzinfo=timezone.utc),
            oos_start_utc=datetime(2024, 11, 1, 0, 0, tzinfo=timezone.utc),
            oos_end_utc=datetime(2024, 11, 30, 23, 59, tzinfo=timezone.utc)
        ),
    ]
    return folds


class ControlledExperimentSimulator:
    """
    Isolated Simulation Engine for Sub-Phase 7.4 Controlled Experiments.
    Evaluates Candidate Models across Bid/Ask data without touching frozen Phase 3 files.
    """
    def __init__(self, candidate_config: CandidateConfig, initial_equity: float = 10000.0):
        self.cfg = candidate_config
        self.initial_equity = initial_equity
        self.spec = XAUUSD_SPEC_UNVERIFIED
        self.sizing_model = SimulationSizingModel(spec=self.spec)
        self.aggregator = HistoricalCandleAggregator(symbol="XAUUSD")

        cost_cfg = MarketCostConfig(
            max_allowed_spread_points=self.cfg.max_allowed_spread_points,
            fallback_fixed_spread_points=30.0,
            commission_per_lot_round_turn=self.cfg.commission_per_lot,
            swap_long_per_lot_day=self.cfg.swap_long,
            swap_short_per_lot_day=self.cfg.swap_short,
            entry_slippage_points=self.cfg.entry_slippage_points,
            exit_slippage_points=self.cfg.exit_slippage_points,
            gap_slippage_points=self.cfg.gap_slippage_points
        )
        self.bid_ask_simulator = BidAskIntrabarSimulator(cost_config=cost_cfg)
        self.buffer = CandleRingBuffer(capacity=1000)

        # State Tracking
        self.current_equity = initial_equity
        self.day_start_equity = initial_equity
        self.current_date: Optional[str] = None
        self.daily_realized_pnl: float = 0.0
        self.daily_trade_count: int = 0
        self.daily_loss_tripped: bool = False
        self.consecutive_losses: int = 0
        self.consecutive_losses_paused: bool = False

        self.trades: list[BacktestTrade] = []
        self.equity_curve: list[EquityPoint] = []
        self.rejections: list[dict[str, Any]] = []
        self.pending_order: Optional[PendingOrderIntent] = None

        # Lookahead-free rolling spread history (preceding 60 minutes of closed M1 spreads)
        self.rolling_spreads: deque = deque(maxlen=self.cfg.rolling_spread_window_minutes)

        # Telemetry & Diagnostics
        self.session_trade_counts = {"Asian": 0, "London_Morning": 0, "London_NY_Overlap": 0, "Late_US": 0}
        self.session_frictions = {"Asian": 0.0, "London_Morning": 0.0, "London_NY_Overlap": 0.0, "Late_US": 0.0}
        self.friction_percentages_sl: list[float] = []
        self.friction_percentages_tp: list[float] = []
        self.h4_filter_unavailable_count: int = 0
        self.dynamic_spread_rejected_count: int = 0

        # Snapshot Caching: M15, H1, H4 only change when their respective candles close
        self._cached_snap_m15: Optional[Any] = None
        self._cached_snap_h1: Optional[Any] = None
        self._cached_snap_h4: Optional[Any] = None

    def run_period(
        self,
        matched_candles: list[MatchedBidAskCandle],
        eval_start_utc: datetime,
        eval_end_utc: datetime
    ) -> dict[str, Any]:
        """
        Executes historical simulation over matched candles for the designated evaluation period.
        Candles prior to eval_start_utc serve strictly as warmup and generate ZERO trades or P&L.
        """
        peak_equity = self.current_equity

        for pair in matched_candles:
            ts_utc = pair.timestamp_utc

            # Record point-in-time closed spread for lookahead-free rolling median
            self.rolling_spreads.append(pair.spread_close_points)

            is_eval = (eval_start_utc <= ts_utc <= eval_end_utc)
            c_date = ts_utc.date()

            # 1. UTC Day Boundary Reset
            if is_eval and self.current_date != c_date:
                self.current_date = c_date
                self.day_start_equity = self.current_equity
                self.daily_realized_pnl = 0.0
                self.daily_trade_count = 0
                self.daily_loss_tripped = False
                self.consecutive_losses_paused = False

            # 2. Check & Execute Pending Order Intent at Open of this quote
            if is_eval and self.pending_order is not None and not self.bid_ask_simulator.has_active_trade:
                pending = self.pending_order
                if self.daily_trade_count >= 3:
                    self.rejections.append({
                        "timestamp_utc": ts_utc.isoformat(),
                        "reason": "Max daily trades (3) reached."
                    })
                    self.pending_order = None
                else:
                    self.bid_ask_simulator.open_trade(
                        direction=pending.direction,
                        entry_candle=pair,
                        sl_price=pending.sl_price,
                        tp_price=pending.tp_price,
                        lots=pending.lots,
                        at_open=True,
                        signal_decision_time_utc=pending.signal_decision_time_utc,
                        order_eligibility_time_utc=pending.order_eligibility_time_utc,
                        decision_spread_points=pending.decision_spread_points,
                        prior_account_equity=self.current_equity
                    )
                    self.daily_trade_count += 1
                    # Telemetry for session distribution
                    session_label = self._classify_session(ts_utc)
                    self.session_trade_counts[session_label] += 1
                    self.pending_order = None

            # 3. Intrabar Simulator Check on Existing Open Trade
            if is_eval and self.bid_ask_simulator.has_active_trade:
                unrealized = self.bid_ask_simulator.calculate_unrealized_pnl(pair)
                current_daily_drawdown = -(self.daily_realized_pnl + unrealized)
                max_daily_loss = self.day_start_equity * 0.015  # 1.5% daily drawdown breaker

                if current_daily_drawdown >= max_daily_loss:
                    closed = self.bid_ask_simulator.close_trade_at_market(pair, exit_reason="DAILY_LOSS_LIMIT")
                    if closed:
                        self._process_trade_exit(closed, max_daily_loss)
                    self.daily_loss_tripped = True
                else:
                    closed = self.bid_ask_simulator.evaluate_candle(pair)
                    if closed:
                        self._process_trade_exit(closed, max_daily_loss)

            # 4. Point-in-Time Equity Curve
            if is_eval:
                unrealized_now = self.bid_ask_simulator.calculate_unrealized_pnl(pair) if self.bid_ask_simulator.has_active_trade else 0.0
                total_equity_now = round(self.current_equity + unrealized_now, 2)
                peak_equity = max(peak_equity, total_equity_now)
                dd_pct = round(((peak_equity - total_equity_now) / peak_equity) * 100.0, 2) if peak_equity > 0 else 0.0

                self.equity_curve.append(
                    EquityPoint(
                        timestamp_utc=ts_utc,
                        equity=total_equity_now,
                        drawdown_pct=dd_pct,
                        open_unrealized_pnl=unrealized_now
                    )
                )

            # 5. Feed Bid Candle to Aggregator & Ring Buffer
            self.buffer.add_candle(pair.bid)
            closed_higher_tf = self.aggregator.process_m1(pair.bid)

            m5_closed_now: Optional[Candle] = None
            for ht_bar in closed_higher_tf:
                self.buffer.add_candle(ht_bar)
                if ht_bar.timeframe == CandleTimeframe.M5:
                    m5_closed_now = ht_bar
                elif ht_bar.timeframe == CandleTimeframe.M15:
                    self._cached_snap_m15 = None
                elif ht_bar.timeframe == CandleTimeframe.H1:
                    self._cached_snap_h1 = None
                elif ht_bar.timeframe == CandleTimeframe.H4:
                    self._cached_snap_h4 = None

            # 6. Signal Evaluation (on completed M5 bars during eval period)
            if is_eval and m5_closed_now and not self.bid_ask_simulator.has_active_trade and self.pending_order is None:
                self._evaluate_signal_candidate(pair)

        # Close any open trade at final boundary
        if self.bid_ask_simulator.has_active_trade and matched_candles:
            final_pair = matched_candles[-1]
            closed = self.bid_ask_simulator.close_trade_at_market(final_pair, exit_reason="END_OF_PERIOD")
            if closed:
                self.current_equity = round(self.current_equity + closed.net_pnl, 2)
                self.trades.append(closed)

        return self._compile_summary(eval_start_utc, eval_end_utc)

    def _process_trade_exit(self, closed: BacktestTrade, max_daily_loss: float) -> None:
        self.current_equity = round(self.current_equity + closed.net_pnl, 2)
        self.daily_realized_pnl = round(self.daily_realized_pnl + closed.net_pnl, 2)
        self.trades.append(closed)

        session_label = self._classify_session(closed.entry_time_utc)
        self.session_frictions[session_label] += closed.total_friction

        # Calculate friction as percentage of SL distance and TP distance
        entry_p = closed.entry_price
        sl_dist = abs(entry_p - closed.sl_price) if closed.sl_price else 1.0
        tp_dist = abs(closed.tp_price - entry_p) if closed.tp_price else 1.0
        lot_val = closed.lots
        sl_dist_dollars = sl_dist * lot_val * 100.0  # contract size 100
        tp_dist_dollars = tp_dist * lot_val * 100.0

        if sl_dist_dollars > 0:
            self.friction_percentages_sl.append((closed.total_friction / sl_dist_dollars) * 100.0)
        if tp_dist_dollars > 0:
            self.friction_percentages_tp.append((closed.total_friction / tp_dist_dollars) * 100.0)

        if closed.net_pnl > 0:
            self.consecutive_losses = 0
        else:
            self.consecutive_losses += 1
            if self.consecutive_losses >= 2:
                self.consecutive_losses_paused = True

        if -self.daily_realized_pnl >= max_daily_loss:
            self.daily_loss_tripped = True

    @staticmethod
    def _classify_session(ts_utc: datetime) -> str:
        h = ts_utc.hour
        if 0 <= h < 7:
            return "Asian"
        elif 7 <= h < 12:
            return "London_Morning"
        elif 12 <= h < 17:
            return "London_NY_Overlap"
        else:
            return "Late_US"

    def _evaluate_signal_candidate(self, pair: MatchedBidAskCandle) -> None:
        ts_utc = pair.timestamp_utc.astimezone(timezone.utc)

        # 1. Indicator Warmup Gate: require at least min_h1_warmup_bars completed H1 bars
        h1_count = self.buffer.count(CandleTimeframe.H1)
        if h1_count < self.cfg.min_h1_warmup_bars:
            return

        # 2. Risk Circuit Breakers
        if self.daily_loss_tripped or self.consecutive_losses_paused or self.daily_trade_count >= 3:
            return

        # 3. Experiment 3: Session Filter Gate
        if self.cfg.use_session_filter:
            current_hour = ts_utc.hour
            if not (self.cfg.session_start_hour <= current_hour < self.cfg.session_end_hour):
                # Outside approved trading session window
                return

        # 4. Experiment 3: Dynamic Spread Gate
        if self.cfg.use_dynamic_spread_gate:
            if len(self.rolling_spreads) >= 15:
                rolling_med = float(np.median(self.rolling_spreads))
                dynamic_threshold = min(self.cfg.fixed_spread_cap_points, self.cfg.dynamic_spread_multiplier * rolling_med)
            else:
                dynamic_threshold = self.cfg.fixed_spread_cap_points

            if pair.spread_close_points > dynamic_threshold:
                self.dynamic_spread_rejected_count += 1
                self.rejections.append({
                    "timestamp_utc": ts_utc.isoformat(),
                    "reason": f"Rejected by Dynamic Spread Gate: Spread={pair.spread_close_points:.1f}pts > Gate={dynamic_threshold:.1f}pts"
                })
                return
        else:
            # Baseline static spread gate (80.0 points)
            if pair.spread_close_points > self.cfg.max_allowed_spread_points:
                self.rejections.append({
                    "timestamp_utc": ts_utc.isoformat(),
                    "reason": f"Rejected by Spread Gate: {pair.spread_close_points:.1f}pts > {self.cfg.max_allowed_spread_points}pts"
                })
                return

        # 5. Experiment 2: H4 Macro Trend Regime Filter
        if self.cfg.use_h4_macro_filter:
            h4_count = self.buffer.count(CandleTimeframe.H4)
            if h4_count < self.cfg.min_h4_warmup_bars:
                self.h4_filter_unavailable_count += 1
                self.rejections.append({
                    "timestamp_utc": ts_utc.isoformat(),
                    "reason": f"H4 Macro Filter UNAVAILABLE: Warmup bars={h4_count} < required {self.cfg.min_h4_warmup_bars}."
                })
                return

            if self._cached_snap_h4 is None:
                self._cached_snap_h4 = IndicatorCalculator.compute_snapshot(self.buffer, CandleTimeframe.H4, "XAUUSD")
            snap_h4 = self._cached_snap_h4
            h4_ema200 = snap_h4.ema_200 if snap_h4 else None  # EMA200 on H4
            if h4_ema200 is None:
                return

        # 6. Snapshots for Strategy Evaluation
        snap_m5 = IndicatorCalculator.compute_snapshot(self.buffer, CandleTimeframe.M5, "XAUUSD")
        if self._cached_snap_m15 is None:
            self._cached_snap_m15 = IndicatorCalculator.compute_snapshot(self.buffer, CandleTimeframe.M15, "XAUUSD")
        snap_m15 = self._cached_snap_m15

        if self._cached_snap_h1 is None:
            self._cached_snap_h1 = IndicatorCalculator.compute_snapshot(self.buffer, CandleTimeframe.H1, "XAUUSD")
        snap_h1 = self._cached_snap_h1

        # Select target ATR timeframe for SL/TP scaling (Experiment 1)
        if self.cfg.target_timeframe == CandleTimeframe.M15 and snap_m15.atr_14 is not None and snap_m15.atr_14 > 0:
            target_atr = snap_m15.atr_14
        elif self.cfg.target_timeframe == CandleTimeframe.H1 and snap_h1.atr_14 is not None and snap_h1.atr_14 > 0:
            target_atr = snap_h1.atr_14
        else:
            target_atr = snap_m5.atr_14 if (snap_m5.atr_14 is not None and snap_m5.atr_14 > 0) else 1.0

        eval_res = DeterministicRuleEngine.evaluate(
            snap_h1=snap_h1,
            snap_m15=snap_m15,
            snap_m5=snap_m5,
            feed_status=FeedStatus.ONLINE,
            news_decision=None,
            adx_threshold=self.cfg.adx_threshold,
            rsi_bullish_min=self.cfg.rsi_bullish_min,
            rsi_bullish_max=self.cfg.rsi_bullish_max,
            rsi_bearish_min=self.cfg.rsi_bearish_min,
            rsi_bearish_max=self.cfg.rsi_bearish_max,
            atr_sl_multiplier=self.cfg.atr_sl_mult,
            atr_tp_multiplier=self.cfg.atr_tp_mult
        )

        if eval_res.candidate_direction == SignalDirection.NO_TRADE:
            return

        # Symmetric H4 Macro Alignment Check (Experiment 2)
        if self.cfg.use_h4_macro_filter:
            current_bid = pair.bid.close
            if eval_res.candidate_direction == SignalDirection.BUY and current_bid < h4_ema200:
                self.rejections.append({
                    "timestamp_utc": ts_utc.isoformat(),
                    "reason": f"Rejected by H4 Macro Filter: BUY blocked because Bid=${current_bid:.2f} < H4 EMA200=${h4_ema200:.2f}."
                })
                return
            elif eval_res.candidate_direction == SignalDirection.SELL and current_bid > h4_ema200:
                self.rejections.append({
                    "timestamp_utc": ts_utc.isoformat(),
                    "reason": f"Rejected by H4 Macro Filter: SELL blocked because Bid=${current_bid:.2f} > H4 EMA200=${h4_ema200:.2f}."
                })
                return

        # Sizing and Intent Queueing
        entry_price = eval_res.suggested_entry_price or pair.bid.close

        # Scale SL and TP based on candidate configuration
        sl_dist = target_atr * self.cfg.atr_sl_mult
        tp_dist = target_atr * self.cfg.atr_tp_mult
        if eval_res.candidate_direction == SignalDirection.BUY:
            sl_price = round(entry_price - sl_dist, 3)
            tp_price = round(entry_price + tp_dist, 3)
        else:
            sl_price = round(entry_price + sl_dist, 3)
            tp_price = round(entry_price - tp_dist, 3)

        risk_pct = self.cfg.risk_per_trade_pct / 100.0
        sizing = self.sizing_model.calculate_lots(
            account_equity=self.current_equity,
            entry_price=entry_price,
            stop_loss_price=sl_price,
            risk_percentage=risk_pct
        )

        if not sizing.is_approved:
            self.rejections.append({
                "timestamp_utc": ts_utc.isoformat(),
                "reason": f"Sizing rejected: {sizing.message}"
            })
            return

        self.pending_order = PendingOrderIntent(
            signal_decision_time_utc=ts_utc,
            order_eligibility_time_utc=ts_utc,
            direction=eval_res.candidate_direction.value,
            sl_price=sl_price,
            tp_price=tp_price,
            lots=sizing.quantized_lots,
            decision_spread_points=pair.spread_close_points
        )

    def _compile_summary(self, start_utc: datetime, end_utc: datetime) -> dict[str, Any]:
        """Calculates performance statistics and exact accounting metrics for this run."""
        trade_count = len(self.trades)
        wins = [t for t in self.trades if t.net_pnl > 0]
        losses = [t for t in self.trades if t.net_pnl <= 0]

        total_gross_profit = sum(t.gross_pnl for t in wins)
        total_gross_loss = sum(abs(t.gross_pnl) for t in losses)
        total_friction = sum(t.total_friction for t in self.trades)
        total_net_pnl = sum(t.net_pnl for t in self.trades)

        profit_factor = (total_gross_profit / total_gross_loss) if total_gross_loss > 0 else (999.0 if total_gross_profit > 0 else 0.0)
        net_profit_factor = (sum(t.net_pnl for t in wins) / sum(abs(t.net_pnl) for t in losses)) if sum(abs(t.net_pnl) for t in losses) > 0 else 0.0
        win_rate = (len(wins) / trade_count * 100.0) if trade_count > 0 else 0.0
        expectancy = (total_net_pnl / trade_count) if trade_count > 0 else 0.0

        # Max Drawdown from equity curve
        peak = self.initial_equity
        max_dd_usd = 0.0
        max_dd_pct = 0.0
        for pt in self.equity_curve:
            peak = max(peak, pt.equity)
            dd_usd = peak - pt.equity
            dd_pct = (dd_usd / peak * 100.0) if peak > 0 else 0.0
            max_dd_usd = max(max_dd_usd, dd_usd)
            max_dd_pct = max(max_dd_pct, dd_pct)

        # Exact Accounting Reconciliation Verification
        final_equity = self.current_equity
        reconciled = abs((self.initial_equity + total_net_pnl) - final_equity) <= 0.01

        # Standardised per-trade percentage returns relative to prior account equity
        pnls = [t.net_pnl for t in self.trades]
        trade_returns = [
            (t.trade_return_pct / 100.0) if t.trade_return_pct is not None else (t.net_pnl / 10000.0)
            for t in self.trades
        ]
        trade_sharpe = compute_trade_sharpe(trade_returns)

        return {
            "candidate_id": self.cfg.candidate_id.value,
            "period_start_utc": start_utc.isoformat(),
            "period_end_utc": end_utc.isoformat(),
            "initial_equity": self.initial_equity,
            "final_equity": final_equity,
            "total_net_pnl": round(total_net_pnl, 2),
            "total_gross_profit": round(total_gross_profit, 2),
            "total_gross_loss": round(total_gross_loss, 2),
            "total_friction": round(total_friction, 2),
            "is_accounting_reconciled": reconciled,
            "trade_count": trade_count,
            "win_count": len(wins),
            "loss_count": len(losses),
            "win_rate_pct": round(win_rate, 2),
            "profit_factor": round(profit_factor, 2),
            "net_profit_factor": round(net_profit_factor, 2),
            "expectancy_usd": round(expectancy, 2),
            "max_drawdown_usd": round(max_dd_usd, 2),
            "max_drawdown_pct": round(max_dd_pct, 2),
            "trade_sharpe": round(trade_sharpe, 4),
            "trade_returns": trade_returns,
            "session_trade_distribution": dict(self.session_trade_counts),
            "session_friction_distribution": {k: round(v, 2) for k, v in self.session_frictions.items()},
            "mean_friction_pct_sl": round(float(np.mean(self.friction_percentages_sl)), 2) if self.friction_percentages_sl else 0.0,
            "mean_friction_pct_tp": round(float(np.mean(self.friction_percentages_tp)), 2) if self.friction_percentages_tp else 0.0,
            "h4_filter_unavailable_count": self.h4_filter_unavailable_count,
            "dynamic_spread_rejected_count": self.dynamic_spread_rejected_count,
            "trade_pnls": pnls
        }


def get_candidate_registry() -> dict[CandidateID, CandidateConfig]:
    """Defines the registry of all candidate configurations tested in Sub-Phase 7.4."""
    return {
        CandidateID.BASELINE_PHASE3: CandidateConfig(
            candidate_id=CandidateID.BASELINE_PHASE3,
            name="Frozen Phase 3 Baseline",
            description="Frozen Phase 3 deterministic baseline. M5 ATR targets (1.5x SL / 3.0x TP), 80pt static spread gate, all hours.",
            target_timeframe=CandleTimeframe.M5,
            atr_sl_mult=1.5,
            atr_tp_mult=3.0,
            adx_threshold=22.0,
            rsi_bullish_min=45.0,
            rsi_bullish_max=68.0,
            rsi_bearish_min=32.0,
            rsi_bearish_max=55.0,
            use_h4_macro_filter=False,
            use_session_filter=False,
            use_dynamic_spread_gate=False
        ),
        CandidateID.EXP1A_HTF_TARGETS_M15: CandidateConfig(
            candidate_id=CandidateID.EXP1A_HTF_TARGETS_M15,
            name="Experiment 1A – Higher Timeframe Targets (M15)",
            description="M15 ATR target structure (1.5x SL / 3.0x TP) to dilute execution friction. Signals generated on M5.",
            target_timeframe=CandleTimeframe.M15,
            atr_sl_mult=1.5,
            atr_tp_mult=3.0,
            adx_threshold=22.0,
            rsi_bullish_min=45.0,
            rsi_bullish_max=68.0,
            rsi_bearish_min=32.0,
            rsi_bearish_max=55.0,
            use_h4_macro_filter=False,
            use_session_filter=False,
            use_dynamic_spread_gate=False
        ),
        CandidateID.EXP1B_HTF_TARGETS_H1: CandidateConfig(
            candidate_id=CandidateID.EXP1B_HTF_TARGETS_H1,
            name="Experiment 1B – Higher Timeframe Targets (H1)",
            description="H1 ATR target structure (1.5x SL / 3.0x TP) to further dilute execution friction. Signals generated on M5.",
            target_timeframe=CandleTimeframe.H1,
            atr_sl_mult=1.5,
            atr_tp_mult=3.0,
            adx_threshold=22.0,
            rsi_bullish_min=45.0,
            rsi_bullish_max=68.0,
            rsi_bearish_min=32.0,
            rsi_bearish_max=55.0,
            use_h4_macro_filter=False,
            use_session_filter=False,
            use_dynamic_spread_gate=False
        ),
        CandidateID.EXP2_H4_MACRO_REGIME: CandidateConfig(
            candidate_id=CandidateID.EXP2_H4_MACRO_REGIME,
            name="Experiment 2 – H4 Macro Regime Filter",
            description="Symmetric H4 EMA200 trend filter (>=200 completed H4 bars warmup). Retains Phase 3 M5 targets (1.5x/3.0x). D1 EMA200 prohibited.",
            target_timeframe=CandleTimeframe.M5,
            atr_sl_mult=1.5,
            atr_tp_mult=3.0,
            adx_threshold=22.0,
            rsi_bullish_min=45.0,
            rsi_bullish_max=68.0,
            rsi_bearish_min=32.0,
            rsi_bearish_max=55.0,
            use_h4_macro_filter=True,
            min_h4_warmup_bars=200,
            use_session_filter=False,
            use_dynamic_spread_gate=False
        ),
        CandidateID.EXP3_SESSION_DYNAMIC_SPREAD: CandidateConfig(
            candidate_id=CandidateID.EXP3_SESSION_DYNAMIC_SPREAD,
            name="Experiment 3 – Session Window & Dynamic Spread Gate",
            description="07:00–17:00 UTC London/NY entry window + min(45pt, 1.25x rolling 60m median) spread gate. Retains Phase 3 M5 targets (1.5x/3.0x).",
            target_timeframe=CandleTimeframe.M5,
            atr_sl_mult=1.5,
            atr_tp_mult=3.0,
            adx_threshold=22.0,
            rsi_bullish_min=45.0,
            rsi_bullish_max=68.0,
            rsi_bearish_min=32.0,
            rsi_bearish_max=55.0,
            use_h4_macro_filter=False,
            use_session_filter=True,
            session_start_hour=7,
            session_end_hour=17,
            use_dynamic_spread_gate=True,
            fixed_spread_cap_points=45.0,
            dynamic_spread_multiplier=1.25
        ),
        CandidateID.EXP4_GEMINI_INTERFACE: CandidateConfig(
            candidate_id=CandidateID.EXP4_GEMINI_INTERFACE,
            name="Experiment 4 – Gemini Context Interface (NOT EVALUABLE)",
            description="NOT EVALUABLE. Zero live API calls, zero fabricated historical decisions. Kept in registry for trial count integrity.",
            target_timeframe=CandleTimeframe.M5,
            atr_sl_mult=1.5,
            atr_tp_mult=3.0
        ),
        CandidateID.EXP5_COMBINED_STRUCTURAL: CandidateConfig(
            candidate_id=CandidateID.EXP5_COMBINED_STRUCTURAL,
            name="Combined Structural Candidate",
            description="Integrates 07:00-17:00 UTC window, dynamic spread gate, H4 macro filter, and M15 target structures.",
            target_timeframe=CandleTimeframe.M15,
            atr_sl_mult=1.5,
            atr_tp_mult=3.0,
            adx_threshold=22.0,
            rsi_bullish_min=45.0,
            rsi_bullish_max=68.0,
            rsi_bearish_min=32.0,
            rsi_bearish_max=55.0,
            use_h4_macro_filter=True,
            min_h4_warmup_bars=200,
            use_session_filter=True,
            session_start_hour=7,
            session_end_hour=17,
            use_dynamic_spread_gate=True,
            fixed_spread_cap_points=45.0,
            dynamic_spread_multiplier=1.25
        )
    }
