"""
Unit Tests for Sub-Phase 7.1 Historical Dataset Validator & Provenance Engine.
Project: XAUUSD AI TRADER v2.1

Tests all 14 mandatory validation requirements:
1. Valid XAUUSD M1 CSV.
2. Invalid OHLC relationships.
3. Duplicate timestamps.
4. Out-of-order timestamps.
5. Missing M1 candles.
6. Normal weekend gaps.
7. Invalid timestamps.
8. UTC normalization.
9. Non-finite prices.
10. Negative or zero prices.
11. Deterministic SHA-256 hash.
12. Source provenance metadata.
13. Original input preservation.
14. No artificial candle generation.
"""
import pytest
from io import StringIO
from pathlib import Path
from datetime import datetime, timezone, timedelta

from backend.core.types import CandleTimeframe
from backend.backtesting.dataset_validator import (
    HistoricalDataValidator,
    DatasetMetadata,
    GapType
)


SAMPLE_VALID_M1_CSV = """timestamp,open,high,low,close,volume
2025-01-02 08:00:00,2650.00,2651.50,2649.50,2651.00,100
2025-01-02 08:01:00,2651.00,2652.00,2650.50,2651.50,110
2025-01-02 08:02:00,2651.50,2653.00,2651.00,2652.50,120
2025-01-02 08:03:00,2652.50,2653.50,2652.00,2653.00,130
2025-01-02 08:04:00,2653.00,2654.00,2652.50,2653.50,140
"""


def test_1_valid_xauusd_m1_csv():
    result = HistoricalDataValidator.validate_csv(SAMPLE_VALID_M1_CSV, source_provider="TEST_PROVIDER")
    assert len(result.candles) == 5
    assert result.metadata.total_rows == 5
    assert result.metadata.valid_rows == 5
    assert result.metadata.invalid_rows == 0
    assert result.metadata.instrument == "XAUUSD"
    assert result.metadata.timeframe == "M1"
    assert result.metadata.source_provider == "TEST_PROVIDER"


def test_2_invalid_ohlc_relationships():
    # Row 1: High < Low
    # Row 2: High < Open
    # Row 3: Low > Close
    bad_ohlc_csv = """timestamp,open,high,low,close,volume
2025-01-02 08:00:00,2650.00,2648.00,2652.00,2651.00,100
2025-01-02 08:01:00,2655.00,2652.00,2650.00,2651.00,100
2025-01-02 08:02:00,2651.00,2653.00,2652.00,2650.00,100
2025-01-02 08:03:00,2652.50,2653.50,2652.00,2653.00,100
"""
    result = HistoricalDataValidator.validate_csv(bad_ohlc_csv)
    assert len(result.candles) == 1
    assert result.metadata.invalid_rows == 3
    assert len(result.violations) == 3
    assert result.candles[0].open == 2652.50


def test_3_duplicate_timestamps_detection_and_deduplication():
    dup_csv = """timestamp,open,high,low,close,volume
2025-01-02 08:00:00,2650.00,2651.00,2649.00,2650.50,100
2025-01-02 08:00:00,2650.00,2651.00,2649.00,2650.50,100
2025-01-02 08:01:00,2650.50,2651.50,2650.00,2651.00,100
"""
    result = HistoricalDataValidator.validate_csv(dup_csv)
    assert len(result.candles) == 2
    assert result.metadata.duplicate_count == 1
    assert any("DUPLICATE_TIMESTAMP" in v.violation_type for v in result.violations)


def test_4_out_of_order_timestamps_detection_and_chronological_sort():
    out_of_order_csv = """timestamp,open,high,low,close,volume
2025-01-02 08:02:00,2651.00,2652.00,2650.50,2651.50,100
2025-01-02 08:00:00,2650.00,2651.00,2649.50,2650.50,100
2025-01-02 08:01:00,2650.50,2651.50,2650.00,2651.00,100
"""
    result = HistoricalDataValidator.validate_csv(out_of_order_csv)
    assert len(result.candles) == 3
    assert result.metadata.out_of_order_count >= 1
    # Verify resulting candles are strictly in chronological order
    assert result.candles[0].timestamp_utc == datetime(2025, 1, 2, 8, 0, tzinfo=timezone.utc)
    assert result.candles[1].timestamp_utc == datetime(2025, 1, 2, 8, 1, tzinfo=timezone.utc)
    assert result.candles[2].timestamp_utc == datetime(2025, 1, 2, 8, 2, tzinfo=timezone.utc)


def test_5_missing_m1_candles_detection():
    # Gap of 5 minutes (missing 4 M1 bars)
    gap_csv = """timestamp,open,high,low,close,volume
2025-01-02 08:00:00,2650.00,2651.00,2649.00,2650.50,100
2025-01-02 08:05:00,2652.00,2653.00,2651.50,2652.50,100
"""
    result = HistoricalDataValidator.validate_csv(gap_csv)
    assert len(result.gaps) == 1
    assert result.gaps[0].missing_bars == 4
    assert result.gaps[0].gap_type == GapType.UNEXPECTED_TRADING_GAP
    assert result.metadata.missing_candle_count == 4
    assert result.metadata.unexpected_gap_count == 1


def test_6_normal_weekend_gaps_classification():
    # Friday 2025-01-03 21:00 to Sunday 2025-01-05 22:00 UTC (49 hours weekend closure)
    weekend_csv = """timestamp,open,high,low,close,volume
2025-01-03 21:00:00,2650.00,2651.00,2649.00,2650.50,100
2025-01-05 22:00:00,2652.00,2653.00,2651.50,2652.50,100
"""
    result = HistoricalDataValidator.validate_csv(weekend_csv)
    assert len(result.gaps) == 1
    assert result.gaps[0].gap_type == GapType.WEEKEND_CLOSURE
    assert result.metadata.weekend_gap_count == 1
    assert result.metadata.unexpected_gap_count == 0


def test_7_invalid_timestamps_filtering():
    corrupt_ts_csv = """timestamp,open,high,low,close,volume
2025-01-02 08:00:00,2650.00,2651.00,2649.00,2650.50,100
not_a_valid_timestamp,2651.00,2652.00,2650.00,2651.50,100
2025-01-02 08:02:00,2652.00,2653.00,2651.00,2652.50,100
"""
    result = HistoricalDataValidator.validate_csv(corrupt_ts_csv)
    assert len(result.candles) == 2
    assert result.metadata.invalid_rows == 1
    assert any("CORRUPT_TIMESTAMP" in v.violation_type for v in result.violations)


def test_8_utc_normalization():
    # Timestamps with non-UTC offset (+02:00) should be converted to UTC
    offset_csv = """timestamp,open,high,low,close,volume
2025-01-02 10:00:00+02:00,2650.00,2651.00,2649.00,2650.50,100
2025-01-02 10:01:00+02:00,2651.00,2652.00,2650.00,2651.50,100
"""
    result = HistoricalDataValidator.validate_csv(offset_csv)
    assert len(result.candles) == 2
    for c in result.candles:
        assert c.timestamp_utc.tzinfo == timezone.utc
    # 10:00:00+02:00 is 08:00:00 UTC
    assert result.candles[0].timestamp_utc == datetime(2025, 1, 2, 8, 0, tzinfo=timezone.utc)


def test_9_non_finite_prices_filtering():
    nan_inf_csv = """timestamp,open,high,low,close,volume
2025-01-02 08:00:00,2650.00,2651.00,2649.00,2650.50,100
2025-01-02 08:01:00,NaN,2652.00,2650.00,2651.50,100
2025-01-02 08:02:00,2651.00,inf,2650.00,2651.50,100
2025-01-02 08:03:00,2652.00,2653.00,2651.00,2652.50,100
"""
    result = HistoricalDataValidator.validate_csv(nan_inf_csv)
    assert len(result.candles) == 2
    assert result.metadata.invalid_rows == 2
    assert any("NON_FINITE_PRICE" in v.violation_type for v in result.violations)


def test_10_negative_or_zero_prices_filtering():
    neg_csv = """timestamp,open,high,low,close,volume
2025-01-02 08:00:00,2650.00,2651.00,2649.00,2650.50,100
2025-01-02 08:01:00,-2651.00,2652.00,2650.00,2651.50,100
2025-01-02 08:02:00,0.00,2652.00,0.00,2651.50,100
2025-01-02 08:03:00,2652.00,2653.00,2651.00,2652.50,100
"""
    result = HistoricalDataValidator.validate_csv(neg_csv)
    assert len(result.candles) == 2
    assert result.metadata.invalid_rows == 2
    assert any("NON_POSITIVE_PRICE" in v.violation_type for v in result.violations)


def test_11_deterministic_sha256_hash():
    result1 = HistoricalDataValidator.validate_csv(SAMPLE_VALID_M1_CSV, dataset_identifier="run_1")
    result2 = HistoricalDataValidator.validate_csv(SAMPLE_VALID_M1_CSV, dataset_identifier="run_2")
    assert result1.metadata.sha256_hash == result2.metadata.sha256_hash
    assert len(result1.metadata.sha256_hash) == 64

    # Any single price change alters the hash
    modified_csv = SAMPLE_VALID_M1_CSV.replace("2650.00", "2650.01")
    result3 = HistoricalDataValidator.validate_csv(modified_csv)
    assert result1.metadata.sha256_hash != result3.metadata.sha256_hash


def test_12_source_provenance_metadata():
    result = HistoricalDataValidator.validate_csv(
        SAMPLE_VALID_M1_CSV,
        source_provider="OFFICIAL_BROKER_ARCHIVE",
        original_timezone="UTC"
    )
    meta = result.metadata
    assert meta.source_provider == "OFFICIAL_BROKER_ARCHIVE"
    assert meta.original_timezone == "UTC"
    assert meta.normalized_timezone == "UTC"
    assert meta.instrument == "XAUUSD"
    assert meta.timeframe == "M1"
    assert meta.acquisition_date is not None


def test_13_original_input_preservation(tmp_path):
    orig_file = tmp_path / "original_input.csv"
    orig_file.write_text(SAMPLE_VALID_M1_CSV, encoding="utf-8")
    orig_content_before = orig_file.read_text(encoding="utf-8")

    result = HistoricalDataValidator.validate_csv(orig_file)
    normalized_output = tmp_path / "normalized_output.csv"
    HistoricalDataValidator.export_normalized_csv(result.candles, normalized_output)

    # Verify original file content is untouched
    assert orig_file.read_text(encoding="utf-8") == orig_content_before
    # Verify separate normalized file exists
    assert normalized_output.is_file()
    assert "2025-01-02 08:00:00,2650.00" in normalized_output.read_text(encoding="utf-8")


def test_14_no_artificial_candle_generation():
    # Gap of 10 minutes between 08:00 and 08:10
    sparse_csv = """timestamp,open,high,low,close,volume
2025-01-02 08:00:00,2650.00,2651.00,2649.00,2650.50,100
2025-01-02 08:10:00,2652.00,2653.00,2651.50,2652.50,100
"""
    result = HistoricalDataValidator.validate_csv(sparse_csv)
    # Exactly 2 candles returned — ZERO synthetic/interpolated candles created
    assert len(result.candles) == 2
    assert result.metadata.missing_candle_count == 9
    assert result.metadata.unexpected_gap_count == 1
