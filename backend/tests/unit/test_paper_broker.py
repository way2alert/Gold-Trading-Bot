import pytest
from datetime import datetime, timezone
from backend.config.instrument_specs import InstrumentSpec
from backend.config.simulation_assumptions import SimulationAssumptionsConfig
from backend.core.types import PriceQuote, FeedStatus
from backend.storage.database import DatabaseManager
from backend.storage.repository import StorageRepository
from backend.storage.models import ExitReason
from backend.risk.circuit_breaker import PersistentCircuitBreakerManager
from backend.risk.manager import RiskManager
from backend.broker.schemas import OrderIntent
from backend.broker.paper_broker import PaperBroker
from backend.strategy.schemas import SignalDecision, SignalDirection


@pytest.fixture
async def broker_setup(tmp_path):
    db_file = str(tmp_path / "test_broker.db")
    db = DatabaseManager(db_file)
    await db.connect()
    repo = StorageRepository(db)
    cb_manager = PersistentCircuitBreakerManager(repo)
    spec = InstrumentSpec(
        symbol="XAUUSD",
        contract_size=100.0,
        tick_size=0.01,
        tick_value=1.00,
        min_lot=0.01,
        max_lot=20.00,
        lot_step=0.01
    )
    rm = RiskManager(repo, cb_manager, spec)
    assumptions = SimulationAssumptionsConfig(
        SIMULATION_SPREAD_POINTS=30.0,      # 30 pts = $0.30
        SIMULATION_SLIPPAGE_POINTS=5.0,     # 5 pts = $0.05
        SIMULATION_COMMISSION_PER_LOT=5.00
    )
    broker = PaperBroker(repo, rm, spec, assumptions)
    yield broker, repo
    await db.disconnect()


def make_quote(bid: float = 2650.0, ask: float = 2650.3, is_stale: bool = False, status: FeedStatus = FeedStatus.ONLINE) -> PriceQuote:
    now_utc = datetime.now(timezone.utc)
    return PriceQuote(
        symbol="XAUUSD",
        bid=bid,
        ask=ask,
        timestamp_utc=now_utc,
        provider_timestamp_utc=now_utc,
        source="twelvedata",
        feed_status=status,
        is_stale=is_stale
    )


def make_decision(direction: SignalDirection = SignalDirection.BUY) -> SignalDecision:
    now_utc = datetime.now(timezone.utc)
    return SignalDecision(
        decision_id="dec-001",
        timestamp_utc=now_utc,
        symbol="XAUUSD",
        final_direction=direction,
        candidate_direction=direction,
        feed_status=FeedStatus.ONLINE,
        idempotency_key=f"idemp_{now_utc.isoformat()}"
    )


@pytest.mark.asyncio
async def test_paper_broker_open_buy_position(broker_setup):
    """Verify opening simulated BUY position with spread, slippage, and commissions."""
    broker, repo = broker_setup
    quote = make_quote(bid=2650.00, ask=2650.30)
    intent = OrderIntent(
        signal_decision=make_decision(SignalDirection.BUY),
        direction="BUY",
        approved_lots=0.09,
        entry_price=2650.30,
        sl_price=2645.00,
        tp_price=2660.00,
        idempotency_key="intent-001"
    )

    res = await broker.open_position(intent, quote)
    assert res.success is True
    # Fill price for BUY = Ask (2650.30) + slippage (0.05) = 2650.35
    assert res.fill_price == 2650.35
    # Commission = 0.09 lots * $5.00/lot = $0.45 (<= 0.5% risk budget on $10k)
    assert res.commission == 0.45
    assert broker.active_position is not None
    assert broker.active_position.entry_price == 2650.35


@pytest.mark.asyncio
async def test_paper_broker_stop_loss_exit_intrabar(broker_setup):
    """Verify automatic Stop Loss trigger on incoming quote with intrabar touch and adverse exit slippage."""
    broker, _ = broker_setup
    quote = make_quote(bid=2650.00, ask=2650.30)
    intent = OrderIntent(
        signal_decision=make_decision(SignalDirection.BUY),
        direction="BUY",
        approved_lots=0.09,
        entry_price=2650.30,
        sl_price=2645.00,
        tp_price=2660.00,
        idempotency_key="intent-sl-touch"
    )
    await broker.open_position(intent, quote)

    # Ingest price touching SL at bid = 2645.00 (within gap threshold)
    sl_quote = make_quote(bid=2645.00, ask=2645.30)
    close_res = await broker.update_price(sl_quote)

    assert close_res is not None
    assert close_res.exit_reason == ExitReason.STOP_LOSS
    # Realistic intrabar stop fill: SL (2645.00) - exit slippage (0.05) = 2644.95
    assert close_res.exit_price == 2644.95
    # Net PnL must be negative
    assert close_res.realized_pnl < 0
    assert broker.active_position is None


@pytest.mark.asyncio
async def test_paper_broker_stop_loss_exit_gap_through(broker_setup):
    """Verify automatic Stop Loss trigger on incoming quote with gap-through and additive gap slippage."""
    broker, _ = broker_setup
    quote = make_quote(bid=2650.00, ask=2650.30)
    intent = OrderIntent(
        signal_decision=make_decision(SignalDirection.BUY),
        direction="BUY",
        approved_lots=0.09,
        entry_price=2650.30,
        sl_price=2645.00,
        tp_price=2660.00,
        idempotency_key="intent-sl-gap"
    )
    await broker.open_position(intent, quote)

    # Ingest price gapping below SL (bid = 2644.50, penetration 0.50 >= 0.20 threshold)
    sl_quote = make_quote(bid=2644.50, ask=2644.80)
    close_res = await broker.update_price(sl_quote)

    assert close_res is not None
    assert close_res.exit_reason == ExitReason.STOP_LOSS
    # Realistic gap stop fill: quote.bid (2644.50) - exit slippage (0.05) - gap slippage (0.10) = 2644.35
    assert close_res.exit_price == 2644.35
    # Net PnL must be negative
    assert close_res.realized_pnl < 0
    assert broker.active_position is None


@pytest.mark.asyncio
async def test_paper_broker_take_profit_exit(broker_setup):
    """Verify automatic Take Profit trigger on incoming quote."""
    broker, _ = broker_setup
    quote = make_quote(bid=2650.00, ask=2650.30)
    intent = OrderIntent(
        signal_decision=make_decision(SignalDirection.BUY),
        direction="BUY",
        approved_lots=0.09,
        entry_price=2650.30,
        sl_price=2645.00,
        tp_price=2660.00,
        idempotency_key="intent-tp"
    )
    await broker.open_position(intent, quote)

    # Ingest price rising to TP (bid = 2660.50 >= 2660.00)
    tp_quote = make_quote(bid=2660.50, ask=2660.80)
    close_res = await broker.update_price(tp_quote)

    assert close_res is not None
    assert close_res.exit_reason == ExitReason.TAKE_PROFIT
    assert close_res.exit_price == 2660.00
    assert close_res.realized_pnl > 0
    assert broker.active_position is None


@pytest.mark.asyncio
async def test_paper_broker_stale_quote_refuses_fills(broker_setup):
    """
    CRITICAL SAFETY REQUIREMENT:
    Verify that stale quotes NEVER trigger order fills or SL/TP exits.
    """
    broker, _ = broker_setup
    quote = make_quote(bid=2650.00, ask=2650.30)
    intent = OrderIntent(
        signal_decision=make_decision(SignalDirection.BUY),
        direction="BUY",
        approved_lots=0.09,
        entry_price=2650.30,
        sl_price=2645.00,
        tp_price=2660.00,
        idempotency_key="intent-stale"
    )
    await broker.open_position(intent, quote)

    # Stale quote drops below SL, but must be ignored!
    stale_quote = make_quote(bid=2640.00, ask=2640.30, is_stale=True, status=FeedStatus.STALE)
    close_res = await broker.update_price(stale_quote)

    assert close_res is None
    assert broker.active_position is not None  # Position remains protected, not closed on stale price


@pytest.mark.asyncio
async def test_paper_broker_rejects_no_trade_signal(broker_setup):
    """Verify that NO_TRADE signals can never open a paper position."""
    broker, _ = broker_setup
    quote = make_quote()
    intent = OrderIntent(
        signal_decision=make_decision(SignalDirection.NO_TRADE),
        direction="BUY",
        approved_lots=0.10,
        entry_price=2650.0,
        sl_price=2645.0,
        tp_price=2660.0,
        idempotency_key="intent-notrade"
    )

    res = await broker.open_position(intent, quote)
    assert res.success is False
    assert "NO_TRADE can never open a position" in res.message


@pytest.mark.asyncio
async def test_paper_broker_pre_fill_revalidation_downsizes_direct_overrisk_call(broker_setup):
    """
    Verify direct over-risk calls to PaperBroker.open_position() are downsized
    under _concurrency_lock so filled risk stays <= 0.5% and never increases initial lots.
    """
    broker, repo = broker_setup
    quote = make_quote(bid=2650.00, ask=2650.30)
    # 0.10 lots at Ask=2650.30 -> SL=2645.00 (+0.05 entry +0.05 exit + $5/lot = $545/lot -> $54.50 = 0.545% > 0.50%)
    over_intent = OrderIntent(
        signal_decision=make_decision(SignalDirection.BUY),
        direction="BUY",
        approved_lots=0.10,
        entry_price=2650.30,
        sl_price=2645.00,
        tp_price=2660.00,
        idempotency_key="intent-reval-downsize",
    )
    res = await broker.open_position(over_intent, quote)
    assert res.success is True
    assert res.position is not None
    assert res.position.lots == 0.09
    assert res.commission == 0.45

    # Close position, then verify favorable lower lot is NEVER scaled upward
    await broker.close_position_manually()
    under_intent = OrderIntent(
        signal_decision=make_decision(SignalDirection.BUY),
        direction="BUY",
        approved_lots=0.05,
        entry_price=2650.30,
        sl_price=2645.00,
        tp_price=2660.00,
        idempotency_key="intent-reval-nocapup",
    )
    res2 = await broker.open_position(under_intent, quote)
    assert res2.success is True
    assert res2.position is not None
    assert res2.position.lots == 0.05
    assert res2.commission == 0.25


@pytest.mark.asyncio
async def test_paper_broker_pre_fill_revalidation_rejects_when_min_lot_exceeds_budget(broker_setup):
    """
    Verify PaperBroker.open_position() rejects when even 0.01 min lot exceeds 0.5% budget
    and leaves daily trades_count and database position state untouched.
    """
    broker, repo = broker_setup
    quote = make_quote(bid=2650.00, ask=2650.30)
    # 0.01 lot at Ask=2650.30 -> SL=2600.00 (+0.05 entry +0.05 exit + $5/lot) = $50.45 > $50.00 budget
    bad_intent = OrderIntent(
        signal_decision=make_decision(SignalDirection.BUY),
        direction="BUY",
        approved_lots=0.01,
        entry_price=2650.30,
        sl_price=2600.00,
        tp_price=2750.00,
        idempotency_key="intent-reval-reject",
    )
    res = await broker.open_position(bad_intent, quote)
    assert res.success is False
    assert "pre-fill risk revalidation" in res.message.lower()
    assert broker.active_position is None
    assert await repo.get_open_paper_position("XAUUSD") is None
    today_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    metrics = await repo.get_or_create_daily_metrics(today_utc, starting_equity=10000.0)
    assert metrics.trades_count == 0
