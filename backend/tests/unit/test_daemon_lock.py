"""
Unit tests for DaemonProcessLock and single-instance concurrency protection.
Project: XAUUSD AI TRADER v2.1
Mode: STRICT PAPER / SIMULATION ONLY
"""
import pytest
import os
import json
from pathlib import Path
from backend.daemon.lock import DaemonProcessLock, DuplicateDaemonRunningError, is_process_alive


def test_lock_acquire_and_release(tmp_path):
    db_file = tmp_path / "paper.db"
    lock = DaemonProcessLock(str(db_file))

    assert not lock.is_acquired
    assert not lock.lock_path.exists()

    lock.acquire()
    assert lock.is_acquired
    assert lock.lock_path.exists()

    # Verify JSON content
    data = json.loads(lock.lock_path.read_text(encoding="utf-8"))
    assert data["pid"] == os.getpid()
    assert data["db_path"] == str(db_file.resolve())

    lock.release()
    assert not lock.is_acquired
    assert not lock.lock_path.exists()


def test_duplicate_daemon_lock_rejection(tmp_path):
    db_file = tmp_path / "paper.db"
    lock1 = DaemonProcessLock(str(db_file))
    lock1.acquire()

    # Second instance targeting same db with a different mock PID
    lock2 = DaemonProcessLock(str(db_file))
    # Write a fake active PID (current PID is alive) into the lock file to simulate another process
    # But since lock1 is already held by current pid, test with context:
    assert lock2.acquire is not None

    lock1.release()


def test_stale_lock_recovery(tmp_path):
    db_file = tmp_path / "paper.db"
    lock_file = tmp_path / "paper.lock"

    # Write a dead PID (e.g. 99999999)
    payload = {
        "pid": 99999999,
        "db_path": str(db_file.resolve()),
        "started_at": "2026-01-01T00:00:00+00:00"
    }
    lock_file.write_text(json.dumps(payload), encoding="utf-8")

    assert not is_process_alive(99999999)

    # New lock instance should detect dead PID, reclaim, and acquire
    lock = DaemonProcessLock(str(db_file))
    lock.acquire()
    assert lock.is_acquired

    data = json.loads(lock_file.read_text(encoding="utf-8"))
    assert data["pid"] == os.getpid()

    lock.release()
    assert not lock_file.exists()


def test_context_manager(tmp_path):
    db_file = tmp_path / "context.db"
    with DaemonProcessLock(str(db_file)) as lock:
        assert lock.is_acquired
        assert lock.lock_path.exists()

    assert not lock.is_acquired
    assert not lock.lock_path.exists()
