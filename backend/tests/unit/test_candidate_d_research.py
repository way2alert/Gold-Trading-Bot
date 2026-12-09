"""
Unit tests for Candidate D structural multi-regime research harness.
Project: XAUUSD AI TRADER v2.1
Mode: STRICTLY OFFLINE RESEARCH / ZERO 2026 ACCESS
"""
from datetime import datetime, timedelta, timezone
import math
import pytest

from backend.backtesting.bid_ask_model import MatchedBidAskCandle
from backend.backtesting.research_candidate_d import (
    AsianBreakoutState,
    CandidateDSpec,
    assert_year_allowed_for_research,
    build_candidate_d_register,
    build_multitf_tape,
    run_candidate_d_on_tape,
)
from backend.core.types import Candle, CandleTimeframe


def _make_synthetic_m1_pairs(days: int = 12, spread: float = 0.30) -> list[MatchedBidAskCandle]:
    start = datetime(2024, 1, 2, 0, 0, tzinfo=timezone.utc)
    pairs: list[MatchedBidAskCandle] = []
    px = 2100.0
    for m in range(days * 1440):
        ts = start + timedelta(minutes=m)
        if ts.weekday() >= 5:
            continue
        # Smooth multi-day oscillation + drift so M15/H1/H4 warm up and trigger signals
        wave = 6.0 * math.sin(m / 180.0) + 0.012 * (m / 60.0)
        o = round(px + wave, 3)
        c = round(o + (0.25 if (m % 30) < 15 else -0.20), 3)
        h = round(max(o, c) + 0.35, 3)
        l = round(min(o, c) - 0.35, 3)
        bid_c = Candle(symbol="XAUUSD", timeframe=CandleTimeframe.M1, timestamp_utc=ts, open=o, high=h, low=l, close=c, volume=10.0)
        ask_c = Candle(symbol="XAUUSD", timeframe=CandleTimeframe.M1, timestamp_utc=ts, open=o + spread, high=h + spread, low=l + spread, close=c + spread, volume=10.0)
        sp_pts = round(spread / 0.01, 2)
        pairs.append(
            MatchedBidAskCandle(
                timestamp_utc=ts,
                bid=bid_c,
                ask=ask_c,
                spread_open_usd=spread,
                spread_close_usd=spread,
                spread_open_points=sp_pts,
                spread_close_points=sp_pts,
            )
        )
    return pairs


def test_2026_strictly_forbidden_in_candidate_d_research():
    with pytest.raises(ValueError, match="2026"):
        assert_year_allowed_for_research(2026)
    with pytest.raises(ValueError):
        assert_year_allowed_for_research(2027)
    for yr in (2019, 2020, 2021, 2022, 2023, 2024, 2025):
        assert_year_allowed_for_research(yr)


def test_multitf_tape_and_candidate_d_families_end_to_end():
    pairs = _make_synthetic_m1_pairs(days=18, spread=0.30)
    tape = build_multitf_tape(pairs, year=2024)
    assert len(tape.m15_contexts_by_idx) > 0

    # Zero-lookahead Asian box must be None before 07:00 UTC and populated after 07:00 UTC
    pre_07 = [ctx for idx, ctx in tape.m15_contexts_by_idx.items() if tape.timestamps_utc[idx].hour < 7]
    post_07 = [ctx for idx, ctx in tape.m15_contexts_by_idx.items() if tape.timestamps_utc[idx].hour >= 7]
    assert all(ctx.asian_high is None and ctx.asian_low is None for ctx in pre_07)
    assert any(ctx.asian_high is not None and ctx.asian_low is not None for ctx in post_07)

    specs = build_candidate_d_register()
    assert len(specs) == 8
    for spec in specs:
        res = run_candidate_d_on_tape(tape, spec)
        assert res["variant_id"] == spec.variant_id
        assert "npf" in res and "max_dd_pct" in res

    state = AsianBreakoutState()
    state.reset_if_new_day("2024-01-02")
    state.broke_up = True
    state.reset_if_new_day("2024-01-03")
    assert state.broke_up is False
