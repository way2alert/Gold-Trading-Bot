"""
Sub-Phase 7.5: Higher-Timeframe Historical Backtest Engine.
Project: XAUUSD AI TRADER v2.1
Mode: STRICTLY RESEARCH / ISOLATED SIMULATION ONLY

Extends HistoricalBacktestEngine to support Higher-Timeframe signal triggers (M15 / H1)
while strictly preserving:
- Zero-lookahead evaluation on completed higher-timeframe candles.
- Convention B stop-loss execution model.
- Stage 1 and Stage 2 friction-aware risk sizing.
- Phase 4 risk controls (0.5% risk, 1.5% daily loss, max 3 trades/day, 2 consecutive loss pause).
- Trade-level accounting reconciliation.
"""
from typing import Optional, Any
from datetime import datetime, timezone
import threading

from backend.core.logger import logger
from backend.core.types import Candle, CandleTimeframe, FeedStatus
from backend.indicators.calculator import IndicatorCalculator
from backend.strategy.schemas import SignalDirection
from backend.strategy.htf_schemas import HTFStrategyConfig
from backend.strategy.htf_candidate import HTFRulesEngine
from backend.backtesting.schemas import (
    BacktestConfiguration,
    BacktestReport,
    HistoricalDataQualityReport,
    EquityPoint
)
from backend.backtesting.engine import HistoricalBacktestEngine, BacktestCancelledError
from backend.backtesting.bid_ask_model import (
    MatchedBidAskCandle,
    SpreadFilter,
    PendingOrderIntent
)
from backend.backtesting.metrics import MetricsCalculator


class HTFBacktestEngine(HistoricalBacktestEngine):
    """
    Backtesting engine specialized for Higher-Timeframe strategy candidates.
    Evaluates trading signals strictly on completed higher-timeframe bars (e.g. M15 or H1).
    """

    def __init__(
        self,
        config: BacktestConfiguration,
        htf_config: HTFStrategyConfig,
        sizing_model: Optional[Any] = None
    ):
        super().__init__(config=config)
        self.htf_config = htf_config
        if sizing_model is not None:
            self.sizing_model = sizing_model

    def _run_bid_ask(
        self,
        matched_candles: list[MatchedBidAskCandle],
        quality_report: HistoricalDataQualityReport,
        cancel_event: Optional[threading.Event] = None,
        eval_start_utc: Optional[datetime] = None
    ) -> BacktestReport:
        """
        Overrides Bid/Ask simulation loop to evaluate signals strictly upon
        the closure of candidate's designated signal timeframe bars (e.g. M15 or H1).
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
        target_tf = self.htf_config.signal_timeframe

        for pair in matched_candles:
            if cancel_event is not None and cancel_event.is_set():
                raise BacktestCancelledError("HTF historical backtest execution was cancelled.")

            ts_utc = pair.timestamp_utc.astimezone(timezone.utc)
            date_str = ts_utc.strftime("%Y-%m-%d")
            is_eval_active = (eval_start_utc is None) or (ts_utc >= eval_start_utc)

            # 1. UTC Day Boundary Transition & Daily Risk Limits Reset
            if is_eval_active and self._current_date != date_str:
                self._current_date = date_str
                self._day_start_equity = self._current_equity
                self._daily_realized_pnl = 0.0
                self._daily_trade_count = 0
                self._daily_loss_tripped = False
                self._consecutive_losses_paused = False

            # 2. Check & Execute Pending Order on Subsequent Historical Quote (Open)
            if is_eval_active:
                self._execute_pending_order_bid_ask(pair)

            # 3. Intrabar Simulator Check on Existing Open Trade
            if is_eval_active and self.bid_ask_simulator.has_active_trade:
                unrealized = self.bid_ask_simulator.calculate_unrealized_pnl(pair)
                current_daily_drawdown = -(self._daily_realized_pnl + unrealized)
                max_daily_loss = self._day_start_equity * (self.config.max_daily_loss_pct / 100.0)

                if current_daily_drawdown >= max_daily_loss:
                    closed_trade = self.bid_ask_simulator.close_trade_at_market(pair, exit_reason="DAILY_LOSS_LIMIT")
                    if closed_trade:
                        self._process_trade_exit(closed_trade, max_daily_loss)
                    self._daily_loss_tripped = True
                else:
                    closed_trade = self.bid_ask_simulator.evaluate_candle(pair)
                    if closed_trade:
                        self._process_trade_exit(closed_trade, max_daily_loss)

            # 4. Record Point-in-Time Equity Point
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

            # 5. Feed M1 Bid Candle to Historical Aggregator
            self.buffer.add_candle(pair.bid)
            closed_higher_tf_candles = self.aggregator.process_m1(pair.bid)

            target_tf_closed_now: Optional[Candle] = None
            for ht_candle in closed_higher_tf_candles:
                self.buffer.add_candle(ht_candle)
                if ht_candle.timeframe == target_tf:
                    target_tf_closed_now = ht_candle

            # 6. Higher-Timeframe Signal Generation (Evaluated strictly on completed target_tf bars)
            if is_eval_active and target_tf_closed_now and not self.bid_ask_simulator.has_active_trade and self._pending_order_bid_ask is None:
                self._evaluate_htf_signal_candidate_bid_ask(pair)

        # 7. Close any open trade at end of backtest
        if self.bid_ask_simulator.has_active_trade and matched_candles:
            final_pair = matched_candles[-1]
            closed_trade = self.bid_ask_simulator.close_trade_at_market(final_pair, exit_reason="END_OF_BACKTEST")
            if closed_trade:
                self._current_equity = round(self._current_equity + closed_trade.net_pnl, 2)
                self._trades.append(closed_trade)

        # 8. Compute Quantitative Performance Metrics & Reconcile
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

    def _evaluate_htf_signal_candidate_bid_ask(self, pair: MatchedBidAskCandle) -> None:
        """Evaluates Higher-Timeframe strategy rules on completed target bar."""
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

        # 3. Dynamic Spread Filter Gate
        is_spread_ok, spread_rejection = SpreadFilter.evaluate(
            spread_points=pair.spread_close_points,
            max_allowed_spread_points=self.htf_config.max_allowed_spread_points
        )
        if not is_spread_ok:
            self._rejections.append({
                "timestamp_utc": ts_utc.isoformat(),
                "reason": spread_rejection
            })
            return

        # 4. Indicator Snapshots
        snap_macro = IndicatorCalculator.compute_snapshot(self.buffer, self.htf_config.confirmation_timeframe, self.config.symbol)
        snap_signal = IndicatorCalculator.compute_snapshot(self.buffer, self.htf_config.signal_timeframe, self.config.symbol)

        eval_res = HTFRulesEngine.evaluate(
            snap_macro=snap_macro,
            snap_signal=snap_signal,
            current_time_utc=ts_utc,
            config=self.htf_config,
            feed_status=FeedStatus.ONLINE,
            signal_bid=pair.bid.close,
            signal_ask=pair.ask.close,
            signal_spread_usd=pair.spread_close_usd
        )

        if eval_res.candidate_direction == SignalDirection.NO_TRADE:
            if eval_res.rejection_reasons:
                for r in eval_res.rejection_reasons:
                    if "Session filter" in r:
                        self._rejections.append({
                            "timestamp_utc": ts_utc.isoformat(),
                            "reason": r
                        })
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
        sizing_res = self.sizing_model.calculate_lots(
            account_equity=self._current_equity,
            entry_price=entry_price,
            stop_loss_price=sl_price,
            direction=eval_res.candidate_direction.value,
            signal_spread_usd=pair.spread_close_usd,
            entry_slippage_usd=self.config.entry_slippage_points * self.spec.tick_size,
            exit_slippage_usd=self.config.exit_slippage_points * self.spec.tick_size,
            commission_per_lot=self.config.commission_per_lot,
            risk_percentage=risk_pct,
            quote_to_account_rate=1.0
        )

        if not sizing_res.is_approved:
            self._rejections.append({
                "timestamp_utc": ts_utc.isoformat(),
                "reason": f"Risk sizing rejected: {sizing_res.message}"
            })
            return

        # 6. Intent Registered (To be filled at open of next M1 bar)
        self._pending_order_bid_ask = PendingOrderIntent(
            direction=eval_res.candidate_direction.value,
            sl_price=sl_price,
            tp_price=tp_price,
            lots=sizing_res.quantized_lots,
            signal_time_utc=ts_utc,
            signal_decision_time_utc=ts_utc,
            order_eligibility_time_utc=ts_utc,
            decision_spread_points=pair.spread_close_points
        )
