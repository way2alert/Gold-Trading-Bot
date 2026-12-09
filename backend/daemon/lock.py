"""
Daemon Process Lock & Concurrency Guard.
Project: XAUUSD AI TRADER v2.1
Mode: STRICT PAPER / SIMULATION ONLY

Prevents multiple daemon instances from concurrently writing to the same
SQLite database or conflicting on paper execution orders.
"""
import os
import sys
import json
from pathlib import Path
from datetime import datetime, timezone
from typing import Optional

from backend.core.logger import logger


class DuplicateDaemonRunningError(RuntimeError):
    """Raised when another daemon process is already active for this database."""
    pass


def is_process_alive(pid: int) -> bool:
    """Checks if a process with the given PID is currently active on the host OS."""
    if pid <= 0:
        return False
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.windll.kernel32
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if handle:
            exit_code = wintypes.DWORD()
            if kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                is_alive = (exit_code.value == 259)  # STILL_ACTIVE = 259
            else:
                is_alive = False
            kernel32.CloseHandle(handle)
            return is_alive
        return False
    else:
        try:
            os.kill(pid, 0)
            return True
        except (OSError, ProcessLookupError):
            return False


class DaemonProcessLock:
    """
    File-based process lock tied to a specific database path.
    Prevents duplicate background daemon execution and ensures clean fail-closed isolation.
    """
    def __init__(self, db_path: str):
        self.db_path = Path(db_path).resolve()
        self.lock_path = self.db_path.with_suffix(".lock")
        self._acquired = False

    @property
    def is_acquired(self) -> bool:
        return self._acquired

    def acquire(self) -> None:
        """
        Acquires exclusive process lock. Raises DuplicateDaemonRunningError if already held.
        Cleans up stale lock files if the previous process terminated unexpectedly.
        """
        if self._acquired:
            return

        current_pid = os.getpid()

        if self.lock_path.exists():
            try:
                data = json.loads(self.lock_path.read_text(encoding="utf-8"))
                existing_pid = int(data.get("pid", 0))
                started_at = data.get("started_at", "unknown")

                if existing_pid == current_pid:
                    self._acquired = True
                    return

                if is_process_alive(existing_pid):
                    raise DuplicateDaemonRunningError(
                        f"Daemon instance is already active for database '{self.db_path}' "
                        f"(Active PID: {existing_pid}, Started: {started_at}). "
                        f"Multiple concurrent daemons are prohibited to preserve state integrity."
                    )
                else:
                    logger.warning(
                        f"Stale lock file found for dead PID {existing_pid} at '{self.lock_path}'. Reclaiming lock."
                    )
            except (json.JSONDecodeError, ValueError) as exc:
                logger.warning(f"Malformed lock file at '{self.lock_path}': {exc}. Reclaiming lock.")

        # Write lock file
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "pid": current_pid,
            "db_path": str(self.db_path),
            "started_at": datetime.now(timezone.utc).isoformat()
        }
        self.lock_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        self._acquired = True
        logger.info(f"Acquired daemon process lock at '{self.lock_path}' (PID: {current_pid}).")

    def release(self) -> None:
        """Releases the process lock and removes the lock file."""
        if not self._acquired and not self.lock_path.exists():
            return

        try:
            if self.lock_path.exists():
                data = json.loads(self.lock_path.read_text(encoding="utf-8"))
                if int(data.get("pid", 0)) == os.getpid():
                    self.lock_path.unlink(missing_ok=True)
                    logger.info(f"Released daemon process lock at '{self.lock_path}'.")
        except Exception as exc:
            logger.warning(f"Error releasing lock file '{self.lock_path}': {exc}")
        finally:
            self._acquired = False

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.release()
