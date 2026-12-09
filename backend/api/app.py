"""
FastAPI Core Application for XAUUSD AI TRADER v2.1.
Phase 6 Architecture: Minimal dashboard backend and telemetry streaming skeleton.

INVARIANTS:
1. Observational-only in Sub-Phase 6.1 (Control endpoints deferred to Sub-Phase 6.2).
2. Localhost binding only: Configured to bind strictly to 127.0.0.1.
3. Strict CORS policy: Disallows wildcard origins; permits only local dashboard origins.
4. Non-interfering: API failures or crashes cannot bypass Phase 1-5 safety controls.
"""
import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import AsyncGenerator

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from backend.core.logger import logger
from backend.config.instrument_specs import XAUUSD_SPEC_UNVERIFIED
from backend.storage.database import DatabaseManager, DEFAULT_DB_PATH
from backend.storage.repository import StorageRepository
from backend.risk.circuit_breaker import PersistentCircuitBreakerManager
from backend.risk.manager import RiskManager
from backend.broker.paper_broker import PaperBroker
from backend.broker.execution_bridge import ExecutionBridge
from backend.market_data.feed_monitor import FeedMonitor
from backend.market_data.buffer import CandleRingBuffer
from backend.market_data.aggregator import CandleAggregator
from backend.strategy.candidate_c_coordinator import CandidateCSignalCoordinator, CANDIDATE_C_FROZEN_CONFIG
from backend.macro.forexfactory_adapter import build_economic_calendar_provider
from backend.macro.news_filter import EconomicNewsFilter
from backend.telemetry.broadcaster import telemetry_broadcaster
from backend.telemetry.events import HeartbeatEvent
from backend.api.routes.telemetry import router as telemetry_ws_router
from backend.api.routes.telemetry import telemetry_api_router
from backend.api.routes.state import router as state_router
from backend.api.routes.controls import router as controls_router
from backend.api.routes.backtest import router as backtest_router
from backend.api.routes.market import router as market_router
from backend.api.routes.trading import router as trading_router
from backend.api.routes.analytics import router as analytics_router
from backend.api.dependencies import (
    SystemStateContainer,
    SandboxStateContainer,
    get_configured_db_path,
    get_configured_sandbox_db_path,
)


# Strict allowed origins - strictly NO wildcard '*'
ALLOWED_ORIGINS = [
    "http://127.0.0.1:8000",
    "http://localhost:8000",
    "http://127.0.0.1:3000",
    "http://localhost:3000",
]


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Manages application lifecycle, database connections, and telemetry heartbeat loop."""
    logger.info("[FastAPIApp] Starting XAUUSD AI TRADER v2.1 API (Phase 6.2+)...")
    start_time = datetime.now(timezone.utc)
    app.state.start_time = start_time
    app.state.lifespan_started = True
    app.state.allowed_origins = ALLOWED_ORIGINS

    # Initialize default system state container if not already provided by launcher or test harness
    created_internal_db = False
    created_sandbox_db = False
    if not hasattr(app.state, "system_container") or app.state.system_container is None:
        db_path = get_configured_db_path()
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        db = DatabaseManager(db_path)
        await db.connect()
        repo = StorageRepository(db)
        cb = PersistentCircuitBreakerManager(repo)
        spec = XAUUSD_SPEC_UNVERIFIED
        rm = RiskManager(repo, cb, spec)
        pb = PaperBroker(repo, rm, spec)
        await pb.recover_state_on_startup()
        await cb.recover_on_boot()

        feed_monitor = FeedMonitor()
        candle_buffer = CandleRingBuffer(capacity=1000)
        candle_aggregator = CandleAggregator(symbol=spec.symbol)
        news_filter = EconomicNewsFilter(
            provider=build_economic_calendar_provider()
        )
        strategy_coordinator = CandidateCSignalCoordinator(
            buffer=candle_buffer,
            feed_monitor=feed_monitor,
            htf_config=CANDIDATE_C_FROZEN_CONFIG,
            symbol=spec.symbol,
            news_filter=news_filter,
        )

        # Initialize isolated PAPER SANDBOX database
        sb_path = get_configured_sandbox_db_path()
        Path(sb_path).parent.mkdir(parents=True, exist_ok=True)
        sb_db = DatabaseManager(sb_path)
        await sb_db.connect()
        sb_repo = StorageRepository(sb_db)
        sb_cb = PersistentCircuitBreakerManager(sb_repo)
        sb_rm = RiskManager(sb_repo, sb_cb, spec)
        sb_pb = PaperBroker(sb_repo, sb_rm, spec)
        await sb_pb.recover_state_on_startup()
        await sb_cb.recover_on_boot()
        sb_bridge = ExecutionBridge(sb_rm, sb_pb)
        sandbox_container = SandboxStateContainer(
            sb_db, sb_repo, sb_cb, sb_rm, sb_pb, sb_bridge, spec=spec, db_path=sb_path
        )
        created_sandbox_db = True

        app.state.system_container = SystemStateContainer(
            db,
            repo,
            cb,
            rm,
            pb,
            spec,
            feed_monitor=feed_monitor,
            candle_buffer=candle_buffer,
            candle_aggregator=candle_aggregator,
            strategy_coordinator=strategy_coordinator,
            sandbox_container=sandbox_container,
            db_path=db_path,
            provider_name="none",
        )
        created_internal_db = True

    # Heartbeat loop reporting actual feed status (never hardcoded ONLINE)
    heartbeat_task = None

    async def heartbeat_loop() -> None:
        try:
            while True:
                await asyncio.sleep(5.0)
                uptime = (datetime.now(timezone.utc) - start_time).total_seconds()
                container = getattr(app.state, "system_container", None)
                actual_feed_status = (
                    container.feed_monitor.status.value
                    if container and getattr(container, "feed_monitor", None) is not None
                    else "DISCONNECTED"
                )
                hb = HeartbeatEvent(
                    uptime_seconds=round(uptime, 1),
                    feed_status=actual_feed_status,
                    active_subscribers=telemetry_broadcaster.subscriber_count
                )
                await telemetry_broadcaster.broadcast(hb)
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            logger.error(f"[FastAPIApp] Heartbeat loop encountered error: {exc}")

    heartbeat_task = asyncio.create_task(heartbeat_loop())

    try:
        yield
    finally:
        logger.info("[FastAPIApp] Shutting down Telemetry API...")
        app.state.lifespan_started = False
        if heartbeat_task and not heartbeat_task.done():
            heartbeat_task.cancel()
            try:
                await heartbeat_task
            except asyncio.CancelledError:
                pass
        await telemetry_broadcaster.clear_all()
        container = getattr(app.state, "system_container", None)
        if created_sandbox_db and container and container.sandbox_container:
            await container.sandbox_container.db.disconnect()
        if created_internal_db and container:
            await container.db.disconnect()
            app.state.system_container = None


def create_app() -> FastAPI:
    """Factory function for FastAPI application initialization."""
    app = FastAPI(
        title="XAUUSD AI TRADER v2.1 Telemetry API",
        description="Institutional-grade telemetry streaming and dashboard API for XAUUSD algorithmic trading.",
        version="2.1.0",
        lifespan=lifespan
    )

    # Strict CORS configuration
    app.add_middleware(
        CORSMiddleware,
        allow_origins=ALLOWED_ORIGINS,
        allow_credentials=True,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["*"],
    )

    # Include routers
    app.include_router(telemetry_ws_router)
    app.include_router(telemetry_api_router)
    app.include_router(state_router)
    app.include_router(controls_router)
    app.include_router(backtest_router)
    app.include_router(market_router)
    app.include_router(trading_router)
    app.include_router(analytics_router)

    # Mount static assets if directory exists
    frontend_dir = Path(__file__).resolve().parent.parent.parent / "frontend"
    frontend_static_dir = frontend_dir / "static"
    if frontend_static_dir.is_dir():
        app.mount("/static", StaticFiles(directory=str(frontend_static_dir)), name="static")

    @app.get("/", tags=["Dashboard"], response_class=FileResponse)
    @app.get("/dashboard", tags=["Dashboard"], response_class=FileResponse)
    async def serve_dashboard():
        """Serves the institutional HTML5 algorithmic trading dashboard."""
        index_file = frontend_dir / "index.html"
        if not index_file.is_file():
            raise HTTPException(status_code=404, detail="Frontend dashboard index.html not found.")
        return FileResponse(
            str(index_file),
            media_type="text/html",
            headers={
                "X-Content-Type-Options": "nosniff",
                "X-Frame-Options": "DENY",
                "Referrer-Policy": "strict-origin-when-cross-origin"
            }
        )

    @app.get("/api/health", tags=["Health"])
    async def health_check() -> dict[str, str | float | int | bool | None]:
        """System health and operational mode check."""
        start_time: datetime = getattr(app.state, "start_time", datetime.now(timezone.utc))
        uptime = (datetime.now(timezone.utc) - start_time).total_seconds()
        container = getattr(app.state, "system_container", None)
        feed_status = (
            container.feed_monitor.status.value
            if container and getattr(container, "feed_monitor", None) is not None
            else "DISCONNECTED"
        )
        db_connected = bool(container and getattr(container.db, "_conn", None) is not None)
        return {
            "status": "HEALTHY",
            "mode": "PAPER_SIMULATION_ONLY",
            "strategy_version": "v2.1",
            "strategy_name": "Candidate C (H1 Trigger, M15 Confirmation, H1 ATR)",
            "feed_status": feed_status,
            "database_connected": db_connected,
            "uptime_seconds": round(uptime, 2),
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "active_subscribers": telemetry_broadcaster.subscriber_count,
            "broker_specifications": "UNVERIFIED"
        }

    return app


# Application entrypoint
app = create_app()
