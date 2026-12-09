from __future__ import annotations

import csv
import uuid
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional

from backend.backtesting.bid_ask_model import MatchedBidAskCandle
from backend.backtesting.research_candidate_d import _compute_tf_snaps
from backend.backtesting.research_candidate_e import (
    H1SwingContext,
    build_candidate_e_register,
    evaluate_candidate_e_signal,
)
from backend.core.events import event_bus
from backend.core.logger import logger
from backend.core.types import Candle, CandleTimeframe, FeedStatus, PriceQuote
from backend.macro.news_filter import EconomicNewsFilter
from backend.market_data.buffer import CandleRingBuffer
from backend.market_data.feed_monitor import FeedMonitor
from backend.strategy.engine import SignalGeneratedEvent
from backend.strategy.schemas import SignalDecision, SignalDirection

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent


def build_frozen_e4_d1_ema200_spec():
    """Frozen E4_PLUS_D1_EMA200 configuration from 2017-2025 + 2026 OOS audit."""
    e4_base = next(
        v for v in build_candidate_e_register()
        if v.variant_id == "E4_H4_DONCHIAN_RECLAIM_TRAIL"
    )
    return replace(e4_base, variant_id="E4_PLUS_D1_EMA200", require_d1_align=True)


FROZEN_E4_D1_EMA200_SPEC = build_frozen_e4_d1_ema200_spec()


def build_frozen_phase_c_e4_trail_25x_spec():
    """
    Promoted Phase C winner `C2_E4_TRAIL_25X`: E4_PLUS_D1_EMA200 with 2.5x H1 ATR trail
    after 1R breakeven (DSR k=6 = 0.965 >= 0.95, BH-FDR q = 0.0439 <= 0.05 on 2017-2025;
    +$538.07 / NPF 2.99 / DD 1.37% on isolated 2026 OOS).
    """
    return replace(
        FROZEN_E4_D1_EMA200_SPEC,
        variant_id="C2_E4_TRAIL_25X",
        trail_atr_mult=2.5,
    )


FROZEN_C2_E4_TRAIL_25X_SPEC = build_frozen_phase_c_e4_trail_25x_spec()


def resolve_e4_family_spec(strategy_name: Optional[str]):
    """Resolves E4-family strategy CLI/config selector to its frozen CandidateESpec."""
    norm = (strategy_name or "").strip().lower()
    if norm in {"e4_d1_ema200", "e4_plus_d1_ema200"}:
        return FROZEN_E4_D1_EMA200_SPEC
    if norm in {"c2_e4_trail_25x", "phase_c_e4_trail_25x", "e4_trail_25x"}:
        return FROZEN_C2_E4_TRAIL_25X_SPEC
    return None


def load_d1_bars_from_local_csvs(
    before_date_utc: Optional[str] = None,
    max_days: int = 260,
    project_root: Path = PROJECT_ROOT,
) -> list[SimpleNamespace]:
    """
    Aggregates strictly completed daily (D1) BID bars from local canonical Dukascopy M1 CSVs
    for D1 EMA200 warmup without touching or contaminating live observation metrics.
    """
    cutoff = before_date_utc or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    candidate_csvs = [
        project_root / "data/historical/dukascopy_2025/normalized_csv/annual/xauusd_m1_bid_20250101_20251231.csv",
        project_root / "data/historical/dukascopy_2026/normalized_csv/ytd_2026/xauusd_m1_bid_20260101_20261201.csv",
        project_root / "data/historical/dukascopy_2026/normalized_csv/annual_2026/xauusd_m1_bid_20260101_20261231.csv",
    ]
    daily_agg: dict[str, dict[str, float | int]] = {}
    seen_files: set[Path] = set()
    for path in candidate_csvs:
        resolved = path.resolve()
        if resolved in seen_files or not path.is_file():
            continue
        seen_files.add(resolved)
        # Prefer ytd_2026 over annual_2026 if both exist; skip annual_2026 if ytd_2026 loaded
        if path.parent.name == "annual_2026" and any(p.parent.name == "ytd_2026" for p in seen_files if p != resolved):
            continue
        with open(path, "r", encoding="utf-8", newline="") as f:
            reader = csv.DictReader(f)
            for row in reader:
                ts_raw = row.get("timestamp_utc") or row.get("timestamp") or ""
                if len(ts_raw) < 10:
                    continue
                d_str = ts_raw[:10]
                if d_str >= cutoff:
                    continue
                try:
                    hi = float(row["high"])
                    lo = float(row["low"])
                    cl = float(row["close"])
                except (KeyError, TypeError, ValueError):
                    continue
                cur = daily_agg.get(d_str)
                if cur is None:
                    daily_agg[d_str] = {"high": hi, "low": lo, "close": cl, "count": 1}
                else:
                    if hi > cur["high"]:
                        cur["high"] = hi
                    if lo < cur["low"]:
                        cur["low"] = lo
                    cur["close"] = cl
                    cur["count"] = int(cur["count"]) + 1

    bars: list[SimpleNamespace] = []
    for d_str in sorted(daily_agg.keys()):
        entry = daily_agg[d_str]
        if int(entry["count"]) >= 600:
            bars.append(
                SimpleNamespace(
                    date_utc=d_str,
                    high=float(entry["high"]),
                    low=float(entry["low"]),
                    close=float(entry["close"]),
                )
            )
    return bars[-max_days:]


class E4D1EMA200SignalCoordinator:
    """
    Paper/Demo Signal Coordinator for frozen E4_PLUS_D1_EMA200.
    Evaluates strictly on completed H1 candles without changing strategy rules.
    """

    def __init__(
        self,
        buffer: CandleRingBuffer,
        feed_monitor: FeedMonitor,
        symbol: str = "XAUUSD",
        require_warmup: bool = True,
        min_warmup_bars: int = 200,
        news_filter: Optional[EconomicNewsFilter] = None,
        spec: Optional[Any] = None,
    ) -> None:
        self.buffer = buffer
        self.feed_monitor = feed_monitor
        self.symbol = symbol
        self.require_warmup = require_warmup
        self.min_warmup_bars = min_warmup_bars
        self.news_filter = news_filter
        self.spec = spec or FROZEN_E4_D1_EMA200_SPEC

        self._h4_bars: list[Candle] = []
        self._last_h4_ts: Optional[datetime] = None
        self._d1_bars: list[Any] = []
        self._d1_date: Optional[str] = None
        self._d1_high: float = 0.0
        self._d1_low: float = 0.0
        self._d1_close: float = 0.0
        self._d1_count: int = 0
        self._last_htf_h1_ts: Optional[datetime] = None
        self._last_evaluated_h1_ts: Optional[datetime] = None
        self.last_decision: Optional[SignalDecision] = None

    def seed_htf_history(
        self,
        h1_bars: Optional[list[Candle]] = None,
        d1_bars: Optional[list[Any]] = None,
        now_utc: Optional[datetime] = None,
    ) -> dict[str, int]:
        """
        Seeds completed historical H4 and D1 bars prior to live H1 bar evaluation
        so H4 EMA50 and D1 EMA200 are warmed up immediately on daemon start.
        """
        ref_now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        today_str = ref_now.strftime("%Y-%m-%d")
        current_h4_hour = (ref_now.hour // 4) * 4
        current_h4_bucket = ref_now.replace(hour=current_h4_hour, minute=0, second=0, microsecond=0)

        h1_source = list(h1_bars if h1_bars is not None else self.buffer.get_candles(CandleTimeframe.H1))
        h1_source.sort(key=lambda c: c.timestamp_utc)

        # 1. Reconstruct strictly completed H4 buckets (< current_h4_bucket)
        h4_buckets: dict[datetime, list[Candle]] = {}
        for c in h1_source:
            if not c.is_closed:
                continue
            ts = c.timestamp_utc.astimezone(timezone.utc) if c.timestamp_utc.tzinfo else c.timestamp_utc.replace(tzinfo=timezone.utc)
            b_ts = ts.replace(hour=(ts.hour // 4) * 4, minute=0, second=0, microsecond=0)
            if b_ts < current_h4_bucket:
                h4_buckets.setdefault(b_ts, []).append(c)

        existing_h4_by_ts: dict[datetime, Candle] = {
            (c.timestamp_utc.astimezone(timezone.utc) if c.timestamp_utc.tzinfo else c.timestamp_utc.replace(tzinfo=timezone.utc)): c
            for c in self._h4_bars
        }
        for b_ts in sorted(h4_buckets.keys()):
            in_bucket = h4_buckets[b_ts]
            if b_ts not in existing_h4_by_ts and in_bucket:
                existing_h4_by_ts[b_ts] = Candle(
                    symbol=self.symbol,
                    timeframe=CandleTimeframe.H4,
                    timestamp_utc=b_ts,
                    open=in_bucket[0].open,
                    high=max(c.high for c in in_bucket),
                    low=min(c.low for c in in_bucket),
                    close=in_bucket[-1].close,
                    volume=sum(c.volume for c in in_bucket),
                    is_closed=True,
                )
        self._h4_bars = [existing_h4_by_ts[k] for k in sorted(existing_h4_by_ts.keys())][-300:]
        self._last_h4_ts = current_h4_bucket

        # 2. Seed completed D1 bars (< today_str)
        merged_d1: dict[str, SimpleNamespace] = {}
        for idx, b in enumerate(self._d1_bars):
            d_key = getattr(b, "date_utc", None) or f"0000-{idx:05d}"
            merged_d1[d_key] = SimpleNamespace(
                date_utc=d_key,
                high=float(b.high),
                low=float(b.low),
                close=float(b.close),
            )
        if d1_bars:
            for idx, b in enumerate(d1_bars):
                d_key = getattr(b, "date_utc", None)
                if d_key is None and getattr(b, "timestamp_utc", None) is not None:
                    d_key = b.timestamp_utc.astimezone(timezone.utc).strftime("%Y-%m-%d")
                if d_key is None:
                    d_key = f"0001-{idx:05d}"
                if d_key >= today_str:
                    continue
                merged_d1[d_key] = SimpleNamespace(
                    date_utc=d_key,
                    high=float(b.high),
                    low=float(b.low),
                    close=float(b.close),
                )

        # Also aggregate any closed prior-day H1 bars from buffer into D1 if not already present
        h1_by_day: dict[str, list[Candle]] = {}
        for c in h1_source:
            if not c.is_closed:
                continue
            ts = c.timestamp_utc.astimezone(timezone.utc) if c.timestamp_utc.tzinfo else c.timestamp_utc.replace(tzinfo=timezone.utc)
            d_str = ts.strftime("%Y-%m-%d")
            if d_str < today_str:
                h1_by_day.setdefault(d_str, []).append(c)
            elif d_str == today_str:
                if self._d1_date != today_str:
                    self._d1_date = today_str
                    self._d1_high = c.high
                    self._d1_low = c.low
                    self._d1_close = c.close
                    self._d1_count = 1
                else:
                    self._d1_high = max(self._d1_high, c.high)
                    self._d1_low = min(self._d1_low, c.low)
                    self._d1_close = c.close
                    self._d1_count += 1
        for d_str in sorted(h1_by_day.keys()):
            bars_day = h1_by_day[d_str]
            if d_str not in merged_d1 and len(bars_day) >= 10:
                merged_d1[d_str] = SimpleNamespace(
                    date_utc=d_str,
                    high=max(c.high for c in bars_day),
                    low=min(c.low for c in bars_day),
                    close=bars_day[-1].close,
                )

        self._d1_bars = [merged_d1[k] for k in sorted(merged_d1.keys())][-300:]
        return {"h4_bars": len(self._h4_bars), "d1_bars": len(self._d1_bars)}

    def _update_htf_state(self, h1_candle: Candle, quote: Optional[PriceQuote]) -> None:
        ts = h1_candle.timestamp_utc.astimezone(timezone.utc)
        if self._last_htf_h1_ts == ts:
            return
        self._last_htf_h1_ts = ts
        d_str = ts.strftime("%Y-%m-%d")

        # Update daily tracker on new UTC day (matches backtest >=600 M1 / >=10 H1 rule)
        if self._d1_date is None:
            self._d1_date = d_str
            self._d1_high = h1_candle.high
            self._d1_low = h1_candle.low
            self._d1_close = h1_candle.close
            self._d1_count = 1
        elif d_str != self._d1_date:
            if self._d1_count >= 10:
                self._d1_bars.append(
                    SimpleNamespace(
                        date_utc=self._d1_date,
                        high=self._d1_high,
                        low=self._d1_low,
                        close=self._d1_close,
                    )
                )
                if len(self._d1_bars) > 300:
                    self._d1_bars = self._d1_bars[-300:]
            self._d1_date = d_str
            self._d1_high = h1_candle.high
            self._d1_low = h1_candle.low
            self._d1_close = h1_candle.close
            self._d1_count = 1
        else:
            if h1_candle.high > self._d1_high:
                self._d1_high = h1_candle.high
            if h1_candle.low < self._d1_low:
                self._d1_low = h1_candle.low
            self._d1_close = h1_candle.close
            self._d1_count += 1

        # Build completed H4 candles in 4-hour UTC buckets (00, 04, 08, 12, 16, 20)
        h4_bucket_hour = (ts.hour // 4) * 4
        bucket_ts = ts.replace(hour=h4_bucket_hour, minute=0, second=0, microsecond=0)
        if self._last_h4_ts is None:
            self._last_h4_ts = bucket_ts
        elif bucket_ts != self._last_h4_ts:
            h1_list = self.buffer.get_candles(CandleTimeframe.H1)[-24:]
            in_bucket = [
                c for c in h1_list
                if self._last_h4_ts <= c.timestamp_utc.astimezone(timezone.utc) < bucket_ts
            ]
            if in_bucket:
                self._h4_bars.append(
                    Candle(
                        symbol=self.symbol,
                        timeframe=CandleTimeframe.H4,
                        timestamp_utc=self._last_h4_ts,
                        open=in_bucket[0].open,
                        high=max(c.high for c in in_bucket),
                        low=min(c.low for c in in_bucket),
                        close=in_bucket[-1].close,
                        volume=sum(c.volume for c in in_bucket),
                    )
                )
                if len(self._h4_bars) > 300:
                    self._h4_bars = self._h4_bars[-300:]
            self._last_h4_ts = bucket_ts

    async def evaluate_on_h1_candle(
        self,
        h1_candle: Optional[Candle] = None,
        current_time_utc: Optional[datetime] = None,
        force_recheck: bool = False,
    ) -> SignalDecision:
        now_utc = (current_time_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        h1_bars = self.buffer.get_candles(CandleTimeframe.H1)[-260:]
        target_h1 = h1_candle or (h1_bars[-1] if h1_bars else None)
        quote = self.feed_monitor.last_valid_quote
        feed_status = quote.feed_status if quote is not None else FeedStatus.DISCONNECTED

        if target_h1 is not None:
            self._update_htf_state(target_h1, quote)

        rejections: list[str] = []
        if target_h1 is None:
            rejections.append("NO_H1_CANDLE")
        elif not force_recheck and self._last_evaluated_h1_ts == target_h1.timestamp_utc:
            rejections.append("DUPLICATE_H1_BAR")

        if quote is None or feed_status != FeedStatus.ONLINE or quote.is_stale:
            rejections.append("FEED_NOT_ONLINE_OR_STALE")

        if self.require_warmup:
            if len(h1_bars) < self.min_warmup_bars:
                rejections.append(f"INSUFFICIENT_H1_WARMUP:{len(h1_bars)}/{self.min_warmup_bars}")
            if self.spec.require_h4_align and len(self._h4_bars) < 50:
                rejections.append(f"INSUFFICIENT_H4_WARMUP:{len(self._h4_bars)}/50")
            if self.spec.require_d1_align and len(self._d1_bars) < 200:
                rejections.append(f"INSUFFICIENT_D1_WARMUP:{len(self._d1_bars)}/200")

        news_decision = None
        if self.news_filter is not None:
            news_decision = self.news_filter.evaluate(now_utc)
            if not news_decision.can_open_new_trade:
                rejections.append(f"MACRO_NEWS_BLOCKED:{news_decision.reason}")

        direction = SignalDirection.NO_TRADE
        entry_px: Optional[float] = None
        sl_px: Optional[float] = None
        tp_px: Optional[float] = None
        atr_h1: Optional[float] = None
        be_trigger_dist: Optional[float] = None
        trail_dist: Optional[float] = None

        if not rejections and target_h1 is not None and quote is not None:
            self._last_evaluated_h1_ts = target_h1.timestamp_utc
            prev_h1 = h1_bars[-2] if len(h1_bars) >= 2 else None
            prior_20 = h1_bars[-21:-1] if len(h1_bars) >= 21 else h1_bars[:-1]
            rec_hi = max((b.high for b in prior_20), default=target_h1.high)
            rec_lo = min((b.low for b in prior_20), default=target_h1.low)

            h1_snaps = _compute_tf_snaps(h1_bars)
            h4_snaps = _compute_tf_snaps(self._h4_bars) if self._h4_bars else []
            d1_snaps = _compute_tf_snaps(self._d1_bars) if self._d1_bars else []

            snap_h1 = h1_snaps[-1] if h1_snaps else None
            prev_snap_h1 = h1_snaps[-2] if len(h1_snaps) >= 2 else None
            snap_h4 = h4_snaps[-1] if h4_snaps else None
            raw_d1 = d1_snaps[-1] if d1_snaps else None
            snap_d1 = replace(raw_d1, ema_20=raw_d1.ema_200) if raw_d1 is not None else None
            atr_h1 = getattr(snap_h1, "atr_14", None)

            ctx = H1SwingContext(
                h1_bar=target_h1,
                prev_h1_bar=prev_h1,
                h1_recent_high_20=rec_hi,
                h1_recent_low_20=rec_lo,
                snap_h1=snap_h1,
                prev_snap_h1=prev_snap_h1,
                snap_h4=snap_h4,
                snap_d1=snap_d1,
            )

            spread_usd = max(0.0, float(quote.ask - quote.bid))
            spread_pts = spread_usd * 100.0
            synthetic_ask_candle = Candle(
                symbol=target_h1.symbol,
                timeframe=target_h1.timeframe,
                timestamp_utc=target_h1.timestamp_utc,
                open=target_h1.open + spread_usd,
                high=target_h1.high + spread_usd,
                low=target_h1.low + spread_usd,
                close=target_h1.close + spread_usd,
                volume=target_h1.volume,
            )
            pair = MatchedBidAskCandle(
                timestamp_utc=target_h1.timestamp_utc,
                bid=target_h1,
                ask=synthetic_ask_candle,
                spread_open_usd=spread_usd,
                spread_close_usd=spread_usd,
                spread_open_points=spread_pts,
                spread_close_points=spread_pts,
            )

            sig_dir, sig_sl, sig_tp, eval_atr = evaluate_candidate_e_signal(
                self.spec,
                target_h1.timestamp_utc.astimezone(timezone.utc),
                pair,
                ctx,
            )
            if eval_atr is not None:
                atr_h1 = eval_atr

            if sig_dir != SignalDirection.NO_TRADE and sig_sl is not None and sig_tp is not None and atr_h1 is not None:
                direction = sig_dir
                entry_px = round(quote.ask, 2) if sig_dir == SignalDirection.BUY else round(quote.bid, 2)
                sl_px = sig_sl
                tp_px = sig_tp
                be_trigger_dist = round(self.spec.sl_atr_mult * atr_h1, 2)
                trail_dist = round(self.spec.trail_atr_mult * atr_h1, 2)
            else:
                no_setup = (
                    "E4_D1_EMA200_NO_SETUP"
                    if self.spec.variant_id == "E4_PLUS_D1_EMA200"
                    else f"{self.spec.variant_id}_NO_SETUP"
                )
                rejections.append(no_setup)

        h1_ts = target_h1.timestamp_utc if target_h1 is not None else now_utc
        idem_prefix = "E4_D1_EMA200" if self.spec.variant_id == "E4_PLUS_D1_EMA200" else self.spec.variant_id
        idem_key = f"{idem_prefix}:{self.symbol}:{h1_ts.isoformat()}"
        decision = SignalDecision(
            decision_id=str(uuid.uuid4()),
            timestamp_utc=now_utc,
            trace_id=str(uuid.uuid4()),
            symbol=self.symbol,
            final_direction=direction,
            candidate_direction=direction,
            h1_candle_timestamp_utc=h1_ts,
            feed_status=feed_status,
            news_filter_decision=news_decision,
            indicators_snapshot={
                "strategy": self.spec.variant_id,
                "h4_bars_count": len(self._h4_bars),
                "d1_bars_count": len(self._d1_bars),
                "h1_atr_14": atr_h1,
                "exit_mode": self.spec.exit_mode,
            },
            deterministic_rules=[],
            suggested_entry_price=entry_px,
            suggested_sl_price=sl_px,
            suggested_tp_price=tp_px,
            atr_14_m5=atr_h1,
            breakeven_trigger_distance=be_trigger_dist,
            trail_distance=trail_dist,
            rejection_reasons=rejections,
            idempotency_key=idem_key,
        )
        self.last_decision = decision
        await event_bus.publish(SignalGeneratedEvent(decision=decision))
        return decision
