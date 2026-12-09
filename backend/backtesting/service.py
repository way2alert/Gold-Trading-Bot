"""
Backtest Execution & Isolation Service.
Project: XAUUSD AI TRADER v2.1 (Sub-Phase 6.3)

RESPONSIBILITIES:
1. Isolated Execution: CPU-intensive backtests execute in worker threads via asyncio.to_thread,
   preventing event loop blocking, broker thread starvation, or telemetry disruption.
2. Concurrency Restriction: Enforces at most ONE active running backtest job at any given time.
3. State Tracking: Tracks job state transitions (QUEUED -> RUNNING -> COMPLETED / FAILED).
4. Comprehensive Report Serialization: Generates complete, reproducible JSON reports conforming
   to Phase 5 & 6 requirements.
5. Strict Isolation: Completely separate from PaperBroker, live circuit breakers, and SQLite paper tables.
"""
import uuid
import asyncio
import threading
from datetime import datetime, timezone, timedelta
from enum import Enum
from pathlib import Path
from typing import Optional, Any
from pydantic import BaseModel, Field

from backend.core.logger import logger
from backend.core.types import Candle, CandleTimeframe
from backend.backtesting.schemas import (
    BacktestConfiguration,
    BacktestMode,
    BacktestReport,
    HistoricalDataQualityReport,
    TimestampConvention
)
from backend.backtesting.data_loader import HistoricalDataLoader, InvalidHistoricalDataError
from backend.backtesting.engine import HistoricalBacktestEngine, BacktestCancelledError
from backend.backtesting.validation import (
    ChronologicalSplitter,
    WalkForwardEngine,
    ParameterSensitivityAnalyzer
)
from backend.backtesting.reporter import BacktestReportFormatter


MAX_CSV_CONTENT_BYTES: int = 5 * 1024 * 1024  # 5 MB
MAX_DATASET_CANDLES: int = 100_000


class BacktestStatus(str, Enum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class BacktestRunRequest(BaseModel):
    """Client request schema for initiating a historical backtest."""
    dataset_path: Optional[str] = Field(None, description="Absolute or relative path to CSV dataset on disk")
    csv_content: Optional[str] = Field(None, max_length=MAX_CSV_CONTENT_BYTES, description="Direct raw CSV text content (max 5MB)")
    synthetic_candles_count: Optional[int] = Field(None, ge=10, le=MAX_DATASET_CANDLES, description="Synthetic candle count for testing")
    dataset_identifier: Optional[str] = Field(None, description="Custom identifier for dataset provenance")
    mode: BacktestMode = Field(default=BacktestMode.HISTORICAL_STRATEGY, description="Backtesting operational mode")
    initial_equity: float = Field(default=10000.0, gt=0, description="Initial balance in USD")
    risk_per_trade_pct: float = Field(default=0.5, gt=0, le=5.0, description="Risk budget per trade")
    max_daily_loss_pct: float = Field(default=1.5, gt=0, description="Max daily drawdown limit (%)")
    max_daily_trades: int = Field(default=3, ge=1, le=20, description="Max accepted entries per day")
    max_consecutive_losses: int = Field(default=2, ge=1, le=10, description="Max consecutive losses")
    spread_points: float = Field(default=30.0, ge=0, description="Simulated spread in points")
    slippage_points: float = Field(default=5.0, ge=0, description="Simulated adverse slippage in points ($0.05)")
    commission_per_lot: float = Field(default=5.00, ge=0, description="Round-turn commission per lot ($5.00)")
    swap_long_per_lot_day: float = Field(default=-12.50, description="Long overnight swap (-$12.50)")
    swap_short_per_lot_day: float = Field(default=4.20, description="Short overnight swap (+$4.20)")
    atr_sl_multiplier: float = Field(default=1.5, gt=0)
    atr_tp_multiplier: float = Field(default=3.0, gt=0)
    require_h1_warmup: bool = Field(default=True, description="Strictly enforce 200 H1 candles warm-up")
    include_train_test_split: bool = Field(default=False, description="Compute chronological train/test split")
    train_ratio: float = Field(default=0.70, gt=0.1, lt=0.95)
    include_walk_forward: bool = Field(default=False, description="Execute rolling walk-forward evaluation")
    walk_forward_windows: int = Field(default=3, ge=2, le=10)
    include_sensitivity: bool = Field(default=False, description="Execute parameter sensitivity evaluation")
    wait: bool = Field(default=False, description="If True, awaits completion and returns final result")


def generate_synthetic_m1_candles(
    start_utc: datetime,
    count: int = 400,
    base_price: float = 2650.0,
    volatility: float = 0.50
) -> list[Candle]:
    """Generates deterministic synthetic M1 candles for testing and validation."""
    candles: list[Candle] = []
    price = base_price

    for i in range(count):
        ts = start_utc + timedelta(minutes=i)
        drift = 0.08 * (1.0 if (i % 30 < 15) else -1.0) + 0.02
        open_ = round(price, 2)
        high = round(open_ + volatility + max(0.0, drift), 2)
        low = round(open_ - volatility + min(0.0, drift), 2)
        close = round(open_ + drift, 2)
        price = close

        candles.append(
            Candle(
                symbol="XAUUSD",
                timeframe=CandleTimeframe.M1,
                timestamp_utc=ts,
                open=open_,
                high=max(open_, high, close),
                low=min(open_, low, close),
                close=close,
                volume=100.0,
                is_closed=True,
                tick_count=100
            )
        )
    return candles


class BacktestJob:
    """Encapsulates the lifecycle, progress, and results of a backtest execution."""
    def __init__(self, backtest_id: str, request: BacktestRunRequest):
        self.backtest_id = backtest_id
        self.request = request
        self.status = BacktestStatus.QUEUED
        self.mode = request.mode
        self.created_at_utc = datetime.now(timezone.utc)
        self.started_at_utc: Optional[datetime] = None
        self.completed_at_utc: Optional[datetime] = None
        self.progress_pct: float = 0.0
        self.message: str = "Backtest queued"
        self.error: Optional[str] = None
        self.report_json: Optional[dict[str, Any]] = None
        self.report_markdown: Optional[str] = None
        self.task: Optional[asyncio.Task] = None
        self.cancel_event = threading.Event()
        self.is_worker_running: bool = False
        self._completed_event = asyncio.Event()
        self._thread_completed_event = threading.Event()

    def mark_started(self) -> None:
        if self.status in (BacktestStatus.CANCELLED, BacktestStatus.FAILED) or self.cancel_event.is_set():
            return
        self.status = BacktestStatus.RUNNING
        self.is_worker_running = True
        self.started_at_utc = datetime.now(timezone.utc)
        self.progress_pct = 10.0
        self.message = "Backtest execution in progress"

    def mark_completed(self, report_json: dict[str, Any], report_markdown: str) -> None:
        if self.status in (BacktestStatus.CANCELLED, BacktestStatus.FAILED) or self.cancel_event.is_set():
            logger.warning(
                f"[BacktestJob] Worker completed after job '{self.backtest_id}' was {self.status.value}. "
                "Discarding late completion."
            )
            return
        self.status = BacktestStatus.COMPLETED
        self.is_worker_running = False
        self.completed_at_utc = datetime.now(timezone.utc)
        self.progress_pct = 100.0
        self.message = "Backtest completed successfully"
        self.report_json = report_json
        self.report_markdown = report_markdown
        self._completed_event.set()
        self._thread_completed_event.set()

    def mark_cancelled(self, reason: str = "Backtest execution was cancelled.") -> None:
        self.cancel_event.set()  # Signal cooperative cancellation to worker thread
        if self.status in (BacktestStatus.COMPLETED, BacktestStatus.FAILED, BacktestStatus.CANCELLED):
            return
        self.status = BacktestStatus.CANCELLED
        self.completed_at_utc = datetime.now(timezone.utc)
        self.error = reason
        self.message = reason
        self._completed_event.set()
        if self.task is None:
            self._thread_completed_event.set()

    def mark_failed(self, error_message: str) -> None:
        if self.status in (BacktestStatus.COMPLETED, BacktestStatus.CANCELLED):
            return
        self.status = BacktestStatus.FAILED
        self.is_worker_running = False
        self.completed_at_utc = datetime.now(timezone.utc)
        self.error = error_message
        self.message = f"Backtest failed: {error_message}"
        self._completed_event.set()
        self._thread_completed_event.set()

    async def wait_completed(self, timeout_seconds: float = 60.0) -> None:
        """Awaits job completion and worker task termination with timeout."""
        try:
            loop = asyncio.get_running_loop()
            if self.task and not self.task.done():
                try:
                    if self.task.get_loop() == loop:
                        await asyncio.wait_for(asyncio.shield(self.task), timeout=timeout_seconds)
                except (asyncio.CancelledError, asyncio.TimeoutError):
                    pass
            # Cross-loop and thread-safe completion barrier:
            await asyncio.to_thread(self._thread_completed_event.wait, timeout_seconds)
        except (asyncio.TimeoutError, Exception):
            pass

    def to_status_dict(self) -> dict[str, Any]:
        return {
            "backtest_id": self.backtest_id,
            "status": self.status.value,
            "mode": self.mode.value,
            "progress_pct": self.progress_pct,
            "message": self.message,
            "created_at_utc": self.created_at_utc.isoformat(),
            "started_at_utc": self.started_at_utc.isoformat() if self.started_at_utc else None,
            "completed_at_utc": self.completed_at_utc.isoformat() if self.completed_at_utc else None,
            "error": self.error
        }

    def to_summary_dict(self) -> dict[str, Any]:
        summary = self.to_status_dict()
        if self.report_json:
            metrics = self.report_json.get("performance_metrics", {})
            summary["dataset_sha256"] = self.report_json.get("dataset_sha256")
            summary["total_trades"] = metrics.get("trade_count", 0)
            summary["win_rate"] = metrics.get("win_rate", 0.0)
            summary["net_pnl"] = self.report_json.get("equity_and_pnl", {}).get("total_net_pnl", 0.0)
            summary["is_valid_for_strategy_evaluation"] = self.report_json.get("validation_status", {}).get("is_valid_for_strategy_evaluation", False)
        return summary


class BacktestConcurrencyConflictError(Exception):
    """Raised when an attempt is made to run a backtest while another is already running."""
    pass


class BacktestManager:
    """
    Singleton Manager orchestrating isolated historical backtest execution.
    Enforces concurrency restrictions, thread-pool isolation, and error handling.
    """
    def __init__(self):
        self._jobs: dict[str, BacktestJob] = {}
        self._active_job_id: Optional[str] = None
        self._concurrency_lock = asyncio.Lock()

    @property
    def active_job_id(self) -> Optional[str]:
        return self._active_job_id

    def get_job(self, backtest_id: str) -> Optional[BacktestJob]:
        return self._jobs.get(backtest_id)

    def list_jobs(self, limit: int = 50) -> list[BacktestJob]:
        sorted_jobs = sorted(self._jobs.values(), key=lambda j: j.created_at_utc, reverse=True)
        return sorted_jobs[:limit]

    async def submit_backtest(self, request: BacktestRunRequest) -> BacktestJob:
        """
        Validates request and queues a new backtest job.
        Raises BacktestConcurrencyConflictError if a backtest worker is already executing.
        """
        async with self._concurrency_lock:
            # Check concurrency restriction: max 1 active running job or executing worker
            if self._active_job_id is not None:
                active_job = self._jobs.get(self._active_job_id)
                if active_job and (active_job.status == BacktestStatus.RUNNING or active_job.is_worker_running):
                    raise BacktestConcurrencyConflictError(
                        f"A backtest worker is currently executing (ID: {self._active_job_id}). "
                        f"Duplicate concurrent backtest runs are restricted to prevent CPU starvation."
                    )

            backtest_id = f"bt-{uuid.uuid4().hex[:10]}"
            job = BacktestJob(backtest_id=backtest_id, request=request)
            self._jobs[backtest_id] = job
            self._active_job_id = backtest_id

        # Launch background execution task in worker thread
        task = asyncio.create_task(self._execute_job_wrapper(job))
        job.task = task
        return job

    def cancel_job(self, backtest_id: str, reason: str = "Backtest execution was cancelled.") -> bool:
        """
        Cooperatively cancels a queued or running backtest job.
        Signals the job's cancel_event so the underlying worker thread terminates promptly.
        Does not immediately cancel the wrapper task, enabling clean completion and lock release.
        """
        job = self._jobs.get(backtest_id)
        if not job:
            return False
        if job.status in (BacktestStatus.COMPLETED, BacktestStatus.FAILED, BacktestStatus.CANCELLED):
            return False

        job.mark_cancelled(reason)
        return True

    async def _execute_job_wrapper(self, job: BacktestJob) -> None:
        # 1. Handle queued cancellation before worker dispatch
        if job.status == BacktestStatus.CANCELLED or job.cancel_event.is_set():
            logger.info(f"[BacktestManager] Job '{job.backtest_id}' was cancelled while queued. Skipping worker dispatch.")
            job.mark_cancelled("Backtest execution was cancelled while queued.")
            async with self._concurrency_lock:
                if self._active_job_id == job.backtest_id:
                    self._active_job_id = None
            job._completed_event.set()
            job._thread_completed_event.set()
            return

        job.mark_started()
        loop = asyncio.get_running_loop()
        worker_future = loop.run_in_executor(None, self._run_simulation_worker, job)

        try:
            # Shield worker_future so direct task cancellation does NOT detach from the worker thread
            report_json, report_md = await asyncio.shield(worker_future)
            job.mark_completed(report_json, report_md)
        except asyncio.CancelledError:
            logger.warning(f"[BacktestManager] Task for '{job.backtest_id}' received CancelledError. Awaiting cooperative worker exit.")
            job.mark_cancelled("Backtest execution was cancelled.")
            job.cancel_event.set()
            # Await the shielded worker_future to ensure the underlying OS thread has fully finished
            # BEFORE releasing the active slot in finally!
            try:
                await asyncio.shield(worker_future)
            except Exception:
                pass
            raise
        except BacktestCancelledError as cancel_err:
            logger.info(f"[BacktestManager] Backtest '{job.backtest_id}' stopped cooperatively.")
            job.mark_cancelled(str(cancel_err))
        except Exception as exc:
            logger.error(f"[BacktestManager] Backtest {job.backtest_id} failed: {exc}", exc_info=True)
            job.mark_failed(str(exc))
        finally:
            # At this exact point, worker_future is guaranteed to have finished!
            job.is_worker_running = False
            async with self._concurrency_lock:
                if self._active_job_id == job.backtest_id:
                    self._active_job_id = None
            job._completed_event.set()
            job._thread_completed_event.set()

    def _run_simulation_worker(self, job: BacktestJob) -> tuple[dict[str, Any], str]:
        """
        Synchronous worker function executed in an isolated thread.
        Does NOT touch live paper broker, live circuit breakers, or SQLite database.
        """
        job.is_worker_running = True
        try:
            req = job.request

            # 1. Ingest / Prepare Candles
            candles: list[Candle] = []
            quality_report: Optional[HistoricalDataQualityReport] = None

            if req.synthetic_candles_count:
                # Deterministic synthetic dataset
                t0 = datetime(2025, 1, 2, 8, 0, 0, tzinfo=timezone.utc)
                candles = generate_synthetic_m1_candles(t0, count=req.synthetic_candles_count)
                canonical_hash = HistoricalDataLoader.compute_canonical_hash(candles)
                available_h1 = len(candles) // 60
                req_warmup = 200 if (req.mode == BacktestMode.HISTORICAL_STRATEGY and req.require_h1_warmup) else 0
                is_warmup_sufficient = available_h1 >= req_warmup
                warning = (
                    f"NOT VALID FOR STRATEGY PERFORMANCE EVALUATION: Dataset has {available_h1} completed H1 bars, "
                    f"but strategy requires minimum {req_warmup} completed H1 candles for H1 EMA 200 warm-up."
                    if not is_warmup_sufficient else None
                )
                quality_report = HistoricalDataQualityReport(
                    symbol="XAUUSD",
                    dataset_identifier=req.dataset_identifier or f"synthetic_{req.synthetic_candles_count}_bars",
                    sha256_hash=canonical_hash,
                    timestamp_convention=TimestampConvention.START_OF_BAR,
                    total_raw_rows=len(candles),
                    valid_candles_count=len(candles),
                    start_timestamp_utc=candles[0].timestamp_utc,
                    end_timestamp_utc=candles[-1].timestamp_utc,
                    coverage_ratio_pct=100.0,
                    required_warmup_h1_bars=req_warmup,
                    available_h1_bars=available_h1,
                    is_warmup_sufficient=is_warmup_sufficient,
                    is_valid_for_strategy_evaluation=is_warmup_sufficient,
                    data_sufficiency_warning=warning,
                    is_valid_for_backtest=True
                )
            elif req.csv_content:
                candles, quality_report = HistoricalDataLoader.load_from_csv(
                    source=req.csv_content,
                    symbol="XAUUSD",
                    dataset_identifier=req.dataset_identifier or "direct_csv_payload",
                    required_h1_warmup=200 if (req.mode == BacktestMode.HISTORICAL_STRATEGY and req.require_h1_warmup) else 0
                )
            elif req.dataset_path:
                p = Path(req.dataset_path)
                if not p.is_file():
                    raise FileNotFoundError(f"Dataset file not found: {req.dataset_path}")
                candles, quality_report = HistoricalDataLoader.load_from_csv(
                    source=p,
                    symbol="XAUUSD",
                    dataset_identifier=req.dataset_identifier or p.name,
                    required_h1_warmup=200 if (req.mode == BacktestMode.HISTORICAL_STRATEGY and req.require_h1_warmup) else 0
                )
            else:
                raise ValueError("Must provide dataset_path, csv_content, or synthetic_candles_count.")

            if not candles:
                raise InvalidHistoricalDataError("Processed dataset is empty. Cannot run backtest.")

            if len(candles) > MAX_DATASET_CANDLES:
                raise ValueError(
                    f"Dataset exceeds maximum allowed candle count of {MAX_DATASET_CANDLES} (contains {len(candles)} candles)."
                )

            # 2. Build BacktestConfiguration
            config = BacktestConfiguration(
                symbol="XAUUSD",
                mode=req.mode,
                initial_equity=req.initial_equity,
                risk_per_trade_pct=req.risk_per_trade_pct,
                max_daily_loss_pct=req.max_daily_loss_pct,
                max_daily_trades=req.max_daily_trades,
                max_consecutive_losses=req.max_consecutive_losses,
                spread_points=req.spread_points,
                slippage_points=req.slippage_points,
                commission_per_lot=req.commission_per_lot,
                swap_long_per_lot_day=req.swap_long_per_lot_day,
                swap_short_per_lot_day=req.swap_short_per_lot_day,
                atr_sl_multiplier=req.atr_sl_multiplier,
                atr_tp_multiplier=req.atr_tp_multiplier,
                require_h1_warmup=req.require_h1_warmup
            )

            # 3. Execute Historical Simulation
            engine = HistoricalBacktestEngine(config=config)
            report: BacktestReport = engine.run(candles, quality_report, cancel_event=job.cancel_event)

            # Abort before validation steps if cancellation was signaled
            if job.cancel_event.is_set():
                raise BacktestCancelledError("Historical backtest execution was cancelled.")

            # 4. Optional Validation Features (Train/Test, Walk-Forward, Sensitivity)
            train_test_data: Optional[dict[str, Any]] = None
            if req.include_train_test_split and len(candles) >= 100:
                if job.cancel_event.is_set():
                    raise BacktestCancelledError("Historical backtest execution was cancelled.")
                try:
                    train_c, test_c = ChronologicalSplitter.split(candles, train_ratio=req.train_ratio, min_candles_per_set=30)
                    is_engine = HistoricalBacktestEngine(config=config)
                    is_rep = is_engine.run(train_c, quality_report, cancel_event=job.cancel_event)
                    oos_engine = HistoricalBacktestEngine(config=config)
                    oos_rep = oos_engine.run(test_c, quality_report, cancel_event=job.cancel_event)
                    train_test_data = {
                        "train_ratio": req.train_ratio,
                        "train_candles": len(train_c),
                        "test_candles": len(test_c),
                        "in_sample_net_pnl": is_rep.metrics.total_net_pnl,
                        "in_sample_trades": is_rep.metrics.total_trades,
                        "in_sample_win_rate": is_rep.metrics.win_rate,
                        "out_of_sample_net_pnl": oos_rep.metrics.total_net_pnl,
                        "out_of_sample_trades": oos_rep.metrics.total_trades,
                        "out_of_sample_win_rate": oos_rep.metrics.win_rate
                    }
                except BacktestCancelledError:
                    raise
                except Exception as exc:
                    logger.warning(f"[BacktestManager] Train/test split failed: {exc}")

            walk_forward_data: Optional[dict[str, Any]] = None
            if req.include_walk_forward and len(candles) >= (req.walk_forward_windows * 100):
                if job.cancel_event.is_set():
                    raise BacktestCancelledError("Historical backtest execution was cancelled.")
                try:
                    wf_rep = WalkForwardEngine.run_walk_forward(
                        candles=candles,
                        quality_report=quality_report,
                        config=config,
                        num_windows=req.walk_forward_windows,
                        train_ratio=req.train_ratio
                    )
                    walk_forward_data = {
                        "total_windows": wf_rep.total_windows,
                        "stability_score": wf_rep.stability_score,
                        "aggregate_oos_net_pnl": wf_rep.aggregate_oos_net_pnl,
                        "aggregate_oos_trades": wf_rep.aggregate_oos_trades,
                        "aggregate_oos_win_rate": wf_rep.aggregate_oos_win_rate,
                        "aggregate_oos_profit_factor": wf_rep.aggregate_oos_profit_factor
                    }
                except BacktestCancelledError:
                    raise
                except Exception as exc:
                    logger.warning(f"[BacktestManager] Walk-forward evaluation failed: {exc}")

            sensitivity_data: Optional[dict[str, Any]] = None
            if req.include_sensitivity and len(candles) >= 100:
                if job.cancel_event.is_set():
                    raise BacktestCancelledError("Historical backtest execution was cancelled.")
                try:
                    sens_results = ParameterSensitivityAnalyzer.evaluate_sensitivity(
                        candles=candles,
                        quality_report=quality_report,
                        base_config=config,
                        parameter_name="atr_sl_multiplier",
                        test_values=[1.2, 1.5, 1.8]
                    )
                    sensitivity_data = {
                        "tested_parameter": "atr_sl_multiplier",
                        "results": [
                            {
                                "parameter_value": r.parameter_value,
                                "net_pnl": r.net_pnl,
                                "win_rate": r.win_rate,
                                "profit_factor": r.profit_factor,
                                "total_trades": r.total_trades
                            }
                            for r in sens_results
                        ]
                    }
                except BacktestCancelledError:
                    raise
                except Exception as exc:
                    logger.warning(f"[BacktestManager] Sensitivity analysis failed: {exc}")

            # 5. Build Complete, Reproducible Report JSON
            report_json = self._build_report_json(
                job=job,
                report=report,
                quality_report=quality_report,
                config=config,
                train_test_data=train_test_data,
                walk_forward_data=walk_forward_data,
                sensitivity_data=sensitivity_data
            )

            report_md = BacktestReportFormatter.format_to_markdown(report)
            return report_json, report_md
        finally:
            job.is_worker_running = False

    def _build_report_json(
        self,
        job: BacktestJob,
        report: BacktestReport,
        quality_report: HistoricalDataQualityReport,
        config: BacktestConfiguration,
        train_test_data: Optional[dict[str, Any]],
        walk_forward_data: Optional[dict[str, Any]],
        sensitivity_data: Optional[dict[str, Any]]
    ) -> dict[str, Any]:
        m = report.metrics
        q = quality_report
        c = config

        warnings: list[str] = []
        if not q.is_warmup_sufficient:
            warnings.append(
                f"INSUFFICIENT H1 EMA200 WARM-UP: Available {q.available_h1_bars} completed H1 bars, "
                f"minimum required is {q.required_warmup_h1_bars}. Exactly 0 strategy trades generated."
            )
        if report.mode == BacktestMode.SYNTHETIC_ACCOUNTING:
            warnings.append(
                "SYNTHETIC ACCOUNTING TEST — NOT STRATEGY BACKTEST. "
                "Results validate only mathematical accounting reconciliation and execution friction."
            )

        return {
            "backtest_id": job.backtest_id,
            "status": "COMPLETED",
            "mode": report.mode.value,
            "is_synthetic_test": (report.mode == BacktestMode.SYNTHETIC_ACCOUNTING),
            "dataset_sha256": report.dataset_sha256,
            "dataset_metadata": {
                "dataset_identifier": q.dataset_identifier,
                "sha256_hash": q.sha256_hash,
                "total_candles": q.valid_candles_count,
                "start_timestamp_utc": q.start_timestamp_utc.isoformat() if q.start_timestamp_utc else None,
                "end_timestamp_utc": q.end_timestamp_utc.isoformat() if q.end_timestamp_utc else None,
                "coverage_ratio_pct": q.coverage_ratio_pct,
                "gap_count": q.gap_count,
                "required_warmup_h1_bars": q.required_warmup_h1_bars,
                "available_h1_bars": q.available_h1_bars,
                "is_warmup_sufficient": q.is_warmup_sufficient,
                "is_valid_for_strategy_evaluation": q.is_valid_for_strategy_evaluation,
                "data_sufficiency_warning": q.data_sufficiency_warning
            },
            "strategy_config_snapshot": {
                "strategy_version": report.strategy_version,
                "atr_sl_multiplier": c.atr_sl_multiplier,
                "atr_tp_multiplier": c.atr_tp_multiplier,
                "rsi_bullish_range": [c.rsi_bullish_min, c.rsi_bullish_max],
                "rsi_bearish_range": [c.rsi_bearish_min, c.rsi_bearish_max],
                "adx_threshold": c.adx_threshold,
                "use_gemini_filter": c.use_gemini_filter
            },
            "backtest_config_snapshot": {
                "symbol": c.symbol,
                "mode": c.mode.value,
                "initial_equity": c.initial_equity,
                "risk_per_trade_pct": c.risk_per_trade_pct,
                "max_daily_loss_pct": c.max_daily_loss_pct,
                "max_daily_trades": c.max_daily_trades,
                "max_consecutive_losses": c.max_consecutive_losses,
                "spread_points": c.spread_points,
                "slippage_points": c.slippage_points,
                "commission_per_lot": c.commission_per_lot,
                "swap_long_per_lot_day": c.swap_long_per_lot_day,
                "swap_short_per_lot_day": c.swap_short_per_lot_day,
                "intrabar_policy": c.intrabar_policy.value,
                "require_h1_warmup": c.require_h1_warmup,
                "min_h1_warmup_bars": c.min_h1_warmup_bars
            },
            "timestamps": {
                "execution_timestamp_utc": report.execution_timestamp_utc.isoformat(),
                "simulation_start_utc": q.start_timestamp_utc.isoformat() if q.start_timestamp_utc else None,
                "simulation_end_utc": q.end_timestamp_utc.isoformat() if q.end_timestamp_utc else None
            },
            "equity_and_pnl": {
                "initial_equity": m.initial_equity,
                "final_equity": m.final_equity,
                "total_gross_pnl": m.total_gross_pnl,
                "total_net_pnl": m.total_net_pnl,
                "gross_profit": m.gross_profit,
                "gross_loss": m.gross_loss,
                "net_profit": m.net_profit,
                "net_loss": m.net_loss,
                "is_fully_reconciled": m.is_fully_reconciled,
                "accounting_reconciliation_error": m.accounting_reconciliation_error
            },
            "total_costs": {
                "total_spread_cost": m.total_spread_cost,
                "total_slippage_cost": m.total_slippage_cost,
                "total_commission_paid": m.total_commission_paid,
                "total_swap_cost": m.total_swap_cost,
                "total_friction_cost": m.total_friction_cost
            },
            "performance_metrics": {
                "trade_count": m.total_trades,
                "winning_trades": m.winning_trades,
                "losing_trades": m.losing_trades,
                "win_rate": m.win_rate,
                "profit_factor_gross": m.profit_factor_gross,
                "profit_factor_net": m.profit_factor_net,
                "max_drawdown_absolute": m.max_drawdown_absolute,
                "max_drawdown_pct": m.max_drawdown_pct,
                "expectancy_per_trade": m.expectancy_per_trade,
                "average_win": m.average_win,
                "average_loss": m.average_loss,
                "risk_reward_ratio": m.risk_reward_ratio,
                "max_consecutive_wins": m.max_consecutive_wins,
                "max_consecutive_losses": m.max_consecutive_losses,
                "holding_duration_minutes_avg": m.avg_holding_duration_minutes,
                "trading_frequency_per_day": m.trading_frequency_per_day
            },
            "long_short_breakdown": {
                "long_trades_count": m.long_trades_count,
                "long_win_rate": m.long_win_rate,
                "long_net_pnl": m.long_net_pnl,
                "short_trades_count": m.short_trades_count,
                "short_win_rate": m.short_win_rate,
                "short_net_pnl": m.short_net_pnl
            },
            "trades_sample": [
                {
                    "trade_id": t.trade_id,
                    "direction": t.direction,
                    "entry_time_utc": t.entry_time_utc.isoformat(),
                    "exit_time_utc": t.exit_time_utc.isoformat(),
                    "entry_price": t.entry_price,
                    "exit_price": t.exit_price,
                    "lots": t.lots,
                    "gross_pnl": t.gross_pnl,
                    "total_friction": t.total_friction,
                    "net_pnl": t.net_pnl,
                    "exit_reason": t.exit_reason,
                    "holding_duration_minutes": t.holding_duration_minutes
                }
                for t in report.trades[:50]
            ],
            "equity_curve_sample": [
                {
                    "timestamp_utc": p.timestamp_utc.isoformat(),
                    "equity": p.equity,
                    "drawdown_pct": p.drawdown_pct
                }
                for p in report.equity_curve[:100]
            ],
            "train_test_split_results": train_test_data,
            "walk_forward_results": walk_forward_data,
            "parameter_sensitivity_results": sensitivity_data,
            "validation_status": {
                "is_warmup_sufficient": q.is_warmup_sufficient,
                "is_valid_for_strategy_evaluation": q.is_valid_for_strategy_evaluation,
                "evaluation_validity_label": (
                    "VALID FOR STRATEGY EVALUATION"
                    if q.is_valid_for_strategy_evaluation
                    else "NOT VALID FOR STRATEGY PERFORMANCE EVALUATION"
                ),
                "warnings": warnings,
                "simulation_notice": report.simulation_notice,
                "provenance_note": q.provenance_note,
                "disclaimer": m.disclaimer
            }
        }


# Global singleton instance
backtest_manager = BacktestManager()
