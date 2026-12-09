"""
Unit Tests for Phase 2C Candidate C Strategy Research Study.
Project: XAUUSD AI TRADER v2.1
Mode: STRICTLY RESEARCH / ISOLATED SIMULATION ONLY

Verifies:
1. Exact zero-lookahead parity between V0_FROZEN_CANDIDATE_C in research_phase2c.py
   and official HTFBacktestEngine.
2. Correctness of every isolated research gate (H4/D1 macro, ADX bands, EMA extension,
   H1 EMA200 counter-trend rejection, session/weekday, ATR% regime, BUY/SELL asymmetry).
3. Zero-lookahead post-bar exit mechanics (BREAKEVEN_1R, ATR_TRAIL_1R, PARTIAL_50_1R_BE)
   and strict Gross - Friction == Net accounting reconciliation.
4. Multiple-testing correction (DSR across k trials + Benjamini-Hochberg FDR).
5. Anti-leakage and frozen Candidate C immutability invariants.
"""
from datetime import datetime, timedelta, timezone
import inspect
import math

import pytest

from backend.core.types import Candle, CandleTimeframe
from backend.indicators.calculator import IndicatorCalculator
from backend.indicators.schemas import IndicatorSnapshot
from backend.strategy.schemas import SignalDirection
from backend.strategy.htf_schemas import HTFSessionFilterMode, HTFStrategyVariant
from backend.strategy.candidate_c_coordinator import CANDIDATE_C_FROZEN_CONFIG
from backend.backtesting.bid_ask_model import MatchedBidAskCandle
from backend.backtesting.htf_engine import HTFBacktestEngine
from backend.backtesting.schemas import (
    BacktestConfiguration,
    BacktestMode,
    HistoricalDataQualityReport,
    TimestampConvention,
)
from backend.backtesting.research_phase2c import (
    ResearchVariantSpec,
    apply_multiple_testing_correction,
    build_hypothesis_register,
    build_year_precomputed_tape,
    evaluate_variant_signal,
    run_phase2c_research_study,
    run_variant_on_tape,
)


def _make_snapshot(
    timeframe: CandleTimeframe,
    close: float = 2500.0,
    ema_20: float = 2495.0,
    ema_50: float = 2490.0,
    ema_200: float = 2470.0,
    rsi_14: float = 55.0,
    macd_line: float = 1.5,
    macd_signal: float = 1.0,
    macd_hist: float = 0.5,
    atr_14: float = 8.0,
    adx_14: float = 28.0,
    ts: datetime = datetime(2024, 6, 5, 14, 0, tzinfo=timezone.utc),
) -> IndicatorSnapshot:
    return IndicatorSnapshot(
        timestamp_utc=ts,
        symbol="XAUUSD",
        timeframe=timeframe,
        close=close,
        ema_20=ema_20,
        ema_50=ema_50,
        ema_200=ema_200,
        rsi_14=rsi_14,
        macd_line=macd_line,
        macd_signal=macd_signal,
        macd_hist=macd_hist,
        atr_14=atr_14,
        adx_14=adx_14,
    )


def _make_pair(ts: datetime, bid_close: float, spread_usd: float = 0.30, bid_open: float | None = None, bid_high: float | None = None, bid_low: float | None = None) -> MatchedBidAskCandle:
    b_open = bid_open if bid_open is not None else bid_close
    b_high = bid_high if bid_high is not None else max(b_open, bid_close) + 0.25
    b_low = bid_low if bid_low is not None else min(b_open, bid_close) - 0.25
    bid = Candle(
        timestamp_utc=ts,
        symbol="XAUUSD",
        timeframe=CandleTimeframe.M1,
        open=round(b_open, 2),
        high=round(b_high, 2),
        low=round(b_low, 2),
        close=round(bid_close, 2),
        volume=10.0,
    )
    ask = Candle(
        timestamp_utc=ts,
        symbol="XAUUSD",
        timeframe=CandleTimeframe.M1,
        open=round(b_open + spread_usd, 2),
        high=round(b_high + spread_usd, 2),
        low=round(b_low + spread_usd, 2),
        close=round(bid_close + spread_usd, 2),
        volume=10.0,
    )
    sp_pts = round(spread_usd * 100.0, 2)
    return MatchedBidAskCandle(
        timestamp_utc=ts,
        bid=bid,
        ask=ask,
        spread_open_usd=spread_usd,
        spread_close_usd=spread_usd,
        spread_open_points=sp_pts,
        spread_close_points=sp_pts,
    )


def _build_synthetic_m1_pairs(total_hours: int = 440) -> list[MatchedBidAskCandle]:
    """Generates continuous synthetic M1 pairs (>= 200 H1 warmup + healthy RSI/ADX signals)."""
    start = datetime(2024, 1, 1, 0, 0, tzinfo=timezone.utc)
    pairs: list[MatchedBidAskCandle] = []
    price = 2100.0
    total_mins = total_hours * 60
    for m in range(total_mins):
        ts = start + timedelta(minutes=m)
        hour_idx = m // 60
        phase = hour_idx % 3
        if hour_idx < 330:
            # Steady 2-up / 1-pullback cycle -> H1 RSI ~ 55-64, ADX >= 22, close > EMA20 > EMA50
            if phase == 0:
                delta = 0.024
            elif phase == 1:
                delta = -0.018
            else:
                delta = 0.022
        else:
            # Bearish 2-down / 1-bounce cycle -> H1 RSI ~ 36-46, triggers TP/SL & SELL signals
            if phase == 0:
                delta = -0.032
            elif phase == 1:
                delta = 0.018
            else:
                delta = -0.028
        new_price = round(price + delta, 2)
        hi = round(max(price, new_price) + 0.35, 2)
        lo = round(min(price, new_price) - 0.35, 2)
        pairs.append(_make_pair(ts, bid_close=new_price, bid_open=price, bid_high=hi, bid_low=lo))
        price = new_price
    return pairs


class TestPhase2CParityAndAntiLeakage:

    def test_frozen_candidate_c_config_unmodified(self):
        cfg = CANDIDATE_C_FROZEN_CONFIG
        assert cfg.variant == HTFStrategyVariant.CANDIDATE_C_H1_M15
        assert cfg.signal_timeframe == CandleTimeframe.H1
        assert cfg.confirmation_timeframe == CandleTimeframe.M15
        assert cfg.session_mode == HTFSessionFilterMode.ALL_SESSIONS
        assert cfg.adx_threshold == 22.0
        assert cfg.atr_sl_multiplier == 1.5
        assert cfg.atr_tp_multiplier == 3.0
        assert cfg.max_allowed_spread_points == 80.0

    def test_hypothesis_register_covers_all_eight_directions(self):
        variants = build_hypothesis_register()
        ids = [v.variant_id for v in variants]
        assert ids[0] == "V0_FROZEN_CANDIDATE_C"
        assert len(variants) == 19
        directions = {v.research_direction for v in variants}
        for prefix in ("1.", "2.", "3.", "4.", "5.", "6.", "7.", "8."):
            assert any(d.startswith(prefix) for d in directions), f"Missing research direction {prefix}"

    def test_research_study_does_not_reference_2026_datasets(self):
        src = inspect.getsource(run_phase2c_research_study)
        assert "2026" not in src or "Zero 2026" in src
        assert "dukascopy_2026" not in src
        assert "xauusd_m1_bid_2026" not in src

    def test_v0_parity_with_official_htf_backtest_engine(self):
        IndicatorCalculator.clear_cache()
        pairs = _build_synthetic_m1_pairs(total_hours=440)
        eval_start = datetime(2024, 1, 12, 0, 0, tzinfo=timezone.utc)

        # Official HTFBacktestEngine
        bt_cfg = BacktestConfiguration(
            mode=BacktestMode.HISTORICAL_STRATEGY,
            symbol="XAUUSD",
            initial_equity=10000.0,
            require_h1_warmup=True,
            min_h1_warmup_bars=200,
            max_allowed_spread_points=80.0,
            spread_points=30.0,
            entry_slippage_points=5.0,
            exit_slippage_points=5.0,
            gap_slippage_points=10.0,
            commission_per_lot=5.0,
            swap_long_per_lot_day=-12.50,
            swap_short_per_lot_day=4.20,
            risk_per_trade_pct=0.5,
            max_daily_trades=3,
            max_daily_loss_pct=1.5,
            max_consecutive_losses=2,
            use_gemini_filter=False,
        )
        qr = HistoricalDataQualityReport(
            dataset_identifier="SYNTH_PARITY",
            sha256_hash="0" * 64,
            timestamp_convention=TimestampConvention.START_OF_BAR,
            total_raw_rows=len(pairs),
            valid_candles_count=len(pairs),
            available_h1_bars=275,
            is_warmup_sufficient=True,
            is_valid_for_strategy_evaluation=True,
            is_valid_for_backtest=True,
        )
        engine = HTFBacktestEngine(config=bt_cfg, htf_config=CANDIDATE_C_FROZEN_CONFIG)
        report = engine.run(m1_candles=pairs, quality_report=qr, eval_start_utc=eval_start)

        # Phase 2C Research Engine V0
        tape = build_year_precomputed_tape(pairs, year=2024)
        v0 = build_hypothesis_register()[0]
        res_v0 = run_variant_on_tape(tape, v0, eval_start_utc=eval_start)

        assert res_v0["trades"] >= 1
        assert res_v0["trades"] == report.metrics.total_trades
        assert res_v0["net_pnl"] == pytest.approx(report.metrics.total_net_pnl, abs=0.02)
        assert res_v0["gross_pnl"] == pytest.approx(report.metrics.total_gross_pnl, abs=0.02)
        assert res_v0["total_friction"] == pytest.approx(report.metrics.total_friction_cost, abs=0.02)
        assert res_v0["max_dd_pct"] == pytest.approx(report.metrics.max_drawdown_pct, abs=0.02)


class TestIsolatedVariantRules:

    def _base_inputs(self, direction: str = "BUY", ts: datetime = datetime(2024, 6, 5, 14, 0, tzinfo=timezone.utc)):
        if direction == "BUY":
            pair = _make_pair(ts, bid_close=2500.0)
            snap_m15 = _make_snapshot(CandleTimeframe.M15, close=2500.0, ema_200=2480.0, ts=ts)
            snap_h1 = _make_snapshot(
                CandleTimeframe.H1, close=2500.0, ema_20=2494.0, ema_50=2488.0, ema_200=2475.0,
                rsi_14=56.0, macd_line=1.5, macd_signal=1.0, macd_hist=0.5, atr_14=8.0, adx_14=28.0, ts=ts,
            )
            snap_h4 = _make_snapshot(CandleTimeframe.H4, close=2500.0, ema_50=2485.0, ts=ts)
            snap_d1 = _make_snapshot(CandleTimeframe.D1, close=2500.0, ema_20=2460.0, ts=ts)
        else:
            pair = _make_pair(ts, bid_close=2460.0)
            snap_m15 = _make_snapshot(CandleTimeframe.M15, close=2460.0, ema_200=2480.0, ts=ts)
            snap_h1 = _make_snapshot(
                CandleTimeframe.H1, close=2460.0, ema_20=2466.0, ema_50=2472.0, ema_200=2490.0,
                rsi_14=44.0, macd_line=-1.5, macd_signal=-1.0, macd_hist=-0.5, atr_14=8.0, adx_14=28.0, ts=ts,
            )
            snap_h4 = _make_snapshot(CandleTimeframe.H4, close=2460.0, ema_50=2475.0, ts=ts)
            snap_d1 = _make_snapshot(CandleTimeframe.D1, close=2460.0, ema_20=2485.0, ts=ts)
        return pair, snap_m15, snap_h1, snap_h4, snap_d1

    def test_htf_macro_gates_h4_and_d1(self):
        ts = datetime(2024, 6, 5, 14, 0, tzinfo=timezone.utc)
        pair, m15, h1, h4, d1 = self._base_inputs("BUY", ts)
        # Bearish H4 rejects BUY
        h4_bear = _make_snapshot(CandleTimeframe.H4, close=2500.0, ema_50=2510.0, ts=ts)
        spec_h4 = ResearchVariantSpec("T_H4", "1", "H1", "H4", "", htf_macro_gate="H4_EMA50")
        d, _, _, _ = evaluate_variant_signal(spec_h4, ts, pair, m15, h1, h4_bear, d1)
        assert d == SignalDirection.NO_TRADE

        d_ok, _, _, _ = evaluate_variant_signal(spec_h4, ts, pair, m15, h1, h4, d1)
        assert d_ok == SignalDirection.BUY

        # Bearish D1 rejects BUY
        d1_bear = _make_snapshot(CandleTimeframe.D1, close=2500.0, ema_20=2520.0, ts=ts)
        spec_d1 = ResearchVariantSpec("T_D1", "1", "H1", "D1", "", htf_macro_gate="D1_EMA20")
        d2, _, _, _ = evaluate_variant_signal(spec_d1, ts, pair, m15, h1, h4, d1_bear)
        assert d2 == SignalDirection.NO_TRADE

    def test_adx_band_and_extension_gates(self):
        ts = datetime(2024, 6, 5, 14, 0, tzinfo=timezone.utc)
        pair, m15, h1, h4, d1 = self._base_inputs("BUY", ts)
        # h1.adx_14 == 28.0; band [26, 40] passes, [30, 40] rejects, [22, 27] rejects
        spec_pass = ResearchVariantSpec("T_ADX1", "2", "H2", "ADX", "", adx_min=26.0, adx_max=40.0)
        assert evaluate_variant_signal(spec_pass, ts, pair, m15, h1, h4, d1)[0] == SignalDirection.BUY

        spec_fail_min = ResearchVariantSpec("T_ADX2", "2", "H2", "ADX", "", adx_min=30.0)
        assert evaluate_variant_signal(spec_fail_min, ts, pair, m15, h1, h4, d1)[0] == SignalDirection.NO_TRADE

        spec_fail_max = ResearchVariantSpec("T_ADX3", "2", "H2", "ADX", "", adx_min=22.0, adx_max=27.0)
        assert evaluate_variant_signal(spec_fail_max, ts, pair, m15, h1, h4, d1)[0] == SignalDirection.NO_TRADE

        # M15 extension = |2500 - 2480| / 8 = 2.5 ATR
        spec_ext_reject = ResearchVariantSpec("T_EXT", "3", "H3", "Ext", "", max_m15_ext_atr=2.0)
        assert evaluate_variant_signal(spec_ext_reject, ts, pair, m15, h1, h4, d1)[0] == SignalDirection.NO_TRADE

        spec_ext_ok = ResearchVariantSpec("T_EXT2", "3", "H3", "Ext", "", min_m15_ext_atr=1.5, max_m15_ext_atr=3.0)
        assert evaluate_variant_signal(spec_ext_ok, ts, pair, m15, h1, h4, d1)[0] == SignalDirection.BUY

    def test_counter_trend_session_weekday_atr_and_asym_gates(self):
        ts_asian_mon = datetime(2024, 6, 3, 2, 0, tzinfo=timezone.utc)  # Monday 02:00 UTC
        pair, m15, h1_bull, h4, d1 = self._base_inputs("BUY", ts_asian_mon)

        # H1 counter-trend BUY when H1 close <= H1 EMA200
        h1_ct = _make_snapshot(
            CandleTimeframe.H1, close=2500.0, ema_20=2495.0, ema_50=2490.0, ema_200=2515.0,
            rsi_14=56.0, macd_line=1.5, macd_signal=1.0, macd_hist=0.5, atr_14=8.0, adx_14=28.0, ts=ts_asian_mon,
        )
        spec_h1_align = ResearchVariantSpec("T_H1", "4", "H4", "H1", "", require_h1_ema200_align=True)
        assert evaluate_variant_signal(spec_h1_align, ts_asian_mon, pair, m15, h1_ct, h4, d1)[0] == SignalDirection.NO_TRADE

        # Session & weekday rejection on Monday 02:00 UTC
        spec_no_asian_buy = ResearchVariantSpec("T_AB", "5", "H5", "AB", "", session_gate="NO_ASIAN_BUY")
        assert evaluate_variant_signal(spec_no_asian_buy, ts_asian_mon, pair, m15, h1_bull, h4, d1)[0] == SignalDirection.NO_TRADE

        spec_wed_fri = ResearchVariantSpec("T_WF", "5", "H5", "WF", "", weekday_gate="WED_TO_FRI")
        assert evaluate_variant_signal(spec_wed_fri, ts_asian_mon, pair, m15, h1_bull, h4, d1)[0] == SignalDirection.NO_TRADE

        # ATR% = 8.0 / 2500.0 * 100 = 0.32%
        spec_atr_reject = ResearchVariantSpec("T_ATR", "6", "H6", "ATR", "", atr_pct_min=0.40)
        assert evaluate_variant_signal(spec_atr_reject, ts_asian_mon, pair, m15, h1_bull, h4, d1)[0] == SignalDirection.NO_TRADE

        # BUY_ONLY rejects SELL
        ts_wed = datetime(2024, 6, 5, 14, 0, tzinfo=timezone.utc)
        p_s, m15_s, h1_s, h4_s, d1_s = self._base_inputs("SELL", ts_wed)
        spec_buy_only = ResearchVariantSpec("T_BO", "8", "H8", "BO", "", direction_policy="BUY_ONLY")
        assert evaluate_variant_signal(spec_buy_only, ts_wed, p_s, m15_s, h1_s, h4_s, d1_s)[0] == SignalDirection.NO_TRADE

        # ASYM_REGIME requires ADX>=28 for SELL (h1_s has 28.0 -> passes; ADX=27.0 -> fails)
        spec_asym = ResearchVariantSpec("T_AS", "8", "H8", "AS", "", direction_policy="ASYM_REGIME")
        assert evaluate_variant_signal(spec_asym, ts_wed, p_s, m15_s, h1_s, h4_s, d1_s)[0] == SignalDirection.SELL
        h1_s_weak = _make_snapshot(
            CandleTimeframe.H1, close=2460.0, ema_20=2466.0, ema_50=2472.0, ema_200=2490.0,
            rsi_14=44.0, macd_line=-1.5, macd_signal=-1.0, macd_hist=-0.5, atr_14=8.0, adx_14=27.0, ts=ts_wed,
        )
        assert evaluate_variant_signal(spec_asym, ts_wed, p_s, m15_s, h1_s_weak, h4_s, d1_s)[0] == SignalDirection.NO_TRADE


class TestExitsAndMultipleTesting:

    def test_exit_modes_reconcile_on_synthetic_tape(self):
        pairs = _build_synthetic_m1_pairs(total_hours=440)
        tape = build_year_precomputed_tape(pairs, year=2024)
        eval_start = datetime(2024, 1, 12, 0, 0, tzinfo=timezone.utc)

        for mode in ("BREAKEVEN_1R", "ATR_TRAIL_1R", "PARTIAL_50_1R_BE"):
            spec = ResearchVariantSpec(
                variant_id=f"TEST_{mode}",
                research_direction="7. Exit",
                hypothesis_id="H7",
                title=mode,
                description=mode,
                exit_mode=mode,
            )
            res = run_variant_on_tape(tape, spec, eval_start_utc=eval_start)
            assert res["trades"] >= 1
            assert res["gross_pnl"] - res["total_friction"] == pytest.approx(res["net_pnl"], abs=0.05)

    def test_multiple_testing_correction_dsr_and_bh_fdr(self):
        fake_variants = [
            {
                "variant_id": f"V{i}",
                "trades": 12,
                "per_trade_sharpe": 0.03 * i,
                "raw_one_sided_p_value": 0.01 * (i + 1),
                "trade_pnls": [10.0, -4.0, 12.0, -3.0, 8.0, 15.0, 9.0, -5.0, 14.0, 11.0, -2.0, 16.0],
            }
            for i in range(10)
        ]
        res_10 = apply_multiple_testing_correction(fake_variants, alpha=0.05)
        res_1 = apply_multiple_testing_correction([fake_variants[-1]], alpha=0.05)
        assert len(res_10) == 10
        # k=10 must penalize DSR strictly below or equal to k=1 for identical return streams
        assert res_10[-1]["deflated_sharpe_ratio"] <= res_1[0]["deflated_sharpe_ratio"]
        # BH-FDR adjusted q-value must be >= raw p-value
        for item in res_10:
            assert item["bh_fdr_q_value"] >= item["raw_p_value"]
