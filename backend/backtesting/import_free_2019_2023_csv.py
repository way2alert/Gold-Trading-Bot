"""
Free 2019-2023 Historical XAUUSD M1 BID/ASK CSV Importer & Canonical Validator.
Project: XAUUSD AI TRADER v2.1
Mode: STRICTLY OFFLINE DATA PREPARATION / ZERO PRICE FABRICATION

Purpose:
  Dukascopy's legacy unauthenticated HTTP bulk endpoint (`datafeed.dukascopy.com`)
  redirects bulk automation to AWS S3 Requester Pays (`HTTP 429`).
  This helper lets you ingest FREE manual/local exports from:
    1) Dukascopy Web Historical Data Feed / JForex CSV (comma/semicolon, Gmt time)
    2) MetaTrader 5 Historical M1 Exports (<DATE> <TIME> <OPEN> <HIGH> <LOW> <CLOSE> <TICKVOL> <VOL>)
    3) Generic Dual BID + ASK CSVs (or combined CSV with explicit bid_* and ask_* OHLC columns)
  into the exact canonical annual schema expected by `research_candidate_d.py` &
  `research_candidate_e.py`:
    `data/historical/dukascopy_{year}/normalized_csv/annual_{year}/xauusd_m1_{bid,ask}_{year}0101_{year}1231.csv`

Safety Guarantees:
  - Strictly rejects years >= 2024 so sealed/canonical 2024, 2025, and 2026 OOS datasets
    can NEVER be modified or overwritten.
  - Zero synthetic price estimation: requires genuine BID and ASK OHLC columns.
"""
import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional
from zoneinfo import ZoneInfo

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.backtesting.data_loader import HistoricalDataLoader
from backend.backtesting.dataset_validator import HistoricalDataValidator
from backend.backtesting.schemas import TimestampConvention
from backend.core.logger import logger
from backend.core.types import Candle, CandleTimeframe

ALLOWED_FREE_IMPORT_YEARS = frozenset({2016, 2017, 2018, 2019, 2020, 2021, 2022, 2023})


def _sha256_file(path: Path) -> str:
    hasher = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            hasher.update(chunk)
    return hasher.hexdigest()


def _normalize_col_name(raw_col: str) -> str:
    return raw_col.strip().strip("<>").lower().replace(" ", "_").replace("-", "_")


def _read_delimited_csv(csv_path: Path) -> pd.DataFrame:
    if not csv_path.is_file():
        raise FileNotFoundError(f"Input CSV file not found: {csv_path}")
    df = pd.read_csv(csv_path, sep=None, engine="python")
    if df.empty:
        raise ValueError(f"Input CSV is empty: {csv_path}")
    df.columns = [_normalize_col_name(str(c)) for c in df.columns]
    return df


def _parse_timestamps_utc(raw_series: pd.Series, source_tz: str = "UTC") -> pd.Series:
    raw_str = raw_series.astype(str).str.strip()
    sample = next((v for v in raw_str.head(10).tolist() if v and v.lower() != "nan"), "")
    has_dot_dmy = "." in sample and len(sample.split(".")) >= 3 and len(sample.split(".")[0]) <= 2
    parsed = pd.to_datetime(raw_str, errors="coerce", dayfirst=has_dot_dmy)
    if parsed.isna().any():
        fallback = pd.to_datetime(raw_str, errors="coerce")
        parsed = parsed.fillna(fallback)
    if parsed.isna().all():
        raise ValueError("Unable to parse any valid timestamps from input CSV.")

    tz_name = (source_tz or "UTC").strip()
    if tz_name.upper() in ("UTC", "GMT", "Z"):
        if parsed.dt.tz is None:
            return parsed.dt.tz_localize(timezone.utc)
        return parsed.dt.tz_convert(timezone.utc)

    src_zone = ZoneInfo(tz_name)
    if parsed.dt.tz is None:
        return parsed.dt.tz_localize(src_zone, nonexistent="shift_forward", ambiguous="NaT").dt.tz_convert(timezone.utc)
    return parsed.dt.tz_convert(timezone.utc)


def _extract_side_candles(
    df: pd.DataFrame,
    year: int,
    side_prefix: Optional[str],
    source_tz: str,
    timestamp_convention: TimestampConvention,
) -> list[Candle]:
    work = df.copy()
    if "timestamp_utc" in work.columns:
        ts_raw = work["timestamp_utc"]
    elif "timestamp" in work.columns:
        ts_raw = work["timestamp"]
    elif "gmt_time" in work.columns:
        ts_raw = work["gmt_time"]
    elif "local_time" in work.columns:
        ts_raw = work["local_time"]
    elif "datetime" in work.columns:
        ts_raw = work["datetime"]
    elif "time" in work.columns and "date" not in work.columns:
        ts_raw = work["time"]
    elif "date" in work.columns and "time" in work.columns:
        ts_raw = work["date"].astype(str).str.strip() + " " + work["time"].astype(str).str.strip()
    else:
        raise ValueError(f"Unsupported timestamp columns: {list(work.columns)}")

    def pick_col(candidates: tuple[str, ...]) -> Optional[str]:
        for name in candidates:
            if name in work.columns:
                return name
        return None

    if side_prefix:
        o_col = pick_col((f"{side_prefix}_open", f"{side_prefix}_o"))
        h_col = pick_col((f"{side_prefix}_high", f"{side_prefix}_h"))
        l_col = pick_col((f"{side_prefix}_low", f"{side_prefix}_l"))
        c_col = pick_col((f"{side_prefix}_close", f"{side_prefix}_c"))
        v_col = pick_col((f"{side_prefix}_volume", f"{side_prefix}_vol", "volume", "tickvol", "tick_volume", "vol"))
    else:
        o_col = pick_col(("open", "o"))
        h_col = pick_col(("high", "h"))
        l_col = pick_col(("low", "l"))
        c_col = pick_col(("close", "c"))
        v_col = pick_col(("volume", "tickvol", "tick_volume", "vol", "v"))

    missing = [lbl for lbl, col in (("open", o_col), ("high", h_col), ("low", l_col), ("close", c_col)) if not col]
    if missing:
        raise ValueError(f"Missing required OHLC columns {missing} in {list(work.columns)}")

    parsed_ts = _parse_timestamps_utc(ts_raw, source_tz=source_tz)
    if timestamp_convention == TimestampConvention.END_OF_BAR:
        parsed_ts = parsed_ts - pd.Timedelta(minutes=1)

    frame = pd.DataFrame(
        {
            "ts": parsed_ts,
            "open": pd.to_numeric(work[o_col], errors="coerce"),
            "high": pd.to_numeric(work[h_col], errors="coerce"),
            "low": pd.to_numeric(work[l_col], errors="coerce"),
            "close": pd.to_numeric(work[c_col], errors="coerce"),
            "volume": pd.to_numeric(work[v_col], errors="coerce").fillna(0.0) if v_col else 0.0,
        }
    ).dropna(subset=["ts", "open", "high", "low", "close"])

    year_start = datetime(year, 1, 1, 0, 0, tzinfo=timezone.utc)
    year_end = datetime(year, 12, 31, 23, 59, 59, tzinfo=timezone.utc)
    frame = frame[(frame["ts"] >= year_start) & (frame["ts"] <= year_end)]

    ohlc_ok = (
        (frame["open"] > 0)
        & (frame["high"] > 0)
        & (frame["low"] > 0)
        & (frame["close"] > 0)
        & (frame["volume"] >= 0)
        & (frame["high"] >= frame["low"])
        & (frame["high"] >= frame["open"])
        & (frame["high"] >= frame["close"])
        & (frame["low"] <= frame["open"])
        & (frame["low"] <= frame["close"])
    )
    frame = frame[ohlc_ok].sort_values("ts").drop_duplicates(subset=["ts"], keep="first")
    if frame.empty:
        raise ValueError(f"Zero valid M1 OHLC bars matched target year {year}.")

    candles: list[Candle] = []
    for row in frame.itertuples(index=False):
        candles.append(
            Candle(
                symbol="XAUUSD",
                timeframe=CandleTimeframe.M1,
                timestamp_utc=row.ts.to_pydatetime().astimezone(timezone.utc),
                open=float(row.open),
                high=float(row.high),
                low=float(row.low),
                close=float(row.close),
                volume=float(row.volume),
                is_closed=True,
                tick_count=max(1, int(round(float(row.volume)))) if float(row.volume) > 0 else 1,
            )
        )
    return candles


def import_free_historical_year(
    year: int,
    bid_csv: Optional[Path] = None,
    ask_csv: Optional[Path] = None,
    combined_csv: Optional[Path] = None,
    source_tz: str = "UTC",
    timestamp_convention: TimestampConvention = TimestampConvention.START_OF_BAR,
    output_root: Path = PROJECT_ROOT / "data" / "historical",
    required_h1_warmup: int = 200,
) -> dict[str, Any]:
    """
    Imports free local XAUUSD M1 BID/ASK CSV exports for a single year in 2019-2023,
    writes canonical annual BID/ASK CSVs, verifies zero negative spreads and SHA-256
    fingerprints, and saves an audit manifest compatible with research_candidate_e.py.
    """
    if year not in ALLOWED_FREE_IMPORT_YEARS:
        raise ValueError(
            f"Refusing year {year}: importer strictly permits {sorted(ALLOWED_FREE_IMPORT_YEARS)} "
            "(canonical 2024-2026 datasets remain sealed/read-only)."
        )

    if combined_csv is not None:
        df_comb = _read_delimited_csv(Path(combined_csv))
        bid_candles = _extract_side_candles(df_comb, year, "bid", source_tz, timestamp_convention)
        ask_candles = _extract_side_candles(df_comb, year, "ask", source_tz, timestamp_convention)
    elif bid_csv is not None and ask_csv is not None:
        bid_candles = _extract_side_candles(_read_delimited_csv(Path(bid_csv)), year, None, source_tz, timestamp_convention)
        ask_candles = _extract_side_candles(_read_delimited_csv(Path(ask_csv)), year, None, source_tz, timestamp_convention)
    else:
        raise ValueError("Provide either (--bid-csv AND --ask-csv) OR --combined-csv.")

    annual_dir = Path(output_root) / f"dukascopy_{year}" / "normalized_csv" / f"annual_{year}"
    bid_out = annual_dir / f"xauusd_m1_bid_{year}0101_{year}1231.csv"
    ask_out = annual_dir / f"xauusd_m1_ask_{year}0101_{year}1231.csv"
    manifest_out = annual_dir / f"xauusd_m1_{year}_manifest.json"

    HistoricalDataValidator.export_normalized_csv(bid_candles, bid_out)
    HistoricalDataValidator.export_normalized_csv(ask_candles, ask_out)

    bid_val = HistoricalDataValidator.validate_csv(
        bid_out,
        source_provider=f"FREE_LOCAL_BID_IMPORT_{year}",
        original_timezone="UTC",
        dataset_identifier=f"dukascopy_{year}_bid",
        timestamp_convention=TimestampConvention.START_OF_BAR,
        required_h1_warmup=required_h1_warmup,
    )
    ask_val = HistoricalDataValidator.validate_csv(
        ask_out,
        source_provider=f"FREE_LOCAL_ASK_IMPORT_{year}",
        original_timezone="UTC",
        dataset_identifier=f"dukascopy_{year}_ask",
        timestamp_convention=TimestampConvention.START_OF_BAR,
        required_h1_warmup=required_h1_warmup,
    )
    matched_pairs, pair_audit = HistoricalDataLoader.load_bid_ask_pairs(
        bid_source=bid_out,
        ask_source=ask_out,
        symbol="XAUUSD",
        timeframe=CandleTimeframe.M1,
        timestamp_convention=TimestampConvention.START_OF_BAR,
        required_h1_warmup=required_h1_warmup,
        dataset_identifier=f"dukascopy_{year}_free_import",
        max_candles=1_000_000,
    )

    manifest = {
        "year": year,
        "symbol": "XAUUSD",
        "timeframe": "M1",
        "source_tz": source_tz,
        "timestamp_convention": timestamp_convention.value,
        "bid_csv_path": str(bid_out),
        "ask_csv_path": str(ask_out),
        "bid_file_sha256": _sha256_file(bid_out),
        "ask_file_sha256": _sha256_file(ask_out),
        "bid_canonical_sha256": bid_val.metadata.sha256_hash,
        "ask_canonical_sha256": ask_val.metadata.sha256_hash,
        "bid_valid_bars": len(bid_val.candles),
        "ask_valid_bars": len(ask_val.candles),
        "matched_bid_ask_bars": len(matched_pairs),
        "bid_validation_status": bid_val.metadata.validation_status,
        "ask_validation_status": ask_val.metadata.validation_status,
        "pair_audit": pair_audit,
        "first_timestamp_utc": matched_pairs[0].timestamp_utc.isoformat(),
        "last_timestamp_utc": matched_pairs[-1].timestamp_utc.isoformat(),
    }
    manifest_text = json.dumps(
        manifest,
        indent=2,
        default=lambda obj: obj.model_dump(mode="json") if hasattr(obj, "model_dump") else str(obj),
    )
    manifest_out.write_text(manifest_text, encoding="utf-8")
    logger.info(
        f"[Free2019_2023Importer] Year {year}: matched={len(matched_pairs)} bars | "
        f"mean_spread={pair_audit.get('mean_spread_pts', 0.0)} pts | manifest={manifest_out}"
    )
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description="Import free 2019-2023 XAUUSD M1 BID/ASK CSV exports cleanly.")
    parser.add_argument("--year", type=int, required=True, choices=sorted(ALLOWED_FREE_IMPORT_YEARS))
    parser.add_argument("--bid-csv", type=Path, default=None, help="Genuine BID M1 CSV export path")
    parser.add_argument("--ask-csv", type=Path, default=None, help="Genuine ASK M1 CSV export path")
    parser.add_argument("--combined-csv", type=Path, default=None, help="Combined CSV containing bid_* and ask_* columns")
    parser.add_argument("--source-tz", default="UTC", help="Source CSV timezone (default UTC; e.g. Europe/Helsinki)")
    parser.add_argument(
        "--timestamp-convention",
        choices=[TimestampConvention.START_OF_BAR.value, TimestampConvention.END_OF_BAR.value],
        default=TimestampConvention.START_OF_BAR.value,
    )
    parser.add_argument("--output-root", type=Path, default=PROJECT_ROOT / "data" / "historical")
    parser.add_argument("--required-h1-warmup", type=int, default=200)
    args = parser.parse_args()

    manifest = import_free_historical_year(
        year=args.year,
        bid_csv=args.bid_csv,
        ask_csv=args.ask_csv,
        combined_csv=args.combined_csv,
        source_tz=args.source_tz,
        timestamp_convention=TimestampConvention(args.timestamp_convention),
        output_root=args.output_root,
        required_h1_warmup=args.required_h1_warmup,
    )
    print(
        json.dumps(
            manifest,
            indent=2,
            default=lambda obj: obj.model_dump(mode="json") if hasattr(obj, "model_dump") else str(obj),
        )
    )


if __name__ == "__main__":
    main()
