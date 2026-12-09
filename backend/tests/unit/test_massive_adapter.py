"""
Comprehensive unit and integration tests for MassiveForexAdapter.
Project: XAUUSD AI TRADER v2.1
Mode: STRICT PAPER / SIMULATION ONLY

Verifies all 14 critical requirements:
1. Valid quote parsing
2. Missing BID rejection
3. Missing ASK rejection
4. Invalid and inverted spread rejection
5. Invalid timestamp rejection
6. Non-XAU symbol rejection
7. Authentication failure
8. Subscription failure
9. Disconnect and reconnection
10. Stale quote fail-closed behavior
11. Graceful shutdown
12. Credential masking
13. FeedMonitor integration
14. Duplicate quote handling
"""
import json
import asyncio
from pathlib import Path
from datetime import datetime, timezone, timedelta
from unittest.mock import AsyncMock, MagicMock, patch
import pytest

from backend.core.types import FeedStatus, PriceQuote
from backend.market_data.feed_monitor import FeedMonitor
from backend.market_data.massive_adapter import MassiveForexAdapter, MassiveApiError


@pytest.fixture
def fixtures_data() -> dict:
    fixtures_path = Path(__file__).parent.parent / "fixtures" / "massive_ws_fixtures.json"
    with open(fixtures_path, "r", encoding="utf-8") as f:
        return json.load(f)


@pytest.fixture
def adapter():
    return MassiveForexAdapter(
        api_key="mock-secret-key-xyz123",
        ws_url="wss://socket.massive.com/forex"
    )


# -------------------------------------------------------------------------
# Test 1: Valid quote parsing
# -------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_01_valid_quote_parsing(adapter, fixtures_data):
    raw_event = fixtures_data["quote_events"]["valid_single_quote"][0]
    now = datetime(2026, 11, 28, 8, 30, 0, tzinfo=timezone.utc)
    quote = adapter.parse_quote_event(raw_event, now_utc=now)

    assert quote is not None
    assert quote.symbol == "XAUUSD"
    assert quote.bid == 2685.10
    assert quote.ask == 2685.35
    assert quote.spread == pytest.approx(0.25, abs=0.001)
    assert quote.source == "massive_ws"
    assert quote.feed_status == FeedStatus.ONLINE
    assert not quote.is_stale

    expected_ts = datetime.fromtimestamp(1732780800123 / 1000.0, tz=timezone.utc)
    assert quote.provider_timestamp_utc == expected_ts


# -------------------------------------------------------------------------
# Test 2: Missing BID rejection
# -------------------------------------------------------------------------
def test_02_missing_bid_rejection(adapter, fixtures_data):
    raw_event = fixtures_data["quote_events"]["missing_bid"][0]
    quote = adapter.parse_quote_event(raw_event)

    assert quote is None
    assert adapter.get_feed_status() == FeedStatus.DEGRADED


# -------------------------------------------------------------------------
# Test 3: Missing ASK rejection
# -------------------------------------------------------------------------
def test_03_missing_ask_rejection(adapter, fixtures_data):
    raw_event = fixtures_data["quote_events"]["missing_ask"][0]
    quote = adapter.parse_quote_event(raw_event)

    assert quote is None
    assert adapter.get_feed_status() == FeedStatus.DEGRADED


# -------------------------------------------------------------------------
# Test 4: Invalid and inverted spread rejection
# -------------------------------------------------------------------------
def test_04_invalid_and_inverted_spread_rejection(adapter, fixtures_data):
    # Inverted spread (ask < bid)
    inverted_event = fixtures_data["quote_events"]["inverted_spread"][0]
    quote = adapter.parse_quote_event(inverted_event)
    assert quote is None
    assert adapter.get_feed_status() == FeedStatus.DEGRADED

    # Non-positive / zero price
    zero_event = fixtures_data["quote_events"]["zero_or_negative_price"][0]
    quote_zero = adapter.parse_quote_event(zero_event)
    assert quote_zero is None
    assert adapter.get_feed_status() == FeedStatus.DEGRADED


# -------------------------------------------------------------------------
# Test 5: Invalid timestamp rejection
# -------------------------------------------------------------------------
def test_05_invalid_timestamp_rejection(adapter, fixtures_data):
    missing_t_event = fixtures_data["quote_events"]["missing_timestamp"][0]
    quote = adapter.parse_quote_event(missing_t_event)
    assert quote is None
    assert adapter.get_feed_status() == FeedStatus.DEGRADED

    # Negative / unparseable timestamp
    bad_t_event = {"ev": "C", "p": "XAU-USD", "b": 2685.10, "a": 2685.35, "t": -100}
    assert adapter.parse_quote_event(bad_t_event) is None


# -------------------------------------------------------------------------
# Test 6: Non-XAU symbol rejection
# -------------------------------------------------------------------------
def test_06_non_xau_symbol_rejection(adapter):
    event_eur = {"ev": "C", "p": "EUR-USD", "b": 1.0550, "a": 1.0552, "t": 1732780800000}
    assert adapter.parse_quote_event(event_eur) is None

    event_btc = {"ev": "C", "p": "BTC-USD", "b": 95000.0, "a": 95005.0, "t": 1732780800000}
    assert adapter.parse_quote_event(event_btc) is None


# -------------------------------------------------------------------------
# Test 7: Authentication failure
# -------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_07_authentication_failure(adapter):
    auth_fail_msg = json.dumps([
        {"ev": "status", "status": "auth_failed", "message": "authentication failed"}
    ])
    with pytest.raises(MassiveApiError, match="auth_failed"):
        await adapter.process_ws_message(auth_fail_msg)

    assert adapter.get_feed_status() == FeedStatus.DISCONNECTED


# -------------------------------------------------------------------------
# Test 8: Subscription failure
# -------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_08_subscription_failure(adapter):
    error_msg = json.dumps([
        {"ev": "status", "status": "error", "message": "subscription limit exceeded"}
    ])
    quotes = await adapter.process_ws_message(error_msg)
    assert len(quotes) == 0
    assert adapter.get_feed_status() == FeedStatus.DEGRADED


# -------------------------------------------------------------------------
# Test 9: Disconnect and reconnection handling
# -------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_09_disconnect_and_reconnection_state(adapter, fixtures_data):
    # Initial status is DISCONNECTED
    assert adapter.get_feed_status() == FeedStatus.DISCONNECTED

    # Handshake simulation
    connected_msg = json.dumps(fixtures_data["connection_events"]["connected"])
    await adapter.process_ws_message(connected_msg)
    # Handshake connected alone must NOT mark feed ONLINE
    assert adapter.get_feed_status() == FeedStatus.DISCONNECTED

    auth_msg = json.dumps(fixtures_data["connection_events"]["auth_success"])
    await adapter.process_ws_message(auth_msg)
    assert adapter.get_feed_status() == FeedStatus.DISCONNECTED

    sub_msg = json.dumps(fixtures_data["connection_events"]["subscribe_success"])
    await adapter.process_ws_message(sub_msg)
    # Subscription alone must NOT mark feed ONLINE
    assert adapter.get_feed_status() == FeedStatus.DISCONNECTED

    # First valid quote triggers ONLINE
    quote_msg = json.dumps(fixtures_data["quote_events"]["valid_single_quote"])
    quotes = await adapter.process_ws_message(quote_msg)
    assert len(quotes) == 1
    assert adapter.get_feed_status() == FeedStatus.ONLINE

    # Disconnect transitions feed back to DISCONNECTED
    await adapter.disconnect()
    assert adapter.get_feed_status() == FeedStatus.DISCONNECTED


# -------------------------------------------------------------------------
# Test 10: Stale quote fail-closed behavior (FeedMonitor integration)
# -------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_10_stale_quote_fail_closed_behavior(adapter):
    monitor = FeedMonitor(max_latency_ms=3000, max_allowed_spread_points=80.0)

    # Quote with provider timestamp 10 seconds in the past
    stale_provider_ts = int((datetime.now(timezone.utc) - timedelta(seconds=10)).timestamp() * 1000)
    stale_event = {
        "ev": "C",
        "p": "XAU-USD",
        "b": 2685.10,
        "a": 2685.35,
        "t": stale_provider_ts
    }
    quote = adapter.parse_quote_event(stale_event)
    assert quote is not None

    annotated_quote = await monitor.process_incoming_quote(quote)
    assert annotated_quote.is_stale is True
    assert annotated_quote.feed_status == FeedStatus.STALE
    assert monitor.status == FeedStatus.STALE


# -------------------------------------------------------------------------
# Test 11: Graceful shutdown
# -------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_11_graceful_shutdown(adapter):
    await adapter.connect()
    assert adapter._ws_task is not None

    await adapter.disconnect()
    assert adapter.get_feed_status() == FeedStatus.DISCONNECTED
    assert adapter._ws_task is None
    assert adapter._stop_event.is_set()


# -------------------------------------------------------------------------
# Test 12: Credential masking
# -------------------------------------------------------------------------
def test_12_credential_masking():
    secret_key = "super-secret-polygon-key-999"
    adapter = MassiveForexAdapter(api_key=secret_key)
    repr_str = repr(adapter)

    assert secret_key not in repr_str
    assert "CONFIGURED" in repr_str

    empty_adapter = MassiveForexAdapter(api_key="")
    assert "NOT_CONFIGURED" in repr(empty_adapter)


# -------------------------------------------------------------------------
# Test 13: FeedMonitor integration (End-to-End Callback Pipeline)
# -------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_13_feed_monitor_integration(adapter, fixtures_data):
    monitor = FeedMonitor(max_latency_ms=5000, max_allowed_spread_points=80.0)
    received_quotes = []

    async def on_quote(q: PriceQuote):
        validated = await monitor.process_incoming_quote(q)
        received_quotes.append(validated)

    adapter.subscribe_quotes(on_quote)

    # Process quote with fresh provider timestamp
    fresh_t_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    quote_event = {
        "ev": "C",
        "p": "XAU-USD",
        "b": 2685.10,
        "a": 2685.35,
        "t": fresh_t_ms
    }
    raw_msg = json.dumps([quote_event])
    await adapter.process_ws_message(raw_msg)

    assert len(received_quotes) == 1
    assert received_quotes[0].feed_status == FeedStatus.ONLINE
    assert received_quotes[0].is_stale is False
    assert monitor.status == FeedStatus.ONLINE

    # Spread anomaly test: spread 1.00 USD = 100 points > 80.0 limit
    anomaly_event = {
        "ev": "C",
        "p": "XAU-USD",
        "b": 2680.00,
        "a": 2681.00,  # 100 pts spread
        "t": fresh_t_ms
    }
    await adapter.process_ws_message(json.dumps([anomaly_event]))

    assert len(received_quotes) == 2
    assert received_quotes[1].feed_status == FeedStatus.DEGRADED
    assert monitor.status == FeedStatus.DEGRADED


# -------------------------------------------------------------------------
# Test 14: Duplicate quote handling
# -------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_14_duplicate_quote_handling(adapter, fixtures_data):
    quote_msg = json.dumps(fixtures_data["quote_events"]["valid_single_quote"])

    # First quote
    quotes1 = await adapter.process_ws_message(quote_msg)
    assert len(quotes1) == 1
    assert adapter.duplicate_count == 0

    # Identical quote (duplicate)
    quotes2 = await adapter.process_ws_message(quote_msg)
    assert len(quotes2) == 1
    assert adapter.duplicate_count == 1

    # Third identical quote
    quotes3 = await adapter.process_ws_message(quote_msg)
    assert len(quotes3) == 1
    assert adapter.duplicate_count == 2
