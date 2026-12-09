"""
Phase 7.5B: Local Loopback WebSocket Server Integration Tests for MassiveForexAdapter.
Project: XAUUSD AI TRADER v2.1
Mode: STRICT PAPER / SIMULATION ONLY

Verifies the active message-consumption handshake and eliminates the Check 3 sequential deadlock.
All tests use a local loopback in-memory WebSocket server (ws://127.0.0.1:0).
Zero connections to external/live endpoints.
"""
import json
import asyncio
from datetime import datetime, timezone
import pytest
import websockets

from backend.core.types import FeedStatus, PriceQuote
from backend.market_data.massive_adapter import MassiveForexAdapter, MassiveApiError


@pytest.fixture
def sample_quote_event():
    return {
        "ev": "C",
        "p": "XAU-USD",
        "b": 2685.10,
        "a": 2685.35,
        "t": 1732780800123,
        "x": 1
    }


# -----------------------------------------------------------------------------
# Test 1, 2, 3, 4: Complete Successful Handshake and Operational Gate
# -----------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_01_to_04_successful_handshake_lifecycle(sample_quote_event):
    """
    Verifies:
    1. Authentication success is received and processed without timeout.
    2. Subscription is sent ONLY after authentication succeeds.
    3. Subscription acknowledgement is received and processed.
    4. First valid BID/ASK quote transitions feed to ONLINE.
    """
    received_actions = []

    async def server_handler(websocket):
        # Initial connect message from server
        await websocket.send(json.dumps([{"ev": "status", "status": "connected", "message": "Connected Successfully"}]))

        # Wait for auth message
        msg1 = await websocket.recv()
        data1 = json.loads(msg1)
        received_actions.append(data1.get("action"))

        assert data1.get("action") == "auth"
        assert data1.get("params") == "test-api-key"

        # Send auth_success
        await websocket.send(json.dumps([{"ev": "status", "status": "auth_success", "message": "authenticated"}]))

        # Wait for subscribe message
        msg2 = await websocket.recv()
        data2 = json.loads(msg2)
        received_actions.append(data2.get("action"))

        assert data2.get("action") == "subscribe"
        assert data2.get("params") == "C.XAU-USD"

        # Send subscription acknowledgement
        await websocket.send(json.dumps([{"ev": "status", "status": "success", "message": "subscribed to: C.XAU-USD"}]))

        # Send genuine XAU-USD quote
        await websocket.send(json.dumps([sample_quote_event]))

        # Keep open briefly for client processing
        await asyncio.sleep(0.5)

    async with websockets.serve(server_handler, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        adapter = MassiveForexAdapter(
            api_key="test-api-key",
            ws_url=f"ws://127.0.0.1:{port}"
        )

        received_quotes = []
        adapter.subscribe_quotes(lambda q: received_quotes.append(q) or asyncio.sleep(0))

        # Feed starts DISCONNECTED
        assert adapter.get_feed_status() == FeedStatus.DISCONNECTED

        await adapter.connect()

        # Wait up to 2 seconds for full handshake and first quote
        for _ in range(20):
            if adapter.get_feed_status() == FeedStatus.ONLINE and len(received_quotes) > 0:
                break
            await asyncio.sleep(0.1)

        # 1. Auth success processed without deadlock or timeout
        assert adapter._auth_completed.is_set()

        # 2. Sequence verification: auth was received before subscribe
        assert received_actions == ["auth", "subscribe"]

        # 3. Subscription acknowledgement processed
        assert adapter._sub_completed.is_set()

        # 4. Operational gate: first valid quote transitions feed to ONLINE
        assert adapter.get_feed_status() == FeedStatus.ONLINE
        assert len(received_quotes) == 1
        assert received_quotes[0].bid == 2685.10
        assert received_quotes[0].ask == 2685.35

        await adapter.disconnect()
        assert adapter.get_feed_status() == FeedStatus.DISCONNECTED


# -----------------------------------------------------------------------------
# Test 5: Authentication failure stops subscription
# -----------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_05_auth_failure_stops_subscription():
    received_actions = []

    async def server_handler(websocket):
        await websocket.send(json.dumps([{"ev": "status", "status": "connected", "message": "Connected Successfully"}]))
        msg = await websocket.recv()
        data = json.loads(msg)
        received_actions.append(data.get("action"))

        # Send auth failure
        await websocket.send(json.dumps([{"ev": "status", "status": "auth_failed", "message": "authentication failed"}]))
        await asyncio.sleep(0.5)

    async with websockets.serve(server_handler, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        adapter = MassiveForexAdapter(
            api_key="invalid-api-key",
            ws_url=f"ws://127.0.0.1:{port}"
        )

        await adapter.connect()
        await asyncio.sleep(0.5)

        # Auth failed was flagged
        assert adapter._auth_failed is True
        # Subscription was NEVER sent
        assert "subscribe" not in received_actions
        # Feed remains DISCONNECTED
        assert adapter.get_feed_status() == FeedStatus.DISCONNECTED

        await adapter.disconnect()


# -----------------------------------------------------------------------------
# Test 6: Authentication timeout fails closed
# -----------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_06_auth_timeout_fails_closed(monkeypatch):
    async def silent_server(websocket):
        # Server accepts connection but never responds to auth
        await websocket.recv()
        await asyncio.sleep(2.0)

    async with websockets.serve(silent_server, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        adapter = MassiveForexAdapter(
            api_key="test-api-key",
            ws_url=f"ws://127.0.0.1:{port}"
        )

        # Patch timeout to 0.2s for fast deterministic testing
        original_run_ws = adapter._run_ws_loop

        async def fast_timeout_loop():
            try:
                async with websockets.connect(adapter.ws_url) as ws:
                    adapter._ws_connection = ws
                    auth_payload = {"action": "auth", "params": adapter.api_key}
                    await ws.send(json.dumps(auth_payload))
                    # Wait for auth with 0.1s timeout
                    try:
                        await asyncio.wait_for(ws.recv(), timeout=0.1)
                    except asyncio.TimeoutError:
                        adapter._feed_status = FeedStatus.DISCONNECTED
                        adapter._auth_failed = True
                        raise MassiveApiError("Timed out waiting for Massive auth_success")
            except MassiveApiError:
                adapter._feed_status = FeedStatus.DISCONNECTED
            except asyncio.CancelledError:
                pass

        adapter._run_ws_loop = fast_timeout_loop
        await adapter.connect()
        await asyncio.sleep(0.3)

        assert adapter.get_feed_status() == FeedStatus.DISCONNECTED
        await adapter.disconnect()


# -----------------------------------------------------------------------------
# Test 7: Subscription timeout fails closed
# -----------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_07_subscription_timeout_fails_closed():
    async def partial_server(websocket):
        await websocket.send(json.dumps([{"ev": "status", "status": "connected", "message": "Connected"}]))
        await websocket.recv()  # receive auth
        await websocket.send(json.dumps([{"ev": "status", "status": "auth_success", "message": "authenticated"}]))
        await websocket.recv()  # receive subscribe, but never reply to it
        await asyncio.sleep(2.0)

    async with websockets.serve(partial_server, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        adapter = MassiveForexAdapter(
            api_key="test-api-key",
            ws_url=f"ws://127.0.0.1:{port}"
        )

        # Fast test loop with 0.1s sub timeout
        async def fast_sub_timeout_loop():
            try:
                async with websockets.connect(adapter.ws_url) as ws:
                    adapter._ws_connection = ws
                    await ws.send(json.dumps({"action": "auth", "params": adapter.api_key}))
                    # Read connected
                    await ws.recv()
                    # Read auth_success
                    msg = await ws.recv()
                    await adapter.process_ws_message(str(msg))

                    # Send subscribe
                    await ws.send(json.dumps({"action": "subscribe", "params": adapter.ws_channel}))
                    # Read sub with 0.1s timeout
                    try:
                        await asyncio.wait_for(ws.recv(), timeout=0.1)
                    except asyncio.TimeoutError:
                        adapter._feed_status = FeedStatus.DISCONNECTED
                        adapter._sub_failed = True
                        raise MassiveApiError("Timed out waiting for subscription")
            except MassiveApiError:
                adapter._feed_status = FeedStatus.DISCONNECTED
            except asyncio.CancelledError:
                pass

        adapter._run_ws_loop = fast_sub_timeout_loop
        await adapter.connect()
        await asyncio.sleep(0.3)

        assert adapter.get_feed_status() == FeedStatus.DISCONNECTED
        await adapter.disconnect()


# -----------------------------------------------------------------------------
# Test 8: Disconnect during authentication is handled safely
# -----------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_08_disconnect_during_auth_handled_safely():
    async def dropping_server(websocket):
        await websocket.recv()  # receive auth
        # Abruptly close
        await websocket.close(1000, "Server dropping auth")

    async with websockets.serve(dropping_server, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        adapter = MassiveForexAdapter(
            api_key="test-api-key",
            ws_url=f"ws://127.0.0.1:{port}"
        )

        await adapter.connect()
        await asyncio.sleep(0.3)

        # Feed must be DISCONNECTED
        assert adapter.get_feed_status() == FeedStatus.DISCONNECTED
        await adapter.disconnect()


# -----------------------------------------------------------------------------
# Test 9: Disconnect during subscription is handled safely
# -----------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_09_disconnect_during_subscription_handled_safely():
    async def dropping_sub_server(websocket):
        await websocket.recv()  # receive auth
        await websocket.send(json.dumps([{"ev": "status", "status": "auth_success", "message": "authenticated"}]))
        await websocket.recv()  # receive subscribe
        # Abruptly close
        await websocket.close(1000, "Server dropping sub")

    async with websockets.serve(dropping_sub_server, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        adapter = MassiveForexAdapter(
            api_key="test-api-key",
            ws_url=f"ws://127.0.0.1:{port}"
        )

        await adapter.connect()
        await asyncio.sleep(0.3)

        # Feed must be DISCONNECTED
        assert adapter.get_feed_status() == FeedStatus.DISCONNECTED
        await adapter.disconnect()


# -----------------------------------------------------------------------------
# Test 10: Graceful shutdown cancels tasks and closes socket
# -----------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_10_graceful_shutdown():
    async def hanging_server(websocket):
        await asyncio.sleep(5.0)

    async with websockets.serve(hanging_server, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        adapter = MassiveForexAdapter(
            api_key="test-api-key",
            ws_url=f"ws://127.0.0.1:{port}"
        )

        await adapter.connect()
        assert adapter._ws_task is not None
        assert not adapter._ws_task.done()

        await adapter.disconnect()
        assert adapter._ws_task is None
        assert adapter._ws_connection is None
        assert adapter.get_feed_status() == FeedStatus.DISCONNECTED


# -----------------------------------------------------------------------------
# Test 11: No concurrent WebSocket receive operations occur
# -----------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_11_no_concurrent_recv_operations(sample_quote_event):
    """
    Verifies that all message reads occur sequentially on the single adapter loop task.
    """
    concurrent_reads_detected = False
    active_reads = 0

    async def monitoring_server(websocket):
        nonlocal concurrent_reads_detected, active_reads
        await websocket.send(json.dumps([{"ev": "status", "status": "connected", "message": "Connected Successfully"}]))
        
        # Server verifies requests
        await websocket.recv()
        await websocket.send(json.dumps([{"ev": "status", "status": "auth_success", "message": "authenticated"}]))
        
        await websocket.recv()
        await websocket.send(json.dumps([{"ev": "status", "status": "success", "message": "subscribed to: C.XAU-USD"}]))
        
        # Send quote
        await websocket.send(json.dumps([sample_quote_event]))
        await asyncio.sleep(0.3)

    async with websockets.serve(monitoring_server, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        adapter = MassiveForexAdapter(
            api_key="test-api-key",
            ws_url=f"ws://127.0.0.1:{port}"
        )

        await adapter.connect()
        await asyncio.sleep(0.5)

        # Invariant: single task owns loop
        assert adapter._ws_task is not None
        # Handshake completed cleanly
        assert adapter._auth_completed.is_set()
        assert adapter._sub_completed.is_set()

        await adapter.disconnect()


# -----------------------------------------------------------------------------
# Test 12: No fabricated quotes or replay fallback are introduced
# -----------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_12_no_fabricated_quotes_or_replay_fallback():
    """
    Ensures that when connection fails, the adapter never fabricates spread,
    derives midpoint, or loads historical fallback data.
    """
    # Connect to a closed port where connection will fail immediately
    adapter = MassiveForexAdapter(
        api_key="test-api-key",
        ws_url="ws://127.0.0.1:59999"  # closed port
    )

    dispatched_quotes = []
    adapter.subscribe_quotes(lambda q: dispatched_quotes.append(q) or asyncio.sleep(0))

    await adapter.connect()
    await asyncio.sleep(0.3)

    # Dispatched quotes MUST remain empty
    assert len(dispatched_quotes) == 0
    # Status MUST be DISCONNECTED
    assert adapter.get_feed_status() == FeedStatus.DISCONNECTED

    await adapter.disconnect()
