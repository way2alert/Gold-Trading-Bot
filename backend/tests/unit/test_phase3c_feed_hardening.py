"""
Phase 3C Offline Tests: Decimal Spread Precision, Symmetric Clock-Skew,
Duplicate/Out-of-Order Filtering, Sifting Heartbeat & Massive Hardening.
Project: XAUUSD AI TRADER v2.1
Mode: STRICT PAPER / SIMULATION ONLY (Mock/Loopback Only — Zero Live Network)
"""
import asyncio
import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import pytest
import websockets

from backend.core.types import FeedStatus, PriceQuote, compute_spread_points_decimal
from backend.market_data.feed_monitor import FeedMonitor
from backend.market_data.massive_adapter import MassiveForexAdapter
from backend.market_data.sifting_adapter import SiftingForexAdapter


@pytest.mark.parametrize(
    "bid,ask,expected_pts,expected_status,expected_accepted",
    [
        (3635.1000, 3635.8999, "79.99", FeedStatus.ONLINE, True),
        (3635.1000, 3635.9000, "80.00", FeedStatus.ONLINE, True),
        (3635.1000, 3635.9001, "80.01", FeedStatus.DEGRADED, False),
        (3635.9100, 3636.7104, "80.04", FeedStatus.DEGRADED, False),
    ],
)
@pytest.mark.asyncio
async def test_phase3c_decimal_spread_boundaries_parity(bid, ask, expected_pts, expected_status, expected_accepted):
    assert compute_spread_points_decimal(bid, ask) == Decimal(expected_pts)

    adapter = SiftingForexAdapter(api_key="dummy-sifting-3c", max_feed_latency_ms=3000, max_allowed_spread_points=80.0)
    monitor = FeedMonitor(max_latency_ms=3000, max_allowed_spread_points=80.0)
    now_utc = datetime.now(timezone.utc)
    t_ms = int(now_utc.timestamp() * 1000)

    quotes = await adapter.process_ws_message(
        json.dumps({"f": "tick", "s": "XAUUSD", "b": bid, "a": ask, "t": t_ms}),
        now_utc=now_utc,
    )
    assert len(quotes) == 1
    assert quotes[0].bid == bid
    assert quotes[0].ask == ask
    assert quotes[0].feed_status == expected_status
    assert adapter.get_feed_status() == expected_status

    res = await monitor.validate_quote(quotes[0], now_utc=now_utc)
    assert res.accepted is expected_accepted
    assert monitor.status == expected_status


@pytest.mark.parametrize(
    "offset_ms,expected_status,expected_accepted,expected_code",
    [
        (2999, FeedStatus.ONLINE, True, None),
        (3000, FeedStatus.ONLINE, True, None),
        (3001, FeedStatus.STALE, False, "STALE_LAG"),
        (-2999, FeedStatus.ONLINE, True, None),
        (-3000, FeedStatus.ONLINE, True, None),
        (-3001, FeedStatus.DEGRADED, False, "CLOCK_SKEW"),
    ],
)
@pytest.mark.asyncio
async def test_phase3c_symmetric_clock_skew_boundaries_raw_latency(
    offset_ms, expected_status, expected_accepted, expected_code
):
    now_utc = datetime(2026, 12, 1, 14, 0, 0, tzinfo=timezone.utc)
    t_ms = int((now_utc - timedelta(milliseconds=offset_ms)).timestamp() * 1000)

    monitor = FeedMonitor(max_latency_ms=3000, max_allowed_spread_points=80.0)
    q = PriceQuote(
        symbol="XAUUSD",
        bid=3611.10,
        ask=3611.40,
        timestamp_utc=now_utc,
        provider_timestamp_utc=datetime.fromtimestamp(t_ms / 1000.0, tz=timezone.utc),
        source="SIFTINGIO_INDICATIVE_SPOT",
    )
    res = await monitor.validate_quote(q, now_utc=now_utc)
    assert res.accepted is expected_accepted
    assert res.feed_status == expected_status
    assert res.rejection_code == expected_code
    # Raw negative latency never clamped
    assert res.raw_lag_ms == pytest.approx(float(offset_ms), abs=1.0)

    adapter = SiftingForexAdapter(api_key="dummy-sifting-3c", max_feed_latency_ms=3000)
    quotes = await adapter.process_ws_message(
        json.dumps({"f": "tick", "s": "XAUUSD", "b": 3611.10, "a": 3611.40, "t": t_ms}),
        now_utc=now_utc,
    )
    assert len(quotes) == 1
    assert quotes[0].feed_status == expected_status
    if offset_ms < -3000:
        assert adapter.get_telemetry_summary()["clock_skew_quotes_count"] == 1
        assert adapter.get_telemetry_summary()["latency_ms"]["distribution"]["<-3000ms"] == 1


def test_phase3c_massive_adapter_negative_clock_skew_and_secret_redaction():
    secret = "dummy-massive-secret-xyz-987"
    adapter = MassiveForexAdapter(api_key=secret, max_feed_latency_ms=3000)
    assert secret not in repr(adapter)

    now_utc = datetime(2026, 12, 1, 14, 0, 0, tzinfo=timezone.utc)
    future_ms = int((now_utc + timedelta(milliseconds=3500)).timestamp() * 1000)

    q = adapter.parse_quote_event(
        {"ev": "C", "p": "XAU-USD", "b": 3611.10, "a": 3611.40, "t": future_ms},
        now_utc=now_utc,
    )
    assert q is None
    assert adapter.get_feed_status() == FeedStatus.DEGRADED
    assert adapter._clock_skew_quotes_count == 1


@pytest.mark.asyncio
async def test_phase3c_sifting_heartbeat_loopback_and_immediate_disconnect_on_failure():
    async def idle_server(ws):
        await ws.send(json.dumps({"f": "ack", "op": "auth", "tier": "free"}))
        await ws.recv()
        await ws.send(json.dumps({"f": "ack", "op": "subscribe", "product": "com", "symbols": ["XAUUSD"]}))
        try:
            await asyncio.sleep(5.0)
        except asyncio.CancelledError:
            pass

    async with websockets.serve(idle_server, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        adapter = SiftingForexAdapter(
            api_key="dummy-sifting-hb",
            ws_url=f"ws://127.0.0.1:{port}",
            heartbeat_interval_sec=0.05,
            heartbeat_ping_timeout_sec=1.0,
        )
        await adapter.connect()
        for _ in range(30):
            if adapter._sub_completed.is_set() and adapter.is_heartbeat_active:
                break
            await asyncio.sleep(0.05)

        assert adapter.is_heartbeat_active is True
        hb1 = adapter._last_heartbeat_utc
        await asyncio.sleep(0.20)
        hb2 = adapter._last_heartbeat_utc
        assert hb1 is not None and hb2 is not None and hb2 > hb1
        # No ticks arrived -> stays DISCONNECTED (never false ONLINE)
        assert adapter.get_feed_status() == FeedStatus.DISCONNECTED

        await adapter.disconnect()
        assert adapter.is_heartbeat_active is False
        assert adapter._heartbeat_task is None

    # Failure in ping immediately clears _is_ws_connected and transitions to DISCONNECTED
    broken_adapter = SiftingForexAdapter(api_key="dummy-broken", heartbeat_interval_sec=0.05, heartbeat_ping_timeout_sec=0.1)

    class BrokenWS:
        closed = False

        async def ping(self):
            raise ConnectionError("broken pipe")

        async def close(self):
            self.closed = True

    ws = BrokenWS()
    broken_adapter._ws_connection = ws
    broken_adapter._is_ws_connected = True
    broken_adapter._feed_status = FeedStatus.ONLINE
    await asyncio.wait_for(asyncio.create_task(broken_adapter._heartbeat_loop(ws)), timeout=2.0)
    assert ws.closed is True
    assert broken_adapter._is_ws_connected is False
    assert broken_adapter.get_feed_status() == FeedStatus.DISCONNECTED
