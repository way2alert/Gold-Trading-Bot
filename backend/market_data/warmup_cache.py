"""
H1 / M15 Warmup Continuity Cache & Restart Recovery (Phase 3E).
Project: XAUUSD AI TRADER v2.1
Mode: STRICT PAPER / SIMULATION ONLY

Safely persists and restores closed H1 and M15 warmup candles across daemon restarts
using an isolated JSON sidecar file (zero database schema mutations).

INVARIANTS:
1. Only closed, validated H1 and M15 candles are cached.
2. Strictly binds cache to provider provenance — never mixes providers or uses replay fallback in live mode.
3. Rejects untrusted/synthetic/monitoring-only candles when official live provenance is expected.
4. Rejects corrupt, malformed, out-of-order, stale, or future-dated caches fail-closed.
5. Deduplicates identical candle timestamps cleanly on restore.
"""
import json
import math
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional, Union

from backend.core.logger import logger
from backend.core.types import Candle, CandleTimeframe
from backend.market_data.buffer import CandleRingBuffer
from backend.observation.models import MONITORING_ONLY_SOURCES, PROVENANCE_LIVE_MASSIVE

UNTRUSTED_CACHE_SOURCES = frozenset({
    "synthetic",
    "simulated",
    "historical",
    "mock",
    "unknown",
    "none",
    "",
})


def resolve_warmup_cache_path(
    warmup_cache_path: Optional[Union[str, Path]],
    db_path: str,
) -> Path:
    """Resolves isolated sidecar path for warmup candle persistence."""
    if warmup_cache_path is not None and str(warmup_cache_path).strip():
        return Path(warmup_cache_path)
    if db_path and db_path != ":memory:":
        p = Path(db_path)
        return p.with_name(f"{p.stem}_warmup_cache.json")
    return Path(tempfile.gettempdir()) / "xauusd_memory_warmup_cache.json"


@dataclass
class WarmupRestoreResult:
    """Structured outcome of warmup cache validation and restoration."""
    restored: bool
    reason: str
    h1_restored: int = 0
    m15_restored: int = 0
    duplicates_skipped: int = 0
    provenance_source: Optional[str] = None
    rejected_details: list[str] = field(default_factory=list)


class WarmupCacheManager:
    """
    Validates, saves, and restores minimum closed M15 and H1 candles for
    Candidate C warmup continuity across restarts.
    """

    VERSION = 1

    def __init__(
        self,
        cache_path: Union[str, Path],
        expected_provenance: str,
        symbol: str = "XAUUSD",
        max_bars_per_tf: int = 250,
        max_cache_age_sec: float = 72.0 * 3600.0,
        max_candle_age_sec: Optional[float] = None,
    ):
        self.cache_path = Path(cache_path)
        self.expected_provenance = (expected_provenance or "").strip()
        self.symbol = symbol.upper()
        self.max_bars_per_tf = max_bars_per_tf
        # Cache-file freshness ceiling (checks saved_at_utc).
        self.max_cache_age_sec = max_cache_age_sec
        # Individual historical bar span ceiling: 200+ H1 bars span >8.3 trading days
        # (~14-30 calendar days across weekends/holidays), separate from cache file freshness.
        default_candle_window_sec = max(30.0 * 86400.0, float(max_cache_age_sec))
        self.max_candle_age_sec = (
            float(max_candle_age_sec) if max_candle_age_sec is not None else default_candle_window_sec
        )

    @staticmethod
    def _validate_candle_entry(raw: dict, expected_tf: CandleTimeframe, expected_symbol: str) -> Candle:
        candle = Candle(**raw)
        if candle.symbol.upper() != expected_symbol:
            raise ValueError(f"Symbol mismatch: {candle.symbol} != {expected_symbol}")
        if candle.timeframe != expected_tf:
            raise ValueError(f"Timeframe mismatch: {candle.timeframe.value} != {expected_tf.value}")
        if not candle.is_closed:
            raise ValueError("Partial/unclosed candle cannot be restored into warmup cache.")
        prices = (candle.open, candle.high, candle.low, candle.close)
        if any((not math.isfinite(p) or p <= 0.0) for p in prices):
            raise ValueError("Non-finite or non-positive OHLC price in cached candle.")
        if candle.high < max(candle.open, candle.close) or candle.low > min(candle.open, candle.close):
            raise ValueError("Inconsistent OHLC bounds in cached candle.")
        if candle.low > candle.high:
            raise ValueError("Inverted low/high in cached candle.")
        ts = candle.timestamp_utc
        ts_utc = ts.astimezone(timezone.utc) if ts.tzinfo else ts.replace(tzinfo=timezone.utc)
        return candle.model_copy(update={"timestamp_utc": ts_utc, "symbol": expected_symbol})

    def save_from_buffer(self, buffer: CandleRingBuffer, now_utc: Optional[datetime] = None) -> Path:
        """Atomically persists closed M15 and H1 candles from buffer alongside provenance."""
        ts_now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        m15 = [c for c in buffer.get_candles(CandleTimeframe.M15) if c.is_closed][-self.max_bars_per_tf :]
        h1 = [c for c in buffer.get_candles(CandleTimeframe.H1) if c.is_closed][-self.max_bars_per_tf :]

        payload = {
            "version": self.VERSION,
            "symbol": self.symbol,
            "provenance_source": self.expected_provenance,
            "saved_at_utc": ts_now.isoformat(),
            "m15_candles": [c.model_dump(mode="json") for c in m15],
            "h1_candles": [c.model_dump(mode="json") for c in h1],
        }
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self.cache_path.with_suffix(self.cache_path.suffix + ".tmp")
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2)
        tmp_path.replace(self.cache_path)
        return self.cache_path

    def restore_into_buffer(
        self,
        buffer: CandleRingBuffer,
        now_utc: Optional[datetime] = None,
    ) -> WarmupRestoreResult:
        """
        Validates cached sidecar file strictly and restores closed M15/H1 bars into buffer.
        Fails closed without altering buffer if validation fails.
        """
        if not self.cache_path.is_file():
            return WarmupRestoreResult(restored=False, reason="MISSING_CACHE")

        try:
            raw_text = self.cache_path.read_text(encoding="utf-8")
            payload = json.loads(raw_text)
            if not isinstance(payload, dict):
                raise ValueError("Cache root must be JSON object.")
        except Exception as exc:
            logger.warning(f"[WarmupCache] Corrupt warmup cache ignored ({self.cache_path}): {exc}")
            return WarmupRestoreResult(restored=False, reason="CORRUPT_CACHE", rejected_details=[str(exc)])

        if payload.get("version") != self.VERSION or str(payload.get("symbol", "")).upper() != self.symbol:
            return WarmupRestoreResult(restored=False, reason="INVALID_HEADER")

        cached_prov = str(payload.get("provenance_source") or "").strip()
        cached_lower = cached_prov.lower()

        if cached_lower in UNTRUSTED_CACHE_SOURCES or "mt5" in cached_lower:
            return WarmupRestoreResult(
                restored=False,
                reason="UNTRUSTED_PROVENANCE",
                provenance_source=cached_prov,
                rejected_details=[f"Untrusted warmup source '{cached_prov}' rejected."],
            )

        # Official live mode (live_massive) strictly refuses monitoring-only / replay / non-massive caches
        if self.expected_provenance == PROVENANCE_LIVE_MASSIVE:
            if cached_prov in MONITORING_ONLY_SOURCES or cached_prov != PROVENANCE_LIVE_MASSIVE:
                return WarmupRestoreResult(
                    restored=False,
                    reason="PROVENANCE_MISMATCH",
                    provenance_source=cached_prov,
                    rejected_details=[
                        f"Refusing to restore '{cached_prov}' cache into official '{self.expected_provenance}' warmup."
                    ],
                )
        elif cached_prov != self.expected_provenance:
            return WarmupRestoreResult(
                restored=False,
                reason="PROVENANCE_MISMATCH",
                provenance_source=cached_prov,
                rejected_details=[
                    f"Provider provenance mismatch: cached='{cached_prov}', active='{self.expected_provenance}'."
                ],
            )

        ref_now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        saved_raw = payload.get("saved_at_utc")
        try:
            saved_dt = datetime.fromisoformat(str(saved_raw))
            if saved_dt.tzinfo is None:
                saved_dt = saved_dt.replace(tzinfo=timezone.utc)
            saved_dt = saved_dt.astimezone(timezone.utc)
        except Exception as exc:
            return WarmupRestoreResult(restored=False, reason="CORRUPT_CACHE", rejected_details=[str(exc)])

        age_sec = (ref_now - saved_dt).total_seconds()
        if age_sec > self.max_cache_age_sec:
            return WarmupRestoreResult(
                restored=False,
                reason="STALE_CACHE",
                provenance_source=cached_prov,
                rejected_details=[f"Warmup cache age {age_sec:.1f}s exceeds limit {self.max_cache_age_sec:.1f}s."],
            )
        if age_sec < -60.0:
            return WarmupRestoreResult(
                restored=False,
                reason="CORRUPT_CACHE",
                provenance_source=cached_prov,
                rejected_details=["Warmup cache saved_at_utc is significantly in the future."],
            )

        try:
            m15_parsed, m15_dups = self._parse_candle_series(
                payload.get("m15_candles", []), CandleTimeframe.M15, ref_now
            )
            h1_parsed, h1_dups = self._parse_candle_series(
                payload.get("h1_candles", []), CandleTimeframe.H1, ref_now
            )
        except ValueError as exc:
            logger.warning(f"[WarmupCache] Rejected malformed/stale candle series: {exc}")
            msg_lower = str(exc).lower()
            code = "STALE_CACHE" if ("stale" in msg_lower and "future" not in msg_lower) else "CORRUPT_CACHE"
            return WarmupRestoreResult(
                restored=False,
                reason=code,
                provenance_source=cached_prov,
                rejected_details=[str(exc)],
            )

        m15_restored = self._append_dedup(buffer, CandleTimeframe.M15, m15_parsed)
        h1_restored = self._append_dedup(buffer, CandleTimeframe.H1, h1_parsed)

        return WarmupRestoreResult(
            restored=True,
            reason="RESTORED",
            h1_restored=h1_restored,
            m15_restored=m15_restored,
            duplicates_skipped=m15_dups + h1_dups,
            provenance_source=cached_prov,
        )

    def _parse_candle_series(
        self,
        items: object,
        tf: CandleTimeframe,
        ref_now: datetime,
    ) -> tuple[list[Candle], int]:
        if not isinstance(items, list):
            raise ValueError(f"Expected list for {tf.value} candles.")
        parsed: list[Candle] = []
        seen_ts: set[datetime] = set()
        dups = 0
        last_ts: Optional[datetime] = None

        for raw in items:
            if not isinstance(raw, dict):
                raise ValueError("Cached candle entry must be dict.")
            c = self._validate_candle_entry(raw, tf, self.symbol)
            if c.timestamp_utc > ref_now + timedelta(seconds=60):
                raise ValueError(f"Future-dated cached {tf.value} candle at {c.timestamp_utc.isoformat()}.")
            if (ref_now - c.timestamp_utc).total_seconds() > self.max_candle_age_sec + (tf.minutes * 60.0):
                raise ValueError(f"Stale cached {tf.value} candle at {c.timestamp_utc.isoformat()}.")
            if c.timestamp_utc in seen_ts:
                dups += 1
                continue
            if last_ts is not None and c.timestamp_utc < last_ts:
                raise ValueError(f"Out-of-order {tf.value} candle series.")
            seen_ts.add(c.timestamp_utc)
            parsed.append(c)
            last_ts = c.timestamp_utc
        return parsed, dups

    @staticmethod
    def _append_dedup(buffer: CandleRingBuffer, tf: CandleTimeframe, candles: list[Candle]) -> int:
        existing_ts = {c.timestamp_utc for c in buffer.get_candles(tf)}
        added = 0
        for c in candles:
            if c.timestamp_utc not in existing_ts:
                buffer.add_candle(c)
                existing_ts.add(c.timestamp_utc)
                added += 1
        return added
