"""
Phase 10: Final Strategy Decision Framework.
Project: XAUUSD AI TRADER v2.1
Mode: STRICT PAPER / SIMULATION ONLY

Provides a formal, evidence-based decision engine for Candidate C.
Defines explicit quantitative criteria for GO, CONDITIONAL GO, and NO-GO.

CRITICAL INVARIANT:
This framework is preparatory logic for evaluating future 60-day observation data.
No final profitability conclusion or live trading deployment can be approved
prior to completing genuine forward paper observation.
"""
from enum import Enum
from typing import Optional, List, Dict, Any
from datetime import datetime, timezone
from dataclasses import dataclass, field

from backend.observation.models import ObservationLifecycleSummary, ObservationLifecycleStatus
from backend.reporting.paper_performance_tracker import PaperPerformanceReport
from backend.reporting.statistical_evaluator import StatisticalEvaluationReport


class DecisionOutcome(str, Enum):
    GO = "GO"
    CONDITIONAL_GO = "CONDITIONAL_GO"
    NO_GO = "NO_GO"


@dataclass
class DecisionGateResult:
    gate_id: str
    gate_name: str
    is_passed: bool
    observed_value: str
    required_threshold: str
    details: str
    severity_on_failure: str  # "FATAL" -> NO_GO, "CONDITIONAL" -> CONDITIONAL_GO


@dataclass
class StrategyDecisionReport:
    generated_at_utc: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    outcome: DecisionOutcome = DecisionOutcome.CONDITIONAL_GO
    gates: List[DecisionGateResult] = field(default_factory=list)
    executive_justification: str = ""
    actionable_recommendations: List[str] = field(default_factory=list)
    is_live_trading_prohibited: bool = True  # Strict safeguard: Never permits real-money execution


class StrategyDecisionFramework:
    """
    Evaluates Candidate C performance telemetry against 6 non-negotiable decision gates:
    Gate 1: Forward Observation Duration (>= 60 valid observation days).
    Gate 2: Trade Sample Size (>= 40 completed trades).
    Gate 3: Net Financial Expectancy (Mean trade PnL > 0 and 95% CI lower bound > 0).
    Gate 4: Drawdown & Risk Preservation (Max DD <= 5.0%, zero risk control breaches).
    Gate 5: Cost Resilience (Profitable under 1.5x friction stress scenario).
    Gate 6: Data & Operational Integrity (Zero DB corruption, zero unhandled daemon halts).
    """
    def __init__(
        self,
        lifecycle: ObservationLifecycleSummary,
        performance: PaperPerformanceReport,
        statistical: StatisticalEvaluationReport
    ):
        self.lifecycle = lifecycle
        self.performance = performance
        self.statistical = statistical

    def evaluate(self) -> StrategyDecisionReport:
        gates: List[DecisionGateResult] = []

        # Gate 1: 60-Day Forward Observation Duration
        g1_passed = self.lifecycle.valid_observation_days >= self.lifecycle.target_valid_days
        gates.append(DecisionGateResult(
            gate_id="GATE_1_DURATION",
            gate_name="60-Day Forward Observation Duration",
            is_passed=g1_passed,
            observed_value=f"{self.lifecycle.valid_observation_days}/{self.lifecycle.target_valid_days} valid days",
            required_threshold=f">= {self.lifecycle.target_valid_days} valid days",
            details="Observation campaign duration must reach 60 verified valid observation days.",
            severity_on_failure="CONDITIONAL"
        ))

        # Gate 2: Trade Sample Size
        min_trades = 40
        g2_passed = self.performance.closed_trades >= min_trades
        gates.append(DecisionGateResult(
            gate_id="GATE_2_SAMPLE_SIZE",
            gate_name="Statistical Sample Size",
            is_passed=g2_passed,
            observed_value=f"{self.performance.closed_trades} trades",
            required_threshold=f">= {min_trades} closed trades",
            details="Trade count must satisfy minimal significance thresholds to limit sample variance.",
            severity_on_failure="CONDITIONAL"
        ))

        # Gate 3: Net Expectancy & Positive Edge
        g3_passed = (
            self.performance.expectancy_per_trade > 0.0
            and self.statistical.ci_95_lower > 0.0
            and not self.statistical.ci_crosses_zero
        )
        gates.append(DecisionGateResult(
            gate_id="GATE_3_NET_EXPECTANCY",
            gate_name="Positive Net Expectancy & 95% Confidence Edge",
            is_passed=g3_passed,
            observed_value=f"Exp=${self.performance.expectancy_per_trade:.2f}, 95% CI=[${self.statistical.ci_95_lower:.2f}, ${self.statistical.ci_95_upper:.2f}]",
            required_threshold="Expectancy > $0.00 and 95% CI Lower Bound > $0.00",
            details="Net expectancy after full Convention B friction must be strictly positive with 95% confidence.",
            severity_on_failure="FATAL"
        ))

        # Gate 4: Drawdown & Risk Preservation
        max_dd_limit = 5.0  # 5.0%
        g4_passed = (
            self.performance.max_drawdown_pct <= max_dd_limit
            and self.lifecycle.active_circuit_breakers_count == 0
        )
        gates.append(DecisionGateResult(
            gate_id="GATE_4_RISK_PRESERVATION",
            gate_name="Capital Preservation & Max Drawdown",
            is_passed=g4_passed,
            observed_value=f"Max DD={self.performance.max_drawdown_pct:.2f}%, Active Breakers={self.lifecycle.active_circuit_breakers_count}",
            required_threshold=f"Max DD <= {max_dd_limit:.1f}% and Zero Breakers Active",
            details="Peak-to-trough equity drawdown must remain within the approved 5.0% threshold.",
            severity_on_failure="FATAL"
        ))

        # Gate 5: Transaction Cost Sensitivity
        scenario_1_5x = next((s for s in self.statistical.sensitivity_scenarios if s.friction_multiplier == 1.5), None)
        g5_passed = scenario_1_5x.is_still_profitable if scenario_1_5x else False
        gates.append(DecisionGateResult(
            gate_id="GATE_5_COST_RESILIENCE",
            gate_name="Friction & Spread Stress Resilience",
            is_passed=g5_passed,
            observed_value=f"Profitable at 1.5x Friction: {g5_passed} (Adj PnL=${scenario_1_5x.adjusted_net_pnl if scenario_1_5x else 0.0})",
            required_threshold="Net PnL > $0.00 under 1.5x friction stress",
            details="Strategy edge must survive adverse spread widening and execution slippage spikes.",
            severity_on_failure="FATAL"
        ))

        # Gate 6: Operational & Data Integrity
        g6_passed = (self.lifecycle.system_failure_days == 0)
        gates.append(DecisionGateResult(
            gate_id="GATE_6_OPERATIONAL_INTEGRITY",
            gate_name="Operational & Data Integrity",
            is_passed=g6_passed,
            observed_value=f"System Failure Days: {self.lifecycle.system_failure_days}",
            required_threshold="0 system failure days",
            details="Runtime must operate without unhandled daemon crashes or data corruption.",
            severity_on_failure="FATAL"
        ))

        # Determine Outcome
        has_fatal_failure = any(not g.is_passed and g.severity_on_failure == "FATAL" for g in gates)
        all_passed = all(g.is_passed for g in gates)

        if has_fatal_failure:
            outcome = DecisionOutcome.NO_GO
            justification = (
                "NO-GO: The strategy failed one or more critical financial, risk, or integrity gates. "
                "Expectancy is negative, drawdown exceeded safe limits, or cost stress eroded the edge."
            )
            recommendations = [
                "Do NOT deploy Candidate C to live or extended observation without structural redesign.",
                "Conduct forensic audit of losing trades and session attribution.",
                "Re-evaluate H1 ATR sizing multiplier and stop loss distance."
            ]
        elif all_passed:
            outcome = DecisionOutcome.GO
            justification = (
                "GO: Candidate C satisfied all 6 decision gates across the complete 60-day observation. "
                "Net expectancy is positive with 95% statistical confidence, drawdown remained below 5%, "
                "and risk controls operated flawlessly."
            )
            recommendations = [
                "Candidate C has fulfilled all paper observation milestones.",
                "Note: Real-money live broker deployment remains PROHIBITED until formal human capital authorization."
            ]
        else:
            outcome = DecisionOutcome.CONDITIONAL_GO
            justification = (
                "CONDITIONAL GO: Critical safety and risk limits were preserved, but forward observation "
                "is incomplete or statistical sample size is insufficient to prove statistical significance."
            )
            recommendations = [
                "Continue or start the controlled 60-day forward paper observation.",
                "Accumulate genuine live tick data until N >= 60 valid observation days are reached.",
                "Maintain frozen risk controls: 0.5% risk cap, 80-point spread gate, Convention B execution."
            ]

        return StrategyDecisionReport(
            outcome=outcome,
            gates=gates,
            executive_justification=justification,
            actionable_recommendations=recommendations,
            is_live_trading_prohibited=True
        )

    def format_markdown(self, report: StrategyDecisionReport) -> str:
        """Renders the decision framework audit report in structured GitHub-flavored Markdown."""
        lines = [
            "# CANDIDATE C STRATEGY DECISION EVALUATION REPORT",
            f"**Evaluation Timestamp:** {report.generated_at_utc.strftime('%Y-%m-%d %H:%M:%S UTC')}  ",
            f"**Final Verdict:** `[{report.outcome.value}]`  ",
            f"**Real-Money Deployment Status:** `PROHIBITED` (Strict Paper Simulation Only)  ",
            "",
            "## 1. Executive Summary & Justification",
            f"> {report.executive_justification}",
            "",
            "## 2. Decision Gate Evaluation Matrix",
            "| Gate ID | Decision Criterion | Observed Metric | Required Threshold | Status |",
            "| :--- | :--- | :--- | :--- | :---: |"
        ]
        for g in report.gates:
            status_badge = "PASSED" if g.is_passed else ("FAILED" if g.severity_on_failure == "FATAL" else "PENDING")
            lines.append(
                f"| `{g.gate_id}` | {g.gate_name} | `{g.observed_value}` | `{g.required_threshold}` | `{status_badge}` |"
            )

        lines.extend([
            "",
            "## 3. Actionable Next Steps & Governance Recommendations",
        ])
        for r in report.actionable_recommendations:
            lines.append(f"- {r}")

        lines.extend([
            "",
            "> [!IMPORTANT]",
            "> **LEGAL & RISK GOVERNANCE DISCLAIMER:** This framework is a mathematical evaluation engine. "
            "No output from this framework constitutes an authorization for live capital risking or broker connectivity."
        ])

        return "\n".join(lines)
