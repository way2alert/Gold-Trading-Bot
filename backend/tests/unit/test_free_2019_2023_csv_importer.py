"""
Unit Tests for Free 2019-2023 XAUUSD M1 BID/ASK CSV Importer.
Project: XAUUSD AI TRADER v2.1
"""
from datetime import datetime, timezone
from pathlib import Path

import pytest

from backend.backtesting.data_loader import HistoricalDataLoader
from backend.backtesting.import_free_2019_2023_csv import import_free_historical_year
from backend.backtesting.schemas import TimestampConvention
from backend.core.types import CandleTimeframe


def test_import_dukascopy_format_2019_and_sha256_manifest(tmp_path):
    bid_csv = tmp_path / "duka_bid_2019.csv"
    ask_csv = tmp_path / "duka_ask_2019.csv"

    # Simulate Dukascopy Web GMT CSV format with a duplicate row and one out-of-year row
    bid_lines = ["Gmt time,Open,High,Low,Close,Volume"]
    ask_lines = ["Gmt time,Open,High,Low,Close,Volume"]
    for m in range(30):
        ts_str = f"02.01.2019 00:{m:02d}:00.000"
        base = 1282.0 + m * 0.1
        bid_lines.append(f"{ts_str},{base:.2f},{base+0.4:.2f},{base-0.2:.2f},{base+0.1:.2f},12")
        ask_lines.append(f"{ts_str},{base+0.30:.2f},{base+0.70:.2f},{base+0.10:.2f},{base+0.40:.2f},14")
    # Duplicate row should be deduplicated cleanly
    bid_lines.append("02.01.2019 00:00:00.000,1282.00,1282.40,1281.80,1282.10,12")
    ask_lines.append("02.01.2019 00:00:00.000,1282.30,1282.70,1282.10,1282.40,14")
    # Out-of-year row (2024) must be ignored
    bid_lines.append("01.01.2024 00:00:00.000,2062.00,2062.50,2061.50,2062.20,10")
    ask_lines.append("01.01.2024 00:00:00.000,2062.30,2062.80,2061.80,2062.50,10")

    bid_csv.write_text("\n".join(bid_lines) + "\n", encoding="utf-8")
    ask_csv.write_text("\n".join(ask_lines) + "\n", encoding="utf-8")

    manifest = import_free_historical_year(
        year=2019,
        bid_csv=bid_csv,
        ask_csv=ask_csv,
        output_root=tmp_path / "historical",
        required_h1_warmup=0,
    )

    assert manifest["year"] == 2019
    assert manifest["matched_bid_ask_bars"] == 30
    assert manifest["bid_validation_status"] == "READY_FOR_BACKTESTING"
    assert manifest["ask_validation_status"] == "READY_FOR_BACKTESTING"
    assert Path(manifest["bid_csv_path"]).is_file()
    assert Path(manifest["ask_csv_path"]).is_file()
    assert len(manifest["bid_file_sha256"]) == 64
    assert len(manifest["ask_file_sha256"]) == 64

    pairs, audit = HistoricalDataLoader.load_bid_ask_pairs(
        bid_source=manifest["bid_csv_path"],
        ask_source=manifest["ask_csv_path"],
        timeframe=CandleTimeframe.M1,
        timestamp_convention=TimestampConvention.START_OF_BAR,
        required_h1_warmup=0,
    )
    assert len(pairs) == 30
    assert pairs[0].timestamp_utc == datetime(2019, 1, 2, 0, 0, tzinfo=timezone.utc)
    assert audit["mean_spread_pts"] == pytest.approx(30.0)


def test_import_combined_mt5_tab_csv_with_timezone_and_year_guard(tmp_path):
    comb_csv = tmp_path / "mt5_combined_2022.tsv"
    lines = ["DATE\tTIME\tBID_OPEN\tBID_HIGH\tBID_LOW\tBID_CLOSE\tASK_OPEN\tASK_HIGH\tASK_LOW\tASK_CLOSE\tTICKVOL"]
    # 03:00 in Europe/Helsinki (UTC+2 in Jan) == 01:00 UTC
    for m in range(15):
        lines.append(
            f"2022.01.03\t03:{m:02d}:00\t1825.00\t1825.50\t1824.80\t1825.20\t"
            f"1825.25\t1825.75\t1825.05\t1825.45\t20"
        )
    comb_csv.write_text("\n".join(lines) + "\n", encoding="utf-8")

    manifest = import_free_historical_year(
        year=2022,
        combined_csv=comb_csv,
        source_tz="Europe/Helsinki",
        output_root=tmp_path / "historical",
        required_h1_warmup=0,
    )
    assert manifest["matched_bid_ask_bars"] == 15
    assert manifest["first_timestamp_utc"] == "2022-01-03T01:00:00+00:00"

    # Canonical 2024-2026 protection: must fail closed
    for sealed_year in (2024, 2025, 2026):
        with pytest.raises(ValueError, match="strictly permits"):
            import_free_historical_year(
                year=sealed_year,
                combined_csv=comb_csv,
                output_root=tmp_path / "historical",
            )
