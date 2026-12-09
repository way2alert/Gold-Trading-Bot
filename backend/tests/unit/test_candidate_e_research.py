"""
Unit tests for Candidate E low-turnover H1/H4 swing research harness.
Project: XAUUSD AI TRADER v2.1
Mode: STRICTLY OFFLINE RESEARCH / ZERO 2026 ACCESS
"""
from backend.backtesting.research_candidate_e import (
    build_candidate_e_register,
    build_h1_swing_tape,
    run_candidate_e_on_tape,
)
from backend.tests.unit.test_candidate_d_research import _make_synthetic_m1_pairs


def test_candidate_e_swing_tape_and_variants_end_to_end():
    pairs = _make_synthetic_m1_pairs(days=18, spread=0.30)
    tape = build_h1_swing_tape(pairs, year=2024)
    assert len(tape.h1_contexts_by_idx) > 0

    specs = build_candidate_e_register()
    assert len(specs) == 4
    for spec in specs:
        res = run_candidate_e_on_tape(tape, spec)
        assert res["variant_id"] == spec.variant_id
        assert "npf" in res and "total_friction" in res
