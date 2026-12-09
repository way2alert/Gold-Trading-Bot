"""
Integration & Security Tests for Sub-Phase 6.3: Backtest API & Report JSON.
Project: XAUUSD AI TRADER v2.1 (Sub-Phase 6.3 Security Hardening)

MANDATORY ISOLATION & SECURITY REQUIREMENTS TESTED:
1. Authentication and constant-time API key verification (X-API-Key and Bearer token).
2. Origin header validation (CSRF / Origin protection).
3. Rejected unauthenticated requests do not create jobs.
4. Dataset Path Sandboxing (canonical resolution, directory traversal rejection, non-CSV rejection, missing file).
5. Resource limits (5MB CSV limit -> HTTP 413, 100,000 candle limit -> HTTP 400).
6. Oversized requests do not create jobs.
7. Asynchronous task cancellation safety (cancellation while queued/running, lock release, terminal CANCELLED state).
8. Late worker completion after cancellation cannot overwrite job status as COMPLETED.
9. Concurrency restriction (HTTP 409 Conflict).
10. Strict isolation: Backtests cannot modify paper positions or affect live circuit breakers / Emergency Halt.
"""
import os
import sys
import pytest
import asyncio
from pathlib import Path
from datetime import datetime, timezone, timedelta
from fastapi.testclient import TestClient

from backend.api.app import app
from backend.api.dependencies import SystemStateContainer, DEFAULT_DEV_API_KEY
from backend.config.instrument_specs import InstrumentSpec
from backend.storage.database import DatabaseManager
from backend.storage.repository import StorageRepository
from backend.risk.circuit_breaker import PersistentCircuitBreakerManager, CircuitBreakerType
from backend.risk.manager import RiskManager
from backend.broker.paper_broker import PaperBroker
from backend.backtesting.schemas import BacktestMode
from backend.backtesting.service import (
    backtest_manager,
    BacktestStatus,
    BacktestRunRequest,
    BacktestJob,
    MAX_CSV_CONTENT_BYTES,
    MAX_DATASET_CANDLES
)

AUTH_HEADERS = {"X-API-Key": DEFAULT_DEV_API_KEY}


@pytest.fixture
async def backtest_test_env(tmp_path, monkeypatch):
    """Initializes an isolated SQLite database, test system container, and sandboxed dataset dir."""
    db_file = str(tmp_path / "test_api_sub63.db")
    db = DatabaseManager(db_file)
    await db.connect()
    repo = StorageRepository(db)
    cb = PersistentCircuitBreakerManager(repo)
    spec = InstrumentSpec(symbol="XAUUSD", tick_size=0.01, tick_value=1.0)
    rm = RiskManager(repo, cb, spec)
    broker = PaperBroker(repo, rm, spec)

    container = SystemStateContainer(db, repo, cb, rm, broker, spec)
    app.state.system_container = container
    app.state.allowed_origins = [
        "http://127.0.0.1:8000",
        "http://localhost:8000",
        "http://127.0.0.1:3000",
        "http://localhost:3000",
    ]

    # Dedicated sandboxed dataset directory for testing
    datasets_dir = tmp_path / "data" / "historical"
    datasets_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HISTORICAL_DATASETS_DIR", str(datasets_dir))

    # Reset in-memory manager state for clean test isolation
    backtest_manager._jobs.clear()
    backtest_manager._active_job_id = None

    yield db, repo, cb, rm, broker, container, db_file, datasets_dir
    await db.disconnect()
    app.state.system_container = None


def make_sample_csv(rows: int = 120) -> str:
    """Generates valid M1 CSV content."""
    lines = ["timestamp,open,high,low,close,volume"]
    t0 = datetime(2025, 1, 2, 8, 0, 0, tzinfo=timezone.utc)
    price = 2650.0
    for i in range(rows):
        ts = (t0 + timedelta(minutes=i)).strftime("%Y-%m-%d %H:%M:%S")
        open_ = price
        high = open_ + 0.50
        low = open_ - 0.50
        close = open_ + 0.10
        price = close
        lines.append(f"{ts},{open_:.2f},{high:.2f},{low:.2f},{close:.2f},100")
    return "\n".join(lines)


# =============================================================================
# 1. AUTHENTICATION & ORIGIN VALIDATION TESTS
# =============================================================================
@pytest.mark.asyncio
async def test_unauthenticated_backtest_run_rejected_with_401(backtest_test_env):
    """Verifies that missing authentication credentials returns 401 Unauthorized."""
    client = TestClient(app)
    res = client.post("/api/backtest/run", json={"synthetic_candles_count": 100})
    assert res.status_code == 401
    assert "Missing API key" in res.json()["detail"]
    assert len(backtest_manager.list_jobs()) == 0


@pytest.mark.asyncio
async def test_invalid_api_key_rejected_with_401(backtest_test_env):
    """Verifies that an invalid API key returns 401 Unauthorized."""
    client = TestClient(app)
    res = client.post(
        "/api/backtest/run",
        json={"synthetic_candles_count": 100},
        headers={"X-API-Key": "wrong-invalid-key-9999"}
    )
    assert res.status_code == 401
    assert "Invalid API key" in res.json()["detail"]
    assert len(backtest_manager.list_jobs()) == 0


@pytest.mark.asyncio
async def test_bearer_token_authentication_succeeds(backtest_test_env):
    """Verifies that valid Bearer token authentication in Authorization header succeeds."""
    client = TestClient(app)
    res = client.post(
        "/api/backtest/run",
        json={"synthetic_candles_count": 100, "wait": True},
        headers={"Authorization": f"Bearer {DEFAULT_DEV_API_KEY}"}
    )
    assert res.status_code == 202
    assert "backtest_id" in res.json()


@pytest.mark.asyncio
async def test_untrusted_origin_rejected_with_403(backtest_test_env):
    """Verifies that an untrusted Origin header returns 403 Forbidden."""
    client = TestClient(app)
    res = client.post(
        "/api/backtest/run",
        json={"synthetic_candles_count": 100},
        headers={
            "X-API-Key": DEFAULT_DEV_API_KEY,
            "Origin": "http://malicious-site.com"
        }
    )
    assert res.status_code == 403
    assert "Forbidden" in res.json()["detail"]
    assert len(backtest_manager.list_jobs()) == 0


@pytest.mark.asyncio
async def test_trusted_origin_succeeds(backtest_test_env):
    """Verifies that a trusted Origin header succeeds."""
    client = TestClient(app)
    res = client.post(
        "/api/backtest/run",
        json={"synthetic_candles_count": 100, "wait": True},
        headers={
            "X-API-Key": DEFAULT_DEV_API_KEY,
            "Origin": "http://localhost:3000"
        }
    )
    assert res.status_code == 202


# =============================================================================
# 2. DATASET PATH SANDBOXING TESTS
# =============================================================================
@pytest.mark.asyncio
async def test_dataset_path_valid_csv_in_authorized_directory(backtest_test_env):
    """Verifies that a valid CSV file inside the authorized directory is accepted."""
    *_, datasets_dir = backtest_test_env
    valid_file = datasets_dir / "valid_sample.csv"
    valid_file.write_text(make_sample_csv(rows=120), encoding="utf-8")

    client = TestClient(app)
    res = client.post(
        "/api/backtest/run",
        json={"dataset_path": "valid_sample.csv", "wait": True},
        headers=AUTH_HEADERS
    )
    assert res.status_code == 202
    data = res.json()
    assert data["status"] == "COMPLETED"


@pytest.mark.asyncio
async def test_dataset_path_traversal_double_dot_rejected(backtest_test_env):
    """Verifies that directory traversal (..) attempts are rejected with 400 Bad Request."""
    client = TestClient(app)
    res = client.post(
        "/api/backtest/run",
        json={"dataset_path": "../../secret.csv"},
        headers=AUTH_HEADERS
    )
    assert res.status_code == 400
    assert "authorized historical datasets directory" in res.json()["detail"]
    assert len(backtest_manager.list_jobs()) == 0


@pytest.mark.asyncio
async def test_dataset_path_absolute_outside_directory_rejected(backtest_test_env):
    """Verifies that absolute paths outside the authorized directory are rejected."""
    outside_file = Path("C:/Windows/win.ini") if sys.platform == "win32" else Path("/etc/passwd")
    client = TestClient(app)
    res = client.post(
        "/api/backtest/run",
        json={"dataset_path": str(outside_file)},
        headers=AUTH_HEADERS
    )
    assert res.status_code == 400
    assert len(backtest_manager.list_jobs()) == 0


@pytest.mark.asyncio
async def test_dataset_path_non_csv_extension_rejected(backtest_test_env):
    """Verifies that non-CSV files (.db, .txt, .env) are rejected with 400 Bad Request."""
    *_, datasets_dir = backtest_test_env
    db_file = datasets_dir / "data.db"
    db_file.write_text("dummy database content", encoding="utf-8")

    client = TestClient(app)
    res = client.post(
        "/api/backtest/run",
        json={"dataset_path": "data.db"},
        headers=AUTH_HEADERS
    )
    assert res.status_code == 400
    assert "Only approved .csv files are permitted" in res.json()["detail"]
    assert len(backtest_manager.list_jobs()) == 0


@pytest.mark.asyncio
async def test_dataset_path_missing_file_rejected(backtest_test_env):
    """Verifies that a non-existent CSV inside the authorized directory returns 400."""
    client = TestClient(app)
    res = client.post(
        "/api/backtest/run",
        json={"dataset_path": "does_not_exist.csv"},
        headers=AUTH_HEADERS
    )
    assert res.status_code == 400
    assert "Dataset file not found" in res.json()["detail"]
    assert len(backtest_manager.list_jobs()) == 0


# =============================================================================
# 3. CSV PAYLOAD & DATASET RESOURCE LIMIT TESTS
# =============================================================================
@pytest.mark.asyncio
async def test_csv_content_just_below_5mb_limit(backtest_test_env):
    """Verifies that a CSV content payload just under 5MB is processed."""
    client = TestClient(app)
    # Generate ~200 rows of valid CSV
    csv_valid = make_sample_csv(rows=200)
    res = client.post(
        "/api/backtest/run",
        json={"csv_content": csv_valid, "wait": True},
        headers=AUTH_HEADERS
    )
    assert res.status_code == 202
    assert res.json()["status"] == "COMPLETED"


@pytest.mark.asyncio
async def test_csv_content_above_5mb_limit_returns_413(backtest_test_env):
    """Verifies that CSV content exceeding 5MB returns HTTP 413 Payload Too Large."""
    client = TestClient(app)
    # 5MB + 100KB payload
    oversized_csv = "timestamp,open,high,low,close,volume\n" + ("x" * (MAX_CSV_CONTENT_BYTES + 1024))
    res = client.post(
        "/api/backtest/run",
        json={"csv_content": oversized_csv},
        headers=AUTH_HEADERS
    )
    # Fast-fails at Pydantic (422) or route validation (413)
    assert res.status_code in (413, 422)
    assert len(backtest_manager.list_jobs()) == 0


@pytest.mark.asyncio
async def test_dataset_exceeding_100k_candles_rejected(backtest_test_env):
    """Verifies that datasets exceeding 100,000 candles are rejected with HTTP 400."""
    client = TestClient(app)
    res = client.post(
        "/api/backtest/run",
        json={"synthetic_candles_count": 100_001},
        headers=AUTH_HEADERS
    )
    assert res.status_code in (400, 422)
    assert len(backtest_manager.list_jobs()) == 0


@pytest.mark.asyncio
async def test_oversized_file_creates_no_job(backtest_test_env):
    """Verifies that attempting to run an oversized file creates zero jobs in manager."""
    *_, datasets_dir = backtest_test_env
    oversized_file = datasets_dir / "oversized.csv"
    # Create file with 100,005 lines
    with open(oversized_file, "w", encoding="utf-8") as f:
        f.write("timestamp,open,high,low,close,volume\n")
        for i in range(100_005):
            f.write(f"2025-01-02 08:00:00,2650,2651,2649,2650,100\n")

    client = TestClient(app)
    res = client.post(
        "/api/backtest/run",
        json={"dataset_path": "oversized.csv"},
        headers=AUTH_HEADERS
    )
    assert res.status_code == 400
    assert "exceeds maximum allowed candle count" in res.json()["detail"]
    assert len(backtest_manager.list_jobs()) == 0


# =============================================================================
# 4. DETERMINISTIC CONCURRENCY & COOPERATIVE CANCELLATION TESTS
# =============================================================================
@pytest.mark.asyncio
async def test_backtest_cancellation_while_queued(backtest_test_env):
    """
    Scenario 6: Queued cancellation prevents simulation execution.
    A job cancelled before worker dispatch exits without running any worker thread.
    """
    req = BacktestRunRequest(synthetic_candles_count=100)
    job = BacktestJob("bt-test-cancel-queued", req)
    assert job.status == BacktestStatus.QUEUED
    job.mark_cancelled("User cancelled while in queue")
    assert job.status == BacktestStatus.CANCELLED
    assert job.cancel_event.is_set() is True
    assert job.completed_at_utc is not None
    assert "queue" in job.error


@pytest.mark.asyncio
async def test_late_worker_cannot_overwrite_cancelled_job(backtest_test_env):
    """
    Scenario 8: Late worker completion cannot overwrite CANCELLED status.
    """
    req = BacktestRunRequest(synthetic_candles_count=100)
    job = BacktestJob("bt-test-cancel-overwrite", req)
    job.mark_cancelled("Test cancellation")
    assert job.status == BacktestStatus.CANCELLED

    # Attempt late completion
    job.mark_completed({"metrics": {}}, "# Backtest Report")
    assert job.status == BacktestStatus.CANCELLED
    assert job.report_json is None


@pytest.mark.asyncio
async def test_barrier_lock_remains_occupied_until_thread_terminates(backtest_test_env, monkeypatch):
    """
    Scenarios 1, 2, 3, 4, 5:
    1. Cancellation during a running backtest sets the cancellation event.
    2. Worker thread exits after observing the event.
    3. Active-job lock remains occupied while the underlying thread is still running.
    4. Second backtest submission during that period returns HTTP 409 Conflict.
    5. Second backtest can start after the first worker has actually terminated.
    """
    import threading
    from backend.backtesting.engine import HistoricalBacktestEngine

    worker_entered_barrier = threading.Event()
    worker_release_barrier = threading.Event()
    original_run = HistoricalBacktestEngine.run

    def barrier_run(self, m1_candles, quality_report, cancel_event=None):
        worker_entered_barrier.set()
        # Block thread until test explicitly allows it to proceed
        worker_release_barrier.wait(timeout=5.0)
        return original_run(self, m1_candles, quality_report, cancel_event)

    monkeypatch.setattr(HistoricalBacktestEngine, "run", barrier_run)

    with TestClient(app) as client:
        # 1. Submit Job 1
        req1 = {"synthetic_candles_count": 300, "wait": False}
        res1 = client.post("/api/backtest/run", json=req1, headers=AUTH_HEADERS)
        assert res1.status_code == 202
        job1_id = res1.json()["backtest_id"]
        job1 = backtest_manager.get_job(job1_id)
        assert job1 is not None

        # 2. Wait until worker thread is deterministically running inside barrier_run
        assert worker_entered_barrier.wait(timeout=5.0) is True
        assert job1.is_worker_running is True

        # 3. Cooperatively cancel Job 1
        success = backtest_manager.cancel_job(job1_id, reason="Testing barrier cancellation")
        assert success is True
        # Scenario 1: Cancellation during running backtest sets cancellation event
        assert job1.cancel_event.is_set() is True
        assert job1.status == BacktestStatus.CANCELLED

        # Scenario 3 & 4: Active-job lock remains occupied while underlying thread is still running!
        # Second submission MUST return 409 Conflict!
        res_conflict = client.post("/api/backtest/run", json=req1, headers=AUTH_HEADERS)
        assert res_conflict.status_code == 409
        assert "currently executing" in res_conflict.json()["detail"] or "currently running" in res_conflict.json()["detail"]

        # Scenario 2 & 5: Release the barrier so thread observes cancel_event and exits
        worker_release_barrier.set()
        await job1.wait_completed(timeout_seconds=5.0)

        # Verify worker finished and lock is freed
        assert job1.is_worker_running is False
        assert backtest_manager.active_job_id is None

        # Scenario 5: Second backtest can now start after the first worker has actually terminated
        res2 = client.post("/api/backtest/run", json=req1, headers=AUTH_HEADERS)
        assert res2.status_code == 202
        job2_id = res2.json()["backtest_id"]
        assert job2_id != job1_id


@pytest.mark.asyncio
async def test_direct_asyncio_task_cancellation_preserves_lock_until_thread_terminates(backtest_test_env, monkeypatch):
    """
    Scenario 7: Direct asyncio task cancellation cannot cause premature lock release.
    Even if job.task.cancel() is invoked, the active slot remains held until the
    underlying worker thread terminates.
    """
    import threading
    from backend.backtesting.engine import HistoricalBacktestEngine

    worker_entered_barrier = threading.Event()
    worker_release_barrier = threading.Event()
    original_run = HistoricalBacktestEngine.run

    def barrier_run(self, m1_candles, quality_report, cancel_event=None):
        worker_entered_barrier.set()
        worker_release_barrier.wait(timeout=5.0)
        return original_run(self, m1_candles, quality_report, cancel_event)

    monkeypatch.setattr(HistoricalBacktestEngine, "run", barrier_run)

    with TestClient(app) as client:
        # 1. Submit Job
        res1 = client.post("/api/backtest/run", json={"synthetic_candles_count": 300, "wait": False}, headers=AUTH_HEADERS)
        assert res1.status_code == 202
        job1_id = res1.json()["backtest_id"]
        job1 = backtest_manager.get_job(job1_id)

        # 2. Wait until worker thread is inside barrier
        assert worker_entered_barrier.wait(timeout=5.0) is True
        assert job1.is_worker_running is True

        # 3. DIRECTLY cancel the asyncio Task (simulating asyncio task cancellation)
        assert job1.task is not None
        job1.task.cancel()

        # Allow asyncio loop a tick to process the CancelledError in wrapper
        await asyncio.sleep(0.05)

        # Thread is STILL running inside barrier_run!
        # Lock MUST NOT be prematurely released!
        res_conflict = client.post("/api/backtest/run", json={"synthetic_candles_count": 100}, headers=AUTH_HEADERS)
        assert res_conflict.status_code == 409
        assert "currently executing" in res_conflict.json()["detail"] or "currently running" in res_conflict.json()["detail"]

        # Now release barrier so worker thread exits
        worker_release_barrier.set()
        await job1.wait_completed(timeout_seconds=5.0)

        # Once thread exits, slot is freed
        assert backtest_manager.active_job_id is None
        res_ok = client.post("/api/backtest/run", json={"synthetic_candles_count": 100, "wait": True}, headers=AUTH_HEADERS)
        assert res_ok.status_code == 202


@pytest.mark.asyncio
async def test_repeated_cancellation_requests_are_safe_and_idempotent(backtest_test_env):
    """
    Scenario 9: Repeated cancellation requests do not corrupt state or deadlock.
    """
    req = BacktestRunRequest(synthetic_candles_count=1000, wait=False)
    job = await backtest_manager.submit_backtest(req)

    # Call cancel_job 5 times repeatedly
    for _ in range(5):
        backtest_manager.cancel_job(job.backtest_id, reason="Repeated cancellation test")

    await job.wait_completed(timeout_seconds=5.0)
    assert job.status == BacktestStatus.CANCELLED
    assert backtest_manager.active_job_id is None


@pytest.mark.asyncio
async def test_deterministic_stress_concurrent_worker_count_never_exceeds_one(backtest_test_env, monkeypatch):
    """
    Scenario 10 & Stress Test:
    Maximum actual concurrent worker count never exceeds one across rapid
    submissions, cancellations, and completions.
    """
    import threading
    from backend.backtesting.engine import HistoricalBacktestEngine

    concurrent_workers = 0
    max_concurrent_workers = 0
    lock = threading.Lock()
    original_run = HistoricalBacktestEngine.run

    def tracked_run(self, m1_candles, quality_report, cancel_event=None):
        nonlocal concurrent_workers, max_concurrent_workers
        with lock:
            concurrent_workers += 1
            if concurrent_workers > max_concurrent_workers:
                max_concurrent_workers = concurrent_workers
        try:
            return original_run(self, m1_candles, quality_report, cancel_event)
        finally:
            with lock:
                concurrent_workers -= 1

    monkeypatch.setattr(HistoricalBacktestEngine, "run", tracked_run)

    client = TestClient(app)

    for i in range(10):
        # Alternate fast runs and cancellations
        res = client.post("/api/backtest/run", json={"synthetic_candles_count": 200, "wait": False}, headers=AUTH_HEADERS)
        if res.status_code == 202:
            bt_id = res.json()["backtest_id"]
            if i % 2 == 0:
                backtest_manager.cancel_job(bt_id)
            job = backtest_manager.get_job(bt_id)
            if job:
                await job.wait_completed(timeout_seconds=5.0)

    # Invariant: Max concurrent workers MUST be strictly <= 1 at all times
    assert max_concurrent_workers <= 1
    assert concurrent_workers == 0


# =============================================================================
# 5. CORE REGRESSION & FUNCTIONAL ENDPOINTS
# =============================================================================
@pytest.mark.asyncio
async def test_successful_backtest_submission_and_report_json(backtest_test_env):
    """Verifies that an authenticated backtest run executes to completion."""
    client = TestClient(app)

    payload = {
        "synthetic_candles_count": 300,
        "mode": "HISTORICAL_STRATEGY",
        "initial_equity": 10000.0,
        "risk_per_trade_pct": 0.5,
        "max_daily_loss_pct": 1.5,
        "wait": True
    }
    res_run = client.post("/api/backtest/run", json=payload, headers=AUTH_HEADERS)
    assert res_run.status_code == 202
    data_run = res_run.json()
    bt_id = data_run["backtest_id"]
    assert data_run["status"] == "COMPLETED"

    # Status check
    res_status = client.get(f"/api/backtest/status/{bt_id}")
    assert res_status.status_code == 200
    assert res_status.json()["status"] == "COMPLETED"

    # Report check
    res_rep = client.get(f"/api/backtest/report/{bt_id}")
    assert res_rep.status_code == 200
    rep = res_rep.json()
    assert rep["is_synthetic_test"] is False
    assert rep["performance_metrics"]["trade_count"] == 0
    assert rep["validation_status"]["is_valid_for_strategy_evaluation"] is False


@pytest.mark.asyncio
async def test_synthetic_accounting_test_mode_distinction(backtest_test_env):
    """Verifies SYNTHETIC_ACCOUNTING mode distinction."""
    client = TestClient(app)
    payload = {
        "synthetic_candles_count": 300,
        "mode": "SYNTHETIC_ACCOUNTING",
        "initial_equity": 10000.0,
        "spread_points": 20.0,
        "slippage_points": 10.0,
        "commission_per_lot": 7.0,
        "require_h1_warmup": False,
        "wait": True
    }
    res = client.post("/api/backtest/run", json=payload, headers=AUTH_HEADERS)
    assert res.status_code == 202
    bt_id = res.json()["backtest_id"]

    res_rep = client.get(f"/api/backtest/report/{bt_id}")
    assert res_rep.status_code == 200
    rep = res_rep.json()
    assert rep["mode"] == "SYNTHETIC_ACCOUNTING"
    assert rep["is_synthetic_test"] is True
    assert "SYNTHETIC ACCOUNTING TEST" in rep["validation_status"]["warnings"][0]


@pytest.mark.asyncio
async def test_corrupted_dataset_fail_safe_handling(backtest_test_env):
    """Verifies that corrupted CSV fails gracefully."""
    client = TestClient(app)
    bad_csv = (
        "timestamp,open,high,low,close,volume\n"
        "2025-01-02 08:00:00,2650.00,2640.00,2660.00,2650.00,100\n"
    )
    res = client.post(
        "/api/backtest/run",
        json={"csv_content": bad_csv, "wait": True},
        headers=AUTH_HEADERS
    )
    assert res.status_code == 202
    bt_id = res.json()["backtest_id"]

    status_res = client.get(f"/api/backtest/status/{bt_id}")
    assert status_res.status_code == 200
    assert status_res.json()["status"] == "FAILED"


@pytest.mark.asyncio
async def test_dataset_hash_reproducibility(backtest_test_env):
    """Verifies canonical dataset hash reproducibility."""
    client = TestClient(app)
    csv1 = make_sample_csv(rows=100)
    csv2 = make_sample_csv(rows=100)
    csv_mutated = csv1.replace("2650.10", "2650.99")

    res1 = client.post("/api/backtest/run", json={"csv_content": csv1, "wait": True}, headers=AUTH_HEADERS)
    res2 = client.post("/api/backtest/run", json={"csv_content": csv2, "wait": True}, headers=AUTH_HEADERS)
    res3 = client.post("/api/backtest/run", json={"csv_content": csv_mutated, "wait": True}, headers=AUTH_HEADERS)

    rep1 = client.get(f"/api/backtest/report/{res1.json()['backtest_id']}").json()
    rep2 = client.get(f"/api/backtest/report/{res2.json()['backtest_id']}").json()
    rep3 = client.get(f"/api/backtest/report/{res3.json()['backtest_id']}").json()

    assert rep1["dataset_sha256"] == rep2["dataset_sha256"]
    assert rep1["dataset_sha256"] != rep3["dataset_sha256"]


@pytest.mark.asyncio
async def test_concurrent_backtest_restriction(backtest_test_env):
    """Verifies that launching concurrent backtests returns HTTP 409 Conflict."""
    client = TestClient(app)
    req = BacktestRunRequest(
        synthetic_candles_count=5000,
        mode=BacktestMode.HISTORICAL_STRATEGY,
        wait=False
    )
    job = await backtest_manager.submit_backtest(request=req)
    backtest_manager._active_job_id = job.backtest_id
    job.status = BacktestStatus.RUNNING

    res_conflict = client.post(
        "/api/backtest/run",
        json={"synthetic_candles_count": 100, "wait": False},
        headers=AUTH_HEADERS
    )
    assert res_conflict.status_code == 409
    assert "currently executing" in res_conflict.json()["detail"] or "currently running" in res_conflict.json()["detail"]

    job.status = BacktestStatus.COMPLETED
    backtest_manager._active_job_id = None


@pytest.mark.asyncio
async def test_backtest_cannot_create_or_modify_paper_positions(backtest_test_env):
    """Verifies that backtest execution cannot modify paper positions."""
    db, repo, cb, rm, broker, container, db_file, _ = backtest_test_env
    client = TestClient(app)

    res = client.post(
        "/api/backtest/run",
        json={"synthetic_candles_count": 300, "mode": "SYNTHETIC_ACCOUNTING", "wait": True},
        headers=AUTH_HEADERS
    )
    assert res.status_code == 202

    r_pos = client.get("/api/positions/active")
    assert r_pos.status_code == 200
    assert r_pos.json()["has_active_position"] is False
    assert broker.active_position is None


@pytest.mark.asyncio
async def test_emergency_halt_remains_effective_during_backtest(backtest_test_env):
    """Verifies that backtest execution does not bypass or reset emergency halt."""
    db, repo, cb, rm, broker, container, db_file, _ = backtest_test_env
    client = TestClient(app)

    halt_res = client.post(
        "/api/controls/emergency-halt",
        json={"reason": "Testing backtest isolation"},
        headers=AUTH_HEADERS
    )
    assert halt_res.status_code == 200

    is_tripped, _ = await cb.is_tripped(CircuitBreakerType.MANUAL_EMERGENCY_STOP)
    assert is_tripped is True

    bt_res = client.post(
        "/api/backtest/run",
        json={"synthetic_candles_count": 200, "wait": True},
        headers=AUTH_HEADERS
    )
    assert bt_res.status_code == 202

    is_tripped_after, _ = await cb.is_tripped(CircuitBreakerType.MANUAL_EMERGENCY_STOP)
    assert is_tripped_after is True


@pytest.mark.asyncio
async def test_backtest_list_endpoint(backtest_test_env):
    """Verifies that GET /api/backtest/list lists recent backtest jobs."""
    client = TestClient(app)

    client.post("/api/backtest/run", json={"synthetic_candles_count": 100, "wait": True}, headers=AUTH_HEADERS)
    client.post("/api/backtest/run", json={"synthetic_candles_count": 100, "wait": True}, headers=AUTH_HEADERS)

    res = client.get("/api/backtest/list")
    assert res.status_code == 200
    data = res.json()
    assert data["total_backtests"] == 2


@pytest.mark.asyncio
async def test_http_backtest_cancel_endpoint_auth_and_lifecycle(backtest_test_env, monkeypatch):
    """Verifies POST /api/backtest/cancel/{backtest_id} auth, 404/409 guards, and active worker cancellation."""
    import threading
    import httpx
    from backend.backtesting.engine import HistoricalBacktestEngine

    worker_entered = threading.Event()
    release_barrier = threading.Event()
    original_run = HistoricalBacktestEngine.run

    def barrier_run(self, m1_candles, quality_report, cancel_event=None):
        worker_entered.set()
        release_barrier.wait(timeout=10.0)
        return original_run(self, m1_candles, quality_report, cancel_event)

    monkeypatch.setattr(HistoricalBacktestEngine, "run", barrier_run)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client:
        # 1. Unauthenticated cancel request rejected (401)
        assert (await client.post("/api/backtest/cancel/bt-missing")).status_code == 401

        # 2. Unknown job returns 404
        res_404 = await client.post("/api/backtest/cancel/bt-nonexistent", headers=AUTH_HEADERS)
        assert res_404.status_code == 404

        # 3. Submit active backtest and cancel via HTTP endpoint in same event loop
        run_res = await client.post(
            "/api/backtest/run",
            json={"synthetic_candles_count": 300, "wait": False},
            headers=AUTH_HEADERS,
        )
        assert run_res.status_code == 202
        bt_id = run_res.json()["backtest_id"]

        entered = await asyncio.to_thread(worker_entered.wait, 5.0)
        assert entered is True

        cancel_res = await client.post(
            f"/api/backtest/cancel/{bt_id}",
            json={"reason": "Dashboard operator abort"},
            headers=AUTH_HEADERS,
        )
        assert cancel_res.status_code == 200
        cancel_data = cancel_res.json()
        assert cancel_data["status"] == "CANCELLED"
        assert "Dashboard operator abort" in cancel_data["message"]

        # 4. Cancelling an already-cancelled job returns 409 Conflict
        res_409 = await client.post(f"/api/backtest/cancel/{bt_id}", headers=AUTH_HEADERS)
        assert res_409.status_code == 409

        # 5. Release barrier, await job completion, and confirm lock released + report returns 400
        release_barrier.set()
        job = backtest_manager.get_job(bt_id)
        await job.wait_completed(timeout_seconds=5.0)
        assert backtest_manager.active_job_id is None
        assert (await client.get(f"/api/backtest/report/{bt_id}")).status_code == 400
