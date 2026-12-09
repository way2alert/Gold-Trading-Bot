"""
API Security, Authentication & System Dependencies.
Project: XAUUSD AI TRADER v2.1 (Sub-Phase 6.2)

INVARIANTS:
1. Constant-time token comparison via hmac.compare_digest.
2. Tokens must NEVER be logged or leaked in error responses.
3. Origin / CSRF validation for state-mutating control requests.
4. Clean dependency injection for database, repository, circuit breakers, and broker.
"""
import os
import hmac
import asyncio
from pathlib import Path
from typing import Optional, Any
from fastapi import Request, HTTPException, status, Header, Depends

from backend.core.logger import logger
from backend.config.settings import settings, sync_windows_user_env
from backend.config.instrument_specs import XAUUSD_SPEC_UNVERIFIED, InstrumentSpec
from backend.storage.database import DatabaseManager, DEFAULT_DB_PATH
from backend.storage.repository import StorageRepository
from backend.risk.circuit_breaker import PersistentCircuitBreakerManager
from backend.risk.manager import RiskManager
from backend.broker.paper_broker import PaperBroker
from backend.broker.execution_bridge import ExecutionBridge

DEFAULT_DEV_API_KEY = "xauusd-dev-control-key-9999"
DEFAULT_RUNTIME_DB_PATH = "data/paper_trading.db"
DEFAULT_SANDBOX_DB_PATH = "data/paper_sandbox.db"


def get_configured_db_path() -> str:
    """
    Returns configured SQLite database path for the dashboard and daemon.
    Protects live data/paper_trading.db during automated pytest runs unless overridden.
    """
    env_path = os.environ.get("DASHBOARD_DB_PATH", "").strip()
    if env_path:
        return env_path
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return DEFAULT_DB_PATH
    return DEFAULT_RUNTIME_DB_PATH


def get_configured_sandbox_db_path() -> str:
    """Returns isolated SQLite database path for PAPER SANDBOX manual testing."""
    env_path = os.environ.get("SANDBOX_DB_PATH", "").strip()
    if env_path:
        return env_path
    return DEFAULT_SANDBOX_DB_PATH


def get_expected_api_key() -> str:
    """
    Retrieves the configured DASHBOARD_API_KEY from environment.
    Fails closed outside automated pytest runs if DASHBOARD_API_KEY is unset.
    """
    sync_windows_user_env()
    if "DASHBOARD_API_KEY" in os.environ:
        configured = (os.environ.get("DASHBOARD_API_KEY") or "").strip()
    else:
        configured = (getattr(settings, "DASHBOARD_API_KEY", "") or "").strip()
    if configured:
        return configured
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return DEFAULT_DEV_API_KEY
    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="Server security misconfiguration: DASHBOARD_API_KEY is not configured.",
    )


def verify_control_auth(
    request: Request,
    x_api_key: Optional[str] = Header(None, alias="X-API-Key"),
    authorization: Optional[str] = Header(None)
) -> bool:
    """
    Authenticates mutating control requests via API key.
    Enforces constant-time token comparison and Origin validation.
    Never logs authentication tokens.
    """
    # 1. Origin / CSRF Protection for mutating control requests
    origin = request.headers.get("origin")
    allowed_origins = getattr(request.app.state, "allowed_origins", [
        "http://127.0.0.1:8000",
        "http://localhost:8000",
        "http://127.0.0.1:3000",
        "http://localhost:3000",
    ])
    if origin and origin not in allowed_origins:
        logger.warning(
            f"[Security] Mutating request rejected: Disallowed Origin header '{origin}'."
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Forbidden: Invalid or untrusted Origin header."
        )

    # 2. Extract provided token
    provided_key: Optional[str] = None
    if x_api_key:
        provided_key = x_api_key.strip()
    elif authorization and authorization.lower().startswith("bearer "):
        provided_key = authorization[7:].strip()

    if not provided_key:
        logger.warning(
            f"[Security] Unauthorized request to {request.url.path}: Missing API key credentials."
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Unauthorized: Missing API key in X-API-Key or Authorization header.",
            headers={"WWW-Authenticate": "Bearer"}
        )

    # 3. Constant-time comparison
    expected_key = get_expected_api_key()
    if not hmac.compare_digest(provided_key, expected_key):
        logger.warning(
            f"[Security] Unauthorized request to {request.url.path}: Invalid API key credentials."
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Unauthorized: Invalid API key credentials.",
            headers={"WWW-Authenticate": "Bearer"}
        )

    return True


class SandboxStateContainer:
    """
    Physically isolated PAPER SANDBOX container backed by its own SQLite database
    so manual paper testing NEVER contaminates Candidate C observation or paper_trading.db.
    """
    def __init__(
        self,
        db: DatabaseManager,
        repo: StorageRepository,
        circuit_breakers: PersistentCircuitBreakerManager,
        risk_manager: RiskManager,
        paper_broker: PaperBroker,
        execution_bridge: ExecutionBridge,
        spec: InstrumentSpec = XAUUSD_SPEC_UNVERIFIED,
        db_path: str = DEFAULT_SANDBOX_DB_PATH,
    ):
        self.db = db
        self.repo = repo
        self.circuit_breakers = circuit_breakers
        self.risk_manager = risk_manager
        self.paper_broker = paper_broker
        self.execution_bridge = execution_bridge
        self.spec = spec
        self.db_path = db_path

    @property
    def execution_lock(self) -> asyncio.Lock:
        return self.paper_broker.execution_lock


class SystemStateContainer:
    """
    Container providing shared access to database, repository, circuit breakers,
    risk manager, paper broker, and live market/strategy/sandbox telemetry across API endpoints.
    """
    def __init__(
        self,
        db: DatabaseManager,
        repo: StorageRepository,
        circuit_breakers: PersistentCircuitBreakerManager,
        risk_manager: RiskManager,
        paper_broker: PaperBroker,
        spec: InstrumentSpec = XAUUSD_SPEC_UNVERIFIED,
        feed_monitor: Optional[Any] = None,
        market_provider: Optional[Any] = None,
        candle_buffer: Optional[Any] = None,
        candle_aggregator: Optional[Any] = None,
        strategy_coordinator: Optional[Any] = None,
        daemon: Optional[Any] = None,
        sandbox_container: Optional[SandboxStateContainer] = None,
        db_path: Optional[str] = None,
        provider_name: str = "none",
    ):
        self.db = db
        self.repo = repo
        self.circuit_breakers = circuit_breakers
        self.risk_manager = risk_manager
        self.paper_broker = paper_broker
        self.spec = spec
        self.feed_monitor = feed_monitor
        self.market_provider = market_provider
        self.candle_buffer = candle_buffer
        self.candle_aggregator = candle_aggregator
        self.strategy_coordinator = strategy_coordinator
        self.daemon = daemon
        self.sandbox_container = sandbox_container
        self.db_path = db_path or getattr(db, "db_path", DEFAULT_DB_PATH)
        self.provider_name = provider_name

    @property
    def execution_lock(self) -> asyncio.Lock:
        """Shared synchronization boundary with PaperBroker coordinating halts and order entries."""
        return self.paper_broker.execution_lock


def get_system_container(request: Request) -> SystemStateContainer:
    """Retrieves the system container from FastAPI app.state."""
    container = getattr(request.app.state, "system_container", None)
    if container is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="System state container not initialized."
        )
    return container
