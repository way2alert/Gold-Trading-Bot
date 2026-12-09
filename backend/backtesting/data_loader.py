"""
Historical Market Data Ingestion & Integrity Engine.
Project: XAUUSD AI TRADER v2.1

Parses CSV historical data, performs strict OHLC integrity validation,
normalizes timestamps to UTC with explicit start/end-of-bar semantics,
detects duplicates and missing bars/gaps, computes canonical SHA-256 fingerprints,
and enforces H1 EMA 200 indicator warm-up data sufficiency guarantees.
"""
from typing import Optional, Union, Any
import hashlib
from io import StringIO
from pathlib import Path
from datetime import datetime, timezone, timedelta
import pandas as pd

from backend.core.types import Candle, CandleTimeframe
from backend.core.logger import logger
from backend.backtesting.schemas import (
    HistoricalDataQualityReport,
    TimestampConvention
)
from backend.backtesting.bid_ask_model import (
    MatchedBidAskCandle,
    DynamicSpreadModel,
    NegativeSpreadError,
    UnmatchedTimestampError
)


class InvalidHistoricalDataError(Exception):
    """Raised when historical dataset violates fundamental integrity or safety checks."""
    pass


class HistoricalDataLoader:
    """
    Ingests and validates historical candle data for XAUUSD backtesting.
    
    Safety and Integrity Guarantees:
    1. Zero Lookahead: Chronologically ordered timestamps strictly enforced.
    2. UTC Normalization: All timestamps converted to explicit timezone.utc.
    3. Explicit Timestamp Semantics: Supports START_OF_BAR (default) and END_OF_BAR.
    4. Canonical Content Fingerprint: Computes SHA-256 on actual candle records.
    5. OHLC Consistency: Rejects candles where High < Low, or Open/Close outside [Low, High].
    6. Indicator Warm-up Verification: Requires 200 completed H1 candles for strategy evaluation.
    """

    SUPPORTED_TIMEFRAMES = {
        "M1": CandleTimeframe.M1,
        "M5": CandleTimeframe.M5,
        "M15": CandleTimeframe.M15,
        "H1": CandleTimeframe.H1,
        "H4": CandleTimeframe.H4,
        "D1": CandleTimeframe.D1,
    }

    @classmethod
    def compute_canonical_hash(cls, candles: list[Candle]) -> str:
        """
        Computes a deterministic, collision-resistant SHA-256 fingerprint over the
        exact canonical time-series content.
        - Independent of temporary filenames or directory paths.
        - Changing any price (Open, High, Low, Close), volume, or timestamp changes the hash.
        - Identical datasets produce identical hashes.
        """
        if not candles:
            return hashlib.sha256(b"").hexdigest()

        hasher = hashlib.sha256()
        for c in candles:
            line = (
                f"{c.timestamp_utc.strftime('%Y-%m-%dT%H:%M:%SZ')},"
                f"{c.open:.4f},{c.high:.4f},{c.low:.4f},{c.close:.4f},{c.volume:.2f}\n"
            )
            hasher.update(line.encode("utf-8"))
        return hasher.hexdigest()

    @classmethod
    def load_from_csv(
        cls,
        source: Union[str, Path, StringIO],
        symbol: str = "XAUUSD",
        timeframe: CandleTimeframe = CandleTimeframe.M1,
        timestamp_convention: TimestampConvention = TimestampConvention.START_OF_BAR,
        dataset_identifier: Optional[str] = None,
        required_h1_warmup: int = 200,
        max_candles: int = 1_000_000
    ) -> tuple[list[Candle], HistoricalDataQualityReport]:
        """
        Loads and validates a historical CSV dataset.
        """
        identifier = dataset_identifier or "unnamed_dataset"

        if isinstance(source, (str, Path)) and str(source).strip() and Path(str(source)).is_file():
            path_obj = Path(str(source))
            identifier = dataset_identifier or path_obj.name
            df = pd.read_csv(path_obj)
        elif isinstance(source, StringIO):
            source.seek(0)
            df = pd.read_csv(source)
        elif isinstance(source, str):
            if not source.strip():
                raise InvalidHistoricalDataError("Dataset is empty. Cannot backtest on empty data.")
            df = pd.read_csv(StringIO(source))
        else:
            raise InvalidHistoricalDataError("Unsupported source type for historical CSV ingestion.")

        if df.empty:
            raise InvalidHistoricalDataError("Dataset is empty. Cannot backtest on empty data.")

        # 1. Normalize Column Names
        column_map = {}
        for col in df.columns:
            cleaned = col.strip().lower()
            if cleaned in ("time", "timestamp", "datetime", "date"):
                column_map[col] = "timestamp"
            elif cleaned in ("open", "o"):
                column_map[col] = "open"
            elif cleaned in ("high", "h"):
                column_map[col] = "high"
            elif cleaned in ("low", "l"):
                column_map[col] = "low"
            elif cleaned in ("close", "c"):
                column_map[col] = "close"
            elif cleaned in ("volume", "vol", "tick_volume", "v"):
                column_map[col] = "volume"

        df = df.rename(columns=column_map)
        required_cols = {"timestamp", "open", "high", "low", "close"}
        missing_cols = required_cols - set(df.columns)
        if missing_cols:
            raise InvalidHistoricalDataError(f"Missing required OHLC columns in CSV: {missing_cols}")

        if "volume" not in df.columns:
            df["volume"] = 0.0

        total_raw_rows = len(df)
        if total_raw_rows > max_candles:
            raise InvalidHistoricalDataError(
                f"Dataset exceeds maximum allowed candle count of {max_candles:,} (contains {total_raw_rows:,} candles)."
            )
        rejection_reasons: list[str] = []
        invalid_candles_count = 0

        # 2. Parse and Normalize Timestamps to UTC
        try:
            df["timestamp_utc"] = pd.to_datetime(df["timestamp"], utc=True)
        except Exception as e:
            raise InvalidHistoricalDataError(f"Failed to parse datetime timestamps: {e}")

        nat_mask = df["timestamp_utc"].isna()
        if nat_mask.any():
            invalid_candles_count += int(nat_mask.sum())
            df = df[~nat_mask]
            rejection_reasons.append(f"Dropped {nat_mask.sum()} rows with invalid datetime timestamps.")

        # 3. Apply Timestamp Semantics
        # Canonical domain convention: Candle.timestamp_utc marks START of the period.
        # If input represents END_OF_BAR, shift backwards by 1 bar duration to get the opening time.
        if timestamp_convention == TimestampConvention.END_OF_BAR:
            df["timestamp_utc"] = df["timestamp_utc"] - pd.Timedelta(minutes=timeframe.minutes)

        # 4. Sort Chronologically
        df = df.sort_values(by="timestamp_utc").reset_index(drop=True)

        # 5. Check & Drop Duplicates
        initial_len = len(df)
        df = df.drop_duplicates(subset=["timestamp_utc"], keep="first").reset_index(drop=True)
        duplicate_count = initial_len - len(df)
        if duplicate_count > 0:
            rejection_reasons.append(f"Deduplicated {duplicate_count} rows with duplicate timestamps.")

        # 6. Validate OHLC Integrity
        valid_mask = (
            (df["open"] > 0) &
            (df["high"] > 0) &
            (df["low"] > 0) &
            (df["close"] > 0) &
            (df["volume"] >= 0) &
            (df["high"] >= df["low"]) &
            (df["high"] >= df["open"]) &
            (df["high"] >= df["close"]) &
            (df["low"] <= df["open"]) &
            (df["low"] <= df["close"])
        )

        invalid_ohlc = int((~valid_mask).sum())
        if invalid_ohlc > 0:
            invalid_candles_count += invalid_ohlc
            df = df[valid_mask].reset_index(drop=True)
            rejection_reasons.append(f"Rejected {invalid_ohlc} bars violating OHLC integrity.")

        if df.empty:
            raise InvalidHistoricalDataError("All rows failed integrity validation. No valid candles remain.")

        # 7. Convert DataFrame to Domain Candle Objects
        candles: list[Candle] = []
        for row in df.itertuples(index=False):
            ts: datetime = row.timestamp_utc.to_pydatetime()
            candle = Candle(
                symbol=symbol,
                timeframe=timeframe,
                timestamp_utc=ts,
                open=float(row.open),
                high=float(row.high),
                low=float(row.low),
                close=float(row.close),
                volume=float(row.volume),
                is_closed=True,
                tick_count=int(row.volume) if row.volume > 0 else 1
            )
            candles.append(candle)

        # 8. Compute Canonical Dataset SHA-256 Fingerprint
        sha256_hash = cls.compute_canonical_hash(candles)

        # 9. Gap & Coverage Analysis
        expected_step = timedelta(minutes=timeframe.minutes)
        gaps_count = 0
        total_gap_minutes = 0.0

        for i in range(1, len(candles)):
            delta = candles[i].timestamp_utc - candles[i - 1].timestamp_utc
            if delta > expected_step:
                gaps_count += 1
                gap_duration = (delta - expected_step).total_seconds() / 60.0
                total_gap_minutes += gap_duration

        start_ts = candles[0].timestamp_utc
        end_ts = candles[-1].timestamp_utc
        total_span_minutes = (end_ts - start_ts).total_seconds() / 60.0
        expected_bars = (total_span_minutes / timeframe.minutes) + 1.0
        coverage_ratio_pct = round(min(100.0, (len(candles) / max(1.0, expected_bars)) * 100.0), 2)

        if total_gap_minutes > 0:
            rejection_reasons.append(f"Detected {gaps_count} data gaps totaling {total_gap_minutes:.1f} minutes.")

        # 10. Warm-Up & Data Sufficiency Evaluation
        # Strategy requires 200 completed H1 candles for H1 EMA 200
        available_h1_bars = len(candles) // 60 if timeframe == CandleTimeframe.M1 else (len(candles) if timeframe == CandleTimeframe.H1 else 0)
        is_warmup_sufficient = available_h1_bars >= required_h1_warmup
        is_valid_eval = is_warmup_sufficient

        warning_msg: Optional[str] = None
        if not is_warmup_sufficient:
            warning_msg = (
                f"NOT VALID FOR STRATEGY PERFORMANCE EVALUATION: Dataset has {available_h1_bars} completed H1 bars "
                f"({len(candles)} {timeframe.value} bars), but strategy requires minimum {required_h1_warmup} "
                f"completed H1 candles for H1 EMA 200 indicator warm-up."
            )
            rejection_reasons.append(warning_msg)

        is_valid_backtest = len(candles) >= 15

        report = HistoricalDataQualityReport(
            symbol=symbol,
            dataset_identifier=identifier,
            sha256_hash=sha256_hash,
            timestamp_convention=timestamp_convention,
            total_raw_rows=total_raw_rows,
            valid_candles_count=len(candles),
            invalid_candles_count=invalid_candles_count,
            duplicate_timestamps_count=duplicate_count,
            gap_count=gaps_count,
            total_gap_duration_minutes=total_gap_minutes,
            start_timestamp_utc=start_ts,
            end_timestamp_utc=end_ts,
            coverage_ratio_pct=coverage_ratio_pct,
            required_warmup_h1_bars=required_h1_warmup,
            available_h1_bars=available_h1_bars,
            is_warmup_sufficient=is_warmup_sufficient,
            is_valid_for_strategy_evaluation=is_valid_eval,
            data_sufficiency_warning=warning_msg,
            rejection_reasons=rejection_reasons,
            is_valid_for_backtest=is_valid_backtest
        )

        return candles, report

    @classmethod
    def load_bid_ask_pairs(
        cls,
        bid_source: Union[str, Path, StringIO],
        ask_source: Union[str, Path, StringIO],
        symbol: str = "XAUUSD",
        timeframe: CandleTimeframe = CandleTimeframe.M1,
        timestamp_convention: TimestampConvention = TimestampConvention.START_OF_BAR,
        required_h1_warmup: int = 200,
        dataset_identifier: Optional[str] = None,
        max_candles: int = 1_000_000
    ) -> tuple[list[MatchedBidAskCandle], dict[str, Any]]:
        """
        Loads, synchronizes, and validates dual BID and ASK historical streams.
        Rejects unmatched timestamps or records them in quality audit.
        Guarantees non-negative spread on every matched bar.
        Computes empirical spread distribution statistics across matched bars.
        """
        import numpy as np

        bid_candles, bid_report = cls.load_from_csv(
            source=bid_source,
            symbol=symbol,
            timeframe=timeframe,
            timestamp_convention=timestamp_convention,
            dataset_identifier=(f"{dataset_identifier}_bid" if dataset_identifier else None),
            required_h1_warmup=required_h1_warmup,
            max_candles=max_candles
        )

        ask_candles, ask_report = cls.load_from_csv(
            source=ask_source,
            symbol=symbol,
            timeframe=timeframe,
            timestamp_convention=timestamp_convention,
            dataset_identifier=(f"{dataset_identifier}_ask" if dataset_identifier else None),
            required_h1_warmup=required_h1_warmup,
            max_candles=max_candles
        )

        bid_map = {c.timestamp_utc: c for c in bid_candles}
        ask_map = {c.timestamp_utc: c for c in ask_candles}

        common_timestamps = sorted(set(bid_map.keys()) & set(ask_map.keys()))
        unmatched_bid_ts = sorted(set(bid_map.keys()) - set(ask_map.keys()))
        unmatched_ask_ts = sorted(set(ask_map.keys()) - set(bid_map.keys()))

        if not common_timestamps:
            raise InvalidHistoricalDataError("No overlapping timestamps found between BID and ASK datasets.")

        matched_pairs: list[MatchedBidAskCandle] = []
        negative_spread_count = 0

        for ts in common_timestamps:
            b_candle = bid_map[ts]
            a_candle = ask_map[ts]

            spread_dict = DynamicSpreadModel.calculate_spread(b_candle, a_candle)
            pair = MatchedBidAskCandle(
                timestamp_utc=ts,
                bid=b_candle,
                ask=a_candle,
                spread_open_usd=spread_dict["spread_open_usd"],
                spread_close_usd=spread_dict["spread_close_usd"],
                spread_open_points=spread_dict["spread_open_points"],
                spread_close_points=spread_dict["spread_close_points"]
            )
            pair.validate_invariants()
            matched_pairs.append(pair)

        # Spread statistics over matched bars
        close_spreads_pts = [p.spread_close_points for p in matched_pairs]
        close_spreads_usd = [p.spread_close_usd for p in matched_pairs]

        spread_summary = {
            "symbol": symbol,
            "total_bid_bars": len(bid_candles),
            "total_ask_bars": len(ask_candles),
            "matched_bars_count": len(matched_pairs),
            "unmatched_bid_count": len(unmatched_bid_ts),
            "unmatched_ask_count": len(unmatched_ask_ts),
            "min_spread_pts": float(np.min(close_spreads_pts)),
            "mean_spread_pts": float(np.round(np.mean(close_spreads_pts), 2)),
            "median_spread_pts": float(np.round(np.median(close_spreads_pts), 2)),
            "std_spread_pts": float(np.round(np.std(close_spreads_pts), 2)),
            "p90_spread_pts": float(np.round(np.percentile(close_spreads_pts, 90), 2)),
            "p95_spread_pts": float(np.round(np.percentile(close_spreads_pts, 95), 2)),
            "p99_spread_pts": float(np.round(np.percentile(close_spreads_pts, 99), 2)),
            "max_spread_pts": float(np.max(close_spreads_pts)),
            "mean_spread_usd": float(np.round(np.mean(close_spreads_usd), 4)),
            "median_spread_usd": float(np.round(np.median(close_spreads_usd), 4)),
            "bid_quality": bid_report,
            "ask_quality": ask_report
        }

        return matched_pairs, spread_summary
