import os
import re
import sys
import json
import logging
from collections import deque
from typing import Any, Optional
from datetime import datetime, timezone
import contextvars

# Context variable for distributed tracing correlation IDs
_trace_id_var: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("trace_id", default=None)

_SECRET_ENV_NAMES = (
    "SIFTING_API_KEY",
    "DASHBOARD_API_KEY",
    "MASSIVE_API_KEY",
    "TWELVEDATA_API_KEY",
    "FINNHUB_API_KEY",
    "GEMINI_API_KEY",
)

_TOKEN_PATTERNS = (
    re.compile(r"(?i)(key|api_key|token|apikey|password|secret)=([^&\s\"']+)"),
    re.compile(r"(?i)(Bearer\s+)([A-Za-z0-9\-._~+/]+=*)"),
)


def redact_secrets(text: str) -> str:
    """Redacts configured API keys and URL/header credential tokens from log text."""
    if not text:
        return text
    sanitized = text
    for env_name in _SECRET_ENV_NAMES:
        val = os.environ.get(env_name, "").strip()
        if val and len(val) >= 6:
            sanitized = sanitized.replace(val, "[REDACTED]")
    sanitized = _TOKEN_PATTERNS[0].sub(r"\1=[REDACTED]", sanitized)
    sanitized = _TOKEN_PATTERNS[1].sub(r"\1[REDACTED]", sanitized)
    return sanitized


class MemoryLogBufferHandler(logging.Handler):
    """Bounded in-memory log ring buffer for dashboard Logs & Alerts screen."""
    def __init__(self, maxlen: int = 500):
        super().__init__()
        self._buffer: deque[dict[str, Any]] = deque(maxlen=maxlen)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            entry: dict[str, Any] = {
                "timestamp_utc": datetime.now(timezone.utc).isoformat(),
                "level": record.levelname,
                "logger": record.name,
                "module": record.module,
                "message": redact_secrets(record.getMessage()),
                "trace_id": get_current_trace_id() or getattr(record, "trace_id", None),
            }
            if record.exc_info:
                formatter = self.formatter or logging.Formatter()
                entry["exception"] = redact_secrets(formatter.formatException(record.exc_info))
            self._buffer.append(entry)
        except Exception:
            pass

    def get_logs(self, limit: int = 100, level: Optional[str] = None) -> list[dict[str, Any]]:
        entries = list(self._buffer)
        if level and level.upper() != "ALL":
            lvl = level.upper()
            entries = [e for e in entries if e["level"] == lvl]
        entries.reverse()
        return entries[:max(1, min(limit, 500))]


memory_log_handler = MemoryLogBufferHandler(maxlen=500)


def get_recent_logs(limit: int = 100, level: Optional[str] = None) -> list[dict[str, Any]]:
    """Returns recent redacted application log entries (newest first)."""
    return memory_log_handler.get_logs(limit=limit, level=level)


def get_current_trace_id() -> Optional[str]:
    return _trace_id_var.get()


def set_trace_id(trace_id: str):
    return _trace_id_var.set(trace_id)


class JSONFormatter(logging.Formatter):
    """
    Structured JSON log formatter with UTC timestamps, trace IDs, and metadata.
    """
    def format(self, record: logging.LogRecord) -> str:
        log_record = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "trace_id": get_current_trace_id() or getattr(record, "trace_id", None),
        }
        if record.exc_info:
            log_record["exception"] = self.formatException(record.exc_info)
        if hasattr(record, "extra_fields") and isinstance(record.extra_fields, dict):
            log_record.update(record.extra_fields)
        return json.dumps(log_record)


def setup_logger(name: str = "xauusd_trader", level: str = "INFO") -> logging.Logger:
    """Configures and returns a structured logger instance."""
    logger = logging.getLogger(name)
    logger.setLevel(getattr(logging, level.upper(), logging.INFO))
    
    # Avoid duplicate handlers on re-entry
    if not logger.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(JSONFormatter())
        logger.addHandler(handler)
        logger.addHandler(memory_log_handler)
        logger.propagate = False
    return logger


logger = setup_logger()
