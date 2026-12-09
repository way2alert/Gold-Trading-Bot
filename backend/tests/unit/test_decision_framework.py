"""
Unit tests for StrategyDecisionFramework.
Project: XAUUSD AI TRADER v2.1
Mode: STRICT PAPER / SIMULATION ONLY
"""
import pytest
from datetime import datetime, timezone

from backend.observation.models import ObservationLifecycleSummary, ObservationLifecycleStatus
from backend.reporting.paper_performance_tracker import PaperPerformanceReport
from backend.reporting.statistical_evaluator import (
    StatisticalEvaluationReport,
    CostSensitivityScenario
)
from backend.reporting.decision_framework import (
    StrategyDecisionFramework,
    DecisionOutcome,
    StrategyDecisionReport
)


def create_mock_telemetry(
    valid_days: int = 60,
    closed_trades: int = 50,
    expectancy: float = 35.0,
    ci_lower: float = 12.0,
    ci_upper: float = 58.0,
    max_dd_pct: float = 2.5,
    system_failures: int = 0,
    is_1_5x_profitable: bool = True
) -> tuple[ObservationLifecycleSummary, PaperPerformanceReport, StatisticalEvaluationReport]:
    lifecycle = ObservationLifecycleSummary(
        lifecycle_status=ObservationLifecycleStatus.COMPLETED if valid_days >= 60 else ObservationLifecycleStatus.IN_PROGRESS,
        target_valid_days=60,
        valid_observation_days=valid_days,
        calendar_days_elapsed=valid_days + 10,
        system_failure_days=system_failures
    )
    performance = PaperPerformanceReport(
        generated_at_utc=datetime.now(timezone.utc),
        database_path="test.db",
        initial_equity=10000.0,
        current_equity=10000.0 + (closed_trades * expectancy),
        net_pnl=closed_trades * expectancy,
        total_trades=closed_trades,
        closed_trades=closed_trades,
        expectancy_per_trade=expectancy,
        max_drawdown_pct=max_dd_pct
    )
    statistical = StatisticalEvaluationReport(
        sample_size=closed_trades,
        sample_size_classification="ROBUST" if closed_trades >= 50 else "PRELIMINARY",
        mean_trade_pnl=expectancy,
        ci_95_lower=ci_lower,
        ci_95_upper=ci_upper,
        ci_crosses_zero=(ci_lower <= 0 <= ci_upper),
        is_statistically_edge_proven=(closed_trades >= 30 and ci_lower > 0),
        sensitivity_scenarios=[
            CostSensitivityScenario(
                scenario_name="1.0x", friction_multiplier=1.0,
                total_friction_usd=150.0, adjusted_net_pnl=closed_trades * expectancy,
                adjusted_expectancy=expectancy, is_still_profitable=(expectancy > 0)
            ),
            CostSensitivityScenario(
                scenario_name="1.5x", friction_multiplier=1.5,
                total_friction_usd=225.0,
                adjusted_net_pnl=(closed_trades * expectancy) - 75.0,
                adjusted_expectancy=expectancy - 1.5,
                is_still_profitable=is_1_5x_profitable
            ),
        ]
    )
    return lifecycle, performance, statistical


def test_decision_framework_conditional_go_on_incomplete_observation():
    # 15 days out of 60 -> CONDITIONAL_GO
    lifecycle, perf, stat = create_mock_telemetry(valid_days=15, closed_trades=18)
    framework = StrategyDecisionFramework(lifecycle, perf, stat)
    report = framework.evaluate()

    assert report.outcome == DecisionOutcome.CONDITIONAL_GO
    assert "CONDITIONAL GO" in report.executive_justification
    assert report.is_live_trading_prohibited is True

    md = framework.format_markdown(report)
    assert "[CONDITIONAL_GO]" in md
    assert "PROHIBITED" in md


def test_decision_framework_no_go_on_negative_expectancy():
    # Negative expectancy -> NO_GO
    lifecycle, perf, stat = create_mock_telemetry(
        valid_days=60, closed_trades=60, expectancy=-15.0, ci_lower=-30.0, ci_upper=0.0
    )
    framework = StrategyDecisionFramework(lifecycle, perf, stat)
    report = framework.evaluate()

    assert report.outcome == DecisionOutcome.NO_GO
    assert "NO-GO" in report.executive_justification


def test_decision_framework_no_go_on_excessive_drawdown():
    # Drawdown 7.2% > 5.0% cap -> NO_GO
    lifecycle, perf, stat = create_mock_telemetry(valid_days=60, closed_trades=60, max_dd_pct=7.2)
    framework = StrategyDecisionFramework(lifecycle, perf, stat)
    report = framework.evaluate()

    assert report.outcome == DecisionOutcome.NO_GO


def test_decision_framework_go_on_full_completion():
    # All 6 criteria satisfied -> GO
    lifecycle, perf, stat = create_mock_telemetry(
        valid_days=60, closed_trades=55, expectancy=42.0, ci_lower=15.0, ci_upper=69.0, max_dd_pct=2.1
    )
    framework = StrategyDecisionFramework(lifecycle, perf, stat)
    report = framework.evaluate()

    assert report.outcome == DecisionOutcome.GO
    assert "GO:" in report.executive_justification
    assert all(g.is_passed for g in report.gates)
    assert report.is_live_trading_prohibited is True
