"""
Backtest Management REST API Endpoints.
Project: XAUUSD AI TRADER v2.1 (Sub-Phase 6.3 Security Hardening)

ENDPOINTS:
- POST /api/backtest/run: Triggers an isolated historical backtest run (Authenticated).
- GET  /api/backtest/status/{backtest_id}: Polls backtest progress and status.
- GET  /api/backtest/report/{backtest_id}: Retrieves complete, reproducible JSON report.
- GET  /api/backtest/list: Lists recent backtest runs.

SECURITY & ISOLATION INVARIANTS:
1. Authentication & Origin: POST /api/backtest/run enforces constant-time API key comparison
   and Origin CSRF validation via verify_control_auth.
2. Dataset Path Sandboxing: dataset_path strictly resolves within the authorized historical
   datasets directory, rejecting path traversal (..), arbitrary absolute paths, symlink escapes,
   and non-CSV files.
3. Resource Limits: Enforces max 5MB CSV content size (HTTP 413) and max 100,000 candles (HTTP 400).
4. Concurrency Limit: Enforces at most 1 active running backtest at a time (returns 409 Conflict).
5. Zero Live Impact: Backtests run in worker threads, completely isolated from PaperBroker.
"""
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional
from fastapi import APIRouter, HTTPException, status, Query, Depends, Body
from pydantic import BaseModel, Field

from backend.core.logger import logger
from backend.api.dependencies import verify_control_auth
from backend.backtesting.service import (
    BacktestRunRequest,
    BacktestStatus,
    BacktestConcurrencyConflictError,
    MAX_CSV_CONTENT_BYTES,
    MAX_DATASET_CANDLES,
    backtest_manager
)

router = APIRouter(prefix="/api/backtest", tags=["Backtesting"])


class BacktestCancelRequest(BaseModel):
    """Optional cancellation justification payload."""
    reason: Optional[str] = Field(
        default="Backtest execution was cancelled by operator.",
        min_length=3,
        max_length=250,
    )

DEFAULT_DATASETS_DIR = (Path.cwd() / "data" / "historical").resolve()


def get_authorized_datasets_dir() -> Path:
    """Returns the canonical absolute path of the authorized historical datasets directory."""
    raw = os.environ.get("HISTORICAL_DATASETS_DIR")
    if raw:
        return Path(raw).resolve()
    return DEFAULT_DATASETS_DIR


def validate_and_sandbox_dataset_path(raw_path: str) -> Path:
    """
    Validates and sandboxes dataset_path to prevent arbitrary local file access,
    directory traversal (..), arbitrary absolute paths, and symlink attacks.
    Ensures file is a regular file with .csv extension within the authorized directory.
    Returns canonical resolved Path.
    """
    if not isinstance(raw_path, str) or not raw_path.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid dataset path parameter."
        )

    clean_path = raw_path.strip()

    # 1. Require .csv extension before path resolution
    if not clean_path.lower().endswith(".csv"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid dataset file format. Only approved .csv files are permitted."
        )

    datasets_dir = get_authorized_datasets_dir()
    datasets_dir.mkdir(parents=True, exist_ok=True)

    # 2. Resolve relative or absolute path
    path_obj = Path(clean_path)
    if path_obj.is_absolute():
        resolved = path_obj.resolve()
    else:
        resolved = (datasets_dir / path_obj).resolve()

    # 3. Path Sandboxing Check: Ensure target resolves strictly within datasets_dir
    try:
        is_safe = resolved.is_relative_to(datasets_dir) and resolved != datasets_dir
    except (ValueError, AttributeError):
        is_safe = False

    if not is_safe:
        logger.warning(f"[Security] Rejected path traversal or unauthorized dataset path: {clean_path}")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid dataset path: Path must reside strictly within the authorized historical datasets directory."
        )

    # 4. Regular file existence check
    if not resolved.is_file():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Dataset file not found."
        )

    # 5. Extension check on resolved target (prevents symlinks disguised as .csv pointing to .db, .env, etc.)
    if resolved.suffix.lower() != ".csv":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid dataset file format. Only approved .csv files are permitted."
        )

    # 6. File size check on disk (max 5 MB)
    file_size = resolved.stat().st_size
    if file_size > MAX_CSV_CONTENT_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"Dataset file exceeds maximum allowed size of {MAX_CSV_CONTENT_BYTES // (1024 * 1024)} MB."
        )

    # 7. Fast pre-allocation line count check (max 100,000 candles + 1 header)
    with open(resolved, "r", encoding="utf-8", errors="ignore") as f:
        line_count = 0
        for _ in f:
            line_count += 1
            if line_count > (MAX_DATASET_CANDLES + 1):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Dataset exceeds maximum allowed candle count of {MAX_DATASET_CANDLES:,}."
                )

    return resolved


@router.post(
    "/run",
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(verify_control_auth)]
)
async def run_backtest(payload: BacktestRunRequest) -> dict:
    """
    Submits and launches an isolated historical backtest run.
    Requires constant-time API key / Bearer authentication and Origin validation.
    Enforces dataset path sandboxing, CSV payload size limits, and candle count limits.
    """
    # 1. Input Presence Validation
    if not payload.dataset_path and not payload.csv_content and not payload.synthetic_candles_count:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Must provide one of 'dataset_path', 'csv_content', or 'synthetic_candles_count'."
        )

    # 2. Resource & Size Limit Checks on Direct CSV Content
    if payload.csv_content:
        encoded_bytes = len(payload.csv_content.encode("utf-8"))
        if encoded_bytes > MAX_CSV_CONTENT_BYTES:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail=f"CSV content exceeds maximum allowed size of {MAX_CSV_CONTENT_BYTES // (1024 * 1024)} MB."
            )
        line_count = payload.csv_content.count("\n")
        if line_count > (MAX_DATASET_CANDLES + 1):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Dataset exceeds maximum allowed candle count of {MAX_DATASET_CANDLES:,}."
            )

    # 3. Resource Limits on Synthetic Candle Count
    if payload.synthetic_candles_count and payload.synthetic_candles_count > MAX_DATASET_CANDLES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Synthetic candles count exceeds maximum allowed of {MAX_DATASET_CANDLES:,}."
        )

    # 4. Dataset Path Sandboxing & Canonical Resolution
    if payload.dataset_path:
        resolved_path = validate_and_sandbox_dataset_path(payload.dataset_path)
        payload.dataset_path = str(resolved_path)

    # 5. Concurrency Check & Submission
    try:
        job = await backtest_manager.submit_backtest(payload)
    except BacktestConcurrencyConflictError as conflict_err:
        logger.warning(f"[BacktestAPI] Concurrency restriction rejected backtest request: {conflict_err}")
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(conflict_err)
        )
    except Exception as exc:
        logger.error(f"[BacktestAPI] Failed to queue backtest job: {exc}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to queue backtest: {exc}"
        )

    # 6. Optional synchronous wait
    if payload.wait:
        await job.wait_completed(timeout_seconds=120.0)

    return job.to_status_dict()


@router.post(
    "/cancel/{backtest_id}",
    dependencies=[Depends(verify_control_auth)]
)
async def cancel_backtest(
    backtest_id: str,
    payload: Optional[BacktestCancelRequest] = Body(default=None),
) -> dict:
    """
    Cooperatively cancels a queued or running historical backtest job.
    Requires API key authentication and Origin validation via verify_control_auth.
    """
    job = backtest_manager.get_job(backtest_id)
    if job is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Backtest job '{backtest_id}' not found."
        )

    if job.status in (BacktestStatus.COMPLETED, BacktestStatus.FAILED, BacktestStatus.CANCELLED):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Backtest job '{backtest_id}' cannot be cancelled in terminal status '{job.status.value}'."
        )

    reason = payload.reason if (payload and payload.reason) else "Backtest execution was cancelled by operator."
    cancelled = backtest_manager.cancel_job(backtest_id, reason=reason)
    if not cancelled:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Backtest job '{backtest_id}' could not be cancelled (status: {job.status.value})."
        )

    logger.info(f"[BacktestAPI] Operator requested cancellation for job '{backtest_id}': {reason}")
    return job.to_status_dict()


@router.get("/status/{backtest_id}")
async def get_backtest_status(backtest_id: str) -> dict:
    """
    Returns current status and execution progress of a backtest job.
    Statuses: QUEUED, RUNNING, COMPLETED, FAILED, CANCELLED.
    """
    job = backtest_manager.get_job(backtest_id)
    if job is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Backtest job '{backtest_id}' not found."
        )
    return job.to_status_dict()


@router.get("/report/{backtest_id}")
async def get_backtest_report(backtest_id: str) -> dict:
    """
    Retrieves the complete, reproducible JSON report for a completed backtest.
    Returns 409 Conflict if backtest is still running; 400 Bad Request if failed or cancelled.
    """
    job = backtest_manager.get_job(backtest_id)
    if job is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Backtest job '{backtest_id}' not found."
        )

    if job.status == BacktestStatus.FAILED:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Backtest execution failed: {job.error}"
        )

    if job.status == BacktestStatus.CANCELLED:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Backtest execution was cancelled: {job.error or job.message}"
        )

    if job.status in (BacktestStatus.QUEUED, BacktestStatus.RUNNING):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Backtest is still running (status: {job.status.value}). Report is not yet available."
        )

    if not job.report_json:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Report data unavailable for completed backtest."
        )

    return job.report_json


@router.get("/list")
async def list_backtests(limit: int = Query(default=20, ge=1, le=100)) -> dict:
    """
    Lists recent backtests with their status and summary metrics.
    """
    jobs = backtest_manager.list_jobs(limit=limit)
    return {
        "total_backtests": len(jobs),
        "backtests": [j.to_summary_dict() for j in jobs]
    }


@router.get("/datasets")
async def list_available_datasets() -> dict:
    """
    Returns a list of authorized historical CSV datasets available in the sandboxed directory.
    Observational / read-only endpoint.
    """
    datasets_dir = get_authorized_datasets_dir()
    datasets_dir.mkdir(parents=True, exist_ok=True)
    files = []
    for p in sorted(datasets_dir.glob("*.csv")):
        if p.is_file():
            stat = p.stat()
            files.append({
                "filename": p.name,
                "size_bytes": stat.st_size,
                "size_kb": round(stat.st_size / 1024, 1),
                "modified_utc": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat()
            })
    return {
        "datasets_directory": str(datasets_dir),
        "total_datasets": len(files),
        "datasets": files
    }
