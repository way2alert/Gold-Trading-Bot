"""
Comprehensive unit tests for SiftingForexAdapter.
Project: XAUUSD AI TRADER v2.1
Mode: STRICT PAPER / SIMULATION ONLY

Verifies all 15 required scenarios:
1. Authentication success
2. Authentication failure
3. Subscription acknowledgement
4. Valid BID/ASK frame
5. Invalid quote rejection (negative / zero price)
6. Stale quote rejection (>3000ms latency)
7. Malformed frame rejection (non-JSON, missing fields)
8. Wrong symbol rejection (e.g., EURUSD vs XAUUSD)
9. Inverted quote rejection (ask <= bid)
10. Liquidity depth parsing (B and A)
11. Duplicate quote detection
12. Reconnection handling with backoff
13. Graceful shutdown
14. Duplicate connection prevention
15. Provenance marking (SIFTINGIO_INDICATIVE_SPOT)
+ Additional: Credential masking & FeedMonitor pipeline integration
"""
import json
import asyncio
from pathlib import Path
from datetime import datetime, timezone, timedelta
from unittest.mock import AsyncMock, MagicMock, patch
import pytest

from backend.core.types import FeedStatus, PriceQuote
from backend.market_data.feed_monitor import FeedMonitor
from backend.market_data.sifting_adapter import SiftingForexAdapter, SiftingApiError


@pytest.fixture
def fixtures_data() -> dict:
    fixtures_path = Path(__file__).parent.parent / "fixtures" / "sifting_ws_fixtures.json"
    with open(fixtures_path, "r", encoding="utf-8") as f:
        return json.load(f)


@pytest.fixture
def adapter():
    return SiftingForexAdapter(
        api_key="mock-sifting-key-xyz123",
        ws_url="wss://stream.sifting.io/ws/v1",
        rest_url="https://api.sifting.io/v1",
        symbol="XAUUSD",
        max_feed_latency_ms=3000
    )


# -------------------------------------------------------------------------
# Scenario 1: Authentication success
# -------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_01_auth_success(adapter, fixtures_data):
    auth_ack = fixtures_data["system_events"]["auth_success"]
    assert not adapter._auth_completed.is_set()

    quotes = await adapter.process_ws_message(json.dumps(auth_ack))
    assert quotes == []
    assert adapter._auth_completed.is_set()
    assert not adapter._auth_failed


# -------------------------------------------------------------------------
# Scenario 2: Authentication failure
# -------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_02_auth_failure(adapter, fixtures_data):
    auth_err = fixtures_data["system_events"]["auth_failure"]
    quotes = await adapter.process_ws_message(json.dumps(auth_err))

    assert quotes == []
    assert adapter._auth_completed.is_set()
    assert adapter._auth_failed is True
    assert adapter.get_feed_status() == FeedStatus.DEGRADED


# -------------------------------------------------------------------------
# Scenario 3: Subscription acknowledgement
# -------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_03_subscription_ack(adapter, fixtures_data):
    sub_ack = fixtures_data["system_events"]["sub_success"]
    assert not adapter._sub_completed.is_set()

    quotes = await adapter.process_ws_message(json.dumps(sub_ack))
    assert quotes == []
    assert adapter._sub_completed.is_set()
    assert not adapter._sub_failed


# -------------------------------------------------------------------------
# Scenario 4: Valid BID/ASK frame
# -------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_04_valid_bid_ask_frame(adapter, fixtures_data):
    raw_event = fixtures_data["quote_events"]["valid_tick"]
    now = datetime.fromtimestamp(1732780800.500, tz=timezone.utc)
    quote = adapter.parse_quote_event(raw_event, now_utc=now)

    assert quote is not None
    assert quote.symbol == "XAUUSD"
    assert quote.bid == 2685.50
    assert quote.ask == 2685.95
    assert quote.spread == pytest.approx(0.45, abs=0.001)
    assert quote.source == "SIFTINGIO_INDICATIVE_SPOT"
    assert quote.feed_status == FeedStatus.ONLINE
    assert not quote.is_stale

    expected_ts = datetime.fromtimestamp(1732780800000 / 1000.0, tz=timezone.utc)
    assert quote.provider_timestamp_utc == expected_ts


# -------------------------------------------------------------------------
# Scenario 5: Invalid quote rejection (negative / zero price)
# -------------------------------------------------------------------------
def test_05_invalid_quote_rejection(adapter, fixtures_data):
    # Negative price
    neg_event = fixtures_data["quote_events"]["negative_price"]
    quote = adapter.parse_quote_event(neg_event)
    assert quote is None
    assert adapter.get_feed_status() == FeedStatus.DEGRADED

    # Zero bid price
    zero_bid_event = {"f": "tick", "s": "XAUUSD", "b": 0.0, "a": 2685.95, "t": 1732780800000}
    quote_zero = adapter.parse_quote_event(zero_bid_event)
    assert quote_zero is None
    assert adapter.get_feed_status() == FeedStatus.DEGRADED

    # Missing bid
    missing_bid = fixtures_data["quote_events"]["missing_bid"]
    assert adapter.parse_quote_event(missing_bid) is None

    # Missing ask
    missing_ask = fixtures_data["quote_events"]["missing_ask"]
    assert adapter.parse_quote_event(missing_ask) is None


# -------------------------------------------------------------------------
# Scenario 6: Stale quote rejection (>3000ms latency)
# -------------------------------------------------------------------------
def test_06_stale_quote_rejection(adapter, fixtures_data):
    # Event timestamp: 1732780790000 (10 seconds before now)
    stale_event = fixtures_data["quote_events"]["stale_tick"]
    now = datetime.fromtimestamp(1732780800.000, tz=timezone.utc)  # 10,000ms elapsed
    quote = adapter.parse_quote_event(stale_event, now_utc=now)

    assert quote is not None
    assert quote.is_stale is True
    assert quote.feed_status == FeedStatus.STALE


# -------------------------------------------------------------------------
# Scenario 7: Malformed frame rejection
# -------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_07_malformed_frame_rejection(adapter):
    # Non-JSON
    quotes = await adapter.process_ws_message("Not a JSON string {}}")
    assert quotes == []

    # Non-dict JSON
    quotes_list = await adapter.process_ws_message("12345")
    assert quotes_list == []

    # Non-tick frame without op
    quotes_empty = await adapter.process_ws_message(json.dumps({"unknown": "data"}))
    assert quotes_empty == []

    # Tick with missing timestamp
    no_t_tick = {"f": "tick", "s": "XAUUSD", "b": 2685.50, "a": 2685.95}
    assert adapter.parse_quote_event(no_t_tick) is None
    assert adapter.get_feed_status() == FeedStatus.DEGRADED


# -------------------------------------------------------------------------
# Scenario 8: Wrong symbol rejection
# -------------------------------------------------------------------------
def test_08_wrong_symbol_rejection(adapter, fixtures_data):
    wrong_sym = fixtures_data["quote_events"]["wrong_symbol"]
    quote = adapter.parse_quote_event(wrong_sym)
    assert quote is None


# -------------------------------------------------------------------------
# Scenario 9: Inverted and zero spread rejection (ask <= bid)
# -------------------------------------------------------------------------
def test_09_inverted_spread_rejection(adapter, fixtures_data):
    # Inverted spread (ask < bid)
    inverted = fixtures_data["quote_events"]["inverted_spread"]
    quote = adapter.parse_quote_event(inverted)
    assert quote is None
    assert adapter.get_feed_status() == FeedStatus.DEGRADED

    # Zero spread (ask == bid)
    zero_spread = fixtures_data["quote_events"]["zero_spread"]
    quote = adapter.parse_quote_event(zero_spread)
    assert quote is None
    assert adapter.get_feed_status() == FeedStatus.DEGRADED


# -------------------------------------------------------------------------
# Scenario 10: Liquidity depth parsing (B and A)
# -------------------------------------------------------------------------
def test_10_liquidity_depth_parsing(adapter, fixtures_data):
    tick = fixtures_data["quote_events"]["valid_tick"]
    quote = adapter.parse_quote_event(tick)
    assert quote is not None
    assert adapter.last_bid_size == 15.0
    assert adapter.last_ask_size == 22.5


# -------------------------------------------------------------------------
# Scenario 11: Duplicate quote detection
# -------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_11_duplicate_quote_detection(adapter, fixtures_data):
    tick_str = json.dumps(fixtures_data["quote_events"]["valid_tick"])

    # First quote
    q1 = await adapter.process_ws_message(tick_str)
    assert len(q1) == 1
    assert adapter.duplicate_count == 0

    # Second identical quote
    q2 = await adapter.process_ws_message(tick_str)
    assert len(q2) == 1
    assert adapter.duplicate_count == 1

    # Third identical quote
    q3 = await adapter.process_ws_message(tick_str)
    assert len(q3) == 1
    assert adapter.duplicate_count == 2


# -------------------------------------------------------------------------
# Scenario 12: Reconnection handling with backoff
# -------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_12_reconnection_handling_with_backoff(adapter):
    # Test that loop handles exceptions with exponential backoff and can be stopped cleanly
    sleep_calls = []

    async def fake_sleep(dur):
        sleep_calls.append(dur)
        if len(sleep_calls) >= 2:
            adapter._stop_event.set()

    with patch("websockets.connect", side_effect=OSError("Network unreachable")):
        with patch("asyncio.sleep", side_effect=fake_sleep):
            task = asyncio.create_task(adapter._run_ws_loop())
            await asyncio.wait_for(task, timeout=5.0)

    assert len(sleep_calls) >= 2
    assert sleep_calls[0] == 1.0
    assert sleep_calls[1] == 2.0


# -------------------------------------------------------------------------
# Scenario 13: Graceful shutdown
# -------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_13_graceful_shutdown(adapter):
    with patch("websockets.connect", side_effect=asyncio.CancelledError):
        await adapter.connect()
        assert adapter._ws_task is not None

        await adapter.disconnect()
        assert adapter.get_feed_status() == FeedStatus.DISCONNECTED
        assert adapter._ws_task is None
        assert adapter._stop_event.is_set()


# -------------------------------------------------------------------------
# Scenario 14: Duplicate connection prevention
# -------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_14_duplicate_connection_prevention(adapter):
    with patch("websockets.connect", side_effect=asyncio.CancelledError):
        await adapter.connect()
        first_task = adapter._ws_task
        assert first_task is not None

        # Attempt second connect while task is running
        await adapter.connect()
        assert adapter._ws_task is first_task

        await adapter.disconnect()


# -------------------------------------------------------------------------
# Scenario 15: Provenance marking (SIFTINGIO_INDICATIVE_SPOT)
# -------------------------------------------------------------------------
def test_15_provenance_marking(adapter, fixtures_data):
    assert adapter.PROVENANCE_SOURCE == "SIFTINGIO_INDICATIVE_SPOT"
    raw_event = fixtures_data["quote_events"]["valid_tick"]
    quote = adapter.parse_quote_event(raw_event)
    assert quote is not None
    assert quote.source == "SIFTINGIO_INDICATIVE_SPOT"


# -------------------------------------------------------------------------
# Additional Test 16: Credential masking
# -------------------------------------------------------------------------
def test_16_credential_masking():
    secret_key = "secret_sifting_key_8888"
    adapter = SiftingForexAdapter(api_key=secret_key)
    repr_str = repr(adapter)

    assert secret_key not in repr_str
    assert "CONFIGURED" in repr_str

    empty_adapter = SiftingForexAdapter(api_key="")
    assert "NOT_CONFIGURED" in repr(empty_adapter)


# -------------------------------------------------------------------------
# Additional Test 17: FeedMonitor pipeline integration
# -------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_17_feed_monitor_integration(adapter):
    monitor = FeedMonitor(max_latency_ms=5000, max_allowed_spread_points=80.0)
    received_quotes = []

    async def on_quote(q: PriceQuote):
        validated = await monitor.process_incoming_quote(q)
        received_quotes.append(validated)

    adapter.subscribe_quotes(on_quote)

    # Process quote with fresh provider timestamp
    fresh_t_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    quote_event = {
        "f": "tick",
        "s": "XAUUSD",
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
        "f": "tick",
        "s": "XAUUSD",
        "b": 2680.00,
        "a": 2681.00,  # 100 pts spread
        "t": fresh_t_ms
    }
    await adapter.process_ws_message(json.dumps([anomaly_event]))

    assert len(received_quotes) == 2
    assert received_quotes[1].feed_status == FeedStatus.DEGRADED
    assert monitor.status == FeedStatus.DEGRADED


# -------------------------------------------------------------------------
# Additional Test 18: Operational Reliability Telemetry Summary Tracking
# -------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_18_telemetry_summary_tracking(adapter):
    # Process auth ack
    await adapter.process_ws_message(json.dumps({"f": "ack", "op": "auth", "tier": "free"}))
    # Process sub ack
    await adapter.process_ws_message(json.dumps({"f": "ack", "op": "subscribe", "product": "com", "symbols": ["XAUUSD"]}))

    # Process valid quote
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    await adapter.process_ws_message(json.dumps({"f": "tick", "s": "XAUUSD", "b": 2680.0, "a": 2680.45, "t": now_ms}))

    summary = adapter.get_telemetry_summary()
    assert summary["auth_acks"] == 1
    assert summary["sub_acks"] == 1
    assert summary["valid_quotes_count"] == 1
    assert summary["total_ticks_received"] == 1
    assert summary["invalid_quotes_count"] == 0
    assert summary["spread_points"]["avg"] == 45.0
    assert "distribution" in summary["latency_ms"]
    assert "distribution" in summary["spread_points"]
    assert "distribution" in summary["interval_ms"]
