"""
Isolated Offline M15 High-Frequency Scalping Research (2018-2025).
Project: XAUUSD AI TRADER v2.1
Mode: STRICTLY OFFLINE RESEARCH / ZERO PRODUCTION EDITS / ZERO 2026 ACCESS

Evaluates 6 pre-registered M15 scalping architectures (S1-S6) using:
- Track A: Canonical raw Dukascopy historical Bid/Ask spreads + TradeWill confirmed
  $15.00/lot RT commission + TradeWill -$3.00/lot/day BUY & SELL swap (Fri 3x).
- Track B (Sensitivity Only): Spread capped at 20.0 pts ($0.20/oz, near TradeWill
  live MT5 14-pt spread) + $15.00/lot RT commission to isolate wide Dukascopy 2025 spread drag.

Strict Invariants:
- 2026 data is hard-blocked (sealed OOS).
- Zero lookahead: decisions strictly at closed M15 bars, fills at next M1 open under Convention B.
- Enforces 0.5% risk/trade via SimulationSizingModel + revalidate_risk_at_fill() (rejects < 0.01).
- Enforces 1.5% daily drawdown halt, 2-consecutive-loss pause, 1 open position, 80-pt spread gate.
- Compares In-Sample (2018-2023) vs Pure Out-of-Sample (2024-2025) + DSR (k=6) + BH-FDR.
"""
import copy
import gc
import json
import math
import sys
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.backtesting.bid_ask_model import (
    BidAskIntrabarSimulator,
    MarketCostConfig,
    MatchedBidAskCandle,
    PendingOrderIntent,
    SpreadFilter,
)
from backend.backtesting.data_loader import HistoricalDataLoader
from backend.backtesting.historical_aggregator import HistoricalCandleAggregator
from backend.backtesting.research_candidate_d import (
    DATASET_PATHS_BY_YEAR,
    TFBarSnap,
    _compute_tf_snaps,
    assert_year_allowed_for_research,
)
from backend.backtesting.research_phase2c import apply_multiple_testing_correction
from backend.backtesting.schemas import BacktestConfiguration, BacktestMode, BacktestTrade, TimestampConvention
from backend.backtesting.statistical_tests import norm_cdf
from backend.config.instrument_specs import XAUUSD_SPEC_UNVERIFIED
from backend.core.types import Candle, CandleTimeframe
from backend.indicators.calculator import calculate_ema
from backend.risk.sizing import SimulationSizingModel
from backend.strategy.schemas import SignalDirection

OUTPUT_DIR = PROJECT_ROOT / "reports" / "m15_scalping_research"
YEARS_IS = (2018, 2019, 2020, 2021, 2022, 2023)
YEARS_OOS = (2024, 2025)
ALL_YEARS = YEARS_IS + YEARS_OOS


@dataclass(frozen=True)
class M15ScalpSpec:
    variant_id: str
    family: str
    description: str
    sl_atr_mult: float
    tp_atr_mult: float
    max_hold_m15_bars: int  # Hard intraday time-exit in M15 bars (0 = EOD flat only)
    use_be_1r: bool = False
    max_daily_trades: int = 5
    max_spread_points: float = 80.0
    sl_atr_tf: str = "M15"  # M15 | H1
    eod_flat_hour_utc: int = 21
    eod_flat_minute_utc: int = 45
    initial_equity: float = 10000.0


def build_scalp_register() -> list[M15ScalpSpec]:
    return [
        M15ScalpSpec(
            variant_id="S1_VOL_COMP_BREAKOUT_60M",
            family="VOLATILITY_BREAKOUT",
            description="Tight M15 compression (range<=0.8*ATR) + 4-bar breakout with strong body in H1 trend (07-19 UTC), 1.4x SL / 2.0x TP, 60m cap.",
            sl_atr_mult=1.4,
            tp_atr_mult=2.0,
            max_hold_m15_bars=4,
        ),
        M15ScalpSpec(
            variant_id="S2_LIQ_SWEEP_RECLAIM_60M",
            family="LIQUIDITY_SWEEP",
            description="Wick sweep beyond 8-bar M15 swing high/low + immediate reclaim close in H4+H1 trend (07-19 UTC), 1.5x SL / 2.0x TP, 60m cap.",
            sl_atr_mult=1.5,
            tp_atr_mult=2.0,
            max_hold_m15_bars=4,
        ),
        M15ScalpSpec(
            variant_id="S3_SESSION_ORB_90M",
            family="SESSION_OPEN_ORB",
            description="London (07:00-07:30Z -> trade 07:30-10:30Z) & NY (12:30-13:00Z -> trade 13:00-16:00Z) M15 ORB aligned with H1 trend, 1.5x SL / 2.2x TP, 90m cap.",
            sl_atr_mult=1.5,
            tp_atr_mult=2.2,
            max_hold_m15_bars=6,
        ),
        M15ScalpSpec(
            variant_id="S4_FAST_15M_IMPULSE_30M",
            family="FAST_SCALP_15_30M",
            description="Direct 15-30m quick scalp: H4+H1 ADX>=25 trend, counter-trend M15 pullback engulfed next M15 close (EMA9>EMA21), 1.2x SL / 1.1x TP, 30m cap.",
            sl_atr_mult=1.2,
            tp_atr_mult=1.1,
            max_hold_m15_bars=2,
        ),
        M15ScalpSpec(
            variant_id="S5_EMA9_21_BE1R_180M",
            family="IMPULSE_PULLBACK_TRAIL",
            description="H1 ADX>=22 + H4 trend + D1 close>EMA50 alignment, M15 EMA9/21 pullback rejection (07-19 UTC), 1.8x SL / BE@1R / 2.7x TP, 180m cap.",
            sl_atr_mult=1.8,
            tp_atr_mult=2.7,
            max_hold_m15_bars=12,
            use_be_1r=True,
        ),
        M15ScalpSpec(
            variant_id="S6_NY_MEAN_REV_VWAP_60M",
            family="MEAN_REVERSION_VWAP",
            description="H1 ADX<20 range regime (13-19 UTC): fade >=1.6x M15 ATR deviation from intraday typical-price anchor with RSI turn, 1.4x SL / 1.6x TP, 60m cap.",
            sl_atr_mult=1.4,
            tp_atr_mult=1.6,
            max_hold_m15_bars=4,
        ),
        M15ScalpSpec(
            variant_id="S7_ORB_EOD_WIDE_25X",
            family="SESSION_OPEN_ORB",
            description="Same London+NY M15 ORB as S3, removing 90m choke: 2.5x M15 ATR SL / 4.0x TP, BE@1R, EOD flat 21:45 UTC.",
            sl_atr_mult=2.5,
            tp_atr_mult=4.0,
            max_hold_m15_bars=0,
            use_be_1r=True,
        ),
        M15ScalpSpec(
            variant_id="S8_NY_ORB_H1ATR_EOD",
            family="SESSION_OPEN_ORB",
            description="NY-only ORB (12:30-13:00Z -> trade 13:00-17:00Z) in H1 trend, 1.8x H1 ATR SL / 3.0x H1 ATR TP, BE@1R, EOD flat 21:45 UTC.",
            sl_atr_mult=1.8,
            tp_atr_mult=3.0,
            max_hold_m15_bars=0,
            use_be_1r=True,
            sl_atr_tf="H1",
            max_daily_trades=2,
        ),
        M15ScalpSpec(
            variant_id="S9_M15_DONCHIAN_H1ATR_EOD",
            family="DONCHIAN_INTRADAY",
            description="D1 EMA50 + H4+H1 ADX>=22 trend, M15 20-bar Donchian breakout (07-18 UTC), 1.5x H1 ATR SL / 2.5x H1 ATR TP, BE@1R, EOD flat 21:45 UTC.",
            sl_atr_mult=1.5,
            tp_atr_mult=2.5,
            max_hold_m15_bars=0,
            use_be_1r=True,
            sl_atr_tf="H1",
            max_daily_trades=2,
        ),
        M15ScalpSpec(
            variant_id="S10_LON_NY_ORB_H1ATR_EOD",
            family="SESSION_OPEN_ORB",
            description="London+NY M15 ORB (S3 entry) sized on wider 1.5x H1 ATR SL / 2.5x H1 ATR TP + BE@1R + EOD flat 21:45 UTC.",
            sl_atr_mult=1.5,
            tp_atr_mult=2.5,
            max_hold_m15_bars=0,
            use_be_1r=True,
            sl_atr_tf="H1",
        ),
    ]


@dataclass(slots=True)
class ScalpDecisionCtx:
    m15_bar: Candle
    prev_m15_bar: Candle
    snap_m15: TFBarSnap
    prev_snap_m15: TFBarSnap
    ema9_m15: Optional[float]
    ema21_m15: Optional[float]
    prev_ema9_m15: Optional[float]
    prev_4_high: float
    prev_4_low: float
    prev_8_high: float
    prev_8_low: float
    prev_20_high: float
    prev_20_low: float
    snap_h1: TFBarSnap
    snap_h4: Optional[TFBarSnap]
    snap_d1: Optional[TFBarSnap]
    lon_or_high: Optional[float]
    lon_or_low: Optional[float]
    ny_or_high: Optional[float]
    ny_or_low: Optional[float]
    intraday_fv_mean: Optional[float]


@dataclass
class ScalpTape:
    year: int
    pairs: list[MatchedBidAskCandle]
    timestamps_utc: list[datetime]
    date_strs: list[str]
    m15_ctx_by_idx: dict[int, ScalpDecisionCtx]
    m15_close_indices: set[int]


def _load_seed_d1_from_2017() -> list[Candle]:
    import csv
    bid_2017 = DATASET_PATHS_BY_YEAR[2017][0]
    daily: dict[str, list[float]] = {}
    with open(bid_2017, "r", encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            ts_raw = row.get("timestamp_utc") or row.get("timestamp") or ""
            if len(ts_raw) < 10:
                continue
            d_str = ts_raw[:10]
            o, h, l, c = float(row["open"]), float(row["high"]), float(row["low"]), float(row["close"])
            if d_str not in daily:
                daily[d_str] = [o, h, l, c]
            else:
                daily[d_str][1] = max(daily[d_str][1], h)
                daily[d_str][2] = min(daily[d_str][2], l)
                daily[d_str][3] = c
    out: list[Candle] = []
    for d_str in sorted(daily.keys()):
        o, h, l, c = daily[d_str]
        out.append(
            Candle(
                symbol="XAUUSD",
                timeframe=CandleTimeframe.D1,
                timestamp_utc=datetime.fromisoformat(d_str).replace(tzinfo=timezone.utc),
                open=o,
                high=h,
                low=l,
                close=c,
                volume=1.0,
                is_closed=True,
            )
        )
    return out[-100:]


def build_scalp_tape(pairs: list[MatchedBidAskCandle], year: int, prior_d1_bars: Optional[list[Candle]] = None) -> tuple[ScalpTape, list[Candle]]:
    agg = HistoricalCandleAggregator(symbol="XAUUSD")
    timestamps: list[datetime] = []
    date_strs: list[str] = []

    m15_bars: list[Candle] = []
    h1_bars: list[Candle] = []
    h4_bars: list[Candle] = []
    d1_bars: list[Candle] = list(prior_d1_bars) if prior_d1_bars else []

    # Track daily OHLC for completed prior D1 bars (zero lookahead: only completed prior days)
    cur_day: Optional[str] = None
    day_o = day_h = day_l = day_c = None
    day_ts0: Optional[datetime] = None

    lon_or_h: Optional[float] = None
    lon_or_l: Optional[float] = None
    ny_or_h: Optional[float] = None
    ny_or_l: Optional[float] = None
    fv_sum: float = 0.0
    fv_cnt: int = 0

    raw_events: list[tuple[int, int, int, int, int, Optional[float], Optional[float], Optional[float], Optional[float], Optional[float]]] = []
    m15_close_indices: set[int] = set()

    for idx, pair in enumerate(pairs):
        ts = pair.timestamp_utc.astimezone(timezone.utc)
        d_str = ts.strftime("%Y-%m-%d")
        timestamps.append(ts)
        date_strs.append(d_str)

        if d_str != cur_day:
            if cur_day is not None and day_o is not None:
                d1_bars.append(
                    Candle(
                        symbol="XAUUSD",
                        timeframe=CandleTimeframe.D1,
                        timestamp_utc=day_ts0,  # type: ignore[arg-type]
                        open=day_o,
                        high=day_h,  # type: ignore[arg-type]
                        low=day_l,  # type: ignore[arg-type]
                        close=day_c,  # type: ignore[arg-type]
                        volume=1.0,
                        is_closed=True,
                    )
                )
            cur_day = d_str
            day_o = pair.bid.open
            day_h = pair.bid.high
            day_l = pair.bid.low
            day_c = pair.bid.close
            day_ts0 = ts
            lon_or_h = lon_or_l = None
            ny_or_h = ny_or_l = None
            fv_sum = 0.0
            fv_cnt = 0
        else:
            day_h = max(day_h, pair.bid.high)  # type: ignore[type-var]
            day_l = min(day_l, pair.bid.low)   # type: ignore[type-var]
            day_c = pair.bid.close

        # London OR: 07:00-07:29 UTC
        if ts.hour == 7 and ts.minute < 30:
            lon_or_h = pair.bid.high if lon_or_h is None else max(lon_or_h, pair.bid.high)
            lon_or_l = pair.bid.low if lon_or_l is None else min(lon_or_l, pair.bid.low)
        # NY OR: 12:30-12:59 UTC
        if ts.hour == 12 and ts.minute >= 30:
            ny_or_h = pair.bid.high if ny_or_h is None else max(ny_or_h, pair.bid.high)
            ny_or_l = pair.bid.low if ny_or_l is None else min(ny_or_l, pair.bid.low)

        fv_sum += (pair.bid.high + pair.bid.low + pair.bid.close) / 3.0
        fv_cnt += 1
        fv_mean = fv_sum / fv_cnt

        closed_m15_idx = -1
        for hc in agg.process_m1(pair.bid):
            if hc.timeframe == CandleTimeframe.M15:
                m15_bars.append(hc)
                closed_m15_idx = len(m15_bars) - 1
            elif hc.timeframe == CandleTimeframe.H1:
                h1_bars.append(hc)
            elif hc.timeframe == CandleTimeframe.H4:
                h4_bars.append(hc)

        if closed_m15_idx >= 20:
            m15_close_indices.add(idx)
            if len(h1_bars) >= 200:
                raw_events.append((
                    idx,
                    closed_m15_idx,
                    len(h1_bars) - 1,
                    len(h4_bars) - 1,
                    len(d1_bars) - 1,
                    lon_or_h,
                    lon_or_l,
                    ny_or_h,
                    ny_or_l,
                    fv_mean,
                ))

    m15_snaps = _compute_tf_snaps(m15_bars)
    h1_snaps = _compute_tf_snaps(h1_bars)
    h4_snaps = _compute_tf_snaps(h4_bars)
    d1_snaps = _compute_tf_snaps(d1_bars)

    m15_closes = np.array([b.close for b in m15_bars], dtype=np.float64)
    ema9_arr = calculate_ema(m15_closes, 9)
    ema21_arr = calculate_ema(m15_closes, 21)

    m15_ctx: dict[int, ScalpDecisionCtx] = {}
    for idx, m15_i, h1_i, h4_i, d1_i, loh, lol, noh, nol, fvm in raw_events:
        snap_m15 = m15_snaps[m15_i]
        prev_snap = m15_snaps[m15_i - 1]
        if not snap_m15.is_warmed_up or snap_m15.atr_14 is None or snap_m15.atr_14 <= 0:
            continue
        p4h = max(b.high for b in m15_bars[m15_i - 4: m15_i])
        p4l = min(b.low for b in m15_bars[m15_i - 4: m15_i])
        p8h = max(b.high for b in m15_bars[m15_i - 8: m15_i])
        p8l = min(b.low for b in m15_bars[m15_i - 8: m15_i])
        p20h = max(b.high for b in m15_bars[m15_i - 20: m15_i])
        p20l = min(b.low for b in m15_bars[m15_i - 20: m15_i])
        e9 = None if math.isnan(ema9_arr[m15_i]) else float(ema9_arr[m15_i])
        e21 = None if math.isnan(ema21_arr[m15_i]) else float(ema21_arr[m15_i])
        pe9 = None if math.isnan(ema9_arr[m15_i - 1]) else float(ema9_arr[m15_i - 1])
        m15_ctx[idx] = ScalpDecisionCtx(
            m15_bar=m15_bars[m15_i],
            prev_m15_bar=m15_bars[m15_i - 1],
            snap_m15=snap_m15,
            prev_snap_m15=prev_snap,
            ema9_m15=e9,
            ema21_m15=e21,
            prev_ema9_m15=pe9,
            prev_4_high=p4h,
            prev_4_low=p4l,
            prev_8_high=p8h,
            prev_8_low=p8l,
            prev_20_high=p20h,
            prev_20_low=p20l,
            snap_h1=h1_snaps[h1_i],
            snap_h4=h4_snaps[h4_i] if h4_i >= 0 else None,
            snap_d1=d1_snaps[d1_i] if d1_i >= 0 else None,
            lon_or_high=loh,
            lon_or_low=lol,
            ny_or_high=noh,
            ny_or_low=nol,
            intraday_fv_mean=fvm,
        )

    return (
        ScalpTape(
            year=year,
            pairs=pairs,
            timestamps_utc=timestamps,
            date_strs=date_strs,
            m15_ctx_by_idx=m15_ctx,
            m15_close_indices=m15_close_indices,
        ),
        d1_bars[-100:],
    )


def _cap_spread_pairs(pairs: list[MatchedBidAskCandle], max_pts: float = 20.0) -> list[MatchedBidAskCandle]:
    """Creates a sensitivity copy capping wide Dukascopy spreads at max_pts ($0.20) for TradeWill spread comparison."""
    max_usd = round(max_pts * 0.01, 2)
    capped: list[MatchedBidAskCandle] = []
    for p in pairs:
        b = p.bid
        a = p.ask
        if p.spread_close_usd <= max_usd and (a.open - b.open) <= max_usd and (a.high - b.high) <= max_usd and (a.low - b.low) <= max_usd:
            capped.append(p)
            continue
        new_ask = Candle(
            symbol=a.symbol,
            timeframe=a.timeframe,
            timestamp_utc=a.timestamp_utc,
            open=round(b.open + min(max(0.01, a.open - b.open), max_usd), 2),
            high=round(b.high + min(max(0.01, a.high - b.high), max_usd), 2),
            low=round(b.low + min(max(0.01, a.low - b.low), max_usd), 2),
            close=round(b.close + min(max(0.01, a.close - b.close), max_usd), 2),
            volume=a.volume,
            is_closed=a.is_closed,
        )
        # Enforce strict OHLC bounds after independent capping
        hi = round(max(new_ask.high, new_ask.open, new_ask.close), 2)
        lo = round(min(new_ask.low, new_ask.open, new_ask.close), 2)
        if lo < b.low:
            lo = round(b.low + 0.01, 2)
        new_ask = Candle(
            symbol=a.symbol,
            timeframe=a.timeframe,
            timestamp_utc=a.timestamp_utc,
            open=new_ask.open,
            high=hi,
            low=lo,
            close=new_ask.close,
            volume=a.volume,
            is_closed=a.is_closed,
        )
        sp_open_usd = round(new_ask.open - b.open, 4)
        sp_close_usd = round(new_ask.close - b.close, 4)
        capped.append(
            MatchedBidAskCandle(
                timestamp_utc=p.timestamp_utc,
                bid=b,
                ask=new_ask,
                spread_open_usd=sp_open_usd,
                spread_close_usd=sp_close_usd,
                spread_open_points=round(sp_open_usd * 100.0, 2),
                spread_close_points=round(sp_close_usd * 100.0, 2),
            )
        )
    return capped


def _h1_trend(ctx: ScalpDecisionCtx, direction: SignalDirection, adx_min: float = 20.0, need_ema200: bool = False) -> bool:
    h1 = ctx.snap_h1
    if h1.ema_20 is None or h1.ema_50 is None or h1.adx_14 is None:
        return False
    if h1.adx_14 < adx_min:
        return False
    if need_ema200:
        if h1.ema_200 is None:
            return False
        if direction == SignalDirection.BUY and h1.close <= h1.ema_200:
            return False
        if direction == SignalDirection.SELL and h1.close >= h1.ema_200:
            return False
    if direction == SignalDirection.BUY:
        return h1.ema_20 > h1.ema_50 and h1.close > h1.ema_50
    return h1.ema_20 < h1.ema_50 and h1.close < h1.ema_50


def _h4_trend(ctx: ScalpDecisionCtx, direction: SignalDirection) -> bool:
    h4 = ctx.snap_h4
    if h4 is None or h4.ema_20 is None or h4.ema_50 is None:
        return False
    if direction == SignalDirection.BUY:
        return h4.ema_20 > h4.ema_50 and h4.close > h4.ema_50
    return h4.ema_20 < h4.ema_50 and h4.close < h4.ema_50


class OrbSessionTracker:
    def __init__(self) -> None:
        self.day: Optional[str] = None
        self.lon_fired = False
        self.ny_fired = False

    def reset_if_new_day(self, d_str: str) -> None:
        if d_str != self.day:
            self.day = d_str
            self.lon_fired = False
            self.ny_fired = False


def evaluate_scalp_signal(
    spec: M15ScalpSpec,
    ts_utc: datetime,
    pair: MatchedBidAskCandle,
    ctx: ScalpDecisionCtx,
    orb: OrbSessionTracker,
) -> tuple[SignalDirection, Optional[float], Optional[float], Optional[float]]:
    c = ctx.m15_bar
    pc = ctx.prev_m15_bar
    atr = float(ctx.snap_m15.atr_14 or 0.0)
    if atr <= 0:
        return SignalDirection.NO_TRADE, None, None, None

    direction = SignalDirection.NO_TRADE
    vid = spec.variant_id

    if vid == "S1_VOL_COMP_BREAKOUT_60M":
        if 7 <= ts_utc.hour < 19:
            prev_rng = pc.high - pc.low
            cur_rng = c.high - c.low
            body = abs(c.close - c.open)
            if prev_rng <= 0.80 * atr and cur_rng > 0 and (body / cur_rng) >= 0.55:
                if _h1_trend(ctx, SignalDirection.BUY, adx_min=20.0, need_ema200=True) and c.close > ctx.prev_4_high and c.close > c.open:
                    direction = SignalDirection.BUY
                elif _h1_trend(ctx, SignalDirection.SELL, adx_min=20.0, need_ema200=True) and c.close < ctx.prev_4_low and c.close < c.open:
                    direction = SignalDirection.SELL

    elif vid == "S2_LIQ_SWEEP_RECLAIM_60M":
        if 7 <= ts_utc.hour < 19:
            sweep_min = 0.15 * atr
            if _h4_trend(ctx, SignalDirection.BUY) and _h1_trend(ctx, SignalDirection.BUY, adx_min=18.0):
                if c.low <= (ctx.prev_8_low - sweep_min) and c.close > ctx.prev_8_low and c.close > c.open:
                    direction = SignalDirection.BUY
            if direction == SignalDirection.NO_TRADE and _h4_trend(ctx, SignalDirection.SELL) and _h1_trend(ctx, SignalDirection.SELL, adx_min=18.0):
                if c.high >= (ctx.prev_8_high + sweep_min) and c.close < ctx.prev_8_high and c.close < c.open:
                    direction = SignalDirection.SELL

    elif vid in {"S3_SESSION_ORB_90M", "S7_ORB_EOD_WIDE_25X", "S10_LON_NY_ORB_H1ATR_EOD"}:
        # London window: 07:30-10:30 UTC
        if not orb.lon_fired and ctx.lon_or_high is not None and ctx.lon_or_low is not None:
            if (ts_utc.hour == 7 and ts_utc.minute >= 30) or (8 <= ts_utc.hour < 10) or (ts_utc.hour == 10 and ts_utc.minute <= 30):
                if c.close > ctx.lon_or_high and c.close > c.open and _h1_trend(ctx, SignalDirection.BUY, adx_min=18.0):
                    orb.lon_fired = True
                    direction = SignalDirection.BUY
                elif c.close < ctx.lon_or_low and c.close < c.open and _h1_trend(ctx, SignalDirection.SELL, adx_min=18.0):
                    orb.lon_fired = True
                    direction = SignalDirection.SELL
        # NY window: 13:00-16:00 UTC
        if direction == SignalDirection.NO_TRADE and not orb.ny_fired and ctx.ny_or_high is not None and ctx.ny_or_low is not None:
            if 13 <= ts_utc.hour < 16:
                if c.close > ctx.ny_or_high and c.close > c.open and _h1_trend(ctx, SignalDirection.BUY, adx_min=18.0):
                    orb.ny_fired = True
                    direction = SignalDirection.BUY
                elif c.close < ctx.ny_or_low and c.close < c.open and _h1_trend(ctx, SignalDirection.SELL, adx_min=18.0):
                    orb.ny_fired = True
                    direction = SignalDirection.SELL

    elif vid == "S4_FAST_15M_IMPULSE_30M":
        if 7 <= ts_utc.hour < 18 and ctx.ema9_m15 is not None and ctx.ema21_m15 is not None:
            if _h4_trend(ctx, SignalDirection.BUY) and _h1_trend(ctx, SignalDirection.BUY, adx_min=25.0):
                if ctx.ema9_m15 > ctx.ema21_m15 and pc.close < pc.open and c.close > pc.high and c.close > c.open:
                    direction = SignalDirection.BUY
            if direction == SignalDirection.NO_TRADE and _h4_trend(ctx, SignalDirection.SELL) and _h1_trend(ctx, SignalDirection.SELL, adx_min=25.0):
                if ctx.ema9_m15 < ctx.ema21_m15 and pc.close > pc.open and c.close < pc.low and c.close < c.open:
                    direction = SignalDirection.SELL

    elif vid == "S5_EMA9_21_BE1R_180M":
        if 7 <= ts_utc.hour < 19 and ctx.ema9_m15 is not None and ctx.ema21_m15 is not None:
            d1_ok_buy = ctx.snap_d1 is not None and ctx.snap_d1.ema_50 is not None and ctx.snap_d1.close > ctx.snap_d1.ema_50
            d1_ok_sell = ctx.snap_d1 is not None and ctx.snap_d1.ema_50 is not None and ctx.snap_d1.close < ctx.snap_d1.ema_50
            if d1_ok_buy and _h4_trend(ctx, SignalDirection.BUY) and _h1_trend(ctx, SignalDirection.BUY, adx_min=22.0):
                if ctx.ema9_m15 > ctx.ema21_m15 and c.low <= ctx.ema9_m15 and c.close > ctx.ema9_m15 and c.close > c.open:
                    direction = SignalDirection.BUY
            if direction == SignalDirection.NO_TRADE and d1_ok_sell and _h4_trend(ctx, SignalDirection.SELL) and _h1_trend(ctx, SignalDirection.SELL, adx_min=22.0):
                if ctx.ema9_m15 < ctx.ema21_m15 and c.high >= ctx.ema9_m15 and c.close < ctx.ema9_m15 and c.close < c.open:
                    direction = SignalDirection.SELL

    elif vid == "S6_NY_MEAN_REV_VWAP_60M":
        h1_adx = ctx.snap_h1.adx_14
        rsi_now = ctx.snap_m15.rsi_14
        rsi_prev = ctx.prev_snap_m15.rsi_14
        fv = ctx.intraday_fv_mean
        if 13 <= ts_utc.hour < 19 and h1_adx is not None and h1_adx < 20.0 and rsi_now is not None and rsi_prev is not None and fv is not None:
            dev = (c.close - fv) / atr
            if dev <= -1.6 and rsi_prev <= 32.0 and rsi_now > rsi_prev and c.close > c.open:
                direction = SignalDirection.BUY
            elif dev >= 1.6 and rsi_prev >= 68.0 and rsi_now < rsi_prev and c.close < c.open:
                direction = SignalDirection.SELL

    elif vid == "S8_NY_ORB_H1ATR_EOD":
        if not orb.ny_fired and ctx.ny_or_high is not None and ctx.ny_or_low is not None:
            if 13 <= ts_utc.hour < 17:
                if c.close > ctx.ny_or_high and c.close > c.open and _h1_trend(ctx, SignalDirection.BUY, adx_min=18.0):
                    orb.ny_fired = True
                    direction = SignalDirection.BUY
                elif c.close < ctx.ny_or_low and c.close < c.open and _h1_trend(ctx, SignalDirection.SELL, adx_min=18.0):
                    orb.ny_fired = True
                    direction = SignalDirection.SELL

    elif vid == "S9_M15_DONCHIAN_H1ATR_EOD":
        if 7 <= ts_utc.hour < 18:
            d1_ok_buy = ctx.snap_d1 is not None and ctx.snap_d1.ema_50 is not None and ctx.snap_d1.close > ctx.snap_d1.ema_50
            d1_ok_sell = ctx.snap_d1 is not None and ctx.snap_d1.ema_50 is not None and ctx.snap_d1.close < ctx.snap_d1.ema_50
            if d1_ok_buy and _h4_trend(ctx, SignalDirection.BUY) and _h1_trend(ctx, SignalDirection.BUY, adx_min=22.0):
                if c.close > ctx.prev_20_high and c.close > c.open:
                    direction = SignalDirection.BUY
            elif d1_ok_sell and _h4_trend(ctx, SignalDirection.SELL) and _h1_trend(ctx, SignalDirection.SELL, adx_min=22.0):
                if c.close < ctx.prev_20_low and c.close < c.open:
                    direction = SignalDirection.SELL

    if direction == SignalDirection.NO_TRADE:
        return SignalDirection.NO_TRADE, None, None, None

    stop_atr = float(ctx.snap_h1.atr_14 or 0.0) if spec.sl_atr_tf == "H1" else atr
    if stop_atr <= 0:
        return SignalDirection.NO_TRADE, None, None, None

    sl_dist = round(spec.sl_atr_mult * stop_atr, 2)
    tp_dist = round(spec.tp_atr_mult * stop_atr, 2)
    if sl_dist <= 0 or tp_dist <= 0:
        return SignalDirection.NO_TRADE, None, None, None
    if direction == SignalDirection.BUY:
        return direction, round(pair.bid.close - sl_dist, 2), round(pair.bid.close + tp_dist, 2), sl_dist
    return direction, round(pair.ask.close + sl_dist, 2), round(pair.bid.close - tp_dist, 2), sl_dist


def run_scalp_on_tape(
    tape: ScalpTape,
    spec: M15ScalpSpec,
    eval_start_utc: datetime,
    initial_equity: float = 10000.0,
) -> dict[str, Any]:
    bt_cfg = BacktestConfiguration(
        mode=BacktestMode.HISTORICAL_STRATEGY,
        initial_equity=initial_equity,
        risk_per_trade_pct=0.5,
        max_daily_loss_pct=1.5,
        max_daily_trades=spec.max_daily_trades,
        max_consecutive_losses=2,
        max_allowed_spread_points=spec.max_spread_points,
        commission_per_lot=15.00,
        entry_slippage_points=5.0,
        exit_slippage_points=5.0,
        gap_slippage_points=10.0,
        swap_long_per_lot_day=-3.00,
        swap_short_per_lot_day=-3.00,
    )
    cost_cfg = MarketCostConfig(
        commission_per_lot_round_turn=15.00,
        swap_long_per_lot_day=-3.00,
        swap_short_per_lot_day=-3.00,
        rollover_hour_utc=22,
        triple_swap_day_of_week=4,  # Friday (Python weekday == 4 -> MT5 DAY_OF_WEEK_FRIDAY)
        entry_slippage_points=5.0,
        exit_slippage_points=5.0,
        gap_slippage_points=10.0,
    )
    sim = BidAskIntrabarSimulator(cost_config=cost_cfg)
    sizing = SimulationSizingModel(spec=XAUUSD_SPEC_UNVERIFIED)
    orb = OrbSessionTracker()

    eq = initial_equity
    peak_eq = eq
    max_dd_pct = 0.0
    max_dd_usd = 0.0

    current_day: Optional[str] = None
    day_start_eq = eq
    daily_trades = 0
    daily_pnl = 0.0
    consec_losses = 0
    daily_loss_tripped = False
    consec_paused = False

    pending: Optional[PendingOrderIntent] = None
    pending_sl_dist = 0.0
    active_sl_dist = 0.0
    active_m15_bars_held = 0
    rejected_sizing = 0
    rejected_prefill = 0
    max_exec_risk_pct = 0.0

    legs: list[BacktestTrade] = []

    def _on_exit(res: BacktestTrade) -> None:
        nonlocal eq, daily_pnl, consec_losses, consec_paused, active_m15_bars_held
        legs.append(res)
        eq = round(eq + res.net_pnl, 2)
        daily_pnl = round(daily_pnl + res.net_pnl, 2)
        active_m15_bars_held = 0
        if res.net_pnl < 0:
            consec_losses += 1
            if consec_losses >= bt_cfg.max_consecutive_losses:
                consec_paused = True
        else:
            consec_losses = 0

    for idx, pair in enumerate(tape.pairs):
        ts = tape.timestamps_utc[idx]
        if ts < eval_start_utc:
            continue

        d_str = tape.date_strs[idx]
        orb.reset_if_new_day(d_str)
        if d_str != current_day:
            current_day = d_str
            day_start_eq = eq
            daily_trades = 0
            daily_pnl = 0.0
            consec_losses = 0
            daily_loss_tripped = False
            consec_paused = False

        # Execute pending entry at next M1 open with live pre-fill risk revalidation
        if pending is not None and not sim.has_active_trade:
            if not daily_loss_tripped and not consec_paused and daily_trades < bt_cfg.max_daily_trades:
                is_sp_ok, _ = SpreadFilter.evaluate(pair.spread_open_points, bt_cfg.max_allowed_spread_points)
                if is_sp_ok:
                    exec_open = float(pair.ask.open if pending.direction == "BUY" else pair.bid.open)
                    reval = sizing.revalidate_risk_at_fill(
                        account_equity=eq,
                        direction=pending.direction,
                        initial_approved_lots=pending.lots,
                        actual_entry_quote=exec_open,
                        sl_price=pending.sl_price,
                        entry_slippage_usd=0.05,
                        exit_slippage_usd=0.05,
                        commission_per_lot=15.00,
                        risk_percentage=0.005,
                        quote_to_account_rate=1.0,
                    )
                    if reval.is_approved:
                        max_exec_risk_pct = max(max_exec_risk_pct, float(reval.effective_risk_percentage))
                        sim.open_trade(
                            direction=pending.direction,
                            entry_candle=pair,
                            sl_price=pending.sl_price,
                            tp_price=pending.tp_price,
                            lots=reval.quantized_lots,
                            at_open=True,
                            signal_decision_time_utc=pending.signal_decision_time_utc,
                            order_eligibility_time_utc=pending.order_eligibility_time_utc,
                            decision_spread_points=pending.decision_spread_points,
                            prior_account_equity=eq,
                        )
                        active_sl_dist = pending_sl_dist
                        active_m15_bars_held = 0
                        daily_trades += 1
                    else:
                        rejected_prefill += 1
            pending = None

        # Manage open position
        if sim.has_active_trade:
            unreal = sim.calculate_unrealized_pnl(pair)
            if -(daily_pnl + unreal) >= day_start_eq * (bt_cfg.max_daily_loss_pct / 100.0):
                closed = sim.close_trade_at_market(pair, exit_reason="DAILY_LOSS_LIMIT")
                if closed:
                    _on_exit(closed)
                daily_loss_tripped = True
            else:
                closed = sim.evaluate_candle(pair)
                if closed:
                    _on_exit(closed)
                else:
                    if spec.use_be_1r and sim._active_trade is not None:
                        t = sim._active_trade
                        if t.direction == "BUY" and pair.bid.high >= t.benchmark_entry_price + active_sl_dist:
                            t.sl_price = max(t.sl_price, round(t.entry_price, 2))
                        elif t.direction == "SELL" and pair.ask.low <= t.benchmark_entry_price - active_sl_dist:
                            t.sl_price = min(t.sl_price, round(t.entry_price, 2))

                    # Count closed M15 bars while open for intraday time-stop
                    if idx in tape.m15_close_indices:
                        active_m15_bars_held += 1

                    # Intraday EOD flat or time-stop exit
                    eod_hit = (ts.hour > spec.eod_flat_hour_utc) or (
                        ts.hour == spec.eod_flat_hour_utc and ts.minute >= spec.eod_flat_minute_utc
                    )
                    if eod_hit:
                        closed = sim.close_trade_at_market(pair, exit_reason="EOD_INTRADAY_FLAT")
                        if closed:
                            _on_exit(closed)
                    elif spec.max_hold_m15_bars > 0 and active_m15_bars_held >= spec.max_hold_m15_bars:
                        closed = sim.close_trade_at_market(pair, exit_reason="TIME_STOP_M15")
                        if closed:
                            _on_exit(closed)

        # Mark-to-market DD tracking
        unreal_now = sim.calculate_unrealized_pnl(pair) if sim.has_active_trade else 0.0
        tot_eq = round(eq + unreal_now, 2)
        if tot_eq > peak_eq:
            peak_eq = tot_eq
        if peak_eq > 0:
            dd_abs = round(peak_eq - tot_eq, 2)
            dd_pct = round((dd_abs / peak_eq) * 100.0, 2)
            if dd_pct > max_dd_pct:
                max_dd_pct = dd_pct
                max_dd_usd = dd_abs

        # Evaluate new M15 entry signal
        if idx in tape.m15_ctx_by_idx and not sim.has_active_trade and pending is None:
            before_eod = (ts.hour < spec.eod_flat_hour_utc) or (
                ts.hour == spec.eod_flat_hour_utc and ts.minute < spec.eod_flat_minute_utc
            )
            if before_eod and not daily_loss_tripped and not consec_paused and daily_trades < bt_cfg.max_daily_trades:
                is_sp_ok, _ = SpreadFilter.evaluate(pair.spread_close_points, bt_cfg.max_allowed_spread_points)
                if is_sp_ok:
                    ctx = tape.m15_ctx_by_idx[idx]
                    direction, sl_price, tp_price, sl_dist = evaluate_scalp_signal(spec, ts, pair, ctx, orb)
                    if direction != SignalDirection.NO_TRADE and sl_price is not None and tp_price is not None and sl_dist is not None:
                        exec_quote = float(pair.ask.close if direction == SignalDirection.BUY else pair.bid.close)
                        sizing_res = sizing.calculate_friction_adjusted_lots(
                            account_equity=eq,
                            entry_price=exec_quote,
                            stop_loss_price=sl_price,
                            direction=direction.value,
                            signal_spread_usd=pair.spread_close_usd,
                            entry_slippage_usd=0.05,
                            exit_slippage_usd=0.05,
                            commission_per_lot=15.00,
                            risk_percentage=0.005,
                            quote_to_account_rate=1.0,
                            nominal_stop_distance_usd=sl_dist,
                            entry_price_is_executable=True,
                        )
                        if sizing_res.is_approved:
                            pending_sl_dist = sl_dist
                            pending = PendingOrderIntent(
                                direction=direction.value,
                                sl_price=sl_price,
                                tp_price=tp_price,
                                lots=sizing_res.quantized_lots,
                                signal_decision_time_utc=ts,
                                order_eligibility_time_utc=ts,
                                decision_spread_points=pair.spread_close_points,
                            )
                        else:
                            rejected_sizing += 1

    if sim.has_active_trade:
        closed = sim.close_trade_at_market(tape.pairs[-1], exit_reason="END_OF_BACKTEST")
        if closed:
            _on_exit(closed)

    pnls = [t.net_pnl for t in legs]
    n = len(pnls)
    net_pnl = round(sum(pnls), 2)
    wins = [x for x in pnls if x > 0]
    losses = [x for x in pnls if x < 0]
    npf = round(sum(wins) / abs(sum(losses)), 4) if losses else (999.0 if wins else 0.0)
    sr = float(np.mean(pnls) / np.std(pnls, ddof=1)) if n >= 3 and np.std(pnls, ddof=1) > 1e-12 else 0.0
    raw_p = round(max(1e-12, 1.0 - norm_cdf(sr * math.sqrt(n))), 6) if n >= 3 else 1.0
    durs = [t.holding_duration_minutes for t in legs]
    exit_counts: dict[str, int] = {}
    for t in legs:
        exit_counts[t.exit_reason] = exit_counts.get(t.exit_reason, 0) + 1

    return {
        "variant_id": spec.variant_id,
        "trades": n,
        "net_pnl": net_pnl,
        "final_equity": round(eq, 2),
        "return_pct": round(((eq / initial_equity) - 1.0) * 100.0, 2),
        "gross_pnl": round(sum(t.gross_pnl for t in legs), 2),
        "spread_cost": round(sum(t.spread_cost for t in legs), 2),
        "slippage_cost": round(sum(t.slippage_cost for t in legs), 2),
        "commission": round(sum(t.commission for t in legs), 2),
        "swap": round(sum(t.swap for t in legs), 2),
        "total_friction": round(sum(t.total_friction for t in legs), 2),
        "lots_total": round(sum(t.lots for t in legs), 2),
        "npf": npf,
        "expectancy": round(net_pnl / n, 2) if n else 0.0,
        "win_rate_pct": round((len(wins) / n) * 100.0, 2) if n else 0.0,
        "avg_hold_min": round(float(np.mean(durs)), 1) if durs else 0.0,
        "med_hold_min": round(float(np.median(durs)), 1) if durs else 0.0,
        "max_dd_pct": max_dd_pct,
        "max_dd_usd": max_dd_usd,
        "per_trade_sharpe": round(sr, 4),
        "raw_one_sided_p_value": raw_p,
        "rejected_sizing": rejected_sizing,
        "rejected_prefill": rejected_prefill,
        "max_exec_risk_pct": round(max_exec_risk_pct, 4),
        "exit_reasons": exit_counts,
        "trade_pnls": pnls,
        "trade_holds": durs,
        "trade_gross": [t.gross_pnl for t in legs],
        "trade_fric": [t.total_friction for t in legs],
        "trade_lots": [t.lots for t in legs],
    }


def _aggregate_subset(per_year: dict[int, dict[str, Any]], years: tuple[int, ...]) -> dict[str, Any]:
    pnls: list[float] = []
    holds: list[float] = []
    gross_all: list[float] = []
    fric_all: list[float] = []
    lots_all: list[float] = []
    max_dd = 0.0
    rej_s = 0
    rej_p = 0
    max_risk = 0.0
    for y in years:
        r = per_year[y]
        pnls.extend(r["trade_pnls"])
        holds.extend(r["trade_holds"])
        gross_all.extend(r["trade_gross"])
        fric_all.extend(r["trade_fric"])
        lots_all.extend(r["trade_lots"])
        max_dd = max(max_dd, r["max_dd_pct"])
        rej_s += r["rejected_sizing"]
        rej_p += r["rejected_prefill"]
        max_risk = max(max_risk, r["max_exec_risk_pct"])
    n = len(pnls)
    wins = [x for x in pnls if x > 0]
    losses = [x for x in pnls if x < 0]
    net = round(sum(pnls), 2)
    npf = round(sum(wins) / abs(sum(losses)), 4) if losses else (999.0 if wins else 0.0)
    sr = float(np.mean(pnls) / np.std(pnls, ddof=1)) if n >= 3 and np.std(pnls, ddof=1) > 1e-12 else 0.0
    raw_p = round(max(1e-12, 1.0 - norm_cdf(sr * math.sqrt(n))), 6) if n >= 3 else 1.0
    return {
        "trades": n,
        "trades_per_year": round(n / len(years), 1),
        "net_pnl": net,
        "gross_pnl": round(sum(gross_all), 2),
        "total_friction": round(sum(fric_all), 2),
        "lots_total": round(sum(lots_all), 2),
        "npf": npf,
        "expectancy": round(net / n, 2) if n else 0.0,
        "win_rate_pct": round((len(wins) / n) * 100.0, 2) if n else 0.0,
        "avg_hold_min": round(float(np.mean(holds)), 1) if holds else 0.0,
        "med_hold_min": round(float(np.median(holds)), 1) if holds else 0.0,
        "worst_yr_dd_pct": round(max_dd, 2),
        "per_trade_sharpe": round(sr, 4),
        "raw_one_sided_p_value": raw_p,
        "rejected_sizing": rej_s,
        "rejected_prefill": rej_p,
        "max_exec_risk_pct": round(max_risk, 4),
        "trade_pnls": pnls,
    }


def main() -> None:
    for yr in ALL_YEARS:
        assert_year_allowed_for_research(yr)

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    specs = build_scalp_register()

    track_a_yr: dict[str, dict[int, dict[str, Any]]] = {s.variant_id: {} for s in specs}
    track_b_yr: dict[str, dict[int, dict[str, Any]]] = {s.variant_id: {} for s in specs}
    prior_d1_bars = _load_seed_d1_from_2017()

    for yr in ALL_YEARS:
        bid_p, ask_p = DATASET_PATHS_BY_YEAR[yr]
        print(f"[M15_SCALP_RESEARCH] Loading {yr}...", flush=True)
        pairs, _ = HistoricalDataLoader.load_bid_ask_pairs(
            bid_source=bid_p,
            ask_source=ask_p,
            symbol="XAUUSD",
            timeframe=CandleTimeframe.M1,
            timestamp_convention=TimestampConvention.START_OF_BAR,
            required_h1_warmup=200,
            dataset_identifier=f"XAUUSD_{yr}_M15_SCALP",
            max_candles=1_000_000,
        )
        start_dt = datetime(yr, 1, 15, 0, 0, tzinfo=timezone.utc)

        tape_a, prior_d1_bars = build_scalp_tape(pairs, yr, prior_d1_bars=prior_d1_bars)
        for sp in specs:
            track_a_yr[sp.variant_id][yr] = run_scalp_on_tape(tape_a, sp, start_dt)

        capped_pairs = _cap_spread_pairs(pairs, max_pts=20.0)
        tape_b = ScalpTape(
            year=yr,
            pairs=capped_pairs,
            timestamps_utc=tape_a.timestamps_utc,
            date_strs=tape_a.date_strs,
            m15_ctx_by_idx=tape_a.m15_ctx_by_idx,
            m15_close_indices=tape_a.m15_close_indices,
        )
        del tape_a
        for sp in specs:
            track_b_yr[sp.variant_id][yr] = run_scalp_on_tape(tape_b, sp, start_dt)

        del tape_b, capped_pairs, pairs
        gc.collect()

    def build_track_report(by_yr_map: dict[str, dict[int, dict[str, Any]]]) -> dict[str, Any]:
        is_list = []
        oos_list = []
        full_list = []
        for sp in specs:
            is_agg = _aggregate_subset(by_yr_map[sp.variant_id], YEARS_IS)
            oos_agg = _aggregate_subset(by_yr_map[sp.variant_id], YEARS_OOS)
            full_agg = _aggregate_subset(by_yr_map[sp.variant_id], ALL_YEARS)
            is_agg["variant_id"] = sp.variant_id
            oos_agg["variant_id"] = sp.variant_id
            full_agg["variant_id"] = sp.variant_id
            is_list.append(is_agg)
            oos_list.append(oos_agg)
            full_list.append(full_agg)

        mtc_full = {m["variant_id"]: m for m in apply_multiple_testing_correction(full_list, alpha=0.05)}
        mtc_is = {m["variant_id"]: m for m in apply_multiple_testing_correction(is_list, alpha=0.05)}
        mtc_oos = {m["variant_id"]: m for m in apply_multiple_testing_correction(oos_list, alpha=0.05)}

        variants_out = []
        for sp in specs:
            vid = sp.variant_id
            yr_clean = {
                str(y): {k: v for k, v in by_yr_map[vid][y].items() if not k.startswith("trade_")}
                for y in ALL_YEARS
            }
            variants_out.append({
                "spec": asdict(sp),
                "by_year": yr_clean,
                "in_sample_2018_2023": {k: v for k, v in next(x for x in is_list if x["variant_id"] == vid).items() if k != "trade_pnls"},
                "out_of_sample_2024_2025": {k: v for k, v in next(x for x in oos_list if x["variant_id"] == vid).items() if k != "trade_pnls"},
                "combined_2018_2025": {k: v for k, v in next(x for x in full_list if x["variant_id"] == vid).items() if k != "trade_pnls"},
                "multiple_testing_full": mtc_full[vid],
                "multiple_testing_is": mtc_is[vid],
                "multiple_testing_oos": mtc_oos[vid],
            })
        return {"variants": variants_out}

    report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "years_in_sample": list(YEARS_IS),
        "years_out_of_sample": list(YEARS_OOS),
        "sealed_2026_untouched": True,
        "tradewill_costs_applied": {
            "commission_per_lot_rt": 15.00,
            "swap_long_per_lot_day": -3.00,
            "swap_short_per_lot_day": -3.00,
            "triple_swap_day": "Friday",
            "entry_slippage_pts": 5.0,
            "exit_slippage_pts": 5.0,
        },
        "track_a_raw_dukascopy_spread": build_track_report(track_a_yr),
        "track_b_sensitivity_20pt_spread": build_track_report(track_b_yr),
    }

    json_path = OUTPUT_DIR / "m15_scalping_research_report.json"
    json_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    print("\n=== TRACK A: RAW DUKASCOPY SPREAD + TRADEWILL $15 COMM ===")
    for v in report["track_a_raw_dukascopy_spread"]["variants"]:
        f = v["combined_2018_2025"]
        i = v["in_sample_2018_2023"]
        o = v["out_of_sample_2024_2025"]
        m = v["multiple_testing_full"]
        print(
            f"{v['spec']['variant_id']:28s} | 8Y: n={f['trades']:4d} ({f['trades_per_year']:5.1f}/yr) Net={f['net_pnl']:8.2f} "
            f"PF={f['npf']:5.3f} WR={f['win_rate_pct']:5.1f}% MedHold={f['med_hold_min']:4.0f}m | "
            f"IS={i['net_pnl']:8.2f} OOS={o['net_pnl']:8.2f} | DSR={m['deflated_sharpe_ratio']:.3f} q={m['bh_fdr_q_value']:.4f}"
        )

    print("\n=== TRACK B (SENSITIVITY ONLY): <=20PT SPREAD + TRADEWILL $15 COMM ===")
    for v in report["track_b_sensitivity_20pt_spread"]["variants"]:
        f = v["combined_2018_2025"]
        i = v["in_sample_2018_2023"]
        o = v["out_of_sample_2024_2025"]
        m = v["multiple_testing_full"]
        print(
            f"{v['spec']['variant_id']:28s} | 8Y: n={f['trades']:4d} ({f['trades_per_year']:5.1f}/yr) Net={f['net_pnl']:8.2f} "
            f"PF={f['npf']:5.3f} WR={f['win_rate_pct']:5.1f}% MedHold={f['med_hold_min']:4.0f}m | "
            f"IS={i['net_pnl']:8.2f} OOS={o['net_pnl']:8.2f} | DSR={m['deflated_sharpe_ratio']:.3f} q={m['bh_fdr_q_value']:.4f}"
        )


if __name__ == "__main__":
    main()
