"""
Statistical Reliability & Performance Evaluation Engine.
Project: XAUUSD AI TRADER v2.1
Mode: STRICT PAPER / SIMULATION ONLY

Performs rigorous statistical analysis on paper trading history:
1. Sample size adequacy checks (minimum 30/50 trade significance thresholds).
2. 95% Confidence Interval and Standard Error for trade expectancy.
3. Parametric distribution metrics (Mean, Median, StdDev, Skewness, Kurtosis).
4. Directional Long/Short balance and Session attribution.
5. Outlier detection (> 3 sigma).
6. Transaction cost sensitivity stress testing (1.5x and 2.0x friction scenarios).
7. Weekly, Monthly, and 60-day consolidated summary reporting (Markdown & JSON).
"""
import math
import json
from typing import Optional, List, Dict, Any
from datetime import datetime, timezone
from dataclasses import dataclass, field
import numpy as np

from backend.storage.models import PaperPositionRecord, PositionStatus
from backend.reporting.paper_performance_tracker import PaperPerformanceReport, PaperPerformanceTracker


# Student-t critical values for two-tailed 95% confidence (alpha = 0.05)
STUDENT_T_95 = {
    1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571,
    6: 2.447, 7: 2.365, 8: 2.306, 9: 2.262, 10: 2.228,
    15: 2.131, 20: 2.086, 25: 2.060, 30: 2.042, 40: 2.021,
    50: 2.009, 60: 2.000, 80: 1.990, 100: 1.984, 120: 1.980
}


def get_t_critical_95(df: int) -> float:
    """Returns two-tailed 95% Student-t critical value for given degrees of freedom."""
    if df <= 0:
        return 1.96
    if df in STUDENT_T_95:
        return STUDENT_T_95[df]
    keys = sorted(STUDENT_T_95.keys())
    for k in keys:
        if df <= k:
            return STUDENT_T_95[k]
    return 1.96  # Asymptote for large samples


@dataclass
class CostSensitivityScenario:
    scenario_name: str
    friction_multiplier: float
    total_friction_usd: float
    adjusted_net_pnl: float
    adjusted_expectancy: float
    is_still_profitable: bool


@dataclass
class StatisticalEvaluationReport:
    generated_at_utc: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    sample_size: int = 0
    sample_size_classification: str = "INSUFFICIENT"  # INSUFFICIENT (<30), PRELIMINARY (30-49), ROBUST (>=50)
    
    # Central Tendency & Dispersion
    mean_trade_pnl: float = 0.0
    median_trade_pnl: float = 0.0
    std_dev_pnl: float = 0.0
    standard_error: float = 0.0
    
    # 95% Confidence Interval for Mean Trade Expectancy
    ci_95_lower: float = 0.0
    ci_95_upper: float = 0.0
    ci_crosses_zero: bool = True
    
    # Distribution Shape
    skewness: float = 0.0
    kurtosis: float = 0.0
    
    # Directional Imbalance
    long_trades_count: int = 0
    short_trades_count: int = 0
    directional_balance_ratio: float = 0.0  # Min / Max (1.0 = perfectly balanced)
    
    # Outliers
    outliers_count: int = 0
    outlier_trades_pnl: List[float] = field(default_factory=list)
    
    # Cost Sensitivity Stress Test
    baseline_friction_usd: float = 0.0
    sensitivity_scenarios: List[CostSensitivityScenario] = field(default_factory=list)
    
    # Warnings & Assessment
    statistical_validity_warning: Optional[str] = None
    is_statistically_edge_proven: bool = False


class StatisticalEvaluator:
    """
    Computes mathematical and statistical validity metrics across closed paper positions.
    """
    def __init__(self, positions: List[PaperPositionRecord], initial_equity: float = 10000.0):
        self.closed_positions = [
            p for p in positions if p.status == PositionStatus.CLOSED and p.realized_pnl is not None
        ]
        self.initial_equity = initial_equity

    def evaluate(self) -> StatisticalEvaluationReport:
        n = len(self.closed_positions)
        report = StatisticalEvaluationReport(sample_size=n)

        if n == 0:
            report.sample_size_classification = "NO_DATA"
            report.statistical_validity_warning = "Zero closed trades recorded. Statistical analysis impossible."
            return report

        pnl_series = np.array([float(p.realized_pnl) for p in self.closed_positions], dtype=np.float64)

        # 1. Sample Size Classification
        if n < 30:
            report.sample_size_classification = "INSUFFICIENT"
            report.statistical_validity_warning = (
                f"INSUFFICIENT SAMPLE SIZE (N={n} < 30): Results carry high variance. "
                "The strategy CANNOT be declared statistically profitable based on this sample size."
            )
        elif n < 50:
            report.sample_size_classification = "PRELIMINARY"
            report.statistical_validity_warning = (
                f"PRELIMINARY SAMPLE SIZE (30 <= N={n} < 50): Moderate statistical significance. "
                "Additional forward observation recommended before capital deployment."
            )
        else:
            report.sample_size_classification = "ROBUST"
            report.statistical_validity_warning = None

        # 2. Central Tendency & Dispersion
        mean_pnl = float(np.mean(pnl_series))
        median_pnl = float(np.median(pnl_series))
        std_pnl = float(np.std(pnl_series, ddof=1)) if n > 1 else 0.0
        se_pnl = (std_pnl / math.sqrt(n)) if n > 0 else 0.0

        report.mean_trade_pnl = round(mean_pnl, 2)
        report.median_trade_pnl = round(median_pnl, 2)
        report.std_dev_pnl = round(std_pnl, 2)
        report.standard_error = round(se_pnl, 2)

        # 3. 95% Confidence Interval for Expectancy
        if n > 1:
            t_crit = get_t_critical_95(n - 1)
            margin = t_crit * se_pnl
            report.ci_95_lower = round(mean_pnl - margin, 2)
            report.ci_95_upper = round(mean_pnl + margin, 2)
            report.ci_crosses_zero = (report.ci_95_lower <= 0.0 <= report.ci_95_upper)
        else:
            report.ci_95_lower = round(mean_pnl, 2)
            report.ci_95_upper = round(mean_pnl, 2)
            report.ci_crosses_zero = True

        # Edge is only statistically proven if N >= 30, mean > 0, and CI lower bound > 0
        report.is_statistically_edge_proven = (
            n >= 30 and report.mean_trade_pnl > 0.0 and report.ci_95_lower > 0.0
        )

        # 4. Distribution Shape (Skewness & Kurtosis)
        if n >= 3 and std_pnl > 1e-6:
            z_scores = (pnl_series - mean_pnl) / std_pnl
            skew = float((n / ((n - 1) * (n - 2))) * np.sum(z_scores ** 3))
            report.skewness = round(skew, 2)
        if n >= 4 and std_pnl > 1e-6:
            z_scores = (pnl_series - mean_pnl) / std_pnl
            kurt = float(
                (n * (n + 1) / ((n - 1) * (n - 2) * (n - 3))) * np.sum(z_scores ** 4)
                - (3 * (n - 1) ** 2) / ((n - 2) * (n - 3))
            )
            report.kurtosis = round(kurt, 2)

        # 5. Directional Balance
        long_count = sum(1 for p in self.closed_positions if p.direction.upper() == "BUY")
        short_count = sum(1 for p in self.closed_positions if p.direction.upper() == "SELL")
        report.long_trades_count = long_count
        report.short_trades_count = short_count
        if max(long_count, short_count) > 0:
            report.directional_balance_ratio = round(
                min(long_count, short_count) / max(long_count, short_count), 2
            )

        # 6. Outlier Detection (> 3 sigma)
        if std_pnl > 1e-6:
            outliers = [float(p) for p in pnl_series if abs(p - mean_pnl) > 3.0 * std_pnl]
            report.outliers_count = len(outliers)
            report.outlier_trades_pnl = [round(x, 2) for x in outliers]

        # 7. Cost Sensitivity Stress Testing
        total_friction = sum(
            (p.spread_at_open_points * 0.01 * p.lots * 100.0)
            + (p.slippage_at_open_points * 0.01 * p.lots * 100.0)
            + p.commission + p.swap
            for p in self.closed_positions
        )
        report.baseline_friction_usd = round(total_friction, 2)
        total_net_pnl = float(np.sum(pnl_series))

        for mult in [1.0, 1.5, 2.0]:
            extra_friction = (mult - 1.0) * total_friction
            adj_net = round(total_net_pnl - extra_friction, 2)
            adj_exp = round(adj_net / n, 2)
            name = (
                "Baseline (1.0x Friction)" if mult == 1.0
                else f"Stress Scenario (+{(mult-1.0)*100:.0f}% Friction / {mult:.1f}x)"
            )
            report.sensitivity_scenarios.append(
                CostSensitivityScenario(
                    scenario_name=name,
                    friction_multiplier=mult,
                    total_friction_usd=round(total_friction * mult, 2),
                    adjusted_net_pnl=adj_net,
                    adjusted_expectancy=adj_exp,
                    is_still_profitable=(adj_net > 0.0)
                )
            )

        return report

    def format_markdown(self, report: StatisticalEvaluationReport) -> str:
        """Formats the statistical analysis into structured Markdown."""
        lines = [
            "# STATISTICAL RELIABILITY & ROBUSTNESS EVALUATION REPORT",
            f"**Generated At:** {report.generated_at_utc.strftime('%Y-%m-%d %H:%M:%S UTC')}  ",
            f"**Sample Size:** `{report.sample_size}` closed trades | Classification: `{report.sample_size_classification}`",
            "",
            "## 1. Trade Expectancy & Confidence Intervals",
            f"- **Mean Trade Expectancy ($\\\\mu$):** `$+`{report.mean_trade_pnl:.2f}/trade`",
            f"- **Median Trade PnL:** `$+`{report.median_trade_pnl:.2f}`",
            f"- **Standard Deviation ($\\\\sigma$):** `${report.std_dev_pnl:.2f}`",
            f"- **Standard Error ($SE$):** `${report.standard_error:.2f}`",
            f"- **95% Confidence Interval for Expectancy:** `[${report.ci_95_lower:.2f}, ${report.ci_95_upper:.2f}]`",
            f"- **Confidence Interval Crosses Zero:** `{'YES (Edge not statistically proven)' if report.ci_crosses_zero else 'NO (Statistically significant positive edge)'}`",
            f"- **Statistical Edge Proven:** `{'YES' if report.is_statistically_edge_proven else 'NO'}`",
            "",
            "## 2. Distribution Shape & Directional Balance",
            f"- **Skewness:** `{report.skewness:.2f}` (Asymmetry of returns)",
            f"- **Kurtosis:** `{report.kurtosis:.2f}` (Tail risk / fat tails)",
            f"- **Long / Short Balance:** Longs: `{report.long_trades_count}` | Shorts: `{report.short_trades_count}` (Balance Ratio: `{report.directional_balance_ratio:.2f}`)",
            f"- **Statistical Outliers (> 3\\\\sigma):** `{report.outliers_count}` trades {report.outlier_trades_pnl if report.outlier_trades_pnl else '(None)'}",
            "",
            "## 3. Transaction Cost Sensitivity Stress Test",
            "| Scenario | Friction Multiplier | Total Friction ($) | Adjusted Net PnL ($) | Expectancy ($/tr) | Status |",
            "| :--- | :---: | :---: | :---: | :---: | :---: |"
        ]
        for s in report.sensitivity_scenarios:
            status_str = "PROFITABLE" if s.is_still_profitable else "UNPROFITABLE"
            lines.append(
                f"| {s.scenario_name} | {s.friction_multiplier:.1f}x | ${s.total_friction_usd:.2f} | ${s.adjusted_net_pnl:.2f} | ${s.adjusted_expectancy:.2f} | `{status_str}` |"
            )

        if report.statistical_validity_warning:
            lines.extend([
                "",
                f"> [!WARNING] **STATISTICAL VALIDITY NOTICE:** {report.statistical_validity_warning}"
            ])

        return "\n".join(lines)
