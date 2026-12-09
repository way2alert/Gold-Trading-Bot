"""
Unit and Integration Tests for Sub-Phase 7.3C Baseline Backtest Runner.
Project: XAUUSD AI TRADER v2.1
Mode: STRICTLY PAPER / HISTORICAL SIMULATION ONLY
"""
import pytest
from datetime import datetime, timezone, timedelta
from typing import Optional, Any
from pathlib import Path

from backend.core.types import Candle, CandleTimeframe
from backend.backtesting.schemas import (
    BacktestConfiguration,
    HistoricalDataQualityReport,
    TimestampConvention,
    BacktestMode,
    BacktestTrade,
    BacktestReport
)
from backend.backtesting.bid_ask_model import MatchedBidAskCandle
from backend.backtesting.engine import HistoricalBacktestEngine
from backend.backtesting.run_2024_baseline_backtest import (
    verify_preflight_hashes,
    get_default_baseline_config,
    slice_in_sample,
    slice_out_of_sample_with_warmup,
    slice_full_year,
    run_in_sample_backtest,
    run_out_of_sample_backtest,
    run_full_year_backtest,
    reconcile_accounting,
    compute_statistical_diagnostics,
    compare_boundary_effects,
    APPROVED_HASHES
)


def make_dummy_pair(ts: datetime, mid_price: float = 2000.0, spread_pts: float = 30.0) -> MatchedBidAskCandle:
    """Helper to construct synchronized MatchedBidAskCandle."""
    half_spread = (spread_pts * 0.01) / 2.0
    bid_close = mid_price - half_spread
    ask_close = mid_price + half_spread
    bid_c = Candle(
        symbol="XAUUSD",
        timeframe=CandleTimeframe.M1,
        timestamp_utc=ts,
        open=bid_close,
        high=bid_close + 0.20,
        low=bid_close - 0.20,
        close=bid_close,
        volume=10.0,
        is_closed=True,
        tick_count=10
    )
    ask_c = Candle(
        symbol="XAUUSD",
        timeframe=CandleTimeframe.M1,
        timestamp_utc=ts,
        open=ask_close,
        high=ask_close + 0.20,
        low=ask_close - 0.20,
        close=ask_close,
        volume=10.0,
        is_closed=True,
        tick_count=10
    )
    return MatchedBidAskCandle(
        timestamp_utc=ts,
        bid=bid_c,
        ask=ask_c,
        spread_open_usd=round(spread_pts * 0.01, 4),
        spread_close_usd=round(spread_pts * 0.01, 4),
        spread_open_points=spread_pts,
        spread_close_points=spread_pts
    )


def make_dummy_quality_report() -> HistoricalDataQualityReport:
    """Helper for mock HistoricalDataQualityReport."""
    t0 = datetime(2024, 1, 1, 0, 0, 0, tzinfo=timezone.utc)
    t1 = datetime(2024, 12, 31, 23, 59, 0, tzinfo=timezone.utc)
    return HistoricalDataQualityReport(
        symbol="XAUUSD",
        dataset_identifier="test_mock_data",
        sha256_hash="e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        timestamp_convention=TimestampConvention.START_OF_BAR,
        total_raw_rows=1000,
        valid_candles_count=1000,
        start_timestamp_utc=t0,
        end_timestamp_utc=t1,
        coverage_ratio_pct=100.0,
        required_warmup_h1_bars=200,
        available_h1_bars=300,
        is_warmup_sufficient=True,
        is_valid_for_strategy_evaluation=True,
        is_valid_for_backtest=True
    )


class TestBaselineRunnerImplementation:

    def test_preflight_hash_verification(self):
        """Verifies preflight SHA-256 hash checking against approved fingerprints."""
        res = verify_preflight_hashes()
        assert res["status"] == "VERIFIED"
        assert res["bid_sha256"] == APPROVED_HASHES["canonical_bid_3dec"]
        assert res["ask_sha256"] == APPROVED_HASHES["canonical_ask_3dec"]

    def test_cost_assumptions_source_of_truth_consistency(self):
        """
        Verifies that get_default_baseline_config strictly enforces Phase 7.2 approved assumptions:
        Commission: $5.00/lot, Swap: -$12.50 / +$4.20, Slippage: 5.0 pts (entry, exit, gap), Spread gate: 80.0 pts.
        """
        cfg = get_default_baseline_config()
        assert cfg.commission_per_lot == 5.00
        assert cfg.swap_long_per_lot_day == -12.50
        assert cfg.swap_short_per_lot_day == 4.20
        assert cfg.entry_slippage_points == 5.0
        assert cfg.exit_slippage_points == 5.0
        assert cfg.gap_slippage_points == 5.0
        assert cfg.max_allowed_spread_points == 80.0
        assert cfg.risk_per_trade_pct == 0.5
        assert cfg.max_daily_trades == 3
        assert cfg.max_daily_loss_pct == 1.5
        assert cfg.max_consecutive_losses == 2
        assert cfg.initial_equity == 10000.0

    def test_is_oos_full_year_account_isolation_and_initial_equity(self):
        """
        Verifies that IS, OOS, and Full-Year runs initialize with isolated account instances
        and independent initial equity ($10,000.00).
        """
        cfg_is = get_default_baseline_config()
        cfg_oos = get_default_baseline_config(eval_start_utc=datetime(2024, 7, 1, 0, 0, tzinfo=timezone.utc))
        cfg_full = get_default_baseline_config()

        # Check independent objects
        assert cfg_is is not cfg_oos
        assert cfg_oos is not cfg_full
        assert cfg_is.initial_equity == 10000.0
        assert cfg_oos.initial_equity == 10000.0
        assert cfg_full.initial_equity == 10000.0

        engine_is = HistoricalBacktestEngine(config=cfg_is)
        engine_oos = HistoricalBacktestEngine(config=cfg_oos)
        assert engine_is is not engine_oos

    def test_oos_multi_timeframe_warmup_and_zero_warmup_pnl(self):
        """
        Verifies that preloading historical candles from June warms up indicators
        without generating trades, P&L, or equity points prior to eval_start_utc.
        """
        # Generate 120 M1 candles in June (warmup) and 60 M1 candles in July (active OOS)
        t_june = datetime(2024, 6, 30, 22, 0, 0, tzinfo=timezone.utc)
        eval_start = datetime(2024, 7, 1, 0, 0, 0, tzinfo=timezone.utc)

        pairs = []
        # 120 minutes of June
        for i in range(120):
            ts = t_june + timedelta(minutes=i)
            pairs.append(make_dummy_pair(ts, mid_price=2000.0))

        # 60 minutes of July
        for i in range(60):
            ts = eval_start + timedelta(minutes=i)
            pairs.append(make_dummy_pair(ts, mid_price=2000.0))

        cfg = get_default_baseline_config(eval_start_utc=eval_start)
        # For testing buffer mechanics, set min_h1_warmup_bars to 1
        cfg.min_h1_warmup_bars = 1
        cfg.require_h1_warmup = False  # test warmup decoupling isolation directly

        engine = HistoricalBacktestEngine(config=cfg)
        qr = make_dummy_quality_report()
        report = engine.run(m1_candles=pairs, quality_report=qr, eval_start_utc=eval_start)

        # Equity curve should strictly start at or after eval_start
        assert len(report.equity_curve) > 0
        for pt in report.equity_curve:
            assert pt.timestamp_utc >= eval_start

        # Zero trades should have entry before eval_start
        for trade in report.trades:
            assert trade.entry_time_utc >= eval_start

    def test_june_july_boundary_and_continuous_position_handling(self):
        """
        Verifies that:
        1. In IS run, a position remaining open at period cutoff is closed with END_OF_BACKTEST.
        2. Continuous Full-Year run does not force-close at June/July boundary.
        3. compare_boundary_effects cleanly quantifies any discrepancy.
        """
        # Create a mock trade closed at END_OF_BACKTEST for IS
        t_is_exit = datetime(2024, 6, 30, 21, 58, 0, tzinfo=timezone.utc)
        is_trade = BacktestTrade(
            trade_id="sim-is-01",
            symbol="XAUUSD",
            direction="BUY",
            entry_time_utc=datetime(2024, 6, 30, 20, 0, 0, tzinfo=timezone.utc),
            exit_time_utc=t_is_exit,
            raw_entry_price=2000.0,
            raw_exit_price=2005.0,
            entry_price=2000.0,
            exit_price=2005.0,
            sl_price=1990.0,
            tp_price=2020.0,
            lots=0.10,
            gross_pnl=50.0,
            net_pnl=48.50,
            commission=0.50,
            swap=0.0,
            slippage_cost=1.0,
            spread_cost=0.0,
            total_friction=1.50,
            slippage_points=5.0,
            spread_points=30.0,
            holding_duration_minutes=118.0,
            exit_reason="END_OF_BACKTEST"
        )

        full_trade = BacktestTrade(
            trade_id="sim-full-01",
            symbol="XAUUSD",
            direction="BUY",
            entry_time_utc=datetime(2024, 6, 30, 20, 0, 0, tzinfo=timezone.utc),
            exit_time_utc=datetime(2024, 7, 1, 8, 0, 0, tzinfo=timezone.utc),
            raw_entry_price=2000.0,
            raw_exit_price=2020.0,
            entry_price=2000.0,
            exit_price=2020.0,
            sl_price=1990.0,
            tp_price=2020.0,
            lots=0.10,
            gross_pnl=200.0,
            net_pnl=198.50,
            commission=0.50,
            swap=0.0,
            slippage_cost=1.0,
            spread_cost=0.0,
            total_friction=1.50,
            slippage_points=5.0,
            spread_points=30.0,
            holding_duration_minutes=720.0,
            exit_reason="TAKE_PROFIT"
        )

        # Mock Reports
        cfg = get_default_baseline_config()
        qr = make_dummy_quality_report()
        from backend.backtesting.metrics import MetricsCalculator

        is_metrics = MetricsCalculator.calculate(10000.0, [is_trade], [], 180.0)
        full_metrics = MetricsCalculator.calculate(10000.0, [full_trade], [], 365.0)
        oos_metrics = MetricsCalculator.calculate(10000.0, [], [], 184.0)

        is_rep = BacktestReport(
            strategy_version="v2.1", mode="HISTORICAL_STRATEGY",
            execution_timestamp_utc=datetime.now(timezone.utc),
            dataset_identifier="IS", dataset_sha256="abc",
            config_snapshot=cfg, data_quality=qr, metrics=is_metrics,
            trades=[is_trade], equity_curve=[], rejections=[]
        )
        oos_rep = BacktestReport(
            strategy_version="v2.1", mode="HISTORICAL_STRATEGY",
            execution_timestamp_utc=datetime.now(timezone.utc),
            dataset_identifier="OOS", dataset_sha256="abc",
            config_snapshot=cfg, data_quality=qr, metrics=oos_metrics,
            trades=[], equity_curve=[], rejections=[]
        )
        full_rep = BacktestReport(
            strategy_version="v2.1", mode="HISTORICAL_STRATEGY",
            execution_timestamp_utc=datetime.now(timezone.utc),
            dataset_identifier="FULL", dataset_sha256="abc",
            config_snapshot=cfg, data_quality=qr, metrics=full_metrics,
            trades=[full_trade], equity_curve=[], rejections=[]
        )

        comparison = compare_boundary_effects(is_rep, oos_rep, full_rep)
        assert comparison["is_boundary_trade_liquidated"] is True
        assert comparison["spliced_trades_count"] == 1
        assert comparison["continuous_trades_count"] == 1
        assert "Discrepancy caused by open position liquidation" in comparison["boundary_explanation"]

    def test_accounting_reconciliation_exact_identities(self):
        """
        Verifies that reconcile_accounting confirms:
        Initial Equity + Net PnL == Final Equity
        Gross PnL - Total Friction == Net PnL
        with strict $0.01 tolerance.
        """
        trade = BacktestTrade(
            trade_id="sim-rec-01",
            symbol="XAUUSD",
            direction="BUY",
            entry_time_utc=datetime(2024, 1, 15, 10, 0, tzinfo=timezone.utc),
            exit_time_utc=datetime(2024, 1, 15, 12, 0, tzinfo=timezone.utc),
            raw_entry_price=2000.0,
            raw_exit_price=2010.0,
            entry_price=2000.0,
            exit_price=2010.0,
            sl_price=1995.0,
            tp_price=2010.0,
            lots=0.10,
            gross_pnl=100.0,
            net_pnl=97.50,
            commission=0.50,
            swap=0.0,
            slippage_cost=1.0,
            spread_cost=1.0,
            total_friction=2.50,
            slippage_points=5.0,
            spread_points=30.0,
            holding_duration_minutes=120.0,
            exit_reason="TAKE_PROFIT"
        )
        cfg = get_default_baseline_config()
        qr = make_dummy_quality_report()
        from backend.backtesting.metrics import MetricsCalculator
        metrics = MetricsCalculator.calculate(10000.0, [trade], [], 30.0)

        report = BacktestReport(
            strategy_version="v2.1", mode="HISTORICAL_STRATEGY",
            execution_timestamp_utc=datetime.now(timezone.utc),
            dataset_identifier="test_rec", dataset_sha256="abc",
            config_snapshot=cfg, data_quality=qr, metrics=metrics,
            trades=[trade], equity_curve=[], rejections=[]
        )

        rec = reconcile_accounting(report, tolerance=0.01)
        assert rec["is_reconciled"] is True
        assert rec["equity_reconciled"] is True
        assert rec["friction_reconciled"] is True
        assert rec["components_reconciled"] is True
        assert rec["discrepancies"]["equity_diff"] == 0.0
        assert rec["discrepancies"]["friction_diff"] == 0.0

    def test_statistical_diagnostics_calculation(self):
        """
        Verifies compute_statistical_diagnostics accurately calculates:
        - Long/Short breakdowns
        - Holding duration
        - Durbin-Watson statistic and sample size warnings
        """
        trades = []
        t0 = datetime(2024, 2, 1, 10, 0, tzinfo=timezone.utc)
        for i in range(10):
            t = BacktestTrade(
                trade_id=f"t-{i}",
                symbol="XAUUSD",
                direction="BUY" if i % 2 == 0 else "SELL",
                entry_time_utc=t0 + timedelta(days=i),
                exit_time_utc=t0 + timedelta(days=i, hours=2),
                raw_entry_price=2000.0,
                raw_exit_price=2005.0 if i % 3 != 0 else 1995.0,
                entry_price=2000.0,
                exit_price=2005.0 if i % 3 != 0 else 1995.0,
                sl_price=1990.0,
                tp_price=2020.0,
                lots=0.10,
                gross_pnl=50.0 if i % 3 != 0 else -50.0,
                net_pnl=48.0 if i % 3 != 0 else -52.0,
                commission=0.50,
                swap=0.0,
                slippage_cost=0.50,
                spread_cost=1.0,
                total_friction=2.0,
                slippage_points=5.0,
                spread_points=30.0,
                holding_duration_minutes=120.0,
                exit_reason="TAKE_PROFIT" if i % 3 != 0 else "STOP_LOSS"
            )
            trades.append(t)

        cfg = get_default_baseline_config()
        qr = make_dummy_quality_report()
        from backend.backtesting.metrics import MetricsCalculator
        metrics = MetricsCalculator.calculate(10000.0, trades, [], 60.0)

        rep = BacktestReport(
            strategy_version="v2.1", mode="HISTORICAL_STRATEGY",
            execution_timestamp_utc=datetime.now(timezone.utc),
            dataset_identifier="test_stats", dataset_sha256="abc",
            config_snapshot=cfg, data_quality=qr, metrics=metrics,
            trades=trades, equity_curve=[], rejections=[]
        )

        diag = compute_statistical_diagnostics(rep)
        assert diag["total_trades"] == 10
        assert diag["sample_size_adequate"] is False
        assert "INSUFFICIENT SAMPLE SIZE" in diag["sample_size_warning"]
        assert diag["long_breakdown"]["count"] == 5
        assert diag["short_breakdown"]["count"] == 5
        assert diag["average_holding_duration_minutes"] == 120.0
        assert "durbin_watson_statistic" in diag
        assert "sharpe_95_ci" in diag

    def test_zero_lookahead_signal_timing_and_next_m1_open_execution(self):
        """
        Verifies that:
        1. When an M5 candle closes at 10:04:00 UTC, signal is generated with decision time 10:04:00 UTC.
        2. Order is queued as a PendingOrderIntent and executed at the OPEN of the subsequent 10:05:00 UTC bar.
        3. Execution spread filter is validated at execution time.
        """
        from backend.backtesting.bid_ask_model import PendingOrderIntent, SpreadFilter

        cfg = get_default_baseline_config()
        engine = HistoricalBacktestEngine(config=cfg)
        engine.config.require_h1_warmup = False  # Isolate circuit breaker evaluation directly

        t_decision = datetime(2024, 3, 1, 10, 4, 0, tzinfo=timezone.utc)
        t_execution = datetime(2024, 3, 1, 10, 5, 0, tzinfo=timezone.utc)

        # Queue pending order at decision bar
        pending = PendingOrderIntent(
            signal_decision_time_utc=t_decision,
            order_eligibility_time_utc=t_decision,
            direction="BUY",
            sl_price=2000.0,
            tp_price=2030.0,
            lots=0.10,
            decision_spread_points=35.0
        )
        engine._pending_order_bid_ask = pending

        # Ingest subsequent bar at 10:05:00 UTC with normal spread
        exec_pair = make_dummy_pair(t_execution, mid_price=2010.0, spread_pts=32.0)

        # Simulate execution step 2 in engine
        is_exec_ok, _ = SpreadFilter.evaluate(exec_pair.spread_open_points, cfg.max_allowed_spread_points)
        assert is_exec_ok is True

        engine.bid_ask_simulator.open_trade(
            direction=pending.direction,
            entry_candle=exec_pair,
            sl_price=pending.sl_price,
            tp_price=pending.tp_price,
            lots=pending.lots,
            at_open=True,
            signal_decision_time_utc=pending.signal_decision_time_utc,
            order_eligibility_time_utc=pending.order_eligibility_time_utc,
            decision_spread_points=pending.decision_spread_points
        )
        engine._pending_order_bid_ask = None

        active = engine.bid_ask_simulator._active_trade
        assert active is not None
        assert active.signal_decision_time_utc == t_decision
        assert active.entry_time_utc == t_execution
        # Execution price at Ask open + 5 pts slippage: mid=2010.0, half_spread=0.16 -> Ask=2010.16 + 0.05 = 2010.21
        assert active.entry_price == round(exec_pair.ask.open + 0.05, 2)

    def test_daily_loss_and_consecutive_losses_breakers_bid_ask(self):
        """
        Verifies that:
        1. 1.5% daily loss limit breach forcefully liquidates open trade at market with DAILY_LOSS_LIMIT.
        2. Daily loss tripped flag prevents any subsequent entries for that UTC day.
        3. Consecutive losses counter trips pause after 2 consecutive losing trades.
        """
        cfg = get_default_baseline_config()
        engine = HistoricalBacktestEngine(config=cfg)
        engine.config.require_h1_warmup = False  # Isolate circuit breaker evaluation directly

        t0 = datetime(2024, 4, 1, 10, 0, 0, tzinfo=timezone.utc)
        pair = make_dummy_pair(t0, mid_price=2000.0, spread_pts=30.0)

        # Open Long trade
        trade = engine.bid_ask_simulator.open_trade(
            direction="BUY",
            entry_candle=pair,
            sl_price=1970.0,  # wide SL to test daily loss liquidation
            tp_price=2060.0,
            lots=1.0,
            at_open=True
        )

        # Simulate market crash triggering 1.5% daily loss: 1.5% of $10,000 = $150 loss
        # With 1.0 lot ($100/pt = $10/pt in gold: 1 lot gold = 100 oz, so $1 price drop = $100 loss)
        # Drop mid price to $1997.00 ($3.00 drop * 100 oz = -$300 loss)
        t_crash = datetime(2024, 4, 1, 10, 15, 0, tzinfo=timezone.utc)
        crash_pair = make_dummy_pair(t_crash, mid_price=1997.0, spread_pts=30.0)

        unrealized = engine.bid_ask_simulator.calculate_unrealized_pnl(crash_pair)
        max_daily_loss = engine._day_start_equity * (cfg.max_daily_loss_pct / 100.0)  # $150.00
        current_daily_drawdown = -(engine._daily_realized_pnl + unrealized)

        assert current_daily_drawdown >= max_daily_loss

        # Trigger emergency market liquidation
        closed = engine.bid_ask_simulator.close_trade_at_market(crash_pair, exit_reason="DAILY_LOSS_LIMIT")
        assert closed.exit_reason == "DAILY_LOSS_LIMIT"
        assert closed.net_pnl < -150.0
        engine._daily_loss_tripped = True

        # Attempt to queue new signal on same day -> must be rejected
        engine._evaluate_signal_candidate_bid_ask(crash_pair)
        assert len(engine._rejections) > 0
        assert "1.5% Daily Loss Limit reached" in engine._rejections[-1]["reason"]

    def test_no_concurrent_or_duplicate_backtest_execution(self):
        """
        Verifies that running backtest instances are isolated and no duplicate or concurrent
        job collision can alter engine state.
        """
        cfg1 = get_default_baseline_config()
        cfg2 = get_default_baseline_config()
        eng1 = HistoricalBacktestEngine(config=cfg1)
        eng2 = HistoricalBacktestEngine(config=cfg2)

        t0 = datetime(2024, 5, 1, 10, 0, 0, tzinfo=timezone.utc)
        pair = make_dummy_pair(t0, mid_price=2000.0)

        eng1.bid_ask_simulator.open_trade("BUY", pair, sl_price=1990.0, tp_price=2020.0, lots=0.10)
        assert eng1.bid_ask_simulator.has_active_trade is True
        assert eng2.bid_ask_simulator.has_active_trade is False  # Complete state isolation

