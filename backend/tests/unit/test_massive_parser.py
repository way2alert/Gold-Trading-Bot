"""
Unit tests and parser specification verification for Massive (Polygon.io) Forex WebSocket events.
Project: XAUUSD AI TRADER v2.1
Mode: STRICT PAPER / SIMULATION SPECIFICATION TEST
Scope: Parser verification only — no live network connections.
"""
import json
from pathlib import Path
from datetime import datetime, timezone
from typing import Optional, Any
import pytest

from backend.core.types import FeedStatus, PriceQuote


def parse_massive_ws_quote(
    event: dict[str, Any],
    now_utc: Optional[datetime] = None
) -> Optional[PriceQuote]:
    """
    Parses a single Massive (Polygon.io) Forex quote event into a normalized PriceQuote.
    
    Official Massive Specification:
    - Event Type ('ev'): 'C'
    - Pair Symbol ('p'): 'XAU-USD' (normalized to 'XAUUSD')
    - Bid Price ('b'): float / number
    - Ask Price ('a'): float / number
    - Unix Milliseconds Timestamp ('t'): integer (ms)
    - Exchange ID ('x'): integer
    
    Fail-Closed Rules:
    1. If 'ev' != 'C', return None (e.g. status messages).
    2. If 'b' or 'a' are missing, null, <= 0, return None.
    3. If ask < bid (inverted book), return None.
    4. If 'p' does not represent XAU/USD, return None.
    5. Never synthesize or estimate missing spread.
    """
    if event.get("ev") != "C":
        return None

    raw_pair = event.get("p", "")
    # Normalize pair symbol: XAU-USD, XAU/USD, C.XAU-USD -> XAUUSD
    norm_pair = raw_pair.replace("-", "").replace("/", "").replace("C.", "").strip().upper()
    if norm_pair != "XAUUSD":
        return None

    raw_bid = event.get("b")
    raw_ask = event.get("a")

    if raw_bid is None or raw_ask is None:
        return None

    try:
        bid = float(raw_bid)
        ask = float(raw_ask)
    except (ValueError, TypeError):
        return None

    # Strict price validation
    if bid <= 0.0 or ask <= 0.0 or ask < bid:
        return None

    # Provider timestamp: Unix milliseconds
    raw_t = event.get("t")
    if raw_t is not None:
        try:
            provider_ts = datetime.fromtimestamp(float(raw_t) / 1000.0, tz=timezone.utc)
        except (ValueError, OSError, OverflowError):
            return None
    else:
        return None

    current_time = now_utc if now_utc is not None else datetime.now(timezone.utc)

    return PriceQuote(
        symbol="XAUUSD",
        bid=round(bid, 2),
        ask=round(ask, 2),
        timestamp_utc=current_time,
        provider_timestamp_utc=provider_ts,
        source="massive_ws",
        feed_status=FeedStatus.ONLINE,
        is_stale=False
    )


@pytest.fixture
def massive_fixtures() -> dict:
    fixtures_path = Path(__file__).parent.parent / "fixtures" / "massive_ws_fixtures.json"
    with open(fixtures_path, "r", encoding="utf-8") as f:
        return json.load(f)


def test_parse_valid_single_quote(massive_fixtures):
    event = massive_fixtures["quote_events"]["valid_single_quote"][0]
    now = datetime(2026, 11, 28, 8, 0, 0, tzinfo=timezone.utc)
    quote = parse_massive_ws_quote(event, now_utc=now)

    assert quote is not None
    assert quote.symbol == "XAUUSD"
    assert quote.bid == 2685.10
    assert quote.ask == 2685.35
    assert quote.spread == pytest.approx(0.25, abs=0.001)
    assert quote.source == "massive_ws"
    assert quote.feed_status == FeedStatus.ONLINE
    # Unix timestamp 1732780800123 ms -> 2024-11-28 08:00:00.123000 UTC
    expected_ts = datetime.fromtimestamp(1732780800123 / 1000.0, tz=timezone.utc)
    assert quote.provider_timestamp_utc == expected_ts


def test_parse_valid_multi_quotes(massive_fixtures):
    events = massive_fixtures["quote_events"]["valid_multi_quotes"]
    quotes = [parse_massive_ws_quote(ev) for ev in events]

    assert len(quotes) == 2
    assert quotes[0] is not None
    assert quotes[0].bid == 2685.12
    assert quotes[0].ask == 2685.38
    assert quotes[1] is not None
    assert quotes[1].bid == 2685.15
    assert quotes[1].ask == 2685.40


def test_missing_bid_fails_closed(massive_fixtures):
    event = massive_fixtures["quote_events"]["missing_bid"][0]
    quote = parse_massive_ws_quote(event)
    assert quote is None, "Missing 'b' must fail closed"


def test_missing_ask_fails_closed(massive_fixtures):
    event = massive_fixtures["quote_events"]["missing_ask"][0]
    quote = parse_massive_ws_quote(event)
    assert quote is None, "Missing 'a' must fail closed"


def test_inverted_spread_fails_closed(massive_fixtures):
    event = massive_fixtures["quote_events"]["inverted_spread"][0]
    quote = parse_massive_ws_quote(event)
    assert quote is None, "Inverted spread (ask < bid) must fail closed"


def test_zero_or_negative_price_fails_closed(massive_fixtures):
    event = massive_fixtures["quote_events"]["zero_or_negative_price"][0]
    quote = parse_massive_ws_quote(event)
    assert quote is None, "Zero or negative price must fail closed"


def test_missing_timestamp_fails_closed(massive_fixtures):
    event = massive_fixtures["quote_events"]["missing_timestamp"][0]
    quote = parse_massive_ws_quote(event)
    assert quote is None, "Missing timestamp 't' must fail closed"


def test_status_events_ignored(massive_fixtures):
    for status_key in ["connected", "auth_success", "auth_failed", "subscribe_success"]:
        event = massive_fixtures["connection_events"][status_key][0]
        quote = parse_massive_ws_quote(event)
        assert quote is None, f"Status event '{status_key}' must not be parsed as quote"


def test_symbol_normalization():
    now = datetime(2026, 11, 28, 8, 0, 0, tzinfo=timezone.utc)
    for pair in ["XAU-USD", "XAU/USD", "xau-usd", "C.XAU-USD"]:
        event = {"ev": "C", "p": pair, "b": 2685.10, "a": 2685.40, "t": 1732780800000}
        quote = parse_massive_ws_quote(event, now_utc=now)
        assert quote is not None
        assert quote.symbol == "XAUUSD"

    # Non-gold currency pair must be rejected
    other_event = {"ev": "C", "p": "EUR-USD", "b": 1.0500, "a": 1.0502, "t": 1732780800000}
    assert parse_massive_ws_quote(other_event, now_utc=now) is None
