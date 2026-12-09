"""
Unit and Regression Tests for Dukascopy BI5 Binary Decoder.
Project: XAUUSD AI TRADER v2.1
Audit Reference: Sub-Phase 7.4 Step 4C (BI5 Decoder Forensic Verification)

Ensures that the 24-byte big-endian (>IIIIIf) record unpacking strictly preserves:
Field 1: sec_offset (UInt32)
Field 2: open_raw   (UInt32)
Field 3: close_raw  (UInt32)  <-- NOT High
Field 4: low_raw    (UInt32)
Field 5: high_raw   (UInt32)  <-- NOT Close
Field 6: volume     (Float32)

Guards against field-order reversal and verifies OHLC invariants.
"""
import lzma
import struct
import pytest
from datetime import datetime, timezone
from pathlib import Path

from backend.backtesting.dukascopy_downloader import DukascopyDownloader


class TestBI5DecoderForensicIntegrity:
    """Rigorous verification of the binary decoder to prevent field-order regressions."""

    def test_synthetic_binary_unpacking_field_order(self):
        """
        Synthesizes a 24-byte record with distinct, non-overlapping price levels:
        Open  = 2050.123 (2050123)
        Close = 2055.456 (2055456)
        Low   = 2048.789 (2048789)
        High  = 2060.999 (2060999)
        Volume = 1.2345
        Offset = 180 sec (00:03:00 UTC)
        """
        downloader = DukascopyDownloader(symbol="XAUUSD")
        
        sec_offset = 180
        open_raw = 2050123
        close_raw = 2055456
        low_raw = 2048789
        high_raw = 2060999
        volume_float = 1.2345
        
        # Pack strictly using Dukascopy specification: (sec_offset, open, close, low, high, volume)
        packed_record = struct.pack(">IIIIIf", sec_offset, open_raw, close_raw, low_raw, high_raw, volume_float)
        compressed = lzma.compress(packed_record)
        
        day_date = datetime(2024, 6, 15, tzinfo=timezone.utc)
        candles = downloader.parse_bi5_candles(compressed, day_date, ignore_flats=False)
        
        assert len(candles) == 1
        c = candles[0]
        
        assert c["timestamp_str"] == "2024-06-15 00:03:00"
        assert c["open"] == 2050.123, f"Expected open 2050.123, got {c['open']}"
        assert c["close"] == 2055.456, f"Expected close 2055.456, got {c['close']}"
        assert c["low"] == 2048.789, f"Expected low 2048.789, got {c['low']}"
        assert c["high"] == 2060.999, f"Expected high 2060.999, got {c['high']}"
        assert c["volume"] == 1.2345, f"Expected volume 1.2345, got {c['volume']}"
        
        # Invariant check
        assert c["low"] <= c["open"] <= c["high"]
        assert c["low"] <= c["close"] <= c["high"]

    def test_field_order_reversal_detection(self):
        """
        Proves that if an incorrect mapping were used (e.g. treating field 3 as High and field 5 as Close),
        an asymmetric candle where Close > High under the false mapping would violate the OHLC invariant.
        """
        sec_offset = 60
        open_raw = 2050000   # 2050.00
        close_raw = 2058000  # 2058.00 (bullish close)
        low_raw = 2045000    # 2045.00
        high_raw = 2060000   # 2060.00
        volume_float = 2.5
        
        chunk = struct.pack(">IIIIIf", sec_offset, open_raw, close_raw, low_raw, high_raw, volume_float)
        
        # Correct mapping:
        s, o_r, c_r, l_r, h_r, v = struct.unpack(">IIIIIf", chunk)
        o, c, l, h = o_r / 1000.0, c_r / 1000.0, l_r / 1000.0, h_r / 1000.0
        assert l <= o <= h
        assert l <= c <= h
        assert h == 2060.0
        assert c == 2058.0
        
        # Incorrect mapping (open, high, low, close):
        s_bad, o_bad, h_bad, l_bad, c_bad, v_bad = struct.unpack(">IIIIIf", chunk)
        o_b, h_b, l_b, c_b = o_bad / 1000.0, h_bad / 1000.0, l_bad / 1000.0, c_bad / 1000.0
        # Under the bad mapping, h_b would be 2058.0 and c_b would be 2060.0 -> close > high!
        assert c_b > h_b, "The bad mapping must produce Close > High on this asymmetric candle"

    def test_actual_raw_bi5_matches_canonical_csv(self):
        """Verifies actual raw 2024 BI5 records match the approved canonical CSV bit-for-bit."""
        bi5_path = Path('data/historical/dukascopy_archive/raw_bi5/2024/XAUUSD_2024_00_01_BID_candles_min_1.bi5')
        if not bi5_path.exists():
            pytest.skip("Raw 2024 BI5 archive not present in workspace.")
            
        downloader = DukascopyDownloader(symbol="XAUUSD")
        compressed = bi5_path.read_bytes()
        day_date = datetime(2024, 1, 1, tzinfo=timezone.utc)
        candles = downloader.parse_bi5_candles(compressed, day_date, ignore_flats=True)
        
        assert len(candles) == 60  # 23:00 to 23:59 UTC
        first_candle = candles[0]
        
        assert first_candle["timestamp_str"] == "2024-01-01 23:00:00"
        assert first_candle["open"] == 2062.598
        assert first_candle["high"] == 2064.525
        assert first_candle["low"] == 2062.405
        assert first_candle["close"] == 2064.235
        assert first_candle["volume"] == 0.0315
        
        # Invariants
        assert first_candle["low"] <= first_candle["open"] <= first_candle["high"]
        assert first_candle["low"] <= first_candle["close"] <= first_candle["high"]
