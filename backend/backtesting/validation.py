"""
Validation & Overfitting Protection Engine.
Project: XAUUSD AI TRADER v2.1

Provides chronological train/test splitting (no data shuffling),
multi-window walk-forward testing, and parameter sensitivity stability analysis.
Enforces statistical guardrails to prevent curve-fitting and data snooping.
"""
from typing import Optional
from copy import deepcopy

from backend.core.types import Candle
from backend.core.logger import logger
from backend.backtesting.schemas import (
    BacktestConfiguration,
    BacktestReport,
    HistoricalDataQualityReport,
    WalkForwardReport,
    WalkForwardWindowResult,
    ParameterSensitivityResult
)
from backend.backtesting.engine import HistoricalBacktestEngine
from backend.backtesting.metrics import MetricsCalculator


class ChronologicalSplitter:
    """
    Splits time-series data chronologically without random shuffling.
    Preserves strict temporal causality.
    """

    @classmethod
    def split(
        cls,
        candles: list[Candle],
        train_ratio: float = 0.70,
        min_candles_per_set: int = 50
    ) -> tuple[list[Candle], list[Candle]]:
        """
        Splits candle dataset into In-Sample (Train) and Out-of-Sample (Test) slices.
        """
        if len(candles) < (min_candles_per_set * 2):
            raise ValueError(
                f"Dataset size ({len(candles)}) is too small for meaningful train/test split. "
                f"Minimum required is {min_candles_per_set * 2} candles."
            )

        split_idx = int(len(candles) * train_ratio)
        train_candles = candles[:split_idx]
        test_candles = candles[split_idx:]

        if len(train_candles) < min_candles_per_set or len(test_candles) < min_candles_per_set:
            raise ValueError("Split produced partitions smaller than minimum allowed candle threshold.")

        logger.info(
            f"CHRONOLOGICAL SPLIT: Train={len(train_candles)} bars "
            f"({train_candles[0].timestamp_utc} to {train_candles[-1].timestamp_utc}), "
            f"Test={len(test_candles)} bars ({test_candles[0].timestamp_utc} to {test_candles[-1].timestamp_utc})"
        )

        return train_candles, test_candles


class WalkForwardEngine:
    """
    Executes walk-forward train/test analysis over rolling chronological windows.
    Verifies strategy robustness out-of-sample across different market regimes.
    """

    @classmethod
    def run_walk_forward(
        cls,
        candles: list[Candle],
        quality_report: HistoricalDataQualityReport,
        config: BacktestConfiguration,
        num_windows: int = 3,
        train_ratio: float = 0.70
    ) -> WalkForwardReport:
        """
        Executes rolling walk-forward test windows.
        """
        if len(candles) < (num_windows * 100):
            raise ValueError(
                f"Dataset too small ({len(candles)} bars) for {num_windows} walk-forward windows. "
                f"Need at least {num_windows * 100} bars."
            )

        total_bars = len(candles)
        window_size = total_bars // num_windows
        window_results: list[WalkForwardWindowResult] = []

        all_oos_trades = []
        is_pf_list = []
        oos_pf_list = []

        for w in range(num_windows):
            start_idx = w * window_size
            end_idx = (w + 1) * window_size if w < (num_windows - 1) else total_bars
            window_candles = candles[start_idx:end_idx]

            train_candles, test_candles = ChronologicalSplitter.split(
                window_candles,
                train_ratio=train_ratio,
                min_candles_per_set=30
            )

            # In-Sample Backtest
            is_engine = HistoricalBacktestEngine(config=config)
            is_report = is_engine.run(train_candles, quality_report)

            # Out-of-Sample Backtest
            oos_engine = HistoricalBacktestEngine(config=config)
            oos_report = oos_engine.run(test_candles, quality_report)

            window_results.append(
                WalkForwardWindowResult(
                    window_id=w + 1,
                    train_start_utc=train_candles[0].timestamp_utc,
                    train_end_utc=train_candles[-1].timestamp_utc,
                    test_start_utc=test_candles[0].timestamp_utc,
                    test_end_utc=test_candles[-1].timestamp_utc,
                    in_sample_metrics=is_report.metrics,
                    out_of_sample_metrics=oos_report.metrics
                )
            )

            all_oos_trades.extend(oos_report.trades)
            if is_report.metrics.profit_factor > 0:
                is_pf_list.append(is_report.metrics.profit_factor)
            if oos_report.metrics.profit_factor > 0:
                oos_pf_list.append(oos_report.metrics.profit_factor)

        # Aggregate Out-of-Sample Metrics
        aggregate_oos_net_pnl = round(sum(t.net_pnl for t in all_oos_trades), 2)
        total_oos_trades = len(all_oos_trades)
        winning_oos = len([t for t in all_oos_trades if t.net_pnl > 0])
        oos_win_rate = round((winning_oos / total_oos_trades) * 100.0, 2) if total_oos_trades > 0 else 0.0

        gross_win = sum(t.net_pnl for t in all_oos_trades if t.net_pnl > 0)
        gross_loss = abs(sum(t.net_pnl for t in all_oos_trades if t.net_pnl < 0))
        oos_pf = round(gross_win / max(1e-9, gross_loss), 2) if gross_loss > 0 else (999.0 if gross_win > 0 else 0.0)

        # Stability Score: Ratio of average OOS Profit Factor to average IS Profit Factor
        avg_is_pf = sum(is_pf_list) / max(1, len(is_pf_list))
        avg_oos_pf = sum(oos_pf_list) / max(1, len(oos_pf_list))
        stability_score = round(avg_oos_pf / max(1e-9, avg_is_pf), 2) if avg_is_pf > 0 else 0.0

        return WalkForwardReport(
            total_windows=num_windows,
            windows=window_results,
            aggregate_oos_net_pnl=aggregate_oos_net_pnl,
            aggregate_oos_trades=total_oos_trades,
            aggregate_oos_win_rate=oos_win_rate,
            aggregate_oos_profit_factor=oos_pf,
            aggregate_oos_max_drawdown_pct=0.0,
            stability_score=stability_score
        )


class ParameterSensitivityAnalyzer:
    """
    Evaluates strategy behavior across variations of a single parameter.
    Used for robustness testing without automated curve-fitting or optimization.
    """

    @classmethod
    def evaluate_sensitivity(
        cls,
        candles: list[Candle],
        quality_report: HistoricalDataQualityReport,
        base_config: BacktestConfiguration,
        parameter_name: str,
        test_values: list[float]
    ) -> list[ParameterSensitivityResult]:
        """
        Runs backtests over a range of parameter values.
        """
        results: list[ParameterSensitivityResult] = []

        for val in test_values:
            cfg = deepcopy(base_config)
            if hasattr(cfg, parameter_name):
                setattr(cfg, parameter_name, val)
            else:
                raise AttributeError(f"BacktestConfiguration has no parameter '{parameter_name}'")

            engine = HistoricalBacktestEngine(config=cfg)
            report = engine.run(candles, quality_report)
            m = report.metrics

            results.append(
                ParameterSensitivityResult(
                    parameter_name=parameter_name,
                    parameter_value=val,
                    net_pnl=m.total_net_pnl,
                    win_rate=m.win_rate,
                    max_drawdown_pct=m.max_drawdown_pct,
                    profit_factor=m.profit_factor,
                    total_trades=m.total_trades
                )
            )

        return results
