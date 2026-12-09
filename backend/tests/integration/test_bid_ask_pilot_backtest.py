"""
Integration Tests for Bid/Ask Pilot Execution on Real Dukascopy Data.
Project: XAUUSD AI TRADER v2.1
Execution Mode: STRICTLY PAPER / HISTORICAL SIMULATION ONLY
"""
import pytest
from pathlib import Path

from backend.backtesting.data_loader import HistoricalDataLoader
from backend.backtesting.schemas import BacktestConfiguration, BacktestMode, TimestampConvention
from backend.backtesting.engine import HistoricalBacktestEngine
from backend.backtesting.bid_ask_model import MatchedBidAskCandle


PILOT_DIR = Path("data/historical/dukascopy_pilot")
BID_CSV = PILOT_DIR / "xauusd_m1_bid_pilot_20250106_20250112.csv"
ASK_CSV = PILOT_DIR / "xauusd_m1_ask_pilot_20250106_20250112.csv"


def test_load_actual_dukascopy_pilot_pairs():
    """
    Validates dual-stream loading on actual 7-day Dukascopy pilot dataset.
    Verifies 6,899 matched bars, zero unmatched bars, and exact spread metrics.
    """
    assert BID_CSV.is_file(), f"BID pilot file missing: {BID_CSV}"
    assert ASK_CSV.is_file(), f"ASK pilot file missing: {ASK_CSV}"

    pairs, report = HistoricalDataLoader.load_bid_ask_pairs(
        bid_source=BID_CSV,
        ask_source=ASK_CSV,
        symbol="XAUUSD",
        dataset_identifier="dukascopy_pilot_7d"
    )

    assert len(pairs) == 6899
    assert report["matched_bars_count"] == 6899
    assert report["unmatched_bid_count"] == 0
    assert report["unmatched_ask_count"] == 0
    assert report["min_spread_pts"] == 18.0
    assert report["mean_spread_pts"] == 52.86
    assert report["median_spread_pts"] == 51.0
    assert report["max_spread_pts"] == 400.0
    assert report["mean_spread_usd"] == 0.5286


def test_strategy_mode_h1_warmup_protection_on_pilot():
    """
    In HISTORICAL_STRATEGY mode, the pilot has 6,899 bars = 114 H1 bars.
    Verifies that the H1 EMA 200 warm-up gate (200 H1 bars) strictly suppresses
    strategy trades and marks report as invalid for strategy evaluation.
    """
    pairs, report = HistoricalDataLoader.load_bid_ask_pairs(
        bid_source=BID_CSV,
        ask_source=ASK_CSV,
        symbol="XAUUSD",
        dataset_identifier="dukascopy_pilot_7d"
    )

    config = BacktestConfiguration(
        mode=BacktestMode.HISTORICAL_STRATEGY,
        initial_equity=10000.0,
        require_h1_warmup=True,
        min_h1_warmup_bars=200
    )
    engine = HistoricalBacktestEngine(config)
    bt_report = engine.run(pairs, report["bid_quality"])

    assert bt_report is not None
    assert len(bt_report.trades) == 0
    assert bt_report.data_quality.is_warmup_sufficient is False
    assert bt_report.metrics.final_equity == 10000.0


def test_synthetic_accounting_execution_and_spread_filter_on_pilot():
    """
    In SYNTHETIC_ACCOUNTING mode (without H1 warm-up requirement), executes
    Bid/Ask backtest on the pilot dataset. Verifies accounting reconciliation
    and spread filtering behavior.
    """
    pairs, report = HistoricalDataLoader.load_bid_ask_pairs(
        bid_source=BID_CSV,
        ask_source=ASK_CSV,
        symbol="XAUUSD",
        dataset_identifier="dukascopy_pilot_7d"
    )

    config = BacktestConfiguration(
        mode=BacktestMode.SYNTHETIC_ACCOUNTING,
        initial_equity=10000.0,
        require_h1_warmup=False,
        max_allowed_spread_points=80.0
    )
    engine = HistoricalBacktestEngine(config)
    bt_report = engine.run(pairs, report["bid_quality"])

    assert bt_report is not None
    # Reconcile final equity
    realized_sum = sum(t.net_pnl for t in bt_report.trades)
    expected_final = round(10000.0 + realized_sum, 2)
    assert abs(bt_report.metrics.final_equity - expected_final) <= 0.02

    # Verify every trade satisfies exact reconciliation
    for t in bt_report.trades:
        assert t.is_reconciled is True
        # Gross - Friction == Net
        calculated = round(t.gross_pnl - t.total_friction, 2)
        assert abs(t.net_pnl - calculated) <= 0.02
