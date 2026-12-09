"""
Regression tests for Steps 1-5:
1. BUY/SELL spread calculation parity & inside-spread stop rejection (no abs() hiding).
2. Cross-path sizing parity: ExecutionBridge == Sandbox Preview == Backtest math.
3. Live pre-fill risk revalidation for BUY (Ask) and SELL (Bid).
4. Authoritative compounded equity source (non-$10k start, no UTC midnight/weekend reset).
5. Governance guards (UNVERIFIED specs, paper-only safety invariants).
"""
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from backend.api.app import create_app
from backend.api.dependencies import SandboxStateContainer, SystemStateContainer, verify_control_auth
from backend.broker.execution_bridge import ExecutionBridge
from backend.broker.paper_broker import PaperBroker
from backend.config.instrument_specs import (
    UNVERIFIED_TRADEWILL_XAUUSD_SPEC,
    XAUUSD_SPEC_UNVERIFIED,
    UnverifiedBrokerSpecificationError,
)
from backend.config.settings import settings
from backend.config.simulation_assumptions import SimulationAssumptionsConfig
from backend.core.types import CandleTimeframe, FeedStatus, PriceQuote
from backend.daemon.paper_runner import PaperSimulationDaemon
from backend.macro.mock_adapter import MockEconomicCalendarAdapter
from backend.macro.news_filter import EconomicNewsFilter
from backend.market_data.aggregator import CandleAggregator
from backend.market_data.buffer import CandleRingBuffer
from backend.market_data.feed_monitor import FeedMonitor
from backend.market_data.replay_adapter import ReplayMarketDataAdapter
from backend.risk.circuit_breaker import PersistentCircuitBreakerManager
from backend.risk.manager import RiskManager
from backend.risk.schemas import SizingRejectionReason
from backend.risk.sizing import BrokerPositionSizingEngine, SimulationSizingModel
from backend.storage.database import DatabaseManager
from backend.storage.repository import StorageRepository
from backend.strategy.schemas import SignalDecision, SignalDirection


def _quote(bid: float, ask: float, ts: datetime | None = None) -> PriceQuote:
    now = ts or datetime.now(timezone.utc)
    return PriceQuote(
        symbol="XAUUSD",
        bid=bid,
        ask=ask,
        timestamp_utc=now,
        provider_timestamp_utc=now,
        source="replay",
        feed_status=FeedStatus.ONLINE,
        is_stale=False,
    )


def _decision(direction: SignalDirection, sl: float, tp: float, key: str, ts: datetime | None = None) -> SignalDecision:
    now = ts or datetime.now(timezone.utc)
    return SignalDecision(
        decision_id=f"dec-{key}",
        timestamp_utc=now,
        symbol="XAUUSD",
        final_direction=direction,
        candidate_direction=direction,
        feed_status=FeedStatus.ONLINE,
        suggested_entry_price=2650.30 if direction == SignalDirection.BUY else 2650.00,
        suggested_sl_price=sl,
        suggested_tp_price=tp,
        idempotency_key=key,
    )


def test_buy_sell_spread_single_count_across_both_entry_conventions_and_rejects_inside_spread():
    model = SimulationSizingModel(XAUUSD_SPEC_UNVERIFIED)
    # Convention 1 (Bid-entry for BUY & SELL, nominal stop = $10.00, spread = $0.30)
    b1 = model.calculate_lots(
        account_equity=10000.0,
        entry_price=2650.00,
        stop_loss_price=2640.00,
        direction="BUY",
        signal_spread_usd=0.30,
        entry_slippage_usd=0.05,
        exit_slippage_usd=0.05,
        commission_per_lot=5.00,
        risk_percentage=0.005,
    )
    s1 = model.calculate_lots(
        account_equity=10000.0,
        entry_price=2650.00,
        stop_loss_price=2660.30,
        direction="SELL",
        signal_spread_usd=0.30,
        entry_slippage_usd=0.05,
        exit_slippage_usd=0.05,
        commission_per_lot=5.00,
        risk_percentage=0.005,
    )
    # Convention 2 (Executable Ask for BUY, Bid for SELL)
    b2 = model.calculate_lots(
        account_equity=10000.0,
        entry_price=2650.30,
        stop_loss_price=2640.00,
        direction="BUY",
        signal_spread_usd=0.30,
        entry_slippage_usd=0.05,
        exit_slippage_usd=0.05,
        commission_per_lot=5.00,
        risk_percentage=0.005,
        entry_price_is_executable=True,
    )
    s2 = model.calculate_lots(
        account_equity=10000.0,
        entry_price=2650.00,
        stop_loss_price=2660.30,
        direction="SELL",
        signal_spread_usd=0.30,
        entry_slippage_usd=0.05,
        exit_slippage_usd=0.05,
        commission_per_lot=5.00,
        risk_percentage=0.005,
        entry_price_is_executable=True,
    )

    assert b1.is_approved and s1.is_approved and b2.is_approved and s2.is_approved
    # Total price risk = 10.00 + 0.30 + 0.10 = $10.40 ($1,040/lot + $5 = $1,045/lot -> floor(50/1045) = 0.04)
    assert b1.quantized_lots == s1.quantized_lots == b2.quantized_lots == s2.quantized_lots == 0.04
    assert b1.sl_distance_ticks == s1.sl_distance_ticks == b2.sl_distance_ticks == s2.sl_distance_ticks == 1040.0

    # Inside-spread SL must be strictly rejected (never hidden by abs or fallback)
    bad_buy = model.calculate_lots(
        account_equity=10000.0,
        entry_price=2650.30,
        stop_loss_price=2650.10,  # Inside Bid=2650.00 .. Ask=2650.30!
        direction="BUY",
        signal_spread_usd=0.30,
        entry_slippage_usd=0.05,
        exit_slippage_usd=0.05,
        commission_per_lot=5.00,
        entry_price_is_executable=True,
    )
    assert bad_buy.is_approved is False
    assert bad_buy.rejection_reason == SizingRejectionReason.INVALID_STOP_DISTANCE

    bad_nom = model.calculate_lots(
        account_equity=10000.0,
        entry_price=2650.30,
        stop_loss_price=2640.00,
        direction="BUY",
        signal_spread_usd=0.30,
        nominal_stop_distance_usd=-0.10,
    )
    assert bad_nom.is_approved is False
    assert bad_nom.rejection_reason == SizingRejectionReason.INVALID_STOP_DISTANCE


@pytest.mark.asyncio
async def test_live_bridge_sandbox_preview_and_backtest_parity_and_sell_revalidation(tmp_path):
    db_file = str(tmp_path / "parity.db")
    db = DatabaseManager(db_file)
    await db.connect()
    try:
        repo = StorageRepository(db)
        cb = PersistentCircuitBreakerManager(repo)
        assumptions = SimulationAssumptionsConfig(
            SIMULATION_SPREAD_POINTS=30.0,
            SIMULATION_SLIPPAGE_POINTS=5.0,
            SIMULATION_EXIT_SLIPPAGE_POINTS=5.0,
            SIMULATION_COMMISSION_PER_LOT=5.00,
        )
        rm = RiskManager(repo, cb, XAUUSD_SPEC_UNVERIFIED, initial_equity=10000.0)
        pb = PaperBroker(repo, rm, XAUUSD_SPEC_UNVERIFIED, assumptions, initial_equity=10000.0)
        bridge = ExecutionBridge(rm, pb)
        sizing = SimulationSizingModel(XAUUSD_SPEC_UNVERIFIED)

        now = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)
        q = _quote(bid=2650.00, ask=2650.30, ts=now)

        # 1. Borderline $50.00 nominal SL on $10,000 -> rejected identically in bridge & backtest sizing
        borderline_dec = _decision(SignalDirection.BUY, sl=2600.00, tp=2750.00, key="borderline-50", ts=now)
        res_bridge_reject = await bridge.process_signal(borderline_dec, q, account_equity=10000.0)
        res_bt_reject = sizing.calculate_lots(
            account_equity=10000.0,
            entry_price=2650.00,
            stop_loss_price=2600.00,
            direction="BUY",
            signal_spread_usd=0.30,
            entry_slippage_usd=0.05,
            exit_slippage_usd=0.05,
            commission_per_lot=5.00,
            risk_percentage=0.005,
        )
        assert res_bridge_reject is not None and res_bridge_reject.success is False
        assert res_bt_reject.is_approved is False
        assert res_bt_reject.rejection_reason == SizingRejectionReason.MIN_LOT_EXCEEDS_RISK_BUDGET

        # 2. Inside-spread SL rejected in bridge without abs() masking
        inside_dec = _decision(SignalDirection.BUY, sl=2650.10, tp=2700.00, key="inside-spread", ts=now)
        res_inside = await bridge.process_signal(inside_dec, q, account_equity=10000.0)
        assert res_inside is not None and res_inside.success is False
        assert "inside-spread" in res_inside.message.lower()

        # 3. Valid SELL signal -> bridge matches backtest lots exactly and fills SELL at Bid - slip
        sell_dec = _decision(SignalDirection.SELL, sl=2660.30, tp=2620.00, key="sell-parity", ts=now)
        res_sell_bt = sizing.calculate_lots(
            account_equity=10000.0,
            entry_price=2650.00,
            stop_loss_price=2660.30,
            direction="SELL",
            signal_spread_usd=0.30,
            entry_slippage_usd=0.05,
            exit_slippage_usd=0.05,
            commission_per_lot=5.00,
            risk_percentage=0.005,
        )
        res_sell_live = await bridge.process_signal(sell_dec, q, account_equity=10000.0)
        assert res_sell_bt.is_approved is True
        assert res_sell_live is not None and res_sell_live.success is True
        assert res_sell_live.position.lots == res_sell_bt.quantized_lots == 0.04
        assert res_sell_live.fill_price == 2649.95  # Bid 2650.00 - 0.05 slip
    finally:
        await db.disconnect()


@pytest.mark.asyncio
async def test_sandbox_preview_rejects_inside_spread_stop_and_uses_compounded_equity(tmp_path):
    p_db = DatabaseManager(str(tmp_path / "p.db"))
    s_db = DatabaseManager(str(tmp_path / "s.db"))
    await p_db.connect()
    await s_db.connect()
    try:
        p_repo, s_repo = StorageRepository(p_db), StorageRepository(s_db)
        p_cb, s_cb = PersistentCircuitBreakerManager(p_repo), PersistentCircuitBreakerManager(s_repo)
        p_rm = RiskManager(p_repo, p_cb, XAUUSD_SPEC_UNVERIFIED, initial_equity=5000.0)
        s_rm = RiskManager(s_repo, s_cb, XAUUSD_SPEC_UNVERIFIED, initial_equity=5000.0)
        p_pb = PaperBroker(p_repo, p_rm, XAUUSD_SPEC_UNVERIFIED, initial_equity=5000.0)
        s_pb = PaperBroker(s_repo, s_rm, XAUUSD_SPEC_UNVERIFIED, initial_equity=5000.0)
        s_bridge = ExecutionBridge(s_rm, s_pb)

        fm = FeedMonitor()
        now = datetime.now(timezone.utc)
        await fm.process_incoming_quote(_quote(2650.00, 2650.30, ts=now))

        sb = SandboxStateContainer(s_db, s_repo, s_cb, s_rm, s_pb, s_bridge, XAUUSD_SPEC_UNVERIFIED, str(tmp_path / "s.db"))
        container = SystemStateContainer(
            db=p_db, repo=p_repo, circuit_breakers=p_cb, risk_manager=p_rm, paper_broker=p_pb,
            spec=XAUUSD_SPEC_UNVERIFIED, feed_monitor=fm, market_provider=None,
            candle_buffer=CandleRingBuffer(), candle_aggregator=CandleAggregator(),
            strategy_coordinator=None, daemon=None, sandbox_container=sb, db_path=str(tmp_path / "p.db"),
        )
        app = create_app()
        app.state.system_container = container
        app.dependency_overrides[verify_control_auth] = lambda: "test-ok"

        with TestClient(app) as client:
            # Inside-spread SL on BUY must reject (was previously masked by abs())
            bad = client.post("/api/trade/preview", json={"direction": "BUY", "sl_price": 2650.10, "tp_price": 2670.0})
            assert bad.status_code == 200
            assert bad.json()["is_approved"] is False

            # Valid SL on $5,000 account (0.5% = $25.00; $10 SL + friction -> 0.02 lots)
            ok = client.post("/api/trade/preview", json={"direction": "BUY", "sl_price": 2640.00, "tp_price": 2680.00})
            assert ok.status_code == 200
            data = ok.json()
            assert data["account_equity"] == 5000.0
            assert data["is_approved"] is True
            assert data["position_size_lots"] == 0.02
    finally:
        await s_db.disconnect()
        await p_db.disconnect()


@pytest.mark.asyncio
async def test_compounded_equity_persists_across_midnight_and_weekend_with_custom_initial_equity(tmp_path):
    db_file = str(tmp_path / "compounding_5k.db")
    telemetry_file = str(tmp_path / "tel.json")
    t0 = datetime.now(timezone.utc)
    cal = MockEconomicCalendarAdapter()
    cal.set_last_successful_sync(t0)
    daemon = PaperSimulationDaemon(
        db_path=db_file,
        provider=ReplayMarketDataAdapter(symbol="XAUUSD"),
        require_warmup=False,
        telemetry_path=telemetry_file,
        news_filter=EconomicNewsFilter(provider=cal),
        initial_equity=5000.0,
    )
    await daemon.start()
    try:
        # Refresh news filter window relative to current UTC day
        await daemon.news_filter.refresh_calendar(t0)
        # First trade on $5,000 initial equity (0.5% = $25): Bid=2650.00, Ask=2650.30, SL=2640.00 -> 0.02 lots
        dec1 = _decision(SignalDirection.BUY, sl=2640.00, tp=2700.00, key="comp-fri-1", ts=t0)
        eq1 = await daemon.risk_manager.get_current_equity(t0)
        assert eq1 == 5000.0
        open_res = await daemon.execution_bridge.process_signal(dec1, _quote(2650.00, 2650.30, ts=t0), eq1)
        assert open_res is not None and open_res.success is True
        assert open_res.position.lots == 0.02

        # Close at TP=2700.00 -> Net realized PnL +$99.20 -> compounded equity $5099.20
        q_close = _quote(2750.00, 2750.30, ts=t0 + timedelta(minutes=30))
        await daemon.paper_broker.update_price(q_close)
        assert daemon.paper_broker.active_position is None
        eq_post = await daemon.risk_manager.get_current_equity(t0)
        assert eq_post > 5090.0  # Compounded > $5,000 initial

        # UTC midnight rollover (+1 day) and multi-day/weekend gap (+3 days) must NOT reset to $10,000 or $5,000!
        eq_next_day = await daemon.risk_manager.get_current_equity(t0 + timedelta(days=1))
        assert eq_next_day == eq_post
        eq_weekend = await daemon.risk_manager.get_current_equity(t0 + timedelta(days=3))
        assert eq_weekend == eq_post
        assert daemon.paper_broker.initial_equity == 5000.0
    finally:
        if daemon.is_running:
            await daemon.stop()


def test_instrument_spec_and_paper_safety_guards_remain_intact():
    assert UNVERIFIED_TRADEWILL_XAUUSD_SPEC.is_verified is False
    assert settings.ACTIVE_BROKER == "paper"
    assert settings.ENABLE_TRADEWILL_ADAPTER is False
    engine = BrokerPositionSizingEngine(UNVERIFIED_TRADEWILL_XAUUSD_SPEC)
    with pytest.raises(UnverifiedBrokerSpecificationError):
        engine.calculate_lots(account_equity=10000.0, entry_price=2650.0, stop_loss_price=2640.0)
