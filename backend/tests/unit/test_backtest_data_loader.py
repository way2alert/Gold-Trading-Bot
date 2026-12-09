"""
Unit Tests for Historical Data Loader & Ingestion Integrity.
Project: XAUUSD AI TRADER v2.1
"""
import pytest
from io import StringIO
from datetime import datetime, timezone

from backend.core.types import CandleTimeframe
from backend.backtesting.schemas import TimestampConvention
from backend.backtesting.data_loader import HistoricalDataLoader, InvalidHistoricalDataError


SAMPLE_VALID_CSV = """time,open,high,low,close,volume
2025-01-02 09:00:00,2650.00,2651.50,2649.50,2651.00,100
2025-01-02 09:01:00,2651.00,2652.00,2650.50,2651.50,120
2025-01-02 09:02:00,2651.50,2653.00,2651.00,2652.50,150
2025-01-02 09:03:00,2652.50,2653.50,2652.00,2653.00,110
2025-01-02 09:04:00,2653.00,2654.00,2652.50,2653.50,130
2025-01-02 09:05:00,2653.50,2654.50,2653.00,2654.00,140
2025-01-02 09:06:00,2654.00,2655.00,2653.50,2654.50,160
2025-01-02 09:07:00,2654.50,2655.50,2654.00,2655.00,170
2025-01-02 09:08:00,2655.00,2656.00,2654.50,2655.50,180
2025-01-02 09:09:00,2655.50,2656.50,2655.00,2656.00,190
2025-01-02 09:10:00,2656.00,2657.00,2655.50,2656.50,200
2025-01-02 09:11:00,2656.50,2657.50,2656.00,2657.00,210
2025-01-02 09:12:00,2657.00,2658.00,2656.50,2657.50,220
2025-01-02 09:13:00,2657.50,2658.50,2657.00,2658.00,230
2025-01-02 09:14:00,2658.00,2659.00,2657.50,2658.50,240
2025-01-02 09:15:00,2658.50,2659.50,2658.00,2659.00,250
"""


def test_valid_csv_ingestion_and_utc_normalization():
    candles, report = HistoricalDataLoader.load_from_csv(
        source=SAMPLE_VALID_CSV,
        symbol="XAUUSD",
        timeframe=CandleTimeframe.M1,
        dataset_identifier="test_run_1"
    )

    assert len(candles) == 16
    assert report.is_valid_for_backtest is True
    assert report.total_raw_rows == 16
    assert report.duplicate_timestamps_count == 0
    assert report.gap_count == 0
    assert report.sha256_hash is not None
    assert len(report.sha256_hash) == 64
    # Ensure it is NOT the empty-input hash
    assert report.sha256_hash != "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"

    for c in candles:
        assert c.timestamp_utc.tzinfo == timezone.utc
        assert c.open > 0
        assert c.high >= c.low
        assert c.high >= c.open
        assert c.low <= c.close


def test_dataset_hash_changes_when_price_changes():
    """Verifies that changing any price modifies the canonical SHA-256 fingerprint."""
    candles1, report1 = HistoricalDataLoader.load_from_csv(SAMPLE_VALID_CSV)
    
    # Modify single price by $0.01 in row 1
    modified_csv = SAMPLE_VALID_CSV.replace("2650.00,2651.50", "2650.01,2651.50")
    candles2, report2 = HistoricalDataLoader.load_from_csv(modified_csv)

    assert report1.sha256_hash != report2.sha256_hash


def test_identical_datasets_produce_identical_hashes():
    """Verifies bit-for-bit reproducibility of the dataset hash."""
    _, report1 = HistoricalDataLoader.load_from_csv(SAMPLE_VALID_CSV, dataset_identifier="run_a")
    _, report2 = HistoricalDataLoader.load_from_csv(SAMPLE_VALID_CSV, dataset_identifier="run_b")
    assert report1.sha256_hash == report2.sha256_hash


def test_timestamp_convention_start_vs_end_of_bar():
    """
    Verifies that END_OF_BAR timestamps are normalized to opening time boundaries.
    """
    csv_sample = "time,open,high,low,close,volume\n2025-01-02 09:05:00,2650.0,2652.0,2649.0,2651.0,100\n"
    
    # 1. As START_OF_BAR (default): timestamp 09:05:00 represents bar starting at 09:05
    c_start, rep_start = HistoricalDataLoader.load_from_csv(
        csv_sample,
        timeframe=CandleTimeframe.M5,
        timestamp_convention=TimestampConvention.START_OF_BAR
    )
    assert c_start[0].timestamp_utc == datetime(2025, 1, 2, 9, 5, tzinfo=timezone.utc)

    # 2. As END_OF_BAR: timestamp 09:05:00 represents bar closing at 09:05, so opens at 09:00
    c_end, rep_end = HistoricalDataLoader.load_from_csv(
        csv_sample,
        timeframe=CandleTimeframe.M5,
        timestamp_convention=TimestampConvention.END_OF_BAR
    )
    assert c_end[0].timestamp_utc == datetime(2025, 1, 2, 9, 0, tzinfo=timezone.utc)


def test_warmup_data_sufficiency_evaluation():
    """Verifies that datasets with fewer than 200 H1 bars are marked not valid for evaluation."""
    candles, report = HistoricalDataLoader.load_from_csv(SAMPLE_VALID_CSV, required_h1_warmup=200)
    assert report.is_warmup_sufficient is False
    assert report.is_valid_for_strategy_evaluation is False
    assert "NOT VALID FOR STRATEGY PERFORMANCE EVALUATION" in report.data_sufficiency_warning


def test_missing_required_columns_rejection():
    bad_csv = "time,open,high,close\n2025-01-02 09:00:00,2650.0,2651.0,2650.5\n"
    with pytest.raises(InvalidHistoricalDataError, match="Missing required OHLC columns"):
        HistoricalDataLoader.load_from_csv(bad_csv)


def test_corrupt_empty_csv_rejection():
    with pytest.raises(InvalidHistoricalDataError):
        HistoricalDataLoader.load_from_csv("")


def test_invalid_ohlc_rows_filtered():
    csv_with_anomalies = """timestamp,open,high,low,close,volume
2025-01-02 09:00:00,2650.00,2651.50,2649.50,2651.00,100
2025-01-02 09:01:00,2651.00,2640.00,2655.00,2651.50,120
2025-01-02 09:02:00,-2651.50,2653.00,2651.00,2652.50,150
2025-01-02 09:03:00,2652.50,2653.50,2652.00,2653.00,110
"""
    candles, report = HistoricalDataLoader.load_from_csv(csv_with_anomalies)
    assert len(candles) == 2
    assert report.invalid_candles_count == 2
    assert report.total_raw_rows == 4


def test_duplicate_timestamps_deduplication():
    csv_duplicates = """timestamp,open,high,low,close,volume
2025-01-02 09:00:00,2650.00,2651.50,2649.50,2651.00,100
2025-01-02 09:00:00,2650.00,2651.50,2649.50,2651.00,100
2025-01-02 09:01:00,2651.00,2652.00,2650.50,2651.50,120
"""
    candles, report = HistoricalDataLoader.load_from_csv(csv_duplicates)
    assert len(candles) == 2
    assert report.duplicate_timestamps_count == 1


def test_gap_detection_and_coverage_calculation():
    csv_with_gap = """timestamp,open,high,low,close,volume
2025-01-02 09:00:00,2650.00,2651.50,2649.50,2651.00,100
2025-01-02 09:01:00,2651.00,2652.00,2650.50,2651.50,120
2025-01-02 09:10:00,2652.00,2653.00,2651.50,2652.50,100
"""
    candles, report = HistoricalDataLoader.load_from_csv(csv_with_gap)
    assert len(candles) == 3
    assert report.gap_count == 1
    assert report.total_gap_duration_minutes == 8.0
    assert report.coverage_ratio_pct < 50.0
