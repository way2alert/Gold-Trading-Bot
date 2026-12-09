"""
Integration Tests for Phase 5 Historical Backtesting Engine & Analytics.
Project: XAUUSD AI TRADER v2.1
"""
import pytest
from datetime import datetime, timezone, timedelta
import numpy as np

from backend.core.types import Candle, CandleTimeframe
from backend.backtesting.schemas import (
    BacktestConfiguration,
    BacktestMode,
    HistoricalDataQualityReport,
    TimestampConvention
)
from backend.backtesting.data_loader import HistoricalDataLoader
from backend.backtesting.engine import HistoricalBacktestEngine
from backend.backtesting.validation import (
    ChronologicalSplitter,
    WalkForwardEngine,
    ParameterSensitivityAnalyzer
)
from backend.backtesting.reporter import BacktestReportFormatter


def generate_synthetic_m1_candles(
    start_utc: datetime,
    count: int = 400,
    base_price: float = 2650.0,
    volatility: float = 0.50
) -> list[Candle]:
    """
    Generates synthetic M1 candles with natural micro-oscillations
    to create clean technical setups and completed higher-timeframe bars.
    """
    candles: list[Candle] = []
    price = base_price

    for i in range(count):
        ts = start_utc + timedelta(minutes=i)
        # Moderate oscillating drift
        drift = 0.08 * np.sin(i / 15.0) + 0.03
        open_ = round(price, 2)
        high = round(open_ + volatility + max(0.0, drift), 2)
        low = round(open_ - volatility + min(0.0, drift), 2)
        close = round(open_ + drift, 2)
        price = close

        candles.append(
            Candle(
                symbol="XAUUSD",
                timeframe=CandleTimeframe.M1,
                timestamp_utc=ts,
                open=open_,
                high=max(open_, high, close),
                low=min(open_, low, close),
                close=close,
                volume=100.0,
                is_closed=True,
                tick_count=100
            )
        )

    return candles


def make_dummy_quality_report(
    candles: list[Candle],
    ident: str = "synthetic_test_set",
    required_h1_warmup: int = 200
) -> HistoricalDataQualityReport:
    canonical_hash = HistoricalDataLoader.compute_canonical_hash(candles)
    available_h1 = len(candles) // 60
    is_warmup_sufficient = available_h1 >= required_h1_warmup
    warning = (
        f"NOT VALID FOR STRATEGY PERFORMANCE EVALUATION: Dataset has {available_h1} completed H1 bars, "
        f"but strategy requires minimum {required_h1_warmup} completed H1 candles for H1 EMA 200 warm-up."
        if not is_warmup_sufficient else None
    )
    return HistoricalDataQualityReport(
        symbol="XAUUSD",
        dataset_identifier=ident,
        sha256_hash=canonical_hash,
        timestamp_convention=TimestampConvention.START_OF_BAR,
        total_raw_rows=len(candles),
        valid_candles_count=len(candles),
        start_timestamp_utc=candles[0].timestamp_utc,
        end_timestamp_utc=candles[-1].timestamp_utc,
        coverage_ratio_pct=100.0,
        required_warmup_h1_bars=required_h1_warmup,
        available_h1_bars=available_h1,
        is_warmup_sufficient=is_warmup_sufficient,
        is_valid_for_strategy_evaluation=is_warmup_sufficient,
        data_sufficiency_warning=warning,
        is_valid_for_backtest=True
    )


def test_canonical_dataset_hash_is_non_empty_and_deterministic():
    """
    CORRECTION 1:
    Verifies that the dataset hash is NOT the empty-input hash (e3b0c442...),
    is completely independent of file names, and changes if any price changes.
    """
    t0 = datetime(2025, 1, 2, 8, 0, 0, tzinfo=timezone.utc)
    candles = generate_synthetic_m1_candles(t0, count=100)
    
    hash1 = HistoricalDataLoader.compute_canonical_hash(candles)
    assert hash1 != "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    assert len(hash1) == 64

    # Identical dataset -> identical hash
    hash2 = HistoricalDataLoader.compute_canonical_hash(candles)
    assert hash1 == hash2

    # Mutated price in 1 candle -> modified hash
    mutated_candles = list(candles)
    mutated_candles[10] = Candle(
        symbol=mutated_candles[10].symbol,
        timeframe=mutated_candles[10].timeframe,
        timestamp_utc=mutated_candles[10].timestamp_utc,
        open=mutated_candles[10].open + 0.05,
        high=mutated_candles[10].high + 0.05,
        low=mutated_candles[10].low,
        close=mutated_candles[10].close,
        volume=mutated_candles[10].volume,
        is_closed=True
    )
    hash_mutated = HistoricalDataLoader.compute_canonical_hash(mutated_candles)
    assert hash1 != hash_mutated


def test_h1_ema_200_warmup_enforcement_and_insufficient_data_produces_zero_trades():
    """
    AUDIT REQUIREMENT:
    In HISTORICAL_STRATEGY mode on insufficient data (e.g. 300 M1 = 5 H1 candles):
    1. Must enforce 200 H1 candles warm-up.
    2. Must produce EXACTLY 0 strategy trades.
    3. Net PnL must be $0.00 and Final Equity == Initial Equity.
    4. Report must show NOT VALID FOR STRATEGY PERFORMANCE EVALUATION.
    5. Synthetic trades must NEVER enter historical strategy performance.
    """
    t0 = datetime(2025, 1, 2, 8, 0, 0, tzinfo=timezone.utc)
    candles = generate_synthetic_m1_candles(t0, count=300)
    quality = make_dummy_quality_report(candles, required_h1_warmup=200)

    config = BacktestConfiguration(
        mode=BacktestMode.HISTORICAL_STRATEGY,
        initial_equity=10000.0
    )
    engine = HistoricalBacktestEngine(config=config)
    report = engine.run(candles, quality)

    # Invariants
    assert report.mode == BacktestMode.HISTORICAL_STRATEGY
    assert report.metrics.total_trades == 0
    assert report.metrics.total_net_pnl == 0.0
    assert report.metrics.final_equity == 10000.0
    assert report.data_quality.is_warmup_sufficient is False
    assert report.data_quality.is_valid_for_strategy_evaluation is False

    # Verify Report Formatting
    md = BacktestReportFormatter.format_to_markdown(report)
    assert "Historical Strategy Backtest Report" in md
    assert "NOT VALID FOR STRATEGY PERFORMANCE EVALUATION" in md
    assert "Exactly 0 strategy trades" in md
    assert "**Total Closed Strategy Trades** | 0" in md
    assert "VERIFIED RECONCILED" in md


def test_strategy_cannot_bypass_warmup():
    """
    Verifies that HISTORICAL_STRATEGY mode cannot bypass H1 EMA 200 warm-up,
    even if require_h1_warmup was manually set to False.
    """
    t0 = datetime(2025, 1, 2, 8, 0, 0, tzinfo=timezone.utc)
    candles = generate_synthetic_m1_candles(t0, count=300)
    quality = make_dummy_quality_report(candles, required_h1_warmup=200)

    # Intentionally attempt to bypass
    config = BacktestConfiguration(
        mode=BacktestMode.HISTORICAL_STRATEGY,
        require_h1_warmup=False
    )
    engine = HistoricalBacktestEngine(config=config)
    report = engine.run(candles, quality)

    assert engine.config.require_h1_warmup is True
    assert report.metrics.total_trades == 0


def test_synthetic_accounting_test_mode_isolation_and_reconciliation():
    """
    AUDIT REQUIREMENT:
    In SYNTHETIC_ACCOUNTING mode:
    1. Validates full friction accounting and equity reconciliation on test trade fixtures.
    2. Stamped prominently: SYNTHETIC ACCOUNTING TEST — NOT STRATEGY BACKTEST.
    3. Completely separated from historical strategy performance metrics.
    """
    t0 = datetime(2025, 1, 2, 8, 0, 0, tzinfo=timezone.utc)
    candles = generate_synthetic_m1_candles(t0, count=300)
    quality = make_dummy_quality_report(candles, required_h1_warmup=0)

    config = BacktestConfiguration(
        mode=BacktestMode.SYNTHETIC_ACCOUNTING,
        initial_equity=10000.0,
        risk_per_trade_pct=0.5,
        max_daily_loss_pct=1.5,
        spread_points=20.0,
        slippage_points=10.0,
        commission_per_lot=7.0,
        require_h1_warmup=False
    )

    engine = HistoricalBacktestEngine(config=config)
    report = engine.run(candles, quality)

    m = report.metrics
    # 1. Mode and Title
    assert report.mode == BacktestMode.SYNTHETIC_ACCOUNTING
    md = BacktestReportFormatter.format_to_markdown(report)
    assert "SYNTHETIC ACCOUNTING TEST — NOT STRATEGY BACKTEST" in md
    assert "These results DO NOT represent historical strategy performance" in md

    # 2. Accounting Reconciliation Proofs
    assert m.is_fully_reconciled is True
    assert m.accounting_reconciliation_error == 0.00
    assert round(m.initial_equity + m.total_net_pnl, 2) == round(m.final_equity, 2)
    assert round(m.total_gross_pnl - m.total_friction_cost, 2) == round(m.total_net_pnl, 2)
    assert round(sum(t.gross_pnl for t in report.trades), 2) == m.total_gross_pnl
    assert round(sum(t.net_pnl for t in report.trades), 2) == m.total_net_pnl
    assert round(sum(t.total_friction for t in report.trades), 2) == m.total_friction_cost


def test_backtest_reproducibility_deterministic_guarantee():
    """
    REPRODUCIBILITY REQUIREMENT:
    The same dataset and configuration MUST produce bit-for-bit identical results.
    """
    t0 = datetime(2025, 1, 2, 8, 0, 0, tzinfo=timezone.utc)
    candles = generate_synthetic_m1_candles(t0, count=250)
    quality = make_dummy_quality_report(candles, required_h1_warmup=0)
    config = BacktestConfiguration(
        mode=BacktestMode.SYNTHETIC_ACCOUNTING,
        initial_equity=10000.0,
        require_h1_warmup=False
    )

    # Run 1
    engine1 = HistoricalBacktestEngine(config=config)
    report1 = engine1.run(candles, quality)

    # Run 2
    engine2 = HistoricalBacktestEngine(config=config)
    report2 = engine2.run(candles, quality)

    assert report1.dataset_sha256 == report2.dataset_sha256
    assert report1.metrics.total_trades == report2.metrics.total_trades
    assert report1.metrics.final_equity == report2.metrics.final_equity
    assert report1.metrics.total_net_pnl == report2.metrics.total_net_pnl
    assert report1.metrics.win_rate == report2.metrics.win_rate
    assert report1.metrics.profit_factor == report2.metrics.profit_factor
    assert len(report1.trades) == len(report2.trades)


def test_backtest_daily_loss_limit_liquidation_and_lockout():
    """
    CORRECTION / SAFETY INVARIANT:
    When cumulative daily loss breaches 1.5% of day-start equity,
    open trades must be actively emergency liquidated at market and
    further entries blocked for that UTC day.
    """
    t0 = datetime(2025, 1, 2, 8, 0, 0, tzinfo=timezone.utc)
    candles = generate_synthetic_m1_candles(t0, count=60, base_price=2650.0)

    config = BacktestConfiguration(
        mode=BacktestMode.SYNTHETIC_ACCOUNTING,
        initial_equity=10000.0,
        max_daily_loss_pct=1.5,
        require_h1_warmup=False
    )
    engine = HistoricalBacktestEngine(config=config)

    # Manually open a paper trade in simulator
    engine.simulator.open_trade(
        direction="BUY",
        entry_candle=candles[-1],
        sl_price=2600.0,
        tp_price=2700.0,
        lots=1.0  # 1 standard lot
    )

    # Plunge candle that pushes unrealized loss over $150 limit
    plunge_ts = t0 + timedelta(minutes=61)
    plunge_candle = Candle(
        symbol="XAUUSD",
        timeframe=CandleTimeframe.M1,
        timestamp_utc=plunge_ts,
        open=2648.0,
        high=2648.2,
        low=2646.0,
        close=2646.5,
        volume=100.0,
        is_closed=True,
        tick_count=100
    )
    candles.append(plunge_candle)
    candles.extend(generate_synthetic_m1_candles(plunge_ts + timedelta(minutes=1), count=20, base_price=2646.5))
    quality = make_dummy_quality_report(candles, required_h1_warmup=0)

    report = engine.run(candles, quality)

    assert len(report.trades) >= 1
    assert report.trades[0].exit_reason == "DAILY_LOSS_LIMIT"
    assert report.trades[0].net_pnl < -150.0
    assert report.metrics.is_fully_reconciled is True


def test_chronological_train_test_split_validation():
    """
    VALIDATION REQUIREMENT:
    Train and test split must be strictly chronological without shuffling.
    """
    t0 = datetime(2025, 1, 2, 8, 0, 0, tzinfo=timezone.utc)
    candles = generate_synthetic_m1_candles(t0, count=200)

    train, test = ChronologicalSplitter.split(candles, train_ratio=0.70)
    assert len(train) == 140
    assert len(test) == 60
    assert train[-1].timestamp_utc < test[0].timestamp_utc


def test_walk_forward_multi_window_engine():
    """
    VALIDATION REQUIREMENT:
    Executes walk-forward rolling test windows and computes stability score.
    """
    t0 = datetime(2025, 1, 2, 8, 0, 0, tzinfo=timezone.utc)
    candles = generate_synthetic_m1_candles(t0, count=350)
    quality = make_dummy_quality_report(candles, required_h1_warmup=0)
    config = BacktestConfiguration(
        mode=BacktestMode.SYNTHETIC_ACCOUNTING,
        initial_equity=10000.0,
        require_h1_warmup=False
    )

    wf_report = WalkForwardEngine.run_walk_forward(
        candles=candles,
        quality_report=quality,
        config=config,
        num_windows=3,
        train_ratio=0.70
    )

    assert wf_report.total_windows == 3
    assert len(wf_report.windows) == 3
    assert wf_report.stability_score >= 0.0


def test_parameter_sensitivity_analysis():
    """
    VALIDATION REQUIREMENT:
    Evaluates strategy parameter variation without automatic curve-fitting.
    """
    t0 = datetime(2025, 1, 2, 8, 0, 0, tzinfo=timezone.utc)
    candles = generate_synthetic_m1_candles(t0, count=150)
    quality = make_dummy_quality_report(candles, required_h1_warmup=0)
    config = BacktestConfiguration(
        mode=BacktestMode.SYNTHETIC_ACCOUNTING,
        initial_equity=10000.0,
        require_h1_warmup=False
    )

    results = ParameterSensitivityAnalyzer.evaluate_sensitivity(
        candles=candles,
        quality_report=quality,
        base_config=config,
        parameter_name="atr_sl_multiplier",
        test_values=[1.2, 1.5, 2.0]
    )

    assert len(results) == 3
    assert results[0].parameter_name == "atr_sl_multiplier"
    assert results[0].parameter_value == 1.2
    assert results[1].parameter_value == 1.5
    assert results[2].parameter_value == 2.0
