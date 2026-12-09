"""
Unit tests for StatisticalEvaluator.
Project: XAUUSD AI TRADER v2.1
Mode: STRICT PAPER / SIMULATION ONLY
"""
import pytest
from datetime import datetime, timezone, timedelta
from backend.storage.models import PaperPositionRecord, PositionStatus, ExitReason
from backend.reporting.statistical_evaluator import StatisticalEvaluator, StatisticalEvaluationReport


def make_dummy_trade(pos_id: str, pnl: float, direction: str = "BUY") -> PaperPositionRecord:
    now = datetime(2026, 11, 28, 10, 0, 0, tzinfo=timezone.utc)
    return PaperPositionRecord(
        position_id=pos_id,
        symbol="XAUUSD",
        direction=direction,
        lots=0.10,
        entry_price=2680.0,
        sl_price=2675.0,
        tp_price=2690.0,
        spread_at_open_points=25.0,
        slippage_at_open_points=5.0,
        commission=0.70,
        status=PositionStatus.CLOSED,
        opened_at_utc=now,
        closed_at_utc=now + timedelta(hours=1),
        exit_price=2690.0 if pnl > 0 else 2675.0,
        exit_reason=ExitReason.TAKE_PROFIT if pnl > 0 else ExitReason.STOP_LOSS,
        realized_pnl=pnl,
        idempotency_key=f"idemp-{pos_id}"
    )


def test_empty_positions():
    evaluator = StatisticalEvaluator([])
    report = evaluator.evaluate()
    assert report.sample_size == 0
    assert report.sample_size_classification == "NO_DATA"


def test_small_sample_size_warning():
    # 10 trades (< 30)
    trades = [make_dummy_trade(f"p-{i}", 50.0 if i % 2 == 0 else -30.0) for i in range(10)]
    evaluator = StatisticalEvaluator(trades)
    report = evaluator.evaluate()

    assert report.sample_size == 10
    assert report.sample_size_classification == "INSUFFICIENT"
    assert report.statistical_validity_warning is not None
    assert "INSUFFICIENT SAMPLE SIZE" in report.statistical_validity_warning
    assert report.is_statistically_edge_proven is False


def test_robust_sample_size_and_confidence_interval():
    # 60 trades with positive mean
    trades = []
    for i in range(60):
        # 40 wins (+60.0), 20 losses (-40.0)
        pnl = 60.0 if i < 40 else -40.0
        trades.append(make_dummy_trade(f"p-{i}", pnl, direction="BUY" if i % 2 == 0 else "SELL"))

    evaluator = StatisticalEvaluator(trades)
    report = evaluator.evaluate()

    assert report.sample_size == 60
    assert report.sample_size_classification == "ROBUST"
    assert report.mean_trade_pnl > 0.0
    assert report.ci_95_lower > 0.0  # Confidently positive
    assert not report.ci_crosses_zero
    assert report.is_statistically_edge_proven is True
    assert len(report.sensitivity_scenarios) == 3

    md = evaluator.format_markdown(report)
    assert "STATISTICAL RELIABILITY & ROBUSTNESS EVALUATION REPORT" in md
    assert "Baseline (1.0x Friction)" in md
