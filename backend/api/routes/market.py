"""
Market Snapshot, Multi-Timeframe Candles & Candidate C Strategy Signal Routes.
Project: XAUUSD AI TRADER v2.1 (Phase B2)
Mode: STRICT PAPER / SIMULATION ONLY

INVARIANTS:
1. NEVER fabricate BID/ASK prices, midpoint quotes, or synthetic candles.
2. When no live feed is connected, explicitly report DISCONNECTED / DATA UNAVAILABLE.
3. Preserve raw non-clamped quote age / latency values (negative values remain intact).
4. Candidate C strategy output comes strictly from backend CandidateCSignalCoordinator / HTFRulesEngine.
5. Zero Gemini or LLM-based trading decisions.
"""
import csv
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, Depends, Query, HTTPException, status

from backend.core.logger import logger
from backend.core.types import Candle, CandleTimeframe, FeedStatus
from backend.indicators.calculator import IndicatorCalculator
from backend.strategy.candidate_c_coordinator import CANDIDATE_C_FROZEN_CONFIG
from backend.strategy.e4_d1_ema200_coordinator import E4D1EMA200SignalCoordinator
from backend.strategy.schemas import SignalDirection
from backend.backtesting.historical_aggregator import HistoricalCandleAggregator
from backend.api.dependencies import SystemStateContainer, get_system_container

router = APIRouter(prefix="/api", tags=["Market & Strategy"])

# Cached tail-aggregated historical candles keyed by (path_str, mtime, timeframe)
_HISTORICAL_CANDLE_CACHE: dict[tuple[str, float, str], list[dict[str, Any]]] = {}

# Preferred historical BID CSV path (genuine Dukascopy 2025 2-decimal BID M1 candles)
_PREFERRED_HIST_PATHS = [
    Path("data/historical/dukascopy_2025/normalized_csv/display/xauusd_m1_bid_2025_display_2dec.csv"),
    Path("data/historical/xauusd_m1_sample_15000.csv"),
    Path("data/historical/xauusd_m1_sample_1200.csv"),
]


def _resolve_historical_csv(datasets_dir: Optional[Path] = None) -> Optional[Path]:
    """Finds the best authorized historical M1 dataset on disk without fabrication."""
    if datasets_dir is not None:
        if datasets_dir.is_dir():
            for name in ("xauusd_m1_bid_2025_display_2dec.csv", "xauusd_m1_sample_15000.csv", "xauusd_m1_sample_1200.csv"):
                cand = datasets_dir / name
                if cand.is_file():
                    return cand
            csvs = sorted(datasets_dir.glob("*.csv"))
            if csvs:
                return csvs[0]
        return None

    for p in _PREFERRED_HIST_PATHS:
        if p.is_file():
            return p
    return None


def _load_tail_m1_candles(csv_path: Path, max_m1_rows: int = 45000) -> list[Candle]:
    """Reads up to the last `max_m1_rows` M1 candles from a genuine CSV file."""
    tail_lines: deque[str] = deque(maxlen=max_m1_rows)
    header: Optional[str] = None
    with open(csv_path, "r", encoding="utf-8", errors="ignore") as f:
        header = f.readline().strip()
        for line in f:
            stripped = line.strip()
            if stripped:
                tail_lines.append(stripped)

    if not header or not tail_lines:
        return []

    cols = [c.strip().lower() for c in header.split(",")]
    reader = csv.DictReader(tail_lines, fieldnames=cols)
    candles: list[Candle] = []
    for row in reader:
        try:
            ts_raw = (row.get("timestamp") or row.get("timestamp_utc") or "").strip()
            if not ts_raw:
                continue
            dt = datetime.fromisoformat(ts_raw.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            candles.append(
                Candle(
                    symbol="XAUUSD",
                    timeframe=CandleTimeframe.M1,
                    timestamp_utc=dt.astimezone(timezone.utc),
                    open=float(row["open"]),
                    high=float(row["high"]),
                    low=float(row["low"]),
                    close=float(row["close"]),
                    volume=float(row.get("volume") or 0.0),
                    is_closed=True,
                    tick_count=0,
                )
            )
        except Exception:
            continue
    return candles


def _get_historical_candles_cached(csv_path: Path, timeframe: CandleTimeframe) -> list[dict[str, Any]]:
    """Aggregates tail M1 CSV rows into M1/M5/M15/H1/H4 cleanly using HistoricalCandleAggregator."""
    mtime = csv_path.stat().st_mtime
    cache_key = (str(csv_path.resolve()), mtime, timeframe.value)
    if cache_key in _HISTORICAL_CANDLE_CACHE:
        return _HISTORICAL_CANDLE_CACHE[cache_key]

    m1_candles = _load_tail_m1_candles(csv_path)
    if not m1_candles:
        return []

    def _serialize(c: Candle) -> dict[str, Any]:
        return {
            "timestamp_utc": c.timestamp_utc.isoformat(),
            "open": round(c.open, 2),
            "high": round(c.high, 2),
            "low": round(c.low, 2),
            "close": round(c.close, 2),
            "volume": round(c.volume, 4),
            "timeframe": c.timeframe.value,
        }

    if timeframe == CandleTimeframe.M1:
        serialized = [_serialize(c) for c in m1_candles]
        _HISTORICAL_CANDLE_CACHE[cache_key] = serialized
        return serialized

    aggregator = HistoricalCandleAggregator(symbol="XAUUSD")
    target_candles: list[Candle] = []
    for m1 in m1_candles:
        completed = aggregator.process_m1(m1)
        for c in completed:
            if c.timeframe == timeframe:
                target_candles.append(c)

    serialized = [_serialize(c) for c in target_candles]
    _HISTORICAL_CANDLE_CACHE[cache_key] = serialized
    return serialized


def _build_m5_from_live_m1(m1_candles: list[Candle]) -> list[Candle]:
    """Aggregates live M1 buffer bars into zero-lookahead M5 bars."""
    if not m1_candles:
        return []
    agg = HistoricalCandleAggregator(symbol="XAUUSD")
    m5_bars: list[Candle] = []
    for m1 in m1_candles:
        for c in agg.process_m1(m1):
            if c.timeframe == CandleTimeframe.M5:
                m5_bars.append(c)
    return m5_bars


def _build_h4_from_live_h1_or_m1(h1_candles: list[Candle], m1_candles: list[Candle]) -> list[Candle]:
    """
    Aggregates completed H1 buffer bars (or M1 fallback) into strictly closed
    4-hour UTC-aligned H4 bars (00, 04, 08, 12, 16, 20 UTC), skipping the active partial H4 bucket.
    """
    if h1_candles:
        now_utc = datetime.now(timezone.utc)
        current_h4_bucket = now_utc.replace(hour=(now_utc.hour // 4) * 4, minute=0, second=0, microsecond=0)
        buckets: dict[datetime, list[Candle]] = {}
        for c in h1_candles:
            if not c.is_closed:
                continue
            ts = c.timestamp_utc.astimezone(timezone.utc) if c.timestamp_utc.tzinfo else c.timestamp_utc.replace(tzinfo=timezone.utc)
            b_ts = ts.replace(hour=(ts.hour // 4) * 4, minute=0, second=0, microsecond=0)
            if b_ts < current_h4_bucket:
                buckets.setdefault(b_ts, []).append(c)
        h4_bars: list[Candle] = []
        for b_ts in sorted(buckets.keys()):
            in_bucket = sorted(buckets[b_ts], key=lambda x: x.timestamp_utc)
            # Require at least 3 closed H1 bars (allows 20:00-23:59 daily rollover bucket cleanly)
            if len(in_bucket) >= 3:
                h4_bars.append(
                    Candle(
                        symbol=in_bucket[0].symbol,
                        timeframe=CandleTimeframe.H4,
                        timestamp_utc=b_ts,
                        open=in_bucket[0].open,
                        high=max(x.high for x in in_bucket),
                        low=min(x.low for x in in_bucket),
                        close=in_bucket[-1].close,
                        volume=sum(x.volume for x in in_bucket),
                        is_closed=True,
                        tick_count=sum(x.tick_count for x in in_bucket),
                    )
                )
        if h4_bars:
            return h4_bars
    return _build_h4_from_live_m1(m1_candles)


def _build_h4_from_live_m1(m1_candles: list[Candle]) -> list[Candle]:
    """Aggregates live M1 buffer bars into zero-lookahead H4 bars if available."""
    if not m1_candles:
        return []
    agg = HistoricalCandleAggregator(symbol="XAUUSD")
    h4_bars: list[Candle] = []
    for m1 in m1_candles:
        for c in agg.process_m1(m1):
            if c.timeframe == CandleTimeframe.H4:
                h4_bars.append(c)
    return h4_bars


@router.get("/market/snapshot")
async def get_market_snapshot(
    container: SystemStateContainer = Depends(get_system_container)
) -> dict[str, Any]:
    """
    Returns live XAUUSD market quote telemetry.
    Never fabricates BID/ASK prices or midpoint values.
    Preserves negative raw quote age / latency measurements without clamping.
    """
    now_utc = datetime.now(timezone.utc)
    fm = container.feed_monitor
    provider = container.market_provider

    feed_status = fm.status.value if fm is not None else FeedStatus.DISCONNECTED.value
    quote = getattr(fm, "_last_quote", None) or (fm.last_valid_quote if fm else None)

    provider_telemetry: dict[str, Any] = {}
    if provider is not None and hasattr(provider, "get_telemetry_summary"):
        try:
            provider_telemetry = provider.get_telemetry_summary()
        except Exception:
            provider_telemetry = {}

    if quote is None:
        return {
            "symbol": container.spec.symbol,
            "data_available": False,
            "feed_status": feed_status,
            "status_label": "DISCONNECTED / DATA UNAVAILABLE" if feed_status == "DISCONNECTED" else feed_status,
            "bid": None,
            "ask": None,
            "spread_points": None,
            "source_timestamp_utc": None,
            "received_timestamp_utc": None,
            "quote_age_ms": None,
            "ingest_latency_ms": None,
            "is_stale": True,
            "quote_frequency_hz": provider_telemetry.get("effective_frequency_hz"),
            "provenance": getattr(provider, "PROVENANCE_SOURCE", None),
            "provider_name": container.provider_name,
            "is_indicative_spot": getattr(provider, "PROVENANCE_SOURCE", None)
            in ("SIFTINGIO_INDICATIVE_SPOT", "MT5_READ_ONLY_TICK_FEED"),
            "spread_gate_points": fm.max_allowed_spread_points if fm else 80.0,
            "stale_threshold_ms": fm.max_latency_ms if fm else 3000,
            "timestamp_utc": now_utc.isoformat(),
        }

    # Preserve exact raw non-clamped latencies (may be negative if host clock lags UTC)
    quote_age_ms = round((now_utc.timestamp() - quote.provider_timestamp_utc.timestamp()) * 1000.0, 2)
    ingest_latency_ms = round((quote.timestamp_utc.timestamp() - quote.provider_timestamp_utc.timestamp()) * 1000.0, 2)
    stale_threshold_ms = fm.max_latency_ms if fm else 3000
    is_stale_now = bool(quote.is_stale or (quote_age_ms > stale_threshold_ms))
    effective_status = FeedStatus.STALE.value if (feed_status == FeedStatus.ONLINE.value and is_stale_now) else feed_status

    return {
        "symbol": quote.symbol,
        "data_available": True,
        "feed_status": effective_status,
        "status_label": effective_status,
        "bid": quote.bid,
        "ask": quote.ask,
        "spread_points": quote.spread_points,
        "source_timestamp_utc": quote.provider_timestamp_utc.isoformat(),
        "received_timestamp_utc": quote.timestamp_utc.isoformat(),
        "quote_age_ms": quote_age_ms,
        "ingest_latency_ms": ingest_latency_ms,
        "is_stale": is_stale_now,
        "quote_frequency_hz": provider_telemetry.get("effective_frequency_hz"),
        "provenance": quote.source,
        "provider_name": container.provider_name,
        "is_indicative_spot": quote.source in ("SIFTINGIO_INDICATIVE_SPOT", "MT5_READ_ONLY_TICK_FEED"),
        "spread_gate_points": fm.max_allowed_spread_points if fm else 80.0,
        "stale_threshold_ms": stale_threshold_ms,
        "bid_size": getattr(provider, "last_bid_size", None) if provider else None,
        "ask_size": getattr(provider, "last_ask_size", None) if provider else None,
        "timestamp_utc": now_utc.isoformat(),
    }


@router.get("/market/candles")
async def get_market_candles(
    timeframe: str = Query(default="M15"),
    limit: int = Query(default=150, ge=10, le=500),
    source: str = Query(default="auto", pattern="^(auto|live|historical)$"),
    container: SystemStateContainer = Depends(get_system_container),
) -> dict[str, Any]:
    """
    Returns genuine OHLC candles for interactive charting (M1, M5, M15, H1, H4).
    Also returns active position SL/TP markers and signal markers when available.
    """
    tf_key = timeframe.strip().upper()
    try:
        tf_enum = CandleTimeframe(tf_key)
        if tf_enum == CandleTimeframe.D1:
            raise ValueError("Use M1, M5, M15, H1, or H4")
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported timeframe '{timeframe}'. Supported: M1, M5, M15, H1, H4.",
        )

    candles_out: list[dict[str, Any]] = []
    data_source = "UNAVAILABLE"
    is_live_data = False
    dataset_name: Optional[str] = None

    # 1. Check Live Buffer first when requested
    if source in ("auto", "live") and container.candle_buffer is not None:
        if tf_enum == CandleTimeframe.H4:
            live_list = _build_h4_from_live_h1_or_m1(
                container.candle_buffer.get_candles(CandleTimeframe.H1),
                container.candle_buffer.get_candles(CandleTimeframe.M1),
            )
        elif tf_enum == CandleTimeframe.M5:
            live_m5 = container.candle_buffer.get_candles(CandleTimeframe.M5)
            if len(live_m5) < limit:
                m5_from_m1 = _build_m5_from_live_m1(container.candle_buffer.get_candles(CandleTimeframe.M1))
                by_ts = {c.timestamp_utc.astimezone(timezone.utc): c for c in m5_from_m1}
                for c in live_m5:
                    by_ts[c.timestamp_utc.astimezone(timezone.utc)] = c
                live_list = [by_ts[k] for k in sorted(by_ts.keys())]
            else:
                live_list = live_m5
        else:
            live_list = container.candle_buffer.get_candles(tf_enum)
        if live_list:
            sliced = live_list[-limit:]
            candles_out = [
                {
                    "timestamp_utc": c.timestamp_utc.isoformat(),
                    "open": round(c.open, 2),
                    "high": round(c.high, 2),
                    "low": round(c.low, 2),
                    "close": round(c.close, 2),
                    "volume": round(c.volume, 4),
                    "timeframe": tf_enum.value,
                }
                for c in sliced
            ]
            data_source = "LIVE_BUFFER"
            is_live_data = True

    # 2. Fallback to genuine Historical CSV if requested or live buffer empty
    if not candles_out and source in ("auto", "historical"):
        import os
        custom_dir = os.environ.get("HISTORICAL_DATASETS_DIR")
        hist_csv = _resolve_historical_csv(Path(custom_dir) if custom_dir else None)
        if hist_csv is not None:
            hist_list = _get_historical_candles_cached(hist_csv, tf_enum)
            if hist_list:
                candles_out = hist_list[-limit:]
                data_source = "HISTORICAL_DATASET"
                is_live_data = False
                dataset_name = hist_csv.name

    # 3. Active position markers (for chart SL/TP/Entry lines)
    active_pos = container.paper_broker.active_position
    if active_pos is None:
        try:
            active_pos = await container.repo.get_open_paper_position(container.spec.symbol)
        except Exception:
            active_pos = None

    position_markers = None
    if active_pos:
        position_markers = {
            "position_id": active_pos.position_id,
            "direction": active_pos.direction,
            "entry_price": active_pos.entry_price,
            "sl_price": active_pos.sl_price,
            "tp_price": active_pos.tp_price,
            "opened_at_utc": active_pos.opened_at_utc.isoformat(),
        }

    # 4. Persisted strategy signal markers matching window
    signal_markers: list[dict[str, Any]] = []
    try:
        recent_signals = await container.repo.get_signal_history(limit=50, offset=0)
        for s in recent_signals:
            if s["final_direction"] in ("BUY", "SELL"):
                p = s.get("payload", {})
                signal_markers.append({
                    "decision_id": s["decision_id"],
                    "timestamp_utc": s["timestamp_utc"],
                    "direction": s["final_direction"],
                    "entry_price": p.get("suggested_entry_price"),
                    "sl_price": p.get("suggested_sl_price"),
                    "tp_price": p.get("suggested_tp_price"),
                })
    except Exception:
        pass

    return {
        "symbol": container.spec.symbol,
        "timeframe": tf_enum.value,
        "data_available": len(candles_out) > 0,
        "data_source": data_source,
        "is_live_data": is_live_data,
        "dataset_name": dataset_name,
        "count": len(candles_out),
        "candles": candles_out,
        "position_markers": position_markers,
        "signal_markers": signal_markers,
        "message": None if candles_out else f"DATA UNAVAILABLE: No {tf_enum.value} candles available for source='{source}'.",
    }


@router.get("/strategy/status")
async def get_strategy_status(
    container: SystemStateContainer = Depends(get_system_container),
) -> dict[str, Any]:
    """
    Returns live Candidate C strategy telemetry strictly from backend CandidateCSignalCoordinator
    and IndicatorCalculator. Never invokes Gemini or an alternate frontend strategy.
    """
    now_utc = datetime.now(timezone.utc)
    cfg = CANDIDATE_C_FROZEN_CONFIG
    fm = container.feed_monitor
    buf = container.candle_buffer
    coord = container.strategy_coordinator
    is_e4 = isinstance(coord, E4D1EMA200SignalCoordinator)
    strat_label = coord.spec.variant_id if is_e4 else "Candidate C"

    h1_bars = buf.count(CandleTimeframe.H1) if buf else 0
    m15_bars = buf.count(CandleTimeframe.M15) if buf else 0
    m1_bars = buf.count(CandleTimeframe.M1) if buf else 0
    h4_bars = len(getattr(coord, "_h4_bars", [])) if is_e4 else 0
    d1_bars = len(getattr(coord, "_d1_bars", [])) if is_e4 else 0

    snap_h1 = IndicatorCalculator.compute_snapshot(buf, CandleTimeframe.H1, container.spec.symbol) if buf else None
    snap_m15 = IndicatorCalculator.compute_snapshot(buf, CandleTimeframe.M15, container.spec.symbol) if buf else None

    last_decision = getattr(coord, "last_decision", None) if coord else None
    persisted_latest: Optional[dict[str, Any]] = None
    if last_decision is None:
        try:
            hist = await container.repo.get_signal_history(limit=1, offset=0)
            if hist:
                persisted_latest = hist[0]
        except Exception:
            persisted_latest = None

    if last_decision is not None:
        raw_dir = last_decision.final_direction.value
        display_signal = "WAIT" if raw_dir == SignalDirection.NO_TRADE.value else raw_dir
        signal_ts = last_decision.timestamp_utc.isoformat()
        rule_outcomes = [r.model_dump() for r in last_decision.deterministic_rules]
        rejection_reasons = list(last_decision.rejection_reasons)
        suggested_entry = last_decision.suggested_entry_price
        suggested_sl = last_decision.suggested_sl_price
        suggested_tp = last_decision.suggested_tp_price
        atr_val = last_decision.atr_14_m5
        explanation = (
            f"{strat_label} evaluated H1 close -> {raw_dir}."
            if not rejection_reasons
            else f"{strat_label} WAIT/NO_TRADE: {'; '.join(rejection_reasons[:3])}"
        )
    elif persisted_latest is not None:
        p = persisted_latest.get("payload", {})
        raw_dir = persisted_latest.get("final_direction", "NO_TRADE")
        display_signal = "WAIT" if raw_dir == "NO_TRADE" else raw_dir
        signal_ts = persisted_latest.get("timestamp_utc")
        rule_outcomes = p.get("deterministic_rules", [])
        rejection_reasons = p.get("rejection_reasons", [])
        suggested_entry = p.get("suggested_entry_price")
        suggested_sl = p.get("suggested_sl_price")
        suggested_tp = p.get("suggested_tp_price")
        atr_val = p.get("atr_14_m5")
        explanation = (
            f"Last persisted H1 evaluation -> {raw_dir}."
            if not rejection_reasons
            else f"WAIT: {'; '.join(rejection_reasons[:3])}"
        )
    else:
        raw_dir = "NO_TRADE"
        display_signal = "WAIT"
        signal_ts = None
        rule_outcomes = []
        rejection_reasons = []
        if fm is None or fm.status != FeedStatus.ONLINE:
            rejection_reasons.append(f"Live feed is {fm.status.value if fm else 'DISCONNECTED'} (requires ONLINE).")
        if h1_bars < cfg.min_h1_warmup_bars:
            rejection_reasons.append(f"H1 warm-up {h1_bars}/{cfg.min_h1_warmup_bars} completed bars.")
        if is_e4 and h4_bars < 50:
            rejection_reasons.append(f"H4 warm-up {h4_bars}/50 completed bars.")
        if is_e4 and d1_bars < 200:
            rejection_reasons.append(f"D1 warm-up {d1_bars}/200 completed bars.")
        suggested_entry = None
        suggested_sl = None
        suggested_tp = None
        atr_val = snap_h1.atr_14 if snap_h1 else None
        explanation = f"Awaiting completed H1 candle close and live ONLINE feed for {strat_label} evaluation."

    h1_trigger_status = "WARMING_UP"
    if snap_h1 and snap_h1.ema_20 is not None and snap_h1.ema_50 is not None:
        if snap_h1.close > snap_h1.ema_20 > snap_h1.ema_50:
            h1_trigger_status = "BULLISH_ALIGNED"
        elif snap_h1.close < snap_h1.ema_20 < snap_h1.ema_50:
            h1_trigger_status = "BEARISH_ALIGNED"
        else:
            h1_trigger_status = "NEUTRAL"

    m15_confirm_status = "WARMING_UP"
    if is_e4:
        m15_confirm_status = (
            f"H4={h4_bars}/50 | D1={d1_bars}/200"
            if (h4_bars < 50 or d1_bars < 200)
            else f"H4+D1 WARMED (H4={h4_bars}, D1={d1_bars})"
        )
    elif snap_m15 and snap_m15.ema_200 is not None:
        m15_confirm_status = "BULLISH (Close > EMA200)" if snap_m15.close > snap_m15.ema_200 else "BEARISH (Close <= EMA200)"

    return {
        "strategy_name": strat_label,
        "strategy_variant": strat_label if is_e4 else cfg.variant.value,
        "signal_timeframe": "H1" if is_e4 else cfg.signal_timeframe.value,
        "confirmation_timeframe": "H4+D1" if is_e4 else cfg.confirmation_timeframe.value,
        "ai_intervention": "DISABLED (Zero LLM / Gemini Intervention)",
        "execution_convention": (
            f"Convention B ({coord.spec.sl_atr_mult}x H1 ATR SL + 1R Breakeven + {coord.spec.trail_atr_mult}x H1 ATR Trail)"
            if is_e4
            else "Convention B (BUY SL @ Bid - 1.5x H1 ATR, SELL SL @ Ask + 1.5x H1 ATR)"
        ),
        "htf_alignment": (
            {
                "h4_bars": h4_bars,
                "h4_warmup_required": 50,
                "h4_warmed_up": h4_bars >= 50,
                "d1_bars": d1_bars,
                "d1_warmup_required": 200,
                "d1_warmed_up": d1_bars >= 200,
            }
            if is_e4
            else None
        ),
        "status": display_signal,
        "raw_direction": raw_dir,
        "feed_status": fm.status.value if fm else FeedStatus.DISCONNECTED.value,
        "h1_trigger": {
            "status": h1_trigger_status,
            "bars_in_buffer": h1_bars,
            "warmup_required": cfg.min_h1_warmup_bars,
            "is_warmed_up": h1_bars >= cfg.min_h1_warmup_bars,
            "close": round(snap_h1.close, 2) if snap_h1 else None,
            "ema_20": round(snap_h1.ema_20, 2) if snap_h1 and snap_h1.ema_20 is not None else None,
            "ema_50": round(snap_h1.ema_50, 2) if snap_h1 and snap_h1.ema_50 is not None else None,
            "ema_200": round(snap_h1.ema_200, 2) if snap_h1 and snap_h1.ema_200 is not None else None,
            "rsi_14": round(snap_h1.rsi_14, 2) if snap_h1 and snap_h1.rsi_14 is not None else None,
            "adx_14": round(snap_h1.adx_14, 2) if snap_h1 and snap_h1.adx_14 is not None else None,
            "macd_hist": round(snap_h1.macd_hist, 4) if snap_h1 and snap_h1.macd_hist is not None else None,
            "atr_14": round(snap_h1.atr_14, 2) if snap_h1 and snap_h1.atr_14 is not None else (round(atr_val, 2) if atr_val is not None else None),
        },
        "m15_confirmation": {
            "status": m15_confirm_status,
            "bars_in_buffer": m15_bars,
            "close": round(snap_m15.close, 2) if snap_m15 else None,
            "ema_200": round(snap_m15.ema_200, 2) if snap_m15 and snap_m15.ema_200 is not None else None,
        },
        "m1_bars_in_buffer": m1_bars,
        "signal_timestamp_utc": signal_ts,
        "explanation": explanation,
        "rejection_reasons": rejection_reasons,
        "rule_outcomes": rule_outcomes,
        "suggested_levels": {
            "entry_price": suggested_entry,
            "sl_price": suggested_sl,
            "tp_price": suggested_tp,
        },
        "frozen_parameters": {
            "adx_threshold": cfg.adx_threshold,
            "rsi_bullish_range": [cfg.rsi_bullish_min, cfg.rsi_bullish_max],
            "rsi_bearish_range": [cfg.rsi_bearish_min, cfg.rsi_bearish_max],
            "atr_sl_multiplier": cfg.atr_sl_multiplier,
            "atr_tp_multiplier": cfg.atr_tp_multiplier,
            "max_allowed_spread_points": cfg.max_allowed_spread_points,
        },
        "timestamp_utc": now_utc.isoformat(),
    }


@router.get("/strategy/signals")
async def get_strategy_signals(
    limit: int = Query(default=30, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    container: SystemStateContainer = Depends(get_system_container),
) -> dict[str, Any]:
    """Returns persisted Candidate C H1 signal evaluation audit records."""
    try:
        signals = await container.repo.get_signal_history(limit=limit, offset=offset)
        return {
            "limit": limit,
            "offset": offset,
            "count": len(signals),
            "signals": signals,
        }
    except Exception as exc:
        logger.error(f"[StrategyAPI] Database error querying signal history: {exc}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to query signal audit log."
        )
