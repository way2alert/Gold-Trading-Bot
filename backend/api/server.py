"""
Unified Local Dashboard Launcher for XAUUSD AI TRADER v2.1.
Mode: STRICT PAPER SIMULATION ONLY

SAFETY & APPROVAL INVARIANTS:
1. Binds strictly to 127.0.0.1 (localhost only) on port 8000 by default.
2. Starts FastAPI dashboard server independently without launching the paper daemon automatically.
3. Paper daemon starts ONLY when explicitly requested via `--with-daemon`.
4. Ensures API, optional read-only feed, and optional daemon share the exact configured DB path.
5. Maintains isolated PAPER SANDBOX DB (`data/paper_sandbox.db`) separate from Candidate C DB.
"""
import os
import sys
import asyncio
import argparse
from pathlib import Path
from typing import Optional
import uvicorn

from backend.core.logger import logger
from backend.core.types import PriceQuote, FeedStatus
from backend.config.settings import (
    settings,
    SUPPORTED_SERVER_PROVIDERS,
    get_mt5_server_timezone,
    get_mt5_symbol,
    get_mt5_terminal_path,
    get_provider_credential,
    resolve_market_data_provider,
)
from backend.config.instrument_specs import XAUUSD_SPEC_UNVERIFIED
from backend.storage.database import DatabaseManager
from backend.storage.repository import StorageRepository
from backend.risk.circuit_breaker import PersistentCircuitBreakerManager
from backend.risk.manager import RiskManager
from backend.broker.paper_broker import PaperBroker
from backend.broker.execution_bridge import ExecutionBridge
from backend.market_data.base import IMarketDataProvider
from backend.market_data.feed_monitor import FeedMonitor
from backend.market_data.buffer import CandleRingBuffer
from backend.market_data.aggregator import CandleAggregator, CandleClosedEvent
from backend.market_data.quote_aggregator import QuoteToCandleAggregator
from backend.strategy.candidate_c_coordinator import CandidateCSignalCoordinator, CANDIDATE_C_FROZEN_CONFIG
from backend.strategy.e4_d1_ema200_coordinator import E4D1EMA200SignalCoordinator, resolve_e4_family_spec
from backend.macro.forexfactory_adapter import build_economic_calendar_provider
from backend.macro.news_filter import EconomicNewsFilter
from backend.core.events import event_bus
from backend.telemetry.broadcaster import telemetry_broadcaster
from backend.telemetry.events import PriceTickEvent, CandleClosedEvent as TelemetryCandleClosedEvent
from backend.api.app import create_app
from backend.api.dependencies import SystemStateContainer, SandboxStateContainer


ALLOWED_LOCAL_HOSTS = {"127.0.0.1", "localhost"}


def build_provider(provider_name: Optional[str]) -> Optional[IMarketDataProvider]:
    """Instantiates the requested market data provider without exposing credentials."""
    resolution = resolve_market_data_provider(cli_provider=provider_name, allow_none=True)
    name = resolution.provider_name
    if name == "none":
        return None
    if name == "sifting":
        from backend.market_data.sifting_adapter import SiftingForexAdapter
        return SiftingForexAdapter(api_key=get_provider_credential("sifting"))
    if name == "twelvedata":
        from backend.market_data.twelvedata_adapter import TwelveDataAdapter
        return TwelveDataAdapter(api_key=get_provider_credential("twelvedata"))
    if name == "massive":
        from backend.market_data.massive_adapter import MassiveForexAdapter
        return MassiveForexAdapter(api_key=get_provider_credential("massive"))
    if name == "replay":
        from backend.market_data.replay_adapter import ReplayMarketDataAdapter
        return ReplayMarketDataAdapter()
    if name == "mt5_readonly":
        from backend.market_data.mt5_adapter import MT5ReadOnlyQuoteAdapter
        return MT5ReadOnlyQuoteAdapter(
            symbol=get_mt5_symbol(),
            terminal_path=get_mt5_terminal_path(),
            server_timezone_name=get_mt5_server_timezone(),
        )
    raise ValueError(f"Unsupported provider: {provider_name}")


async def run_local_server(
    host: str = "127.0.0.1",
    port: int = 8000,
    db_path: str = "data/paper_trading.db",
    sandbox_db_path: str = "data/paper_sandbox.db",
    with_daemon: bool = False,
    provider_name: Optional[str] = "none",
    no_warmup: bool = False,
    strategy_name: str = "candidate_c",
    allow_mt5_official: Optional[bool] = None,
) -> None:
    """Boots FastAPI dashboard and optionally attaches read-only feed or paper daemon."""
    if host not in ALLOWED_LOCAL_HOSTS:
        raise ValueError(f"Security Violation: Refusing non-localhost host '{host}'. Must be 127.0.0.1 or localhost.")

    if with_daemon:
        if provider_name is not None and str(provider_name).strip().lower() == "none":
            raise ValueError("Cannot start --with-daemon with provider 'none'. Specify an explicit live/replay provider.")
        resolution = resolve_market_data_provider(cli_provider=provider_name, allow_none=False)
        if resolution.provider_name != "replay" and not resolution.has_credentials:
            raise ValueError(
                f"Fail-closed daemon startup aborted for '{resolution.provider_name}': {resolution.diagnostic}"
            )
        effective_provider = resolution.provider_name
    else:
        if provider_name is None:
            effective_provider = "none"
        else:
            effective_provider = resolve_market_data_provider(cli_provider=provider_name, allow_none=True).provider_name

    os.environ["DASHBOARD_DB_PATH"] = db_path
    os.environ["SANDBOX_DB_PATH"] = sandbox_db_path

    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    Path(sandbox_db_path).parent.mkdir(parents=True, exist_ok=True)

    spec = XAUUSD_SPEC_UNVERIFIED

    # 1. Shared primary storage & broker (Candidate C / observation DB)
    db = DatabaseManager(db_path)
    await db.connect()
    repo = StorageRepository(db)
    cb = PersistentCircuitBreakerManager(repo)
    rm = RiskManager(repo, cb, spec, initial_equity=settings.INITIAL_PAPER_EQUITY)
    pb = PaperBroker(repo, rm, spec, initial_equity=settings.INITIAL_PAPER_EQUITY)
    await cb.recover_on_boot()
    await pb.recover_state_on_startup()

    # 2. Shared isolated PAPER SANDBOX storage & broker
    sb_db = DatabaseManager(sandbox_db_path)
    await sb_db.connect()
    sb_repo = StorageRepository(sb_db)
    sb_cb = PersistentCircuitBreakerManager(sb_repo)
    sb_rm = RiskManager(sb_repo, sb_cb, spec, initial_equity=settings.INITIAL_PAPER_EQUITY)
    sb_pb = PaperBroker(sb_repo, sb_rm, spec, initial_equity=settings.INITIAL_PAPER_EQUITY)
    await sb_cb.recover_on_boot()
    await sb_pb.recover_state_on_startup()
    sb_bridge = ExecutionBridge(sb_rm, sb_pb)
    sandbox_container = SandboxStateContainer(
        sb_db, sb_repo, sb_cb, sb_rm, sb_pb, sb_bridge, spec=spec, db_path=sandbox_db_path
    )

    # 3. Shared telemetry, macro news filter & strategy coordinators
    buffer = CandleRingBuffer(capacity=1000)
    feed_monitor = FeedMonitor()
    candle_aggregator = CandleAggregator(symbol=spec.symbol)
    news_filter = EconomicNewsFilter(
        provider=build_economic_calendar_provider()
    )
    norm_strategy = (strategy_name or "candidate_c").strip().lower()
    e4_spec = resolve_e4_family_spec(norm_strategy)
    if e4_spec is not None:
        strategy_coordinator = E4D1EMA200SignalCoordinator(
            buffer=buffer,
            feed_monitor=feed_monitor,
            symbol=spec.symbol,
            require_warmup=not no_warmup,
            news_filter=news_filter,
            spec=e4_spec,
        )
    else:
        strategy_coordinator = CandidateCSignalCoordinator(
            buffer=buffer,
            feed_monitor=feed_monitor,
            htf_config=CANDIDATE_C_FROZEN_CONFIG,
            symbol=spec.symbol,
            require_warmup=not no_warmup,
            news_filter=news_filter,
        )

    daemon = None
    readonly_provider = None
    readonly_quote_agg = None

    if with_daemon:
        from backend.daemon.paper_runner import PaperSimulationDaemon
        adapter = build_provider(effective_provider)
        daemon = PaperSimulationDaemon(
            db_path=db_path,
            provider=adapter,
            spec=spec,
            require_warmup=not no_warmup,
            db=db,
            repo=repo,
            circuit_breakers=cb,
            risk_manager=rm,
            paper_broker=pb,
            initial_equity=settings.INITIAL_PAPER_EQUITY,
            buffer=buffer,
            feed_monitor=feed_monitor,
            candle_aggregator=candle_aggregator,
            strategy_coordinator=strategy_coordinator,
            strategy_name=norm_strategy,
            news_filter=news_filter,
            allow_mt5_official_observation=allow_mt5_official,
        )
    elif effective_provider != "none":
        # Read-only market feed attachment (NO automated trading)
        readonly_provider = build_provider(effective_provider)
        readonly_quote_agg = QuoteToCandleAggregator(candle_aggregator, symbol=spec.symbol)

        async def _on_readonly_quote(quote: PriceQuote) -> None:
            validation = await feed_monitor.validate_quote(quote)
            validated = validation.quote
            raw_latency_ms = round(
                (validated.timestamp_utc.timestamp() - validated.provider_timestamp_utc.timestamp()) * 1000.0,
                2
            )
            await telemetry_broadcaster.broadcast(
                PriceTickEvent(
                    bid=validated.bid,
                    ask=validated.ask,
                    spread_points=validated.spread_points,
                    feed_latency_ms=raw_latency_ms,
                    feed_status=validated.feed_status.value,
                    source=validated.source,
                    provider_timestamp_utc=validated.provider_timestamp_utc,
                )
            )
            is_replay_lag = (
                not validation.accepted
                and effective_provider == "replay"
                and validated.source == "replay"
                and validation.rejection_code == "STALE_LAG"
            )
            if not validation.accepted and not is_replay_lag:
                return
            if validated.feed_status == FeedStatus.ONLINE and not validated.is_stale:
                await sb_pb.update_price(validated)
            await readonly_quote_agg.process_quote(validated)

        async def _on_readonly_candle(ev: CandleClosedEvent) -> None:
            c = ev.candle
            buffer.add_candle(c)
            await telemetry_broadcaster.broadcast(
                TelemetryCandleClosedEvent(
                    timeframe=c.timeframe.value,
                    candle_timestamp_utc=c.timestamp_utc,
                    open=c.open,
                    high=c.high,
                    low=c.low,
                    close=c.close,
                    volume=c.volume,
                )
            )

        event_bus.subscribe(CandleClosedEvent, _on_readonly_candle)
        readonly_provider.subscribe_quotes(_on_readonly_quote)

    app = create_app()
    app.state.system_container = SystemStateContainer(
        db=db,
        repo=repo,
        circuit_breakers=cb,
        risk_manager=rm,
        paper_broker=pb,
        spec=spec,
        feed_monitor=feed_monitor,
        market_provider=daemon.provider if daemon else readonly_provider,
        candle_buffer=buffer,
        candle_aggregator=candle_aggregator,
        strategy_coordinator=strategy_coordinator,
        daemon=daemon,
        sandbox_container=sandbox_container,
        db_path=db_path,
        provider_name=effective_provider,
    )

    if daemon is not None:
        logger.info(f"[Launcher] Explicitly starting PaperSimulationDaemon (--with-daemon, provider={effective_provider})...")
        await daemon.start()
    elif readonly_provider is not None:
        logger.info(f"[Launcher] Attaching read-only market feed (provider={effective_provider}, daemon=DISABLED)...")
        await readonly_provider.connect()
        if hasattr(readonly_provider, "start_polling") and readonly_provider.get_feed_status() == FeedStatus.ONLINE:
            readonly_provider.start_polling()
    else:
        logger.info("[Launcher] Starting standalone dashboard API (feed=DISCONNECTED, daemon=OFFLINE).")

    config = uvicorn.Config(
        app=app,
        host=host,
        port=port,
        log_level="info",
    )
    server = uvicorn.Server(config)

    try:
        await server.serve()
    finally:
        if daemon is not None and daemon.is_running:
            await daemon.stop()
        if readonly_provider is not None:
            await readonly_provider.disconnect()
        await sb_db.disconnect()
        await db.disconnect()


def main() -> None:
    parser = argparse.ArgumentParser(description="XAUUSD AI TRADER v2.1 — Local Dashboard Launcher")
    parser.add_argument("--host", default="127.0.0.1", help="Host address (strictly 127.0.0.1 or localhost)")
    parser.add_argument("--port", type=int, default=8000, help="Port number (default: 8000)")
    parser.add_argument("--db-path", default="data/paper_trading.db", help="Primary SQLite database path")
    parser.add_argument("--sandbox-db-path", default="data/paper_sandbox.db", help="Isolated PAPER SANDBOX SQLite database path")
    parser.add_argument(
        "--with-daemon",
        action="store_true",
        help="Explicitly start PaperSimulationDaemon alongside dashboard (disabled by default)",
    )
    parser.add_argument(
        "--provider",
        choices=list(SUPPORTED_SERVER_PROVIDERS),
        default=None,
        help="Optional market feed provider (defaults to offline 'none' for standalone dashboard; falls back to MARKET_DATA_PROVIDER when --with-daemon is set)",
    )
    parser.add_argument("--no-warmup", action="store_true", help="Disable H1 warmup requirement for testing")
    parser.add_argument(
        "--strategy",
        choices=["candidate_c", "e4_d1_ema200", "c2_e4_trail_25x"],
        default="candidate_c",
        help="Active strategy coordinator (default: candidate_c; promoted Phase C winner: c2_e4_trail_25x)",
    )
    parser.add_argument(
        "--allow-mt5-official",
        action="store_true",
        help="Allow audited MT5_READ_ONLY_TICK_FEED provenance for official 60-day counting",
    )
    args = parser.parse_args()

    if args.host not in ALLOWED_LOCAL_HOSTS:
        logger.error(f"Refusing to bind to non-localhost host '{args.host}'. Only 127.0.0.1 / localhost is permitted.")
        sys.exit(2)

    try:
        asyncio.run(
            run_local_server(
                host=args.host,
                port=args.port,
                db_path=args.db_path,
                sandbox_db_path=args.sandbox_db_path,
                with_daemon=args.with_daemon,
                provider_name=args.provider,
                no_warmup=args.no_warmup,
                strategy_name=args.strategy,
                allow_mt5_official=True if args.allow_mt5_official else None,
            )
        )
    except ValueError as exc:
        logger.error(str(exc))
        sys.exit(2)


if __name__ == "__main__":
    main()
