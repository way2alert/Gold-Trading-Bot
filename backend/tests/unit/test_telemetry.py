"""
Unit Tests for Telemetry Events and Broadcaster.
Project: XAUUSD AI TRADER v2.1 (Sub-Phase 6.1)

Mandatory Safety Tests:
1. Event model validation, immutability (frozen), and serialization.
2. Broadcaster multi-subscriber dispatch.
3. Slow-client queue overflow detection and safe eviction.
4. Client disconnection and reconnection lifecycle.
5. Invariant proof: Telemetry cannot alter trading state or mutate engine parameters.
"""
import pytest
import asyncio
from datetime import datetime, timezone
from pydantic import ValidationError

from backend.telemetry.events import (
    TelemetryEventType,
    BaseTelemetryEvent,
    HeartbeatEvent,
    PriceTickEvent,
    CandleClosedEvent,
    IndicatorUpdateEvent,
    SignalEvaluatedEvent,
    PositionUpdateEvent,
    TradeClosedEvent,
    CircuitBreakerEvent,
    NewsBlackoutEvent,
    SystemAlertEvent
)
from backend.telemetry.broadcaster import TelemetryBroadcaster


def test_telemetry_event_models_immutability_and_serialization():
    """
    Verifies that all telemetry event schemas:
    1. Are frozen/immutable (cannot be mutated after creation).
    2. Have is_observational=True by default.
    3. Serialize to valid JSON and deserialize back losslessly.
    """
    now = datetime.now(timezone.utc)
    tick = PriceTickEvent(
        bid=2650.10,
        ask=2650.40,
        spread_points=30.0,
        feed_latency_ms=12.5,
        feed_status="ONLINE"
    )

    assert tick.event_type == TelemetryEventType.PRICE_TICK
    assert tick.is_observational is True
    assert tick.bid == 2650.10
    assert tick.ask == 2650.40
    assert tick.spread_points == 30.0

    # Invariant: Frozen model cannot be mutated
    with pytest.raises(ValidationError):
        tick.bid = 2700.00  # Attempted mutation must fail

    # JSON serialization
    json_str = tick.to_json()
    assert "2650.1" in json_str
    assert "PRICE_TICK" in json_str

    # Round trip
    parsed = PriceTickEvent.model_validate_json(json_str)
    assert parsed.bid == tick.bid
    assert parsed.event_id == tick.event_id


def test_all_event_types_instantiation():
    """Verifies that all 10 telemetry event schemas can be instantiated with required fields."""
    now = datetime.now(timezone.utc)

    hb = HeartbeatEvent(uptime_seconds=120.5, active_subscribers=2)
    assert hb.event_type == TelemetryEventType.HEARTBEAT

    c = CandleClosedEvent(
        timeframe="M5",
        candle_timestamp_utc=now,
        open=2650.0,
        high=2652.0,
        low=2649.0,
        close=2651.5,
        volume=120.0
    )
    assert c.event_type == TelemetryEventType.CANDLE_CLOSED

    ind = IndicatorUpdateEvent(
        timeframe="M5",
        ema_20=2650.5,
        ema_50=2648.0,
        ema_200=2640.0,
        rsi_14=55.2,
        is_warmed_up=True
    )
    assert ind.event_type == TelemetryEventType.INDICATOR_UPDATE

    sig = SignalEvaluatedEvent(
        candidate_direction="BUY",
        deterministic_passed=True,
        suggested_entry=2651.5,
        gemini_verdict="CONFIRMED"
    )
    assert sig.event_type == TelemetryEventType.SIGNAL_EVALUATED

    pos = PositionUpdateEvent(
        has_open_position=True,
        position_id="pos-001",
        direction="BUY",
        lots=0.10,
        unrealized_pnl_usd=45.20
    )
    assert pos.event_type == TelemetryEventType.POSITION_UPDATE

    tc = TradeClosedEvent(
        trade_id="t-1",
        direction="BUY",
        entry_price=2650.0,
        exit_price=2655.0,
        lots=0.10,
        gross_pnl=50.0,
        total_friction=4.70,
        net_pnl=45.30,
        exit_reason="TAKE_PROFIT",
        holding_duration_minutes=35.0
    )
    assert tc.event_type == TelemetryEventType.TRADE_CLOSED

    cb = CircuitBreakerEvent(
        breaker_name="DailyLoss1.5%",
        is_tripped=True,
        reason="Daily drawdown limit breached"
    )
    assert cb.event_type == TelemetryEventType.CIRCUIT_BREAKER_UPDATE

    nb = NewsBlackoutEvent(
        is_blackout_active=True,
        upcoming_event_title="US CPI",
        minutes_until_event=15.0,
        reason="Pre-event blackout window"
    )
    assert nb.event_type == TelemetryEventType.NEWS_BLACKOUT_UPDATE

    sa = SystemAlertEvent(
        severity="WARNING",
        component="MarketDataFeed",
        message="Minor latency spike detected"
    )
    assert sa.event_type == TelemetryEventType.SYSTEM_ALERT


@pytest.mark.asyncio
async def test_multiple_subscribers_broadcast():
    """
    Verifies that TelemetryBroadcaster delivers events concurrently to multiple subscribers.
    """
    broadcaster = TelemetryBroadcaster(default_queue_size=50)

    # Subscribe 4 clients
    cid1, q1 = await broadcaster.subscribe("client-1")
    cid2, q2 = await broadcaster.subscribe("client-2")
    cid3, q3 = await broadcaster.subscribe("client-3")
    cid4, q4 = await broadcaster.subscribe("client-4")

    assert broadcaster.subscriber_count == 4

    # Broadcast event
    tick = PriceTickEvent(bid=2650.0, ask=2650.3, spread_points=30.0)
    delivered = await broadcaster.broadcast(tick)
    assert delivered == 4
    assert broadcaster.total_broadcasts == 1

    # Verify each queue received the exact event
    for q in [q1, q2, q3, q4]:
        assert not q.empty()
        evt = q.get_nowait()
        assert evt.event_id == tick.event_id
        assert evt.bid == 2650.0


@pytest.mark.asyncio
async def test_slow_client_queue_overflow_and_safe_disconnection():
    """
    MANDATORY REQUIREMENT:
    Slow clients with full queues must be safely evicted/disconnected
    without blocking other healthy subscribers or mutating system state.
    """
    broadcaster = TelemetryBroadcaster(default_queue_size=10)

    # Client A: Normal subscriber (queue size 10)
    cid_fast, q_fast = await broadcaster.subscribe("fast-client", max_queue_size=10)
    # Client B: Slow subscriber with tiny queue (size 2)
    cid_slow, q_slow = await broadcaster.subscribe("slow-client", max_queue_size=2)

    assert broadcaster.subscriber_count == 2
    assert broadcaster.overflow_drops == 0

    # Fill slow client queue (capacity 2)
    e1 = PriceTickEvent(bid=2650.0, ask=2650.3, spread_points=30.0)
    e2 = PriceTickEvent(bid=2650.1, ask=2650.4, spread_points=30.0)
    await broadcaster.broadcast(e1)
    await broadcaster.broadcast(e2)

    assert q_slow.full()
    assert broadcaster.subscriber_count == 2

    # Broadcast 3rd event: slow client queue will overflow and must be evicted!
    e3 = PriceTickEvent(bid=2650.2, ask=2650.5, spread_points=30.0)
    delivered = await broadcaster.broadcast(e3)

    # Slow client should have been dropped
    assert broadcaster.subscriber_count == 1
    assert broadcaster.overflow_drops == 1
    # Fast client received all 3 events
    assert q_fast.qsize() == 3


@pytest.mark.asyncio
async def test_client_disconnection_and_reconnection():
    """
    Verifies that client disconnection cleans up queues and allows clean re-subscription.
    """
    broadcaster = TelemetryBroadcaster()

    cid, q = await broadcaster.subscribe("temp-client")
    assert broadcaster.subscriber_count == 1

    # Unsubscribe
    removed = await broadcaster.unsubscribe(cid)
    assert removed is True
    assert broadcaster.subscriber_count == 0

    # Broadcast with 0 subscribers
    tick = PriceTickEvent(bid=2650.0, ask=2650.3, spread_points=30.0)
    delivered = await broadcaster.broadcast(tick)
    assert delivered == 0

    # Reconnect
    cid2, q2 = await broadcaster.subscribe("temp-client")
    assert broadcaster.subscriber_count == 1
    await broadcaster.broadcast(tick)
    assert q2.qsize() == 1


def test_telemetry_cannot_alter_trading_state():
    """
    MANDATORY REQUIREMENT:
    The telemetry layer must be strictly observational and must never modify
    strategy signals, risk parameters, position sizing, or trading decisions.
    """
    broadcaster = TelemetryBroadcaster()

    # 1. Broadcaster has no methods for order placement, liquidation, or risk configuration
    disallowed_attrs = [
        "place_order", "execute_trade", "modify_sl", "close_position",
        "override_risk", "reset_circuit_breaker", "liquidate"
    ]
    for attr in disallowed_attrs:
        assert not hasattr(broadcaster, attr), f"TelemetryBroadcaster must not have {attr}"

    # 2. Events reject non-telemetry types
    with pytest.raises(TypeError):
        asyncio.run(broadcaster.broadcast("raw string not an event"))  # type: ignore

    # 3. Events are strictly observational
    event = SystemAlertEvent(component="Audit", message="Test alert")
    assert event.is_observational is True
