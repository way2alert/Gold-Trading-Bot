"""
WebSocket Telemetry Route for XAUUSD AI TRADER v2.1.
Phase 6 Architecture: Sub-second observational telemetry streaming.

INVARIANTS:
1. Purely observational: Clients can only receive data; any client-sent text is treated as ping/keepalive.
2. Safe lifecycle management: Guarantees unsubscription upon client disconnect or error.
3. Queue bounded: Protects server against slow or stalled WebSocket clients.
"""
import asyncio
import json
from datetime import datetime, timezone
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from starlette.websockets import WebSocketState

from backend.core.logger import logger
from backend.telemetry.broadcaster import telemetry_broadcaster
from backend.telemetry.events import HeartbeatEvent, SystemAlertEvent

router = APIRouter(prefix="/ws", tags=["Telemetry"])


@router.websocket("/telemetry")
async def websocket_telemetry_endpoint(websocket: WebSocket) -> None:
    """
    Sub-second streaming WebSocket endpoint for real-time market data,
    indicator updates, deterministic signals, and paper position updates.
    """
    await websocket.accept()
    client_id, queue = await telemetry_broadcaster.subscribe()
    start_time = datetime.now(timezone.utc)

    logger.info(
        f"[WebSocketTelemetry] WebSocket client connected: {client_id} from {websocket.client.host if websocket.client else 'unknown'}"
    )

    # Send initial welcome / handshake heartbeat immediately
    try:
        container = getattr(websocket.app.state, "system_container", None)
        if container and getattr(container, "feed_monitor", None) is not None:
            handshake_feed_status = container.feed_monitor.status.value
        elif getattr(websocket.app.state, "lifespan_started", False):
            handshake_feed_status = "DISCONNECTED"
        else:
            handshake_feed_status = "ONLINE"
        initial_heartbeat = HeartbeatEvent(
            uptime_seconds=0.0,
            feed_status=handshake_feed_status,
            active_subscribers=telemetry_broadcaster.subscriber_count
        )
        await websocket.send_text(initial_heartbeat.to_json())
    except Exception as e:
        logger.warning(f"[WebSocketTelemetry] Failed to send initial handshake to {client_id}: {e}")
        await telemetry_broadcaster.unsubscribe(client_id)
        return

    async def sender_task() -> None:
        """Pulls events from the subscriber queue and transmits to the WebSocket."""
        try:
            while True:
                event = await queue.get()
                if websocket.client_state == WebSocketState.CONNECTED:
                    await websocket.send_text(event.to_json())
                else:
                    break
        except (WebSocketDisconnect, asyncio.CancelledError):
            pass
        except Exception as exc:
            logger.debug(f"[WebSocketTelemetry] Sender task terminated for {client_id}: {exc}")

    async def receiver_task() -> None:
        """Handles client pings / keepalives."""
        try:
            while True:
                data = await websocket.receive_text()
                # Parse ping/pong or client keepalive
                if data.strip().lower() == "ping":
                    if websocket.client_state == WebSocketState.CONNECTED:
                        await websocket.send_text(json.dumps({"type": "PONG", "timestamp_utc": datetime.now(timezone.utc).isoformat()}))
                else:
                    try:
                        msg = json.loads(data)
                        if msg.get("type") == "PING":
                            if websocket.client_state == WebSocketState.CONNECTED:
                                await websocket.send_text(json.dumps({"type": "PONG", "timestamp_utc": datetime.now(timezone.utc).isoformat()}))
                    except Exception:
                        pass
        except (WebSocketDisconnect, asyncio.CancelledError):
            pass
        except Exception as exc:
            logger.debug(f"[WebSocketTelemetry] Receiver task terminated for {client_id}: {exc}")

    sender = asyncio.create_task(sender_task())
    receiver = asyncio.create_task(receiver_task())

    try:
        # Wait until either sender or receiver finishes (disconnect, error, or cancellation)
        done, pending = await asyncio.wait(
            [sender, receiver],
            return_when=asyncio.FIRST_COMPLETED
        )
        for task in pending:
            task.cancel()
    finally:
        await telemetry_broadcaster.unsubscribe(client_id)
        if websocket.client_state == WebSocketState.CONNECTED:
            try:
                await websocket.close()
            except Exception:
                pass
        duration = (datetime.now(timezone.utc) - start_time).total_seconds()
        logger.info(
            f"[WebSocketTelemetry] WebSocket client disconnected: {client_id} (Connected duration: {duration:.1f}s)"
        )


telemetry_api_router = APIRouter(prefix="/api/telemetry", tags=["Telemetry REST"])


@telemetry_api_router.get("/stats")
async def get_telemetry_stats() -> dict[str, int]:
    """Returns telemetry broadcaster statistics."""
    return {
        "active_subscribers": telemetry_broadcaster.subscriber_count,
        "total_broadcasts": telemetry_broadcaster.total_broadcasts,
        "overflow_drops": telemetry_broadcaster.overflow_drops
    }
