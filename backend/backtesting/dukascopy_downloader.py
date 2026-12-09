"""
Dukascopy Historical Market Data Downloader & Parser.
Project: XAUUSD AI TRADER v2.1 (Sub-Phase 7.1)

SAFETY INVARIANTS:
1. STRICT PAPER / HISTORICAL SIMULATION ONLY.
2. Conservative rate-limiting (2.5s delay + exponential backoff) to respect Dukascopy server limits.
3. Preserves all raw downloaded .bi5 binary containers in data/historical/dukascopy_pilot/raw_bi5/.
4. Accurately unpacks 24-byte big-endian binary records (>IIIIIf) with point factor 1000.
5. Produces distinct, unmixed BID and ASK CSV datasets.
"""
import time
import lzma
import struct
import hashlib
import json
import urllib.request
import urllib.error
from pathlib import Path
from datetime import datetime, timezone, timedelta
from typing import Optional, Any

from backend.core.logger import logger


KNOWN_BULLION_HOLIDAYS_2019 = {
    "2019-01-01",  # New Year's Day
    "2019-01-21",  # MLK Jr. Day (CME Bullion early close)
    "2019-02-18",  # Presidents' Day (CME Bullion early close)
    "2019-04-19",  # Good Friday (CME bullion closed)
    "2019-05-27",  # Memorial Day (CME Bullion early close)
    "2019-07-04",  # US Independence Day (CME Bullion early close)
    "2019-09-02",  # Labor Day (CME Bullion early close)
    "2019-11-28",  # Thanksgiving Day (CME Bullion early close)
    "2019-12-25",  # Christmas Day
}

KNOWN_BULLION_HOLIDAYS_2020 = {
    "2020-01-01",  # New Year's Day
    "2020-01-20",  # MLK Jr. Day (CME Bullion early close)
    "2020-02-17",  # Presidents' Day (CME Bullion early close)
    "2020-04-10",  # Good Friday (CME bullion closed)
    "2020-05-25",  # Memorial Day (CME Bullion early close)
    "2020-07-03",  # US Independence Day observed (CME Bullion early close)
    "2020-09-07",  # Labor Day (CME Bullion early close)
    "2020-11-26",  # Thanksgiving Day (CME Bullion early close)
    "2020-12-25",  # Christmas Day
}

KNOWN_BULLION_HOLIDAYS_2021 = {
    "2021-01-01",  # New Year's Day
    "2021-01-18",  # MLK Jr. Day (CME Bullion early close)
    "2021-02-15",  # Presidents' Day (CME Bullion early close)
    "2021-04-02",  # Good Friday (CME bullion closed)
    "2021-05-31",  # Memorial Day (CME Bullion early close)
    "2021-07-05",  # US Independence Day observed (CME Bullion early close)
    "2021-09-06",  # Labor Day (CME Bullion early close)
    "2021-11-25",  # Thanksgiving Day (CME Bullion early close)
    "2021-12-24",  # Christmas Day observed (CME Bullion early close)
    "2021-12-25",  # Christmas Day
    "2021-12-31",  # New Year's Day 2022 observed
}

KNOWN_BULLION_HOLIDAYS_2022 = {
    "2022-01-01",  # New Year's Day
    "2022-01-17",  # MLK Jr. Day (CME Bullion early close)
    "2022-02-21",  # Presidents' Day (CME Bullion early close)
    "2022-04-15",  # Good Friday (CME bullion closed)
    "2022-05-30",  # Memorial Day (CME Bullion early close)
    "2022-06-20",  # Juneteenth observed (CME Bullion early close)
    "2022-07-04",  # US Independence Day (CME Bullion early close)
    "2022-09-05",  # Labor Day (CME Bullion early close)
    "2022-11-24",  # Thanksgiving Day (CME Bullion early close)
    "2022-12-25",  # Christmas Day
    "2022-12-26",  # Christmas Day observed
}

KNOWN_BULLION_HOLIDAYS_2023 = {
    "2023-01-01",  # New Year's Day
    "2023-01-02",  # New Year's Day observed
    "2023-01-16",  # MLK Jr. Day (CME Bullion early close)
    "2023-02-20",  # Presidents' Day (CME Bullion early close)
    "2023-04-07",  # Good Friday (CME bullion closed)
    "2023-05-29",  # Memorial Day (CME Bullion early close)
    "2023-06-19",  # Juneteenth (CME Bullion early close)
    "2023-07-04",  # US Independence Day (CME Bullion early close)
    "2023-09-04",  # Labor Day (CME Bullion early close)
    "2023-11-23",  # Thanksgiving Day (CME Bullion early close)
    "2023-12-25",  # Christmas Day
}

KNOWN_BULLION_HOLIDAYS_2024 = {
    "2024-01-01",  # New Year's Day
    "2024-01-15",  # MLK Jr. Day (CME Bullion early close)
    "2024-02-19",  # Presidents' Day (CME Bullion early close)
    "2024-03-29",  # Good Friday (CME bullion closed)
    "2024-05-27",  # Memorial Day (CME Bullion early close)
    "2024-06-19",  # Juneteenth (CME Bullion early close)
    "2024-07-04",  # US Independence Day (CME Bullion early close)
    "2024-09-02",  # Labor Day (CME Bullion early close)
    "2024-11-28",  # Thanksgiving Day (CME Bullion early close)
    "2024-12-25",  # Christmas Day
}

KNOWN_BULLION_HOLIDAYS_2025 = {
    "2025-01-01",  # New Year's Day
    "2025-01-20",  # MLK Jr. Day (CME Bullion early close)
    "2025-02-17",  # Presidents' Day (CME Bullion early close)
    "2025-04-18",  # Good Friday (CME bullion closed)
    "2025-05-26",  # Memorial Day (CME Bullion early close)
    "2025-06-19",  # Juneteenth (CME Bullion early close)
    "2025-07-03",  # US Independence Day early close
    "2025-07-04",  # US Independence Day
    "2025-09-01",  # Labor Day (CME Bullion early close)
    "2025-11-27",  # Thanksgiving Day (CME Bullion early close)
    "2025-12-25",  # Christmas Day
}

KNOWN_BULLION_HOLIDAYS_2026 = {
    "2026-01-01",  # New Year's Day
    "2026-01-19",  # MLK Jr. Day (CME Bullion early close)
    "2026-02-16",  # Presidents' Day (CME Bullion early close)
    "2026-04-03",  # Good Friday (CME bullion closed)
    "2026-05-25",  # Memorial Day (CME Bullion early close)
    "2026-06-19",  # Juneteenth (CME Bullion early close)
    "2026-07-03",  # US Independence Day observed (CME Bullion early close)
    "2026-09-07",  # Labor Day (CME Bullion early close)
    "2026-11-26",  # Thanksgiving Day (CME Bullion early close)
    "2026-12-25",  # Christmas Day
}

ALL_KNOWN_BULLION_HOLIDAYS = (
    KNOWN_BULLION_HOLIDAYS_2019
    | KNOWN_BULLION_HOLIDAYS_2020
    | KNOWN_BULLION_HOLIDAYS_2021
    | KNOWN_BULLION_HOLIDAYS_2022
    | KNOWN_BULLION_HOLIDAYS_2023
    | KNOWN_BULLION_HOLIDAYS_2024
    | KNOWN_BULLION_HOLIDAYS_2025
    | KNOWN_BULLION_HOLIDAYS_2026
)


class DukascopyRateLimitError(RuntimeError):
    """Raised when Dukascopy HTTP 429 throttling persists past conservative retry/abort limits."""

    def __init__(self, url: str, status_code: int = 429, retry_after: Optional[str] = None):
        self.url = url
        self.status_code = status_code
        self.retry_after = retry_after
        super().__init__(f"Dukascopy HTTP {status_code} rate limit persisted for {url} (Retry-After={retry_after}).")


def is_us_dst_utc(ts_utc: datetime) -> bool:
    """
    Returns True when UTC timestamp falls within US Daylight Saving Time (EDT):
    from 2nd Sunday of March 07:00 UTC to 1st Sunday of November 06:00 UTC.
    During US EDT, CME/Dukascopy daily rollover occurs ~20:59-22:00 UTC instead of ~21:59-23:00 UTC.
    """
    ts = ts_utc.astimezone(timezone.utc) if ts_utc.tzinfo else ts_utc.replace(tzinfo=timezone.utc)
    yr = ts.year
    # 2nd Sunday in March
    mar1 = datetime(yr, 3, 1, 7, 0, tzinfo=timezone.utc)
    first_sun_mar = mar1 + timedelta(days=(6 - mar1.weekday()) % 7)
    dst_start = first_sun_mar + timedelta(days=7)
    # 1st Sunday in November
    nov1 = datetime(yr, 11, 1, 6, 0, tzinfo=timezone.utc)
    dst_end = nov1 + timedelta(days=(6 - nov1.weekday()) % 7)
    return dst_start <= ts < dst_end


def classify_xauusd_gap(start_ts: datetime, end_ts: datetime) -> str:
    """
    Classifies a gap in XAUUSD M1 history cleanly without fabricating bars:
    - MARKET_HOLIDAY: Spans a known 2019-2026 bullion/CME holiday or early-close window.
    - WEEKEND_CLOSURE: Friday/Saturday close to Sunday/Monday open (>= 20h).
    - DAILY_ROLLOVER: Regular daily maintenance break (~<= 75m), DST-aware (20:50-22:10 EDT or 21:50-23:10 EST).
    - MINOR_LIQUIDITY_GAP: <= 15 minutes thin-liquidity pause.
    - UNEXPECTED_WEEKDAY_GAP: Anything larger during regular trading hours.
    """
    s_utc = start_ts.astimezone(timezone.utc) if start_ts.tzinfo else start_ts.replace(tzinfo=timezone.utc)
    e_utc = end_ts.astimezone(timezone.utc) if end_ts.tzinfo else end_ts.replace(tzinfo=timezone.utc)
    duration_min = (e_utc - s_utc).total_seconds() / 60.0

    cur = s_utc.date()
    end_d = e_utc.date()
    while cur <= end_d:
        if cur.strftime("%Y-%m-%d") in ALL_KNOWN_BULLION_HOLIDAYS:
            return "MARKET_HOLIDAY"
        cur += timedelta(days=1)

    if s_utc.weekday() in (4, 5, 6) and e_utc.weekday() in (6, 0) and duration_min >= 1200:
        return "WEEKEND_CLOSURE"

    in_dst = is_us_dst_utc(s_utc)
    in_rollover_window = (
        (20 <= s_utc.hour <= 22 and (s_utc.hour > 20 or s_utc.minute >= 50))
        if in_dst
        else (21 <= s_utc.hour <= 23 and (s_utc.hour > 21 or s_utc.minute >= 50))
    )
    if in_rollover_window and duration_min <= 75:
        return "DAILY_ROLLOVER"

    if duration_min <= 15:
        return "MINOR_LIQUIDITY_GAP"

    return "UNEXPECTED_WEEKDAY_GAP"


def compute_standardized_spread_stats_pts(pairs: list[Any]) -> dict[str, Any]:
    """
    Standardized spread distribution in $0.01 points (1 pt = $0.01 USD/oz) matching XAUUSD_SPEC_UNVERIFIED.
    Uses pair.spread_close_points / (ask.close - bid.close)*100.0 consistently for min/mean/p95/max.
    """
    import numpy as np

    if not pairs:
        return {
            "unit": "pts ($0.01 USD/oz)",
            "min_spread_pts": 0.0,
            "mean_spread_pts": 0.0,
            "median_spread_pts": 0.0,
            "std_spread_pts": 0.0,
            "p90_spread_pts": 0.0,
            "p95_spread_pts": 0.0,
            "p99_spread_pts": 0.0,
            "max_spread_pts": 0.0,
            "max_spread_timestamp_utc": None,
            "negative_spread_count": 0,
        }

    spreads_pts: list[float] = []
    neg_count = 0
    max_sp = -1.0
    max_ts: Optional[str] = None
    for p in pairs:
        sp = round((float(p.ask.close) - float(p.bid.close)) * 100.0, 2)
        if sp < -1e-6 or float(p.spread_open_points) < -1e-6:
            neg_count += 1
        if sp > max_sp:
            max_sp = sp
            max_ts = p.bid.timestamp_utc.isoformat()
        spreads_pts.append(sp)

    arr = np.asarray(spreads_pts, dtype=float)
    return {
        "unit": "pts ($0.01 USD/oz)",
        "min_spread_pts": round(float(np.min(arr)), 2),
        "mean_spread_pts": round(float(np.mean(arr)), 2),
        "median_spread_pts": round(float(np.median(arr)), 2),
        "std_spread_pts": round(float(np.std(arr)), 2),
        "p90_spread_pts": round(float(np.percentile(arr, 90)), 2),
        "p95_spread_pts": round(float(np.percentile(arr, 95)), 2),
        "p99_spread_pts": round(float(np.percentile(arr, 99)), 2),
        "max_spread_pts": round(float(max_sp), 2),
        "max_spread_timestamp_utc": max_ts,
        "negative_spread_count": neg_count,
    }


class DukascopyDownloader:
    """
    Downloads and extracts Dukascopy 1-minute historical candle archives.
    
    URL Pattern:
    http://datafeed.dukascopy.com/datafeed/{SYMBOL}/{YEAR}/{MONTH_0_INDEXED}/{DAY}/{SIDE}_candles_min_1.bi5
    """
    BASE_URL = "http://datafeed.dukascopy.com/datafeed"
    POINT_FACTOR = 1000.0  # Gold (XAUUSD) point multiplier: prices scaled by 1,000

    def __init__(
        self,
        symbol: str = "XAUUSD",
        download_dir: Optional[Path] = None,
        request_delay_sec: float = 2.5,
        max_retries: int = 8,
        abort_on_consecutive_429: Optional[int] = None,
    ):
        self.symbol = symbol.upper()
        self.download_dir = download_dir or Path("data/historical/dukascopy_pilot")
        self.raw_bi5_dir = self.download_dir / "raw_bi5"
        self.raw_bi5_dir.mkdir(parents=True, exist_ok=True)
        self.request_delay_sec = request_delay_sec
        self.max_retries = max_retries
        self.abort_on_consecutive_429 = abort_on_consecutive_429
        self.consecutive_429_count = 0

    def _fetch_file_with_retry(self, url: str) -> tuple[bytes, int]:
        """
        Fetches binary payload with conservative exponential backoff on HTTP 429.
        Never bypasses 429 or hammers the server; raises DukascopyRateLimitError
        cleanly if 429 persists through max_retries or conservative abort limit.
        Returns tuple of (payload_bytes, http_status_code).
        """
        headers = {
            "User-Agent": "DukascopyNode/1.0",
            "Accept": "*/*",
            "Connection": "close"
        }
        saw_429 = False
        last_retry_after: Optional[str] = None

        for attempt in range(1, self.max_retries + 1):
            try:
                req = urllib.request.Request(url, headers=headers)
                with urllib.request.urlopen(req, timeout=30) as resp:
                    if resp.status == 200:
                        self.consecutive_429_count = 0
                        return resp.read(), 200
                    return b"", resp.status
            except urllib.error.HTTPError as he:
                if he.code == 429:
                    saw_429 = True
                    self.consecutive_429_count += 1
                    retry_header = he.headers.get("Retry-After")
                    last_retry_after = retry_header
                    if self.abort_on_consecutive_429 is not None and self.consecutive_429_count >= self.abort_on_consecutive_429:
                        raise DukascopyRateLimitError(url=url, status_code=429, retry_after=retry_header)
                    if attempt == self.max_retries:
                        raise DukascopyRateLimitError(url=url, status_code=429, retry_after=retry_header)
                    if retry_header and retry_header.isdigit():
                        backoff = max(float(retry_header), 30.0)
                    else:
                        backoff = 30.0 + (attempt * 15.0)
                    logger.warning(
                        f"[DukascopyDownloader] HTTP 429 encountered for {url}. "
                        f"Backing off conservatively for {backoff:.1f}s (attempt {attempt}/{self.max_retries})..."
                    )
                    time.sleep(backoff)
                elif he.code == 404:
                    self.consecutive_429_count = 0
                    logger.info(f"[DukascopyDownloader] 404 Not Found for {url} (expected on empty/holiday days).")
                    return b"", 404
                else:
                    logger.error(f"[DukascopyDownloader] HTTP {he.code} on {url}: {he}")
                    if attempt == self.max_retries:
                        return b"", int(he.code)
                    time.sleep(min(60.0, self.request_delay_sec * (2 ** min(attempt, 4)) + 2.0))
            except Exception as e:
                logger.error(f"[DukascopyDownloader] Exception on {url}: {e} (attempt {attempt}/{self.max_retries})")
                if attempt == self.max_retries:
                    raise
                time.sleep(min(60.0, self.request_delay_sec * (2 ** min(attempt, 4)) + 3.0))

        if saw_429:
            raise DukascopyRateLimitError(url=url, status_code=429, retry_after=last_retry_after)
        raise RuntimeError(f"Failed to fetch {url} after {self.max_retries} retries.")

    def download_daily_bi5(
        self,
        date_utc: datetime,
        side: str,
        target_dir: Optional[Path] = None,
        force_redownload: bool = False
    ) -> tuple[Path, bytes, dict[str, Any]]:
        """
        Downloads a single daily .bi5 candle container and saves it to target_dir (or default raw_bi5).
        side must be 'BID' or 'ASK'.
        Implements resumability: if target file already exists with size > 0 and not force_redownload,
        reads from disk directly without network delay.
        Classifies request state into SUCCESS_ACTIVE, EXPECTED_CLOSURE, ANOMALOUS_404, or CORRUPTED_PAYLOAD.
        """
        side_upper = side.upper()
        if side_upper not in ("BID", "ASK"):
            raise ValueError(f"side must be 'BID' or 'ASK', got '{side}'")

        dest_dir = target_dir or self.raw_bi5_dir
        dest_dir.mkdir(parents=True, exist_ok=True)

        year = date_utc.year
        month_0_idx = date_utc.month - 1  # Dukascopy uses 0-based month index (00 = Jan)
        day = date_utc.day
        date_str = date_utc.strftime("%Y-%m-%d")

        filename = f"{self.symbol}_{year}_{month_0_idx:02d}_{day:02d}_{side_upper}_candles_min_1.bi5"
        raw_path = dest_dir / filename
        url = f"{self.BASE_URL}/{self.symbol}/{year}/{month_0_idx:02d}/{day:02d}/{side_upper}_candles_min_1.bi5"

        is_weekend = (date_utc.weekday() in (5, 6))  # Saturday=5, Sunday=6
        is_holiday = (date_str in ALL_KNOWN_BULLION_HOLIDAYS)
        is_expected_closure_date = is_weekend or is_holiday

        was_cached = False
        recovered_corrupt_cache = False
        if raw_path.is_file() and raw_path.stat().st_size > 0 and not force_redownload:
            cached_bytes = raw_path.read_bytes()
            cache_valid = False
            try:
                cached_decomp = lzma.decompress(cached_bytes)
                cache_valid = (len(cached_decomp) % 24 == 0)
            except Exception:
                cache_valid = False

            if cache_valid:
                compressed_bytes = cached_bytes
                status_code = 200
                was_cached = True
            else:
                recovered_corrupt_cache = True
                logger.warning(
                    f"[DukascopyDownloader] Cached .bi5 at {raw_path} failed LZMA/24B check; re-downloading {url}..."
                )

        if not was_cached:
            logger.info(f"[DukascopyDownloader] Fetching {url}...")
            compressed_bytes, status_code = self._fetch_file_with_retry(url)
            if status_code == 200 and len(compressed_bytes) > 0:
                raw_path.write_bytes(compressed_bytes)
            elif status_code != 404 and compressed_bytes:
                raw_path.write_bytes(compressed_bytes)
            time.sleep(self.request_delay_sec)

        # Request state classification
        if status_code == 200:
            if len(compressed_bytes) > 0:
                try:
                    decomp = lzma.decompress(compressed_bytes)
                    if len(decomp) % 24 != 0:
                        request_state = "CORRUPTED_PAYLOAD"
                        logger.error(f"[DukascopyDownloader] Corrupted payload size ({len(decomp)}B) on {url}")
                    else:
                        request_state = "SUCCESS_ACTIVE"
                except Exception as de:
                    request_state = "CORRUPTED_PAYLOAD"
                    logger.error(f"[DukascopyDownloader] Decompression failed for {url}: {de}")
            else:
                request_state = "EXPECTED_CLOSURE" if is_expected_closure_date else "EMPTY_PAYLOAD"
        elif status_code == 404:
            if is_expected_closure_date:
                request_state = "EXPECTED_CLOSURE"
            else:
                request_state = "ANOMALOUS_404"
                logger.warning(f"[DukascopyDownloader] ANOMALOUS 404 on regular trading day {date_str} for {url}")
        else:
            request_state = "HTTP_ERROR"

        sha256 = hashlib.sha256(compressed_bytes).hexdigest() if compressed_bytes else None
        log_entry = {
            "url": url,
            "date": date_str,
            "side": side_upper,
            "filename": filename,
            "status_code": status_code,
            "request_state": request_state,
            "compressed_bytes": len(compressed_bytes),
            "sha256_compressed": sha256,
            "was_cached": was_cached,
            "recovered_corrupt_cache": recovered_corrupt_cache,
            "downloaded_at_utc": datetime.now(timezone.utc).isoformat()
        }

        return raw_path, compressed_bytes, log_entry

    def parse_bi5_candles(
        self,
        compressed_bytes: bytes,
        day_date_utc: datetime,
        ignore_flats: bool = True
    ) -> list[dict[str, Any]]:
        """
        Decompresses and unpacks Dukascopy 24-byte M1 records (>IIIIIf).
        Record structure:
        - time_offset_sec (UInt32)
        - open_raw (UInt32)
        - close_raw (UInt32)
        - low_raw (UInt32)
        - high_raw (UInt32)
        - volume_float (Float32)
        """
        if not compressed_bytes:
            return []

        try:
            decomp = lzma.decompress(compressed_bytes)
        except Exception as e:
            logger.error(f"[DukascopyDownloader] LZMA decompression failed: {e}")
            return []

        record_size = 24
        total_records = len(decomp) // record_size
        candles: list[dict[str, Any]] = []

        day_start_utc = datetime(
            day_date_utc.year, day_date_utc.month, day_date_utc.day,
            tzinfo=timezone.utc
        )

        for i in range(total_records):
            chunk = decomp[i * record_size:(i + 1) * record_size]
            sec_offset, open_raw, close_raw, low_raw, high_raw, volume_float = struct.unpack(">IIIIIf", chunk)

            ts_utc = day_start_utc + timedelta(seconds=sec_offset)
            open_p = round(open_raw / self.POINT_FACTOR, 3)
            high_p = round(high_raw / self.POINT_FACTOR, 3)
            low_p = round(low_raw / self.POINT_FACTOR, 3)
            close_p = round(close_raw / self.POINT_FACTOR, 3)
            vol = round(volume_float, 4)

            # Detect flat zero-volume records (weekend closures / unquoted periods)
            is_flat = (vol == 0.0 and open_p == high_p == low_p == close_p)
            if ignore_flats and is_flat:
                continue

            candles.append({
                "timestamp_utc": ts_utc,
                "timestamp_str": ts_utc.strftime("%Y-%m-%d %H:%M:%S"),
                "open": open_p,
                "high": high_p,
                "low": low_p,
                "close": close_p,
                "volume": vol,
                "is_flat": is_flat
            })

        return candles

    def acquire_pilot_range(
        self,
        start_date: datetime,
        end_date: datetime,
    ) -> dict[str, Any]:
        """
        Acquires both BID and ASK M1 datasets for the exact pilot date range.
        Saves raw bi5 containers, raw CSVs with flats, and standard clean M1 CSVs.
        """
        current = start_date
        bid_candles_clean: list[dict[str, Any]] = []
        ask_candles_clean: list[dict[str, Any]] = []
        bid_candles_raw: list[dict[str, Any]] = []
        ask_candles_raw: list[dict[str, Any]] = []
        acquisition_logs: list[dict[str, Any]] = []

        while current < end_date:
            date_str = current.strftime("%Y-%m-%d")
            logger.info(f"[DukascopyDownloader] Processing pilot date: {date_str}...")

            # 1. Fetch & Parse BID
            _, bid_bytes, bid_log = self.download_daily_bi5(current, "BID")
            acquisition_logs.append(bid_log)
            bid_parsed_clean = self.parse_bi5_candles(bid_bytes, current, ignore_flats=True)
            bid_parsed_raw = self.parse_bi5_candles(bid_bytes, current, ignore_flats=False)
            bid_candles_clean.extend(bid_parsed_clean)
            bid_candles_raw.extend(bid_parsed_raw)

            # 2. Fetch & Parse ASK
            _, ask_bytes, ask_log = self.download_daily_bi5(current, "ASK")
            acquisition_logs.append(ask_log)
            ask_parsed_clean = self.parse_bi5_candles(ask_bytes, current, ignore_flats=True)
            ask_parsed_raw = self.parse_bi5_candles(ask_bytes, current, ignore_flats=False)
            ask_candles_clean.extend(ask_parsed_clean)
            ask_candles_raw.extend(ask_parsed_raw)

            current += timedelta(days=1)

        # Export CSVs
        bid_clean_csv = self.download_dir / "xauusd_m1_bid_pilot_20250106_20250112.csv"
        ask_clean_csv = self.download_dir / "xauusd_m1_ask_pilot_20250106_20250112.csv"
        bid_raw_csv = self.download_dir / "xauusd_m1_bid_with_flats_raw.csv"
        ask_raw_csv = self.download_dir / "xauusd_m1_ask_with_flats_raw.csv"
        log_json = self.download_dir / "pilot_acquisition_log.json"

        def _write_csv(data: list[dict[str, Any]], path: Path) -> None:
            lines = ["timestamp,open,high,low,close,volume\n"]
            for row in data:
                lines.append(f"{row['timestamp_str']},{row['open']:.2f},{row['high']:.2f},{row['low']:.2f},{row['close']:.2f},{row['volume']}\n")
            path.write_text("".join(lines), encoding="utf-8")

        _write_csv(bid_candles_clean, bid_clean_csv)
        _write_csv(ask_candles_clean, ask_clean_csv)
        _write_csv(bid_candles_raw, bid_raw_csv)
        _write_csv(ask_candles_raw, ask_raw_csv)
        log_json.write_text(json.dumps(acquisition_logs, indent=2), encoding="utf-8")

        logger.info(
            f"[DukascopyDownloader] Pilot acquisition complete. "
            f"BID clean bars: {len(bid_candles_clean)}, ASK clean bars: {len(ask_candles_clean)}."
        )

        return {
            "bid_clean_csv": bid_clean_csv,
            "ask_clean_csv": ask_clean_csv,
            "bid_raw_csv": bid_raw_csv,
            "ask_raw_csv": ask_raw_csv,
            "log_json": log_json,
            "bid_clean_count": len(bid_candles_clean),
            "ask_clean_count": len(ask_candles_clean),
            "acquisition_logs": acquisition_logs
        }

    def acquire_archive_2024(
        self,
        archive_root: Optional[Path] = None,
        force_redownload: bool = False
    ) -> dict[str, Any]:
        """
        Executes sequential, rate-limited acquisition for the full calendar year 2024:
        - 2024-01-01 00:00:00 UTC to 2024-12-31 23:59:59 UTC (366 days, 732 requests ceiling).
        - Saves raw .bi5 files to archive_root/raw_bi5/2024/.
        - Resumable: skips download if raw file exists on disk with size > 0.
        - Classifies all 732 requests (SUCCESS_ACTIVE, EXPECTED_CLOSURE, ANOMALOUS_404, etc.).
        - Preserves full $0.001 source precision in canonical simulation CSVs.
        - Generates optional 2-decimal display CSVs in display/ directory.
        - Generates complete download manifest in manifests/dukascopy_2024_download_manifest.json.
        """
        root_dir = archive_root or Path("data/historical/dukascopy_archive")
        raw_bi5_dir = root_dir / "raw_bi5" / "2024"
        norm_annual_dir = root_dir / "normalized_csv" / "annual"
        display_dir = root_dir / "normalized_csv" / "display"
        manifests_dir = root_dir / "manifests"

        raw_bi5_dir.mkdir(parents=True, exist_ok=True)
        norm_annual_dir.mkdir(parents=True, exist_ok=True)
        display_dir.mkdir(parents=True, exist_ok=True)
        manifests_dir.mkdir(parents=True, exist_ok=True)

        start_date = datetime(2024, 1, 1, tzinfo=timezone.utc)
        end_date = datetime(2024, 12, 31, tzinfo=timezone.utc)

        current = start_date
        bid_candles_clean: list[dict[str, Any]] = []
        ask_candles_clean: list[dict[str, Any]] = []
        acquisition_logs: list[dict[str, Any]] = []

        total_days = 366
        day_index = 0

        logger.info(f"[DukascopyDownloader] Initiating 2024 Historical Acquisition ({start_date.date()} to {end_date.date()})...")

        while current <= end_date:
            day_index += 1
            date_str = current.strftime("%Y-%m-%d")

            # Progress log every 15 days or last day
            if day_index % 15 == 1 or day_index == total_days:
                logger.info(f"[DukascopyDownloader] Progress: Day {day_index}/{total_days} ({date_str})...")

            # 1. BID side
            _, bid_bytes, bid_log = self.download_daily_bi5(
                date_utc=current,
                side="BID",
                target_dir=raw_bi5_dir,
                force_redownload=force_redownload
            )
            acquisition_logs.append(bid_log)
            if bid_log["request_state"] == "SUCCESS_ACTIVE" and bid_bytes:
                bid_parsed = self.parse_bi5_candles(bid_bytes, current, ignore_flats=True)
                bid_candles_clean.extend(bid_parsed)

            # 2. ASK side
            _, ask_bytes, ask_log = self.download_daily_bi5(
                date_utc=current,
                side="ASK",
                target_dir=raw_bi5_dir,
                force_redownload=force_redownload
            )
            acquisition_logs.append(ask_log)
            if ask_log["request_state"] == "SUCCESS_ACTIVE" and ask_bytes:
                ask_parsed = self.parse_bi5_candles(ask_bytes, current, ignore_flats=True)
                ask_candles_clean.extend(ask_parsed)

            current += timedelta(days=1)

        # Export Canonical 3-Decimal CSVs ($0.001 precision preserved)
        bid_3dec_csv = norm_annual_dir / "xauusd_m1_bid_20240101_20241231.csv"
        ask_3dec_csv = norm_annual_dir / "xauusd_m1_ask_20240101_20241231.csv"

        def _write_3dec_csv(data: list[dict[str, Any]], path: Path) -> str:
            lines = ["timestamp,open,high,low,close,volume\n"]
            for row in data:
                lines.append(f"{row['timestamp_str']},{row['open']:.3f},{row['high']:.3f},{row['low']:.3f},{row['close']:.3f},{row['volume']:.4f}\n")
            content = "".join(lines)
            path.write_text(content, encoding="utf-8")
            return hashlib.sha256(content.encode("utf-8")).hexdigest()

        sha256_bid_3dec = _write_3dec_csv(bid_candles_clean, bid_3dec_csv)
        sha256_ask_3dec = _write_3dec_csv(ask_candles_clean, ask_3dec_csv)

        # Export Optional 2-Decimal Display CSVs
        bid_2dec_csv = display_dir / "xauusd_m1_bid_2024_display_2dec.csv"
        ask_2dec_csv = display_dir / "xauusd_m1_ask_2024_display_2dec.csv"

        def _write_2dec_csv(data: list[dict[str, Any]], path: Path) -> str:
            lines = ["timestamp,open,high,low,close,volume\n"]
            for row in data:
                lines.append(f"{row['timestamp_str']},{row['open']:.2f},{row['high']:.2f},{row['low']:.2f},{row['close']:.2f},{row['volume']:.4f}\n")
            content = "".join(lines)
            path.write_text(content, encoding="utf-8")
            return hashlib.sha256(content.encode("utf-8")).hexdigest()

        sha256_bid_2dec = _write_2dec_csv(bid_candles_clean, bid_2dec_csv)
        sha256_ask_2dec = _write_2dec_csv(ask_candles_clean, ask_2dec_csv)

        # Compile Manifest and Request Classification Statistics
        success_active = sum(1 for l in acquisition_logs if l["request_state"] == "SUCCESS_ACTIVE")
        expected_closures = sum(1 for l in acquisition_logs if l["request_state"] == "EXPECTED_CLOSURE")
        anomalous_404s = [l for l in acquisition_logs if l["request_state"] == "ANOMALOUS_404"]
        empty_payloads = sum(1 for l in acquisition_logs if l["request_state"] == "EMPTY_PAYLOAD")
        corrupted_payloads = sum(1 for l in acquisition_logs if l["request_state"] == "CORRUPTED_PAYLOAD")

        manifest_data = {
            "acquisition_period": "2024-01-01 to 2024-12-31",
            "symbol": self.symbol,
            "total_requests": len(acquisition_logs),
            "state_breakdown": {
                "SUCCESS_ACTIVE": success_active,
                "EXPECTED_CLOSURE": expected_closures,
                "ANOMALOUS_404": len(anomalous_404s),
                "EMPTY_PAYLOAD": empty_payloads,
                "CORRUPTED_PAYLOAD": corrupted_payloads
            },
            "anomalous_404_details": anomalous_404s,
            "datasets": {
                "canonical_bid_3dec": {
                    "path": str(bid_3dec_csv),
                    "bars_count": len(bid_candles_clean),
                    "sha256": sha256_bid_3dec
                },
                "canonical_ask_3dec": {
                    "path": str(ask_3dec_csv),
                    "bars_count": len(ask_candles_clean),
                    "sha256": sha256_ask_3dec
                },
                "display_bid_2dec": {
                    "path": str(bid_2dec_csv),
                    "sha256": sha256_bid_2dec
                },
                "display_ask_2dec": {
                    "path": str(ask_2dec_csv),
                    "sha256": sha256_ask_2dec
                }
            },
            "requests_log": acquisition_logs
        }

        manifest_path = manifests_dir / "dukascopy_2024_download_manifest.json"
        manifest_path.write_text(json.dumps(manifest_data, indent=2), encoding="utf-8")

        logger.info(
            f"[DukascopyDownloader] 2024 Acquisition Complete. Total Requests: {len(acquisition_logs)}, "
            f"Active: {success_active}, Closures: {expected_closures}, Anomalous 404: {len(anomalous_404s)}. "
            f"BID Bars: {len(bid_candles_clean)}, ASK Bars: {len(ask_candles_clean)}."
        )

        return {
            "manifest_path": manifest_path,
            "bid_3dec_csv": bid_3dec_csv,
            "ask_3dec_csv": ask_3dec_csv,
            "bid_2dec_csv": bid_2dec_csv,
            "ask_2dec_csv": ask_2dec_csv,
            "bid_clean_count": len(bid_candles_clean),
            "ask_clean_count": len(ask_candles_clean),
            "manifest_data": manifest_data
        }

    def acquire_archive_2025(
        self,
        archive_root: Optional[Path] = None,
        force_redownload: bool = False
    ) -> dict[str, Any]:
        """
        Executes sequential, rate-limited acquisition for the full calendar year 2025:
        - 2025-01-01 00:00:00 UTC to 2025-12-31 23:59:59 UTC (365 days, 730 requests ceiling).
        - Saves raw .bi5 files to archive_root/raw_bi5/2025/.
        - Resumable: skips download if raw file exists on disk with size > 0.
        - Classifies all 730 requests (SUCCESS_ACTIVE, EXPECTED_CLOSURE, ANOMALOUS_404, etc.).
        - Preserves full $0.001 source precision in canonical simulation CSVs.
        - Generates optional 2-decimal display CSVs in display/ directory.
        - Generates complete download manifest in manifests/dukascopy_2025_download_manifest.json.
        """
        root_dir = archive_root or Path("data/historical/dukascopy_2025")
        raw_bi5_dir = root_dir / "raw_bi5" / "2025"
        norm_annual_dir = root_dir / "normalized_csv" / "annual"
        display_dir = root_dir / "normalized_csv" / "display"
        manifests_dir = root_dir / "manifests"

        raw_bi5_dir.mkdir(parents=True, exist_ok=True)
        norm_annual_dir.mkdir(parents=True, exist_ok=True)
        display_dir.mkdir(parents=True, exist_ok=True)
        manifests_dir.mkdir(parents=True, exist_ok=True)

        manifest_path = manifests_dir / "dukascopy_2025_download_manifest.json"

        start_date = datetime(2025, 1, 1, tzinfo=timezone.utc)
        end_date = datetime(2025, 12, 31, tzinfo=timezone.utc)

        current = start_date
        bid_candles_clean: list[dict[str, Any]] = []
        ask_candles_clean: list[dict[str, Any]] = []
        acquisition_logs: list[dict[str, Any]] = []

        total_days = 365
        day_index = 0

        logger.info(f"[DukascopyDownloader] Initiating 2025 Historical Acquisition ({start_date.date()} to {end_date.date()})...")

        def _flush_checkpoint():
            checkpoint_data = {
                "acquisition_period": "2025-01-01 to 2025-12-31",
                "symbol": self.symbol,
                "current_day_index": day_index,
                "total_days": total_days,
                "total_requests": len(acquisition_logs),
                "bid_candles_so_far": len(bid_candles_clean),
                "ask_candles_so_far": len(ask_candles_clean),
                "requests_log": acquisition_logs
            }
            manifest_path.write_text(json.dumps(checkpoint_data, indent=2), encoding="utf-8")

        try:
            while current <= end_date:
                day_index += 1
                date_str = current.strftime("%Y-%m-%d")

                # Progress log every 10 days or first/last day
                if day_index % 10 == 1 or day_index == total_days:
                    logger.info(f"[DukascopyDownloader] Progress: Day {day_index}/{total_days} ({date_str}) | BID bars: {len(bid_candles_clean)}, ASK bars: {len(ask_candles_clean)}...")

                # 1. BID side
                _, bid_bytes, bid_log = self.download_daily_bi5(
                    date_utc=current,
                    side="BID",
                    target_dir=raw_bi5_dir,
                    force_redownload=force_redownload
                )
                acquisition_logs.append(bid_log)
                if bid_log["request_state"] == "SUCCESS_ACTIVE" and bid_bytes:
                    bid_parsed = self.parse_bi5_candles(bid_bytes, current, ignore_flats=True)
                    bid_candles_clean.extend(bid_parsed)

                # 2. ASK side
                _, ask_bytes, ask_log = self.download_daily_bi5(
                    date_utc=current,
                    side="ASK",
                    target_dir=raw_bi5_dir,
                    force_redownload=force_redownload
                )
                acquisition_logs.append(ask_log)
                if ask_log["request_state"] == "SUCCESS_ACTIVE" and ask_bytes:
                    ask_parsed = self.parse_bi5_candles(ask_bytes, current, ignore_flats=True)
                    ask_candles_clean.extend(ask_parsed)

                # Flush checkpoint manifest every 10 days
                if day_index % 10 == 0:
                    _flush_checkpoint()

                current += timedelta(days=1)
        except Exception as exc:
            logger.error(f"[DukascopyDownloader] Interrupted or failed on day {day_index} ({current}): {exc}")
            _flush_checkpoint()
            raise

        # Export Canonical 3-Decimal CSVs ($0.001 precision preserved)
        bid_3dec_csv = norm_annual_dir / "xauusd_m1_bid_20250101_20251231.csv"
        ask_3dec_csv = norm_annual_dir / "xauusd_m1_ask_20250101_20251231.csv"

        def _write_3dec_csv(data: list[dict[str, Any]], path: Path) -> str:
            lines = ["timestamp,open,high,low,close,volume\n"]
            for row in data:
                lines.append(f"{row['timestamp_str']},{row['open']:.3f},{row['high']:.3f},{row['low']:.3f},{row['close']:.3f},{row['volume']:.4f}\n")
            content = "".join(lines)
            path.write_text(content, encoding="utf-8")
            return hashlib.sha256(content.encode("utf-8")).hexdigest()

        logger.info("[DukascopyDownloader] Writing canonical 3-decimal BID CSV...")
        sha256_bid_3dec = _write_3dec_csv(bid_candles_clean, bid_3dec_csv)
        logger.info("[DukascopyDownloader] Writing canonical 3-decimal ASK CSV...")
        sha256_ask_3dec = _write_3dec_csv(ask_candles_clean, ask_3dec_csv)

        # Export Optional 2-Decimal Display CSVs
        bid_2dec_csv = display_dir / "xauusd_m1_bid_2025_display_2dec.csv"
        ask_2dec_csv = display_dir / "xauusd_m1_ask_2025_display_2dec.csv"

        def _write_2dec_csv(data: list[dict[str, Any]], path: Path) -> str:
            lines = ["timestamp,open,high,low,close,volume\n"]
            for row in data:
                lines.append(f"{row['timestamp_str']},{row['open']:.2f},{row['high']:.2f},{row['low']:.2f},{row['close']:.2f},{row['volume']:.4f}\n")
            content = "".join(lines)
            path.write_text(content, encoding="utf-8")
            return hashlib.sha256(content.encode("utf-8")).hexdigest()

        logger.info("[DukascopyDownloader] Writing display 2-decimal BID CSV...")
        sha256_bid_2dec = _write_2dec_csv(bid_candles_clean, bid_2dec_csv)
        logger.info("[DukascopyDownloader] Writing display 2-decimal ASK CSV...")
        sha256_ask_2dec = _write_2dec_csv(ask_candles_clean, ask_2dec_csv)

        # Compile Final Manifest and Request Classification Statistics
        success_active = sum(1 for l in acquisition_logs if l["request_state"] == "SUCCESS_ACTIVE")
        expected_closures = sum(1 for l in acquisition_logs if l["request_state"] == "EXPECTED_CLOSURE")
        anomalous_404s = [l for l in acquisition_logs if l["request_state"] == "ANOMALOUS_404"]
        empty_payloads = sum(1 for l in acquisition_logs if l["request_state"] == "EMPTY_PAYLOAD")
        corrupted_payloads = sum(1 for l in acquisition_logs if l["request_state"] == "CORRUPTED_PAYLOAD")

        manifest_data = {
            "acquisition_period": "2025-01-01 to 2025-12-31",
            "symbol": self.symbol,
            "total_requests": len(acquisition_logs),
            "state_breakdown": {
                "SUCCESS_ACTIVE": success_active,
                "EXPECTED_CLOSURE": expected_closures,
                "ANOMALOUS_404": len(anomalous_404s),
                "EMPTY_PAYLOAD": empty_payloads,
                "CORRUPTED_PAYLOAD": corrupted_payloads
            },
            "anomalous_404_details": anomalous_404s,
            "datasets": {
                "canonical_bid_3dec": {
                    "path": str(bid_3dec_csv),
                    "bars_count": len(bid_candles_clean),
                    "sha256": sha256_bid_3dec
                },
                "canonical_ask_3dec": {
                    "path": str(ask_3dec_csv),
                    "bars_count": len(ask_candles_clean),
                    "sha256": sha256_ask_3dec
                },
                "display_bid_2dec": {
                    "path": str(bid_2dec_csv),
                    "sha256": sha256_bid_2dec
                },
                "display_ask_2dec": {
                    "path": str(ask_2dec_csv),
                    "sha256": sha256_ask_2dec
                }
            },
            "requests_log": acquisition_logs
        }

        manifest_path.write_text(json.dumps(manifest_data, indent=2), encoding="utf-8")

        logger.info(
            f"[DukascopyDownloader] 2025 Acquisition Complete. Total Requests: {len(acquisition_logs)}, "
            f"Active: {success_active}, Closures: {expected_closures}, Anomalous 404: {len(anomalous_404s)}. "
            f"BID Bars: {len(bid_candles_clean)}, ASK Bars: {len(ask_candles_clean)}."
        )

        return {
            "manifest_path": manifest_path,
            "bid_3dec_csv": bid_3dec_csv,
            "ask_3dec_csv": ask_3dec_csv,
            "bid_2dec_csv": bid_2dec_csv,
            "ask_2dec_csv": ask_2dec_csv,
            "bid_clean_count": len(bid_candles_clean),
            "ask_clean_count": len(ask_candles_clean),
            "manifest_data": manifest_data
        }

    @staticmethod
    def deduplicate_and_sort_candles(candles: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
        """Deduplicates parsed candles by UTC timestamp and returns chronologically sorted records + dup count."""
        seen: dict[datetime, dict[str, Any]] = {}
        duplicate_count = 0
        for row in candles:
            ts = row["timestamp_utc"]
            if ts in seen:
                duplicate_count += 1
            seen[ts] = row
        ordered = [seen[ts] for ts in sorted(seen.keys())]
        return ordered, duplicate_count

    def acquire_archive_range(
        self,
        start_date: datetime,
        end_date: datetime,
        archive_root: Path,
        year_label: str = "2026_ytd",
        raw_subdir: str = "2026",
        manifest_filename: str = "dukascopy_2026_download_manifest.json",
        force_redownload: bool = False,
        stop_on_rate_limit: bool = True,
        checkpoint_interval_days: int = 5,
        batch_size: int = 0,
        batch_cooldown_sec: float = 0.0,
    ) -> dict[str, Any]:
        """
        Rate-limited, resumable, integrity-checked Dukascopy M1 BID/ASK acquisition
        over an explicit UTC calendar date range [start_date, end_date] inclusive.
        Flushes resumable checkpoint state on interval and stops cleanly on HTTP 429 throttling.
        Never touches prior archive roots; enforces SHA-256 parity with exact LF line endings.
        """
        start_day = datetime(start_date.year, start_date.month, start_date.day, tzinfo=timezone.utc)
        end_day = datetime(end_date.year, end_date.month, end_date.day, tzinfo=timezone.utc)
        if end_day < start_day:
            raise ValueError(f"end_date ({end_day.date()}) cannot precede start_date ({start_day.date()}).")

        raw_bi5_dir = archive_root / "raw_bi5" / raw_subdir
        norm_dir = archive_root / "normalized_csv" / year_label
        display_dir = archive_root / "normalized_csv" / "display"
        manifests_dir = archive_root / "manifests"

        raw_bi5_dir.mkdir(parents=True, exist_ok=True)
        norm_dir.mkdir(parents=True, exist_ok=True)
        display_dir.mkdir(parents=True, exist_ok=True)
        manifests_dir.mkdir(parents=True, exist_ok=True)

        manifest_path = manifests_dir / manifest_filename
        checkpoint_path = manifests_dir / f"pause_checkpoint_{year_label}.json"

        total_days = (end_day - start_day).days + 1
        current = start_day
        bid_candles_raw: list[dict[str, Any]] = []
        ask_candles_raw: list[dict[str, Any]] = []
        acquisition_logs: list[dict[str, Any]] = []
        day_index = 0
        last_completed_date: Optional[str] = None
        rate_limit_paused_info: Optional[dict[str, Any]] = None
        uncached_in_batch = 0

        logger.info(
            f"[DukascopyDownloader] Initiating {year_label} Historical Acquisition "
            f"({start_day.date()} to {end_day.date()}, {total_days} days)..."
        )

        def _flush_checkpoint(status: str = "IN_PROGRESS", pause_reason: Optional[str] = None) -> None:
            checkpoint_data = {
                "status": status,
                "pause_reason": pause_reason,
                "updated_at_utc": datetime.now(timezone.utc).isoformat(),
                "acquisition_period": f"{start_day.date()} to {end_day.date()}",
                "symbol": self.symbol,
                "year_label": year_label,
                "current_day_index": day_index,
                "total_days": total_days,
                "last_completed_date": last_completed_date,
                "resume_next_date": current.strftime("%Y-%m-%d"),
                "planned_requests": total_days * 2,
                "total_requests": len(acquisition_logs),
                "bid_candles_so_far": len(bid_candles_raw),
                "ask_candles_so_far": len(ask_candles_raw),
                "requests_log": acquisition_logs,
            }
            manifest_path.write_text(json.dumps(checkpoint_data, indent=2), encoding="utf-8")
            checkpoint_summary = {k: v for k, v in checkpoint_data.items() if k != "requests_log"}
            checkpoint_path.write_text(json.dumps(checkpoint_summary, indent=2), encoding="utf-8")

        try:
            while current <= end_day:
                day_index += 1
                date_str = current.strftime("%Y-%m-%d")
                if day_index % 10 == 1 or day_index == total_days:
                    logger.info(
                        f"[DukascopyDownloader] Progress: Day {day_index}/{total_days} ({date_str}) | "
                        f"BID bars: {len(bid_candles_raw)}, ASK bars: {len(ask_candles_raw)}..."
                    )

                day_rate_limited = False
                for side_name, sink in (("BID", bid_candles_raw), ("ASK", ask_candles_raw)):
                    try:
                        _, payload_bytes, log_entry = self.download_daily_bi5(
                            date_utc=current,
                            side=side_name,
                            target_dir=raw_bi5_dir,
                            force_redownload=force_redownload,
                        )
                    except DukascopyRateLimitError as rle:
                        log_entry = {
                            "url": rle.url,
                            "date": date_str,
                            "side": side_name,
                            "filename": f"{self.symbol}_{current.year}_{current.month - 1:02d}_{current.day:02d}_{side_name}_candles_min_1.bi5",
                            "status_code": rle.status_code,
                            "request_state": "RATE_LIMITED_429",
                            "compressed_bytes": 0,
                            "sha256_compressed": None,
                            "was_cached": False,
                            "recovered_corrupt_cache": False,
                            "error": str(rle),
                            "retry_after": rle.retry_after,
                            "downloaded_at_utc": datetime.now(timezone.utc).isoformat(),
                        }
                        acquisition_logs.append(log_entry)
                        rate_limit_paused_info = {
                            "date": date_str,
                            "side": side_name,
                            "url": rle.url,
                            "retry_after": rle.retry_after,
                            "error": str(rle),
                        }
                        _flush_checkpoint(status="PAUSED_RATE_LIMIT_429", pause_reason=str(rle))
                        if stop_on_rate_limit:
                            day_rate_limited = True
                            break
                        continue
                    except Exception as exc:
                        log_entry = {
                            "url": (
                                f"{self.BASE_URL}/{self.symbol}/{current.year}/"
                                f"{current.month - 1:02d}/{current.day:02d}/{side_name}_candles_min_1.bi5"
                            ),
                            "date": date_str,
                            "side": side_name,
                            "filename": f"{self.symbol}_{current.year}_{current.month - 1:02d}_{current.day:02d}_{side_name}_candles_min_1.bi5",
                            "status_code": 0,
                            "request_state": "NETWORK_ERROR",
                            "compressed_bytes": 0,
                            "sha256_compressed": None,
                            "was_cached": False,
                            "recovered_corrupt_cache": False,
                            "error": f"{type(exc).__name__}: {exc}",
                            "downloaded_at_utc": datetime.now(timezone.utc).isoformat(),
                        }
                        payload_bytes = b""

                    acquisition_logs.append(log_entry)
                    if log_entry["request_state"] == "SUCCESS_ACTIVE" and payload_bytes:
                        parsed = self.parse_bi5_candles(payload_bytes, current, ignore_flats=True)
                        sink.extend(parsed)
                    if not log_entry.get("was_cached"):
                        uncached_in_batch += 1
                        if batch_size > 0 and batch_cooldown_sec > 0 and uncached_in_batch >= batch_size:
                            _flush_checkpoint(status="BATCH_COOLDOWN")
                            logger.info(
                                f"[DukascopyDownloader] Proactive cooldown: sleeping {batch_cooldown_sec:.0f}s "
                                f"after {uncached_in_batch} uncached requests..."
                            )
                            time.sleep(batch_cooldown_sec)
                            uncached_in_batch = 0

                if day_rate_limited:
                    break

                last_completed_date = date_str
                if checkpoint_interval_days > 0 and (day_index % checkpoint_interval_days == 0):
                    _flush_checkpoint(status="IN_PROGRESS")

                current += timedelta(days=1)
        except Exception as exc:
            logger.error(f"[DukascopyDownloader] Interrupted on day {day_index} ({current}): {exc}")
            _flush_checkpoint(status="INTERRUPTED", pause_reason=f"{type(exc).__name__}: {exc}")
            raise

        bid_candles_clean, bid_dup_count = self.deduplicate_and_sort_candles(bid_candles_raw)
        ask_candles_clean, ask_dup_count = self.deduplicate_and_sort_candles(ask_candles_raw)

        start_ymd = start_day.strftime("%Y%m%d")
        end_ymd = end_day.strftime("%Y%m%d")
        bid_3dec_csv = norm_dir / f"xauusd_m1_bid_{start_ymd}_{end_ymd}.csv"
        ask_3dec_csv = norm_dir / f"xauusd_m1_ask_{start_ymd}_{end_ymd}.csv"
        bid_2dec_csv = display_dir / f"xauusd_m1_bid_{year_label}_display_2dec.csv"
        ask_2dec_csv = display_dir / f"xauusd_m1_ask_{year_label}_display_2dec.csv"

        def _write_csv(data: list[dict[str, Any]], path: Path, decimals: int) -> str:
            lines = ["timestamp,open,high,low,close,volume\n"]
            fmt = f".{decimals}f"
            for row in data:
                lines.append(
                    f"{row['timestamp_str']},{format(row['open'], fmt)},{format(row['high'], fmt)},"
                    f"{format(row['low'], fmt)},{format(row['close'], fmt)},{row['volume']:.4f}\n"
                )
            content_bytes = "".join(lines).encode("utf-8")
            path.write_bytes(content_bytes)
            return hashlib.sha256(content_bytes).hexdigest()

        sha256_bid_3dec = _write_csv(bid_candles_clean, bid_3dec_csv, decimals=3)
        sha256_ask_3dec = _write_csv(ask_candles_clean, ask_3dec_csv, decimals=3)
        sha256_bid_2dec = _write_csv(bid_candles_clean, bid_2dec_csv, decimals=2)
        sha256_ask_2dec = _write_csv(ask_candles_clean, ask_2dec_csv, decimals=2)

        success_active = sum(1 for l in acquisition_logs if l["request_state"] == "SUCCESS_ACTIVE")
        expected_closures = sum(1 for l in acquisition_logs if l["request_state"] == "EXPECTED_CLOSURE")
        anomalous_404s = [l for l in acquisition_logs if l["request_state"] == "ANOMALOUS_404"]
        empty_payloads = sum(1 for l in acquisition_logs if l["request_state"] == "EMPTY_PAYLOAD")
        corrupted_payloads = sum(1 for l in acquisition_logs if l["request_state"] == "CORRUPTED_PAYLOAD")
        rate_limited_429s = [l for l in acquisition_logs if l["request_state"] == "RATE_LIMITED_429"]
        failed_requests = [
            l for l in acquisition_logs if l["request_state"] in ("HTTP_ERROR", "NETWORK_ERROR", "RATE_LIMITED_429")
        ]
        recovered_corrupt_count = sum(1 for l in acquisition_logs if l.get("recovered_corrupt_cache"))

        manifest_data = {
            "status": "PAUSED_RATE_LIMIT_429" if rate_limit_paused_info else "COMPLETED",
            "acquisition_period": f"{start_day.date()} to {end_day.date()}",
            "symbol": self.symbol,
            "total_days": total_days,
            "planned_requests": total_days * 2,
            "total_requests": len(acquisition_logs),
            "paused_by_rate_limit": rate_limit_paused_info is not None,
            "rate_limit_pause_details": rate_limit_paused_info,
            "checkpoint_path": str(checkpoint_path),
            "state_breakdown": {
                "SUCCESS_ACTIVE": success_active,
                "EXPECTED_CLOSURE": expected_closures,
                "ANOMALOUS_404": len(anomalous_404s),
                "EMPTY_PAYLOAD": empty_payloads,
                "CORRUPTED_PAYLOAD": corrupted_payloads,
                "RATE_LIMITED_429": len(rate_limited_429s),
                "HTTP_OR_NETWORK_ERROR": len(failed_requests),
            },
            "deduplication": {
                "bid_duplicates_removed": bid_dup_count,
                "ask_duplicates_removed": ask_dup_count,
                "recovered_corrupt_cache_count": recovered_corrupt_count,
            },
            "anomalous_404_details": anomalous_404s,
            "failed_request_details": failed_requests,
            "datasets": {
                "canonical_bid_3dec": {
                    "path": str(bid_3dec_csv),
                    "bars_count": len(bid_candles_clean),
                    "sha256": sha256_bid_3dec,
                },
                "canonical_ask_3dec": {
                    "path": str(ask_3dec_csv),
                    "bars_count": len(ask_candles_clean),
                    "sha256": sha256_ask_3dec,
                },
                "display_bid_2dec": {
                    "path": str(bid_2dec_csv),
                    "sha256": sha256_bid_2dec,
                },
                "display_ask_2dec": {
                    "path": str(ask_2dec_csv),
                    "sha256": sha256_ask_2dec,
                },
            },
            "requests_log": acquisition_logs,
        }

        manifest_path.write_text(json.dumps(manifest_data, indent=2), encoding="utf-8")

        return {
            "manifest_path": manifest_path,
            "bid_3dec_csv": bid_3dec_csv,
            "ask_3dec_csv": ask_3dec_csv,
            "bid_2dec_csv": bid_2dec_csv,
            "ask_2dec_csv": ask_2dec_csv,
            "bid_clean_count": len(bid_candles_clean),
            "ask_clean_count": len(ask_candles_clean),
            "manifest_data": manifest_data,
        }
