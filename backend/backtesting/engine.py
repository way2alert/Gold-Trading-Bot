"""
Historical Backtesting Orchestrator Engine.
Project: XAUUSD AI TRADER v2.1

Orchestrates data replay, lookahead-free candle aggregation, deterministic strategy
rule evaluation, position sizing, pessimistic intrabar simulation, and equity tracking.
Produces complete BacktestReport with full auditability, data sufficiency checks,
and exact accounting reconciliation.
"""
from typing import Optional, Any, Union
from datetime import datetime, timezone
import threading

from backend.core.types import Candle, CandleTimeframe, FeedStatus
from backend.core.logger import logger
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
    SpreadFilter,
    PendingOrderIntent
)
from backend.backtesting.metrics import MetricsCalculator


class BacktestCancelledError(Exception):
    """Raised when historical backtest is cancelled via cooperative cancellation token."""
    pass


class HistoricalBacktestEngine:
    """
    Main Historical Backtesting Orchestrator.
    
    Guarantees:
    1. Zero Lookahead: Candles and indicators are strictly point-in-time.
    2. Conservative Execution: Intrabar simulator prioritizes SL over TP on collision.
    3. Strict Risk Manager Invariants:
       - 0.5% risk per trade.
       - Max 1 open paper position.
       - Max 3 trades per day.
       - Max 1.5% daily drawdown (active liquidation at market upon breach).
       - Pause after 2 consecutive losses.
    4. Exact Friction & Accounting Reconciliation:
       - Initial + Net PnL == Final Equity
       - Gross PnL - Total Friction == Net PnL
    5. Indicator Warm-up Protection:
       - Strictly enforces 200 completed H1 candles for H1 EMA 200.
       - No trades can be opened during the warm-up period.
    """

    def __init__(self, config: Optional[BacktestConfiguration] = None):
        self.config = config or BacktestConfiguration()
        if self.config.mode == BacktestMode.HISTORICAL_STRATEGY:
            # Enforce H1 EMA 200 warm-up strictly in HISTORICAL_STRATEGY mode
            self.config.require_h1_warmup = True
            self.config.min_h1_warmup_bars = 200
        self.spec = XAUUSD_SPEC_UNVERIFIED
        self.sizing_model = SimulationSizingModel(spec=self.spec)
        self.aggregator = HistoricalCandleAggregator(symbol=self.config.symbol)
        self.simulator = IntrabarSimulator(config=self.config)
        
        cost_cfg = MarketCostConfig(
            max_allowed_spread_points=self.config.max_allowed_spread_points,
            fallback_fixed_spread_points=self.config.spread_points,
            commission_per_lot_round_turn=self.config.commission_per_lot,
            swap_long_per_lot_day=self.config.swap_long_per_lot_day,
            swap_short_per_lot_day=self.config.swap_short_per_lot_day,
            entry_slippage_points=self.config.entry_slippage_points,
            exit_slippage_points=self.config.exit_slippage_points,
            gap_slippage_points=self.config.gap_slippage_points,
        )
        self.bid_ask_simulator = BidAskIntrabarSimulator(cost_config=cost_cfg)
        self.buffer = CandleRingBuffer(capacity=1000)

        # State Tracking
        self._current_equity: float = self.config.initial_equity
        self._day_start_equity: float = self.config.initial_equity
        self._current_date: Optional[str] = None
        self._daily_realized_pnl: float = 0.0
        self._daily_trade_count: int = 0
        self._daily_loss_tripped: bool = False
        self._consecutive_losses: int = 0
        self._consecutive_losses_paused: bool = False

        self._trades: list[BacktestTrade] = []
        self._equity_curve: list[EquityPoint] = []
        self._rejections: list[dict[str, Any]] = []
        self._pending_order_single: Optional[PendingOrderIntent] = None
        self._pending_order_bid_ask: Optional[PendingOrderIntent] = None

    def run(
        self,
        m1_candles: Union[list[Candle], list[MatchedBidAskCandle]],
        quality_report: HistoricalDataQualityReport,
        cancel_event: Optional[threading.Event] = None,
        eval_start_utc: Optional[datetime] = None
    ) -> BacktestReport:
        """
        Executes historical backtest over provided chronological candles.
        Automatically uses Bid/Ask execution model if MatchedBidAskCandle items are passed,
        or legacy single-stream model if standard Candle items are passed.
        Supports cooperative cancellation via optional threading.Event.
        Supports decoupled warmup via optional eval_start_utc.
        """
        if not m1_candles:
            raise ValueError("Cannot run backtest: candle dataset is empty.")

        effective_eval_start = eval_start_utc or getattr(self.config, "eval_start_utc", None)

        if isinstance(m1_candles[0], MatchedBidAskCandle):
            return self._run_bid_ask(m1_candles, quality_report, cancel_event, effective_eval_start)
        return self._run_single_stream(m1_candles, quality_report, cancel_event, effective_eval_start)

    def _run_single_stream(
        self,
        m1_candles: list[Candle],
        quality_report: HistoricalDataQualityReport,
        cancel_event: Optional[threading.Event] = None,
        eval_start_utc: Optional[datetime] = None
    ) -> BacktestReport:
        """Executes single-stream benchmark simulation with fixed spread assumptions."""

        start_time_utc = datetime.now(timezone.utc)
        self._current_equity = self.config.initial_equity
        self._day_start_equity = self.config.initial_equity
        self._current_date = None
        self._daily_realized_pnl = 0.0
        self._daily_trade_count = 0
        self._daily_loss_tripped = False
        self._consecutive_losses = 0
        self._consecutive_losses_paused = False
        self._trades = []
        self._equity_curve = []
        self._rejections = []
        self._pending_order_single = None

        peak_equity = self.config.initial_equity

        for candle in m1_candles:
            # Check cooperative cancellation token every candle
            if cancel_event is not None and cancel_event.is_set():
                logger.info(
                    f"[HistoricalBacktestEngine] Cancellation token observed at {candle.timestamp_utc}. "
                    "Aborting historical backtest run cleanly."
                )
                raise BacktestCancelledError("Historical backtest execution was cancelled.")

            ts_utc = candle.timestamp_utc.astimezone(timezone.utc)
            date_str = ts_utc.strftime("%Y-%m-%d")

            is_eval_active = (eval_start_utc is None) or (ts_utc >= eval_start_utc)

            # ------------------------------------------------------------------
            # 1. UTC Day Boundary Transition & Daily Risk Limits Reset
            # ------------------------------------------------------------------
            if is_eval_active and self._current_date != date_str:
                self._current_date = date_str
                self._day_start_equity = self._current_equity
                self._daily_realized_pnl = 0.0
                self._daily_trade_count = 0
                self._daily_loss_tripped = False
                self._consecutive_losses_paused = False

            # ------------------------------------------------------------------
            # 2. Check & Execute Pending Order on First Subsequent Quote (Open)
            # ------------------------------------------------------------------
            if is_eval_active:
                self._execute_pending_order_single(candle)

            # ------------------------------------------------------------------
            # 3. Intrabar Simulator Check on Existing Open Trade
            # ------------------------------------------------------------------
            if is_eval_active and self.simulator.has_active_trade:
                # 3a. Active Capital Protection: Check daily equity drawdown
                unrealized = self.simulator.calculate_unrealized_pnl(candle)
                current_daily_drawdown = -(self._daily_realized_pnl + unrealized)
                max_daily_loss = self._day_start_equity * (self.config.max_daily_loss_pct / 100.0)

                if current_daily_drawdown >= max_daily_loss:
                    logger.warning(
                        f"DAILY LOSS LIMIT REACHED in backtest at {ts_utc}: "
                        f"Drawdown=${current_daily_drawdown:.2f} >= Limit=${max_daily_loss:.2f}. "
                        "Liquidating open trade at market."
                    )
                    closed_trade = self.simulator.close_trade_at_market(candle, exit_reason="DAILY_LOSS_LIMIT")
                    if closed_trade:
                        self._process_trade_exit(closed_trade, max_daily_loss)
                    self._daily_loss_tripped = True
                else:
                    # 3b. Standard SL/TP Intrabar Evaluation
                    closed_trade = self.simulator.evaluate_candle(candle)
                    if closed_trade:
                        self._process_trade_exit(closed_trade, max_daily_loss)

            # ------------------------------------------------------------------
            # 4. Record Point-in-Time Equity Point
            # ------------------------------------------------------------------
            if is_eval_active:
                unrealized_now = self.simulator.calculate_unrealized_pnl(candle) if self.simulator.has_active_trade else 0.0
                total_equity_now = round(self._current_equity + unrealized_now, 2)
                peak_equity = max(peak_equity, total_equity_now)
                dd_pct = round(((peak_equity - total_equity_now) / peak_equity) * 100.0, 2) if peak_equity > 0 else 0.0

                self._equity_curve.append(
                    EquityPoint(
                        timestamp_utc=ts_utc,
                        equity=total_equity_now,
                        drawdown_pct=dd_pct,
                        open_unrealized_pnl=unrealized_now
                    )
                )

            # ------------------------------------------------------------------
            # 5. Feed M1 Candle to Historical Aggregator
            # ------------------------------------------------------------------
            self.buffer.add_candle(candle)
            closed_higher_tf_candles = self.aggregator.process_m1(candle)

            m5_closed_now: Optional[Candle] = None
            for ht_candle in closed_higher_tf_candles:
                self.buffer.add_candle(ht_candle)
                if ht_candle.timeframe == CandleTimeframe.M5:
                    m5_closed_now = ht_candle

            # ------------------------------------------------------------------
            # 6. Deterministic Signal Generation (Evaluated on Completed M5 Bars)
            # ------------------------------------------------------------------
            if is_eval_active and m5_closed_now and not self.simulator.has_active_trade and self._pending_order_single is None:
                self._evaluate_signal_candidate(candle)

        # ----------------------------------------------------------------------
        # 6. Post-Run Finalization: Close any trailing position at final close
        # ----------------------------------------------------------------------
        if self.simulator.has_active_trade and m1_candles:
            final_candle = m1_candles[-1]
            closed_trade = self.simulator.close_trade_at_market(final_candle, exit_reason="END_OF_BACKTEST")
            if closed_trade:
                self._current_equity = round(self._current_equity + closed_trade.net_pnl, 2)
                self._trades.append(closed_trade)

        # ----------------------------------------------------------------------
        # 7. Compute Quantitative Performance Metrics & Reconcile
        # ----------------------------------------------------------------------
        active_candles = [c for c in m1_candles if eval_start_utc is None or c.timestamp_utc.astimezone(timezone.utc) >= eval_start_utc]
        total_days = max(1.0, len(active_candles) / 1440.0)
        metrics = MetricsCalculator.calculate(
            initial_equity=self.config.initial_equity,
            trades=self._trades,
            equity_curve=self._equity_curve,
            total_trading_days=total_days
        )

        daily_breakdown = MetricsCalculator.calculate_period_breakdown(self._trades, period_type="day")
        weekly_breakdown = MetricsCalculator.calculate_period_breakdown(self._trades, period_type="week")
        monthly_breakdown = MetricsCalculator.calculate_period_breakdown(self._trades, period_type="month")

        return BacktestReport(
            strategy_version="v2.1",
            mode=self.config.mode,
            execution_timestamp_utc=start_time_utc,
            dataset_identifier=quality_report.dataset_identifier,
            dataset_sha256=quality_report.sha256_hash,
            config_snapshot=self.config,
            data_quality=quality_report,
            metrics=metrics,
            trades=self._trades,
            equity_curve=self._equity_curve,
            rejections=self._rejections,
            daily_breakdown=daily_breakdown,
            weekly_breakdown=weekly_breakdown,
            monthly_breakdown=monthly_breakdown
        )

    def _process_trade_exit(self, closed_trade: BacktestTrade, max_daily_loss: float) -> None:
        """Updates internal equity and risk streaks upon trade completion."""
        self._current_equity = round(self._current_equity + closed_trade.net_pnl, 2)
        self._daily_realized_pnl = round(self._daily_realized_pnl + closed_trade.net_pnl, 2)
        self._trades.append(closed_trade)

        if closed_trade.net_pnl > 0:
            self._consecutive_losses = 0
        else:
            self._consecutive_losses += 1
            if self._consecutive_losses >= self.config.max_consecutive_losses:
                self._consecutive_losses_paused = True

        if -self._daily_realized_pnl >= max_daily_loss:
            self._daily_loss_tripped = True

    def _evaluate_signal_candidate(self, current_m1: Candle) -> None:
        """Evaluates multi-timeframe deterministic rules against completed buffers."""
        ts_utc = current_m1.timestamp_utc.astimezone(timezone.utc)

        # 1. Warm-up and Data Sufficiency Gate
        if self.config.require_h1_warmup:
            h1_count = self.buffer.count(CandleTimeframe.H1)
            if h1_count < self.config.min_h1_warmup_bars:
                # Still within indicator warm-up phase: never generate trades
                return

        # 2. Risk Manager Circuit Breaker Guards
        if self._daily_loss_tripped:
            self._rejections.append({
                "timestamp_utc": ts_utc.isoformat(),
                "reason": "Rejected: 1.5% Daily Loss Limit reached for current UTC day."
            })
            return

        if self._consecutive_losses_paused:
            self._rejections.append({
                "timestamp_utc": ts_utc.isoformat(),
                "reason": f"Rejected: Consecutive losses pause ({self.config.max_consecutive_losses}) active."
            })
            return

        if self._daily_trade_count >= self.config.max_daily_trades:
            self._rejections.append({
                "timestamp_utc": ts_utc.isoformat(),
                "reason": f"Rejected: Max daily trades ({self.config.max_daily_trades}) reached for current UTC day."
            })
            return

        # 3. Indicator Snapshots
        snap_m5 = IndicatorCalculator.compute_snapshot(self.buffer, CandleTimeframe.M5, self.config.symbol)
        snap_m15 = IndicatorCalculator.compute_snapshot(self.buffer, CandleTimeframe.M15, self.config.symbol)
        snap_h1 = IndicatorCalculator.compute_snapshot(self.buffer, CandleTimeframe.H1, self.config.symbol)

        fixed_spread_usd = self.config.spread_points * self.spec.tick_size

        eval_res = DeterministicRuleEngine.evaluate(
            snap_h1=snap_h1,
            snap_m15=snap_m15,
            snap_m5=snap_m5,
            feed_status=FeedStatus.ONLINE,
            news_decision=None,
            adx_threshold=self.config.adx_threshold,
            rsi_bullish_min=self.config.rsi_bullish_min,
            rsi_bullish_max=self.config.rsi_bullish_max,
            rsi_bearish_min=self.config.rsi_bearish_min,
            rsi_bearish_max=self.config.rsi_bearish_max,
            atr_sl_multiplier=self.config.atr_sl_multiplier,
            atr_tp_multiplier=self.config.atr_tp_multiplier,
            signal_spread_usd=fixed_spread_usd
        )

        if eval_res.candidate_direction == SignalDirection.NO_TRADE:
            return

        # 4. Position Sizing
        entry_price = eval_res.suggested_entry_price or current_m1.close
        sl_price = eval_res.suggested_sl_price
        tp_price = eval_res.suggested_tp_price

        if sl_price is None or tp_price is None:
            self._rejections.append({
                "timestamp_utc": ts_utc.isoformat(),
                "reason": "Rejected: Missing suggested SL or TP price."
            })
            return

        risk_pct = self.config.risk_per_trade_pct / 100.0
        entry_slippage_usd = self.config.entry_slippage_points * self.spec.tick_size
        exit_slippage_usd = self.config.exit_slippage_points * self.spec.tick_size
        commission_per_lot = self.config.commission_per_lot

        sizing_res = self.sizing_model.calculate_lots(
            account_equity=self._current_equity,
            entry_price=entry_price,
            stop_loss_price=sl_price,
            direction=eval_res.candidate_direction.value,
            signal_spread_usd=fixed_spread_usd,
            entry_slippage_usd=entry_slippage_usd,
            exit_slippage_usd=exit_slippage_usd,
            commission_per_lot=commission_per_lot,
            risk_percentage=risk_pct
        )

        if not sizing_res.is_approved:
            self._rejections.append({
                "timestamp_utc": ts_utc.isoformat(),
                "reason": f"Sizing rejected: {sizing_res.message}"
            })
            return

        # 5. Queue Pending Order Intent for First Subsequent Historical Quote
        self._pending_order_single = PendingOrderIntent(
            signal_decision_time_utc=ts_utc,
            order_eligibility_time_utc=ts_utc,
            direction=eval_res.candidate_direction.value,
            sl_price=sl_price,
            tp_price=tp_price,
            lots=sizing_res.quantized_lots,
            decision_spread_points=self.config.spread_points
        )

    def _run_bid_ask(
        self,
        matched_candles: list[MatchedBidAskCandle],
        quality_report: HistoricalDataQualityReport,
        cancel_event: Optional[threading.Event] = None,
        eval_start_utc: Optional[datetime] = None
    ) -> BacktestReport:
        """
        Executes historical backtest over synchronized MatchedBidAskCandle items.
        - Long entries fill at Ask, exits evaluate on Bid.
        - Short entries fill at Bid, exits evaluate on Ask.
        - Point-in-time spread filter rejects entries when spread > max_allowed_spread_points.
        - Supports decoupled warmup via optional eval_start_utc.
        """
        start_time_utc = datetime.now(timezone.utc)
        self._current_equity = self.config.initial_equity
        self._day_start_equity = self.config.initial_equity
        self._current_date = None
        self._daily_realized_pnl = 0.0
        self._daily_trade_count = 0
        self._daily_loss_tripped = False
        self._consecutive_losses = 0
        self._consecutive_losses_paused = False
        self._trades = []
        self._equity_curve = []
        self._rejections = []
        self._pending_order_bid_ask = None

        peak_equity = self.config.initial_equity

        for pair in matched_candles:
            if cancel_event is not None and cancel_event.is_set():
                logger.info(
                    f"[HistoricalBacktestEngine] Cancellation token observed at {pair.timestamp_utc}. "
                    "Aborting historical backtest run cleanly."
                )
                raise BacktestCancelledError("Historical backtest execution was cancelled.")

            ts_utc = pair.timestamp_utc.astimezone(timezone.utc)
            date_str = ts_utc.strftime("%Y-%m-%d")

            is_eval_active = (eval_start_utc is None) or (ts_utc >= eval_start_utc)

            # ------------------------------------------------------------------
            # 1. UTC Day Boundary Transition & Daily Risk Limits Reset
            # ------------------------------------------------------------------
            if is_eval_active and self._current_date != date_str:
                self._current_date = date_str
                self._day_start_equity = self._current_equity
                self._daily_realized_pnl = 0.0
                self._daily_trade_count = 0
                self._daily_loss_tripped = False
                self._consecutive_losses_paused = False

            # ------------------------------------------------------------------
            # 2. Check & Execute Pending Order on Subsequent Historical Quote (Open)
            # ------------------------------------------------------------------
            if is_eval_active:
                self._execute_pending_order_bid_ask(pair)

            # ------------------------------------------------------------------
            # 3. Intrabar Simulator Check on Existing Open Trade
            # ------------------------------------------------------------------
            if is_eval_active and self.bid_ask_simulator.has_active_trade:
                unrealized = self.bid_ask_simulator.calculate_unrealized_pnl(pair)
                current_daily_drawdown = -(self._daily_realized_pnl + unrealized)
                max_daily_loss = self._day_start_equity * (self.config.max_daily_loss_pct / 100.0)

                if current_daily_drawdown >= max_daily_loss:
                    logger.warning(
                        f"DAILY LOSS LIMIT REACHED in Bid/Ask backtest at {ts_utc}: "
                        f"Drawdown=${current_daily_drawdown:.2f} >= Limit=${max_daily_loss:.2f}. "
                        "Liquidating open trade at market."
                    )
                    closed_trade = self.bid_ask_simulator.close_trade_at_market(pair, exit_reason="DAILY_LOSS_LIMIT")
                    if closed_trade:
                        self._process_trade_exit(closed_trade, max_daily_loss)
                    self._daily_loss_tripped = True
                else:
                    closed_trade = self.bid_ask_simulator.evaluate_candle(pair)
                    if closed_trade:
                        self._process_trade_exit(closed_trade, max_daily_loss)

            # ------------------------------------------------------------------
            # 4. Record Point-in-Time Equity Point
            # ------------------------------------------------------------------
            if is_eval_active:
                unrealized_now = self.bid_ask_simulator.calculate_unrealized_pnl(pair) if self.bid_ask_simulator.has_active_trade else 0.0
                total_equity_now = round(self._current_equity + unrealized_now, 2)
                peak_equity = max(peak_equity, total_equity_now)
                dd_pct = round(((peak_equity - total_equity_now) / peak_equity) * 100.0, 2) if peak_equity > 0 else 0.0

                self._equity_curve.append(
                    EquityPoint(
                        timestamp_utc=ts_utc,
                        equity=total_equity_now,
                        drawdown_pct=dd_pct,
                        open_unrealized_pnl=unrealized_now
                    )
                )

            # ------------------------------------------------------------------
            # 5. Feed Bid Candle to Historical Aggregator for Indicator Calculation
            # ------------------------------------------------------------------
            self.buffer.add_candle(pair.bid)
            closed_higher_tf_candles = self.aggregator.process_m1(pair.bid)

            m5_closed_now: Optional[Candle] = None
            for ht_candle in closed_higher_tf_candles:
                self.buffer.add_candle(ht_candle)
                if ht_candle.timeframe == CandleTimeframe.M5:
                    m5_closed_now = ht_candle

            # ------------------------------------------------------------------
            # 6. Deterministic Signal Generation (Evaluated on Completed M5 Bars)
            # ------------------------------------------------------------------
            if is_eval_active and m5_closed_now and not self.bid_ask_simulator.has_active_trade and self._pending_order_bid_ask is None:
                self._evaluate_signal_candidate_bid_ask(pair)

        # 6. Post-Run Finalization: Close any trailing position at final close
        if self.bid_ask_simulator.has_active_trade and matched_candles:
            final_pair = matched_candles[-1]
            closed_trade = self.bid_ask_simulator.close_trade_at_market(final_pair, exit_reason="END_OF_BACKTEST")
            if closed_trade:
                self._current_equity = round(self._current_equity + closed_trade.net_pnl, 2)
                self._trades.append(closed_trade)

        # 7. Compute Quantitative Performance Metrics & Reconcile
        active_candles = [p for p in matched_candles if eval_start_utc is None or p.timestamp_utc.astimezone(timezone.utc) >= eval_start_utc]
        total_days = max(1.0, len(active_candles) / 1440.0)
        metrics = MetricsCalculator.calculate(
            initial_equity=self.config.initial_equity,
            trades=self._trades,
            equity_curve=self._equity_curve,
            total_trading_days=total_days
        )

        daily_breakdown = MetricsCalculator.calculate_period_breakdown(self._trades, period_type="day")
        weekly_breakdown = MetricsCalculator.calculate_period_breakdown(self._trades, period_type="week")
        monthly_breakdown = MetricsCalculator.calculate_period_breakdown(self._trades, period_type="month")

        return BacktestReport(
            strategy_version="v2.1",
            mode=self.config.mode,
            execution_timestamp_utc=start_time_utc,
            dataset_identifier=quality_report.dataset_identifier,
            dataset_sha256=quality_report.sha256_hash,
            config_snapshot=self.config,
            data_quality=quality_report,
            metrics=metrics,
            trades=self._trades,
            equity_curve=self._equity_curve,
            rejections=self._rejections,
            daily_breakdown=daily_breakdown,
            weekly_breakdown=weekly_breakdown,
            monthly_breakdown=monthly_breakdown
        )

    def _evaluate_signal_candidate_bid_ask(self, pair: MatchedBidAskCandle) -> None:
        """Evaluates multi-timeframe rules and SpreadFilter on matched Bid/Ask pair."""
        ts_utc = pair.timestamp_utc.astimezone(timezone.utc)

        # 1. Warm-up and Data Sufficiency Gate
        if self.config.require_h1_warmup:
            h1_count = self.buffer.count(CandleTimeframe.H1)
            if h1_count < self.config.min_h1_warmup_bars:
                return

        # 2. Risk Manager Circuit Breaker Guards
        if self._daily_loss_tripped:
            self._rejections.append({
                "timestamp_utc": ts_utc.isoformat(),
                "reason": "Rejected: 1.5% Daily Loss Limit reached for current UTC day."
            })
            return

        if self._consecutive_losses_paused:
            self._rejections.append({
                "timestamp_utc": ts_utc.isoformat(),
                "reason": f"Rejected: Consecutive losses pause ({self.config.max_consecutive_losses}) active."
            })
            return

        if self._daily_trade_count >= self.config.max_daily_trades:
            self._rejections.append({
                "timestamp_utc": ts_utc.isoformat(),
                "reason": f"Rejected: Max daily trades ({self.config.max_daily_trades}) reached for current UTC day."
            })
            return

        # 3. Dynamic Spread Filter Gate (Evaluated at Entry Decision Point with ZERO lookahead)
        is_spread_ok, spread_rejection = SpreadFilter.evaluate(
            spread_points=pair.spread_close_points,
            max_allowed_spread_points=self.config.max_allowed_spread_points
        )
        if not is_spread_ok:
            self._rejections.append({
                "timestamp_utc": ts_utc.isoformat(),
                "reason": spread_rejection
            })
            return

        # 4. Indicator Snapshots
        snap_m5 = IndicatorCalculator.compute_snapshot(self.buffer, CandleTimeframe.M5, self.config.symbol)
        snap_m15 = IndicatorCalculator.compute_snapshot(self.buffer, CandleTimeframe.M15, self.config.symbol)
        snap_h1 = IndicatorCalculator.compute_snapshot(self.buffer, CandleTimeframe.H1, self.config.symbol)

        eval_res = DeterministicRuleEngine.evaluate(
            snap_h1=snap_h1,
            snap_m15=snap_m15,
            snap_m5=snap_m5,
            feed_status=FeedStatus.ONLINE,
            news_decision=None,
            adx_threshold=self.config.adx_threshold,
            rsi_bullish_min=self.config.rsi_bullish_min,
            rsi_bullish_max=self.config.rsi_bullish_max,
            rsi_bearish_min=self.config.rsi_bearish_min,
            rsi_bearish_max=self.config.rsi_bearish_max,
            atr_sl_multiplier=self.config.atr_sl_multiplier,
            atr_tp_multiplier=self.config.atr_tp_multiplier,
            signal_spread_usd=pair.spread_close_usd,
            ask_close=pair.ask.close
        )

        if eval_res.candidate_direction == SignalDirection.NO_TRADE:
            return

        # 5. Position Sizing
        entry_price = eval_res.suggested_entry_price or pair.bid.close
        sl_price = eval_res.suggested_sl_price
        tp_price = eval_res.suggested_tp_price

        if sl_price is None or tp_price is None:
            self._rejections.append({
                "timestamp_utc": ts_utc.isoformat(),
                "reason": "Rejected: Missing suggested SL or TP price."
            })
            return

        risk_pct = self.config.risk_per_trade_pct / 100.0
        entry_slippage_usd = self.config.entry_slippage_points * self.spec.tick_size
        exit_slippage_usd = self.config.exit_slippage_points * self.spec.tick_size
        commission_per_lot = self.config.commission_per_lot

        sizing_res = self.sizing_model.calculate_lots(
            account_equity=self._current_equity,
            entry_price=entry_price,
            stop_loss_price=sl_price,
            direction=eval_res.candidate_direction.value,
            signal_spread_usd=pair.spread_close_usd,
            entry_slippage_usd=entry_slippage_usd,
            exit_slippage_usd=exit_slippage_usd,
            commission_per_lot=commission_per_lot,
            risk_percentage=risk_pct
        )

        if not sizing_res.is_approved:
            self._rejections.append({
                "timestamp_utc": ts_utc.isoformat(),
                "reason": f"Sizing rejected: {sizing_res.message}"
            })
            return

        # 6. Queue Pending Order Intent for First Subsequent Historical Quote
        self._pending_order_bid_ask = PendingOrderIntent(
            signal_decision_time_utc=ts_utc,
            order_eligibility_time_utc=ts_utc,
            direction=eval_res.candidate_direction.value,
            sl_price=sl_price,
            tp_price=tp_price,
            lots=sizing_res.quantized_lots,
            decision_spread_points=pair.spread_close_points
        )

    def _execute_pending_order_single(self, candle: Candle) -> None:
        """Executes or rejects pending single-stream order at candle open."""
        if self._pending_order_single is None or self.simulator.has_active_trade:
            return

        pending = self._pending_order_single
        ts_utc = candle.timestamp_utc.astimezone(timezone.utc)

        if self._daily_trade_count >= self.config.max_daily_trades:
            self._rejections.append({
                "timestamp_utc": ts_utc.isoformat(),
                "reason": f"Execution rejected: Max daily trades ({self.config.max_daily_trades}) reached for current UTC day."
            })
            self._pending_order_single = None
            return

        # Stage 2 Pre-Fill Risk Revalidation immediately before simulated entry fill
        actual_entry_quote = candle.open
        entry_slippage_usd = self.config.entry_slippage_points * self.spec.tick_size
        exit_slippage_usd = self.config.exit_slippage_points * self.spec.tick_size
        commission_per_lot = self.config.commission_per_lot
        risk_pct = self.config.risk_per_trade_pct / 100.0

        reval_res = self.sizing_model.revalidate_risk_at_fill(
            account_equity=self._current_equity,
            direction=pending.direction,
            initial_approved_lots=pending.lots,
            actual_entry_quote=actual_entry_quote,
            sl_price=pending.sl_price,
            entry_slippage_usd=entry_slippage_usd,
            exit_slippage_usd=exit_slippage_usd,
            commission_per_lot=commission_per_lot,
            risk_percentage=risk_pct,
            quote_to_account_rate=1.0
        )

        if not reval_res.is_approved:
            self._rejections.append({
                "timestamp_utc": ts_utc.isoformat(),
                "reason": f"Execution revalidation rejected: {reval_res.message}"
            })
            self._pending_order_single = None
            return

        self.simulator.open_trade(
            direction=pending.direction,
            entry_candle=candle,
            sl_price=pending.sl_price,
            tp_price=pending.tp_price,
            lots=reval_res.quantized_lots,
            at_open=True
        )
        self._daily_trade_count += 1
        self._pending_order_single = None

    def _execute_pending_order_bid_ask(self, pair: MatchedBidAskCandle) -> None:
        """Executes or rejects pending Bid/Ask matched order at candle open."""
        if self._pending_order_bid_ask is None or self.bid_ask_simulator.has_active_trade:
            return

        pending = self._pending_order_bid_ask
        ts_utc = pair.timestamp_utc.astimezone(timezone.utc)

        # A. Execution-Time Spread Validation
        is_exec_spread_ok, exec_spread_rejection = SpreadFilter.evaluate(
            spread_points=pair.spread_open_points,
            max_allowed_spread_points=self.config.max_allowed_spread_points
        )
        if not is_exec_spread_ok:
            self._rejections.append({
                "timestamp_utc": ts_utc.isoformat(),
                "reason": f"Execution rejected at open: {exec_spread_rejection}"
            })
            self._pending_order_bid_ask = None
            return

        # B. Daily Trade Count Gate at Execution Time
        if self._daily_trade_count >= self.config.max_daily_trades:
            self._rejections.append({
                "timestamp_utc": ts_utc.isoformat(),
                "reason": f"Execution rejected: Max daily trades ({self.config.max_daily_trades}) reached for current UTC day."
            })
            self._pending_order_bid_ask = None
            return

        # Stage 2 Pre-Fill Risk Revalidation immediately before simulated entry fill
        actual_entry_quote = pair.ask.open if pending.direction == "BUY" else pair.bid.open
        entry_slippage_usd = self.config.entry_slippage_points * self.spec.tick_size
        exit_slippage_usd = self.config.exit_slippage_points * self.spec.tick_size
        commission_per_lot = self.config.commission_per_lot
        risk_pct = self.config.risk_per_trade_pct / 100.0

        reval_res = self.sizing_model.revalidate_risk_at_fill(
            account_equity=self._current_equity,
            direction=pending.direction,
            initial_approved_lots=pending.lots,
            actual_entry_quote=actual_entry_quote,
            sl_price=pending.sl_price,
            entry_slippage_usd=entry_slippage_usd,
            exit_slippage_usd=exit_slippage_usd,
            commission_per_lot=commission_per_lot,
            risk_percentage=risk_pct,
            quote_to_account_rate=1.0
        )

        if not reval_res.is_approved:
            self._rejections.append({
                "timestamp_utc": ts_utc.isoformat(),
                "reason": f"Execution revalidation rejected: {reval_res.message}"
            })
            self._pending_order_bid_ask = None
            return

        # C. Execute on first eligible subsequent historical quote at open
        self.bid_ask_simulator.open_trade(
            direction=pending.direction,
            entry_candle=pair,
            sl_price=pending.sl_price,
            tp_price=pending.tp_price,
            lots=reval_res.quantized_lots,
            at_open=True,
            signal_decision_time_utc=pending.signal_decision_time_utc,
            order_eligibility_time_utc=pending.order_eligibility_time_utc,
            decision_spread_points=pending.decision_spread_points
        )
        self._daily_trade_count += 1
        self._pending_order_bid_ask = None
