"""
Historical Dataset Normalization, Validation & Provenance Engine.
Project: XAUUSD AI TRADER v2.1 (Sub-Phase 7.1)

SAFETY INVARIANTS:
1. STRICT PAPER / HISTORICAL SIMULATION ONLY.
2. NEVER interpolate or fabricate missing market prices.
3. NEVER create artificial M1 candles to mask data gaps.
4. Distinguish normal weekend market closures and daily rollover pauses from unexpected trading gaps.
5. Preserve original source CSV files completely unmodified.
6. Generate deterministic, collision-resistant canonical SHA-256 content hashes.
7. Enforce strict OHLC mathematical validity, finite positive floats, and UTC normalization.
"""
from typing import Optional, Union, Any
from pathlib import Path
from io import StringIO
import math
import hashlib
import json
from datetime import datetime, timezone, timedelta
from pydantic import BaseModel, Field
import pandas as pd

from backend.core.types import Candle, CandleTimeframe
from backend.core.logger import logger
from backend.backtesting.schemas import TimestampConvention


class GapType(str):
    WEEKEND_CLOSURE = "WEEKEND_CLOSURE"
    DAILY_ROLLOVER = "DAILY_ROLLOVER"
    UNEXPECTED_TRADING_GAP = "UNEXPECTED_TRADING_GAP"


class GapRecord(BaseModel):
    """Detailed record of a gap in historical M1 market data."""
    start_timestamp_utc: datetime
    end_timestamp_utc: datetime
    gap_duration_minutes: float
    missing_bars: int
    gap_type: str
    description: str


class DataQualityViolation(BaseModel):
    """Specific data quality anomaly or violation encountered during ingestion."""
    row_index: int
    timestamp_raw: Optional[str] = None
    violation_type: str
    raw_values: dict[str, Any] = Field(default_factory=dict)
    detail: str


class DatasetMetadata(BaseModel):
    """Comprehensive provenance and validation metadata for a historical dataset."""
    original_filename: str
    source_provider: str
    acquisition_date: str
    instrument: str = "XAUUSD"
    timeframe: str = "M1"
    original_timezone: str
    normalized_timezone: str = "UTC"
    first_timestamp_utc: Optional[str] = None
    last_timestamp_utc: Optional[str] = None
    total_rows: int = 0
    valid_rows: int = 0
    invalid_rows: int = 0
    duplicate_count: int = 0
    out_of_order_count: int = 0
    missing_candle_count: int = 0
    weekend_gap_count: int = 0
    unexpected_gap_count: int = 0
    sha256_hash: str = ""
    validation_status: str = "NOT_READY_FOR_BACKTESTING"
    is_warmup_sufficient: bool = False
    available_h1_bars: int = 0
    quality_warnings: list[str] = Field(default_factory=list)
    notes: str = ""


class DatasetValidationResult:
    """Encapsulates the complete result of a dataset validation run."""
    def __init__(
        self,
        metadata: DatasetMetadata,
        candles: list[Candle],
        gaps: list[GapRecord],
        violations: list[DataQualityViolation],
        is_valid: bool
    ):
        self.metadata = metadata
        self.candles = candles
        self.gaps = gaps
        self.violations = violations
        self.is_valid = is_valid


class HistoricalDataValidator:
    """
    Production-grade Historical Dataset Ingestion, Normalization and Validation Engine.
    
    Guarantees:
    - Zero Lookahead: Enforces strict chronological order.
    - Zero Fabrication: Gaps are counted and categorized, NEVER filled with synthetic candles.
    - Full Preservative Auditing: Original input is untouched; anomalies are cataloged.
    - Mathematical Precision: Strict OHLC bounds, positive finite floats, UTC timestamps.
    - Deterministic Provenance: SHA-256 fingerprint matches across identical normalized content.
    """

    @staticmethod
    def is_weekend_gap(start_utc: datetime, end_utc: datetime) -> bool:
        """
        Determines whether a gap corresponds to standard Forex/Gold weekend market closure.
        XAUUSD closes Friday ~21:00/22:00 UTC and reopens Sunday ~21:00/22:00 UTC.
        """
        duration_hours = (end_utc - start_utc).total_seconds() / 3600.0
        # Typical weekend closure is between 40 and 56 hours
        if 36.0 <= duration_hours <= 60.0:
            # Starts Friday (weekday 4) and ends Sunday (weekday 6) or Monday (weekday 0)
            if start_utc.weekday() == 4 and end_utc.weekday() in (6, 0):
                return True
            # In cases where start timestamp is Saturday (weekday 5) due to late settlement
            if start_utc.weekday() == 5 and end_utc.weekday() in (6, 0):
                return True
        return False

    @staticmethod
    def is_daily_rollover(start_utc: datetime, end_utc: datetime) -> bool:
        """
        Determines whether a gap corresponds to normal daily market maintenance break.
        XAUUSD typically halts for ~45-75 minutes Monday-Thursday between 21:00 and 23:00 UTC.
        """
        duration_mins = (end_utc - start_utc).total_seconds() / 60.0
        if 40.0 <= duration_mins <= 80.0:
            if start_utc.weekday() in (0, 1, 2, 3, 4) and start_utc.hour in (21, 22):
                return True
        return False

    @classmethod
    def compute_canonical_hash(cls, candles: list[Candle]) -> str:
        """
        Computes deterministic SHA-256 fingerprint matching HistoricalDataLoader convention.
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
    def validate_csv(
        cls,
        source: Union[str, Path, StringIO],
        source_provider: str = "EXTERNAL_CSV",
        original_timezone: str = "UTC",
        dataset_identifier: Optional[str] = None,
        timestamp_convention: TimestampConvention = TimestampConvention.START_OF_BAR,
        required_h1_warmup: int = 200,
    ) -> DatasetValidationResult:
        """
        Parses and performs exhaustive validation on a historical CSV dataset.
        Never modifies the original source.
        """
        filename = "in_memory_csv"
        if isinstance(source, (str, Path)) and Path(str(source)).is_file():
            path_obj = Path(str(source))
            filename = path_obj.name
            df = pd.read_csv(path_obj)
        elif isinstance(source, StringIO):
            source.seek(0)
            df = pd.read_csv(source)
        elif isinstance(source, str):
            if not source.strip():
                raise ValueError("Dataset is empty. Cannot validate empty data.")
            df = pd.read_csv(StringIO(source))
        else:
            raise ValueError("Unsupported source format for historical CSV validation.")

        total_rows = len(df)
        if total_rows == 0:
            raise ValueError("Dataset contains 0 rows.")

        identifier = dataset_identifier or filename
        acquisition_date = datetime.now(timezone.utc).strftime("%Y-%m-%d")

        violations: list[DataQualityViolation] = []
        quality_warnings: list[str] = []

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
            raise ValueError(f"Schema violation: Missing required OHLC columns: {missing_cols}")

        has_volume = "volume" in df.columns
        if not has_volume:
            df["volume"] = 0.0
            quality_warnings.append("Volume column not supplied by provider. Volume set to 0.0 (not fabricated).")

        # 2. Row-by-Row Parse and Detailed Validation
        valid_records: list[dict[str, Any]] = []
        invalid_rows_count = 0

        for idx, row in enumerate(df.itertuples(index=False)):
            raw_ts = getattr(row, "timestamp")
            raw_dict = {
                "timestamp": str(raw_ts),
                "open": getattr(row, "open"),
                "high": getattr(row, "high"),
                "low": getattr(row, "low"),
                "close": getattr(row, "close"),
                "volume": getattr(row, "volume") if has_volume else None
            }

            # A. Parse timestamp
            parsed_ts: Optional[datetime] = None
            try:
                # Use pd.to_datetime with UTC conversion
                ts_dt = pd.to_datetime(raw_ts, utc=True)
                if pd.isna(ts_dt):
                    violations.append(DataQualityViolation(
                        row_index=idx,
                        timestamp_raw=str(raw_ts),
                        violation_type="CORRUPT_TIMESTAMP",
                        raw_values=raw_dict,
                        detail="Timestamp parsed as NaT (missing or unparseable datetime)."
                    ))
                    invalid_rows_count += 1
                    continue
                parsed_ts = ts_dt.to_pydatetime()
            except Exception as e:
                violations.append(DataQualityViolation(
                    row_index=idx,
                    timestamp_raw=str(raw_ts),
                    violation_type="CORRUPT_TIMESTAMP",
                    raw_values=raw_dict,
                    detail=f"Datetime parsing exception: {e}"
                ))
                invalid_rows_count += 1
                continue

            # Apply Timestamp Convention
            if timestamp_convention == TimestampConvention.END_OF_BAR:
                parsed_ts = parsed_ts - timedelta(minutes=1)

            # B. Validate OHLC numbers: finite and positive
            try:
                o = float(getattr(row, "open"))
                h = float(getattr(row, "high"))
                l = float(getattr(row, "low"))
                c = float(getattr(row, "close"))
                v = float(getattr(row, "volume")) if has_volume else 0.0
            except (ValueError, TypeError) as e:
                violations.append(DataQualityViolation(
                    row_index=idx,
                    timestamp_raw=str(raw_ts),
                    violation_type="NON_NUMERIC_PRICE",
                    raw_values=raw_dict,
                    detail=f"Non-numeric field: {e}"
                ))
                invalid_rows_count += 1
                continue

            if not (math.isfinite(o) and math.isfinite(h) and math.isfinite(l) and math.isfinite(c) and math.isfinite(v)):
                violations.append(DataQualityViolation(
                    row_index=idx,
                    timestamp_raw=str(raw_ts),
                    violation_type="NON_FINITE_PRICE",
                    raw_values=raw_dict,
                    detail=f"Price or volume contains NaN, Inf, or -Inf."
                ))
                invalid_rows_count += 1
                continue

            if o <= 0 or h <= 0 or l <= 0 or c <= 0:
                violations.append(DataQualityViolation(
                    row_index=idx,
                    timestamp_raw=str(raw_ts),
                    violation_type="NON_POSITIVE_PRICE",
                    raw_values=raw_dict,
                    detail=f"Zero or negative price detected (O={o}, H={h}, L={l}, C={c})."
                ))
                invalid_rows_count += 1
                continue

            if v < 0:
                violations.append(DataQualityViolation(
                    row_index=idx,
                    timestamp_raw=str(raw_ts),
                    violation_type="NEGATIVE_VOLUME",
                    raw_values=raw_dict,
                    detail=f"Negative volume detected (V={v})."
                ))
                invalid_rows_count += 1
                continue

            # C. Validate OHLC geometric consistency
            if h < l:
                violations.append(DataQualityViolation(
                    row_index=idx,
                    timestamp_raw=str(raw_ts),
                    violation_type="INVALID_OHLC_HIGH_LESS_THAN_LOW",
                    raw_values=raw_dict,
                    detail=f"High ({h}) < Low ({l})."
                ))
                invalid_rows_count += 1
                continue

            if h < o or h < c:
                violations.append(DataQualityViolation(
                    row_index=idx,
                    timestamp_raw=str(raw_ts),
                    violation_type="INVALID_OHLC_HIGH_BELOW_BODY",
                    raw_values=raw_dict,
                    detail=f"High ({h}) is below Open ({o}) or Close ({c})."
                ))
                invalid_rows_count += 1
                continue

            if l > o or l > c:
                violations.append(DataQualityViolation(
                    row_index=idx,
                    timestamp_raw=str(raw_ts),
                    violation_type="INVALID_OHLC_LOW_ABOVE_BODY",
                    raw_values=raw_dict,
                    detail=f"Low ({l}) is above Open ({o}) or Close ({c})."
                ))
                invalid_rows_count += 1
                continue

            valid_records.append({
                "timestamp_utc": parsed_ts,
                "open": o,
                "high": h,
                "low": l,
                "close": c,
                "volume": v,
                "orig_idx": idx
            })

        if not valid_records:
            raise ValueError("All rows in dataset failed validation checks.")

        # 3. Check Monotonicity (Out of Order)
        out_of_order_count = 0
        for i in range(1, len(valid_records)):
            if valid_records[i]["timestamp_utc"] < valid_records[i - 1]["timestamp_utc"]:
                out_of_order_count += 1
                violations.append(DataQualityViolation(
                    row_index=valid_records[i]["orig_idx"],
                    timestamp_raw=valid_records[i]["timestamp_utc"].isoformat(),
                    violation_type="OUT_OF_ORDER_TIMESTAMP",
                    detail=f"Timestamp {valid_records[i]['timestamp_utc']} is earlier than preceding timestamp {valid_records[i-1]['timestamp_utc']}."
                ))

        if out_of_order_count > 0:
            quality_warnings.append(f"Found {out_of_order_count} out-of-order timestamp records. Chronologically sorted for normalized representation.")

        # Sort chronologically
        valid_records.sort(key=lambda r: r["timestamp_utc"])

        # 4. Check Duplicate Timestamps
        deduped_records: list[dict[str, Any]] = []
        duplicate_count = 0
        seen_timestamps = set()

        for rec in valid_records:
            ts = rec["timestamp_utc"]
            if ts in seen_timestamps:
                duplicate_count += 1
                violations.append(DataQualityViolation(
                    row_index=rec["orig_idx"],
                    timestamp_raw=ts.isoformat(),
                    violation_type="DUPLICATE_TIMESTAMP",
                    detail=f"Duplicate timestamp {ts.isoformat()} dropped from normalized set."
                ))
            else:
                seen_timestamps.add(ts)
                deduped_records.append(rec)

        if duplicate_count > 0:
            quality_warnings.append(f"Found {duplicate_count} duplicate timestamp records. Kept first occurrence for normalized dataset.")

        # 5. Convert to Domain Candle Objects
        candles: list[Candle] = []
        for rec in deduped_records:
            candle = Candle(
                symbol="XAUUSD",
                timeframe=CandleTimeframe.M1,
                timestamp_utc=rec["timestamp_utc"],
                open=rec["open"],
                high=rec["high"],
                low=rec["low"],
                close=rec["close"],
                volume=rec["volume"],
                is_closed=True,
                tick_count=int(rec["volume"]) if rec["volume"] > 0 else 1
            )
            candles.append(candle)

        # 6. Detailed Gap Analysis (Weekend Closures vs Daily Rollovers vs Unexpected Gaps)
        gaps: list[GapRecord] = []
        weekend_gap_count = 0
        unexpected_gap_count = 0
        total_missing_candles = 0
        expected_step = timedelta(minutes=1)

        for i in range(1, len(candles)):
            prev_ts = candles[i - 1].timestamp_utc
            curr_ts = candles[i].timestamp_utc
            delta = curr_ts - prev_ts
            if delta > expected_step:
                gap_mins = (delta - expected_step).total_seconds() / 60.0
                missing_bars = int(gap_mins)
                total_missing_candles += missing_bars

                if cls.is_weekend_gap(prev_ts, curr_ts):
                    gap_type = GapType.WEEKEND_CLOSURE
                    desc = f"Standard weekend market closure (~{gap_mins / 60.0:.1f} hours)."
                    weekend_gap_count += 1
                elif cls.is_daily_rollover(prev_ts, curr_ts):
                    gap_type = GapType.DAILY_ROLLOVER
                    desc = f"Standard daily rollover settlement pause ({gap_mins:.0f} mins)."
                else:
                    gap_type = GapType.UNEXPECTED_TRADING_GAP
                    desc = f"UNEXPECTED trading gap ({gap_mins:.0f} missing M1 bars) during active market hours."
                    unexpected_gap_count += 1

                gaps.append(GapRecord(
                    start_timestamp_utc=prev_ts,
                    end_timestamp_utc=curr_ts,
                    gap_duration_minutes=gap_mins,
                    missing_bars=missing_bars,
                    gap_type=gap_type,
                    description=desc
                ))

        if unexpected_gap_count > 0:
            quality_warnings.append(
                f"Detected {unexpected_gap_count} UNEXPECTED trading gaps totaling missing bars during active market hours."
            )

        # 7. Check for Synthetic / Constant Price Patterns
        if len(candles) >= 50:
            close_diffs = [round(candles[i].close - candles[i - 1].close, 2) for i in range(1, min(200, len(candles)))]
            unique_diffs = set(close_diffs)
            if len(unique_diffs) <= 3:
                quality_warnings.append(
                    "DATASET PROVENANCE WARNING: Repetitive mathematical price increments detected. "
                    "This dataset appears to be a SYNTHETIC TEST FIXTURE, NOT authentic broker market data."
                )

        # 8. Data Sufficiency & H1 Warmup Evaluation
        available_h1_bars = len(candles) // 60
        is_warmup_sufficient = available_h1_bars >= required_h1_warmup
        if not is_warmup_sufficient:
            quality_warnings.append(
                f"INSUFFICIENT WARM-UP DATA: Dataset contains {available_h1_bars} completed H1 bars "
                f"({len(candles)} M1 bars), but strategy requires minimum {required_h1_warmup} completed H1 bars for H1 EMA 200."
            )

        # 9. Compute Canonical Hash
        sha256_hash = cls.compute_canonical_hash(candles)

        first_ts = candles[0].timestamp_utc.strftime("%Y-%m-%dT%H:%M:%SZ") if candles else None
        last_ts = candles[-1].timestamp_utc.strftime("%Y-%m-%dT%H:%M:%SZ") if candles else None

        # Validation Status Determination
        validation_status = "READY_FOR_BACKTESTING"
        if not is_warmup_sufficient or unexpected_gap_count > 10 or "SYNTHETIC TEST FIXTURE" in str(quality_warnings):
            validation_status = "NOT_READY_FOR_BACKTESTING"

        metadata = DatasetMetadata(
            original_filename=filename,
            source_provider=source_provider,
            acquisition_date=acquisition_date,
            instrument="XAUUSD",
            timeframe="M1",
            original_timezone=original_timezone,
            normalized_timezone="UTC",
            first_timestamp_utc=first_ts,
            last_timestamp_utc=last_ts,
            total_rows=total_rows,
            valid_rows=len(candles),
            invalid_rows=invalid_rows_count,
            duplicate_count=duplicate_count,
            out_of_order_count=out_of_order_count,
            missing_candle_count=total_missing_candles,
            weekend_gap_count=weekend_gap_count,
            unexpected_gap_count=unexpected_gap_count,
            sha256_hash=sha256_hash,
            validation_status=validation_status,
            is_warmup_sufficient=is_warmup_sufficient,
            available_h1_bars=available_h1_bars,
            quality_warnings=quality_warnings,
            notes=f"Validated via Sub-Phase 7.1 HistoricalDataValidator. Identified {len(gaps)} total gaps ({weekend_gap_count} weekend closures)."
        )

        return DatasetValidationResult(
            metadata=metadata,
            candles=candles,
            gaps=gaps,
            violations=violations,
            is_valid=(validation_status == "READY_FOR_BACKTESTING")
        )

    @classmethod
    def export_normalized_csv(cls, candles: list[Candle], output_path: Union[str, Path]) -> Path:
        """
        Exports validated, chronologically sorted, UTC-normalized candles to CSV.
        Does NOT alter the original source dataset.
        """
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)

        lines = ["timestamp,open,high,low,close,volume\n"]
        for c in candles:
            lines.append(
                f"{c.timestamp_utc.strftime('%Y-%m-%d %H:%M:%S')},"
                f"{c.open:.2f},{c.high:.2f},{c.low:.2f},{c.close:.2f},{c.volume:.0f}\n"
            )

        out.write_text("".join(lines), encoding="utf-8")
        logger.info(f"[HistoricalDataValidator] Exported {len(candles)} normalized candles to {out}")
        return out

    @classmethod
    def save_metadata_json(cls, metadata: DatasetMetadata, output_path: Union[str, Path]) -> Path:
        """Saves canonical metadata JSON."""
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(metadata.model_dump(), indent=2), encoding="utf-8")
        logger.info(f"[HistoricalDataValidator] Saved dataset metadata to {out}")
        return out

    @classmethod
    def generate_markdown_report(cls, result: DatasetValidationResult) -> str:
        """Generates comprehensive GitHub Flavored Markdown validation report."""
        meta = result.metadata
        report_lines = [
            "# HISTORICAL DATA VALIDATION REPORT",
            "",
            f"**Dataset Identifier:** `{meta.original_filename}`  ",
            f"**Source Provider:** `{meta.source_provider}`  ",
            f"**Acquisition Date:** `{meta.acquisition_date}`  ",
            f"**Validation Status:** **`{meta.validation_status}`**  ",
            f"**Canonical SHA-256:** `{meta.sha256_hash}`  ",
            "",
            "---",
            "",
            "## 1. Executive Summary & Verification Matrix",
            "",
            "| Parameter | Metric / Finding | Status |",
            "| :--- | :--- | :---: |",
            f"| **Instrument / Timeframe** | {meta.instrument} / {meta.timeframe} | PASS |",
            f"| **Total Raw Rows** | {meta.total_rows:,} | INFO |",
            f"| **Valid Normalized Rows** | {meta.valid_rows:,} | {'PASS' if meta.valid_rows > 0 else 'FAIL'} |",
            f"| **Invalid / Corrupted Rows** | {meta.invalid_rows:,} | {'PASS' if meta.invalid_rows == 0 else 'WARNING'} |",
            f"| **Duplicate Timestamps** | {meta.duplicate_count:,} | {'PASS' if meta.duplicate_count == 0 else 'WARNING'} |",
            f"| **Out-of-Order Records** | {meta.out_of_order_count:,} | {'PASS' if meta.out_of_order_count == 0 else 'WARNING'} |",
            f"| **First Timestamp (UTC)** | {meta.first_timestamp_utc or 'N/A'} | PASS |",
            f"| **Last Timestamp (UTC)** | {meta.last_timestamp_utc or 'N/A'} | PASS |",
            f"| **Completed H1 Bars** | {meta.available_h1_bars:,} bars | {'PASS' if meta.is_warmup_sufficient else 'FAIL'} |",
            f"| **H1 Warmup Sufficiency (>=200)** | {'SUFFICIENT' if meta.is_warmup_sufficient else 'INSUFFICIENT'} | {'PASS' if meta.is_warmup_sufficient else 'FAIL'} |",
            f"| **Weekend Market Closures** | {meta.weekend_gap_count:,} closures | NORMAL |",
            f"| **Unexpected Trading Gaps** | {meta.unexpected_gap_count:,} gaps | {'PASS' if meta.unexpected_gap_count == 0 else 'WARNING'} |",
            "",
            "---",
            "",
            "## 2. Gap and Missing Candle Analysis",
            "",
            f"- **Total Missing Candles Count:** `{meta.missing_candle_count:,}`",
            f"- **Standard Weekend Closures:** `{meta.weekend_gap_count}` (Normal Friday 21:00 to Sunday 22:00 UTC closures)",
            f"- **Unexpected Intraday Gaps:** `{meta.unexpected_gap_count}`",
            "",
        ]

        if result.gaps:
            report_lines.append("### Detailed Gap Breakdown (Sample up to 10)")
            report_lines.append("")
            report_lines.append("| Start (UTC) | End (UTC) | Duration (min) | Missing M1 Bars | Gap Category |")
            report_lines.append("| :--- | :--- | :---: | :---: | :--- |")
            for g in result.gaps[:10]:
                report_lines.append(
                    f"| {g.start_timestamp_utc.strftime('%Y-%m-%d %H:%M')} | "
                    f"{g.end_timestamp_utc.strftime('%Y-%m-%d %H:%M')} | "
                    f"{g.gap_duration_minutes:.1f} | {g.missing_bars} | {g.gap_type} |"
                )
            report_lines.append("")

        report_lines.extend([
            "---",
            "",
            "## 3. Data Quality Warnings & Integrity Observations",
            "",
        ])

        if meta.quality_warnings:
            for w in meta.quality_warnings:
                report_lines.append(f"- > [!WARNING] {w}")
        else:
            report_lines.append("- No quality warnings recorded. Dataset is clean.")

        report_lines.extend([
            "",
            "---",
            "",
            "## 4. Final Recommendation & Readiness",
            "",
            f"**Validation Verdict:** `{meta.validation_status}`  ",
            "",
            "> [!IMPORTANT] Invariant Protection: No artificial candles have been inserted, and missing prices were never interpolated.",
            "",
            f"**Audit Notes:** {meta.notes}",
            ""
        ])

        return "\n".join(report_lines)
