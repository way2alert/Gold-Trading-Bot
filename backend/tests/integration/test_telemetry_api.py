"""
Integration Tests for FastAPI Telemetry & WebSocket API.
Project: XAUUSD AI TRADER v2.1 (Sub-Phase 6.1)

Mandatory Verification:
1. REST /api/health returns valid schema and confirms PAPER_SIMULATION_ONLY.
2. /ws/telemetry connection lifecycle, immediate handshake, and ping/pong keepalive.
3. Multiple concurrent WebSocket subscribers receiving broadcast events.
4. Clean disconnection cleanup: subscriber count decremented upon connection close.
5. Telemetry broadcaster statistics endpoint /api/telemetry/stats.
"""
import pytest
import asyncio
from fastapi.testclient import TestClient

from backend.api.app import app
from backend.telemetry.broadcaster import telemetry_broadcaster
from backend.telemetry.events import PriceTickEvent, SystemAlertEvent


@pytest.fixture(autouse=True)
def clean_broadcaster():
    """Ensures telemetry broadcaster has clean state for each test."""
    asyncio.run(telemetry_broadcaster.clear_all())
    yield
    asyncio.run(telemetry_broadcaster.clear_all())


def test_health_endpoint():
    """
    Verifies that GET /api/health:
    1. Returns HTTP 200.
    2. Reports mode: PAPER_SIMULATION_ONLY.
    3. Confirms broker specifications are UNVERIFIED.
    """
    client = TestClient(app)
    response = client.get("/api/health")
    assert response.status_code == 200

    data = response.json()
    assert data["status"] == "HEALTHY"
    assert data["mode"] == "PAPER_SIMULATION_ONLY"
    assert data["strategy_version"] == "v2.1"
    assert data["broker_specifications"] == "UNVERIFIED"
    assert "uptime_seconds" in data
    assert "timestamp_utc" in data


def test_telemetry_stats_endpoint():
    """Verifies that GET /api/telemetry/stats reports accurate broadcaster telemetry."""
    client = TestClient(app)
    response = client.get("/api/telemetry/stats")
    assert response.status_code == 200

    data = response.json()
    assert "active_subscribers" in data
    assert "total_broadcasts" in data
    assert "overflow_drops" in data
    assert data["active_subscribers"] == 0


def test_websocket_telemetry_handshake_and_broadcast():
    """
    Verifies that a WebSocket client:
    1. Connects and immediately receives a HEARTBEAT handshake.
    2. Receives broadcasted telemetry events.
    """
    client = TestClient(app)

    with client.websocket_connect("/ws/telemetry") as ws:
        # 1. Initial Handshake
        handshake = ws.receive_json()
        assert handshake["event_type"] == "HEARTBEAT"
        assert handshake["feed_status"] == "ONLINE"
        assert handshake["is_observational"] is True

        # 2. Broadcast an event from backend
        tick = PriceTickEvent(
            bid=2652.50,
            ask=2652.80,
            spread_points=30.0,
            feed_latency_ms=8.5,
            feed_status="ONLINE"
        )
        asyncio.run(telemetry_broadcaster.broadcast(tick))

        # 3. Client receives broadcasted event
        received_event = ws.receive_json()
        assert received_event["event_type"] == "PRICE_TICK"
        assert received_event["bid"] == 2652.50
        assert received_event["ask"] == 2652.80
        assert received_event["event_id"] == tick.event_id


def test_websocket_ping_pong_heartbeat():
    """Verifies that the WebSocket endpoint responds to client ping messages."""
    client = TestClient(app)

    with client.websocket_connect("/ws/telemetry") as ws:
        # Discard initial handshake
        _ = ws.receive_json()

        # Send raw string "ping"
        ws.send_text("ping")
        pong = ws.receive_json()
        assert pong["type"] == "PONG"
        assert "timestamp_utc" in pong

        # Send JSON {"type": "PING"}
        ws.send_json({"type": "PING"})
        pong2 = ws.receive_json()
        assert pong2["type"] == "PONG"


def test_websocket_safe_disconnect_cleanup():
    """
    Verifies that client disconnection automatically decrements the active subscriber count
    and unsubscribes from the broadcaster.
    """
    client = TestClient(app)
    assert telemetry_broadcaster.subscriber_count == 0

    with client.websocket_connect("/ws/telemetry") as ws:
        # Initial handshake
        _ = ws.receive_json()
        assert telemetry_broadcaster.subscriber_count == 1

    # After exiting context manager, client is closed
    assert telemetry_broadcaster.subscriber_count == 0


def test_multiple_concurrent_websocket_subscribers():
    """
    Verifies that multiple concurrent WebSocket subscribers:
    1. Both receive the broadcast event simultaneously.
    2. Disconnecting one subscriber leaves the other intact.
    """
    client = TestClient(app)

    with client.websocket_connect("/ws/telemetry") as ws1:
        # Handshake for ws1
        _ = ws1.receive_json()
        assert telemetry_broadcaster.subscriber_count == 1

        with client.websocket_connect("/ws/telemetry") as ws2:
            # Handshake for ws2
            _ = ws2.receive_json()
            assert telemetry_broadcaster.subscriber_count == 2

            # Broadcast alert to both
            alert = SystemAlertEvent(
                severity="INFO",
                component="Test",
                message="Broadcast to all clients"
            )
            asyncio.run(telemetry_broadcaster.broadcast(alert))

            e1 = ws1.receive_json()
            e2 = ws2.receive_json()
            assert e1["event_type"] == "SYSTEM_ALERT"
            assert e2["event_type"] == "SYSTEM_ALERT"
            assert e1["event_id"] == alert.event_id
            assert e2["event_id"] == alert.event_id

        # ws2 disconnected, ws1 remains
        assert telemetry_broadcaster.subscriber_count == 1

    # Both disconnected
    assert telemetry_broadcaster.subscriber_count == 0
