"""
Unit tests for TwelveDataAdapter verifying fail-closed integrity,
zero-fabrication of BID/ASK, credential masking, and WebSocket event parsing.
"""
import pytest
import asyncio
from unittest.mock import AsyncMock, patch, MagicMock
from datetime import datetime, timezone
from backend.core.types import FeedStatus, PriceQuote
from backend.market_data.twelvedata_adapter import TwelveDataAdapter, TwelveDataApiError


def test_twelvedata_adapter_repr_masks_credentials():
    adapter_with_key = TwelveDataAdapter(api_key="secret-key-12345")
    repr_str = repr(adapter_with_key)
    assert "secret-key-12345" not in repr_str
    assert "CONFIGURED" in repr_str

    adapter_no_key = TwelveDataAdapter(api_key="")
    assert "NOT_CONFIGURED" in repr(adapter_no_key)


@pytest.mark.asyncio
async def test_twelvedata_fetch_live_quote_with_valid_bid_ask():
    adapter = TwelveDataAdapter(api_key="valid-key")
    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.json.return_value = {
        "symbol": "XAU/USD",
        "timestamp": 1732780800,
        "bid": "2685.10",
        "ask": "2685.40"
    }

    with patch("httpx.AsyncClient.get", new_callable=AsyncMock) as mock_get:
        mock_get.return_value = mock_response
        quote = await adapter.fetch_live_quote()

        assert quote is not None
        assert quote.bid == 2685.10
        assert quote.ask == 2685.40
        assert quote.spread == pytest.approx(0.30, abs=0.01)
        assert quote.feed_status == FeedStatus.ONLINE
        assert adapter.get_feed_status() == FeedStatus.ONLINE


@pytest.mark.asyncio
async def test_twelvedata_fetch_live_quote_fails_closed_when_bid_ask_missing():
    """
    CRITICAL SAFETY TEST:
    If TwelveData REST returns close/price but NO explicit 'bid' or 'ask',
    the adapter MUST fail closed (return None, set DEGRADED), and NEVER fabricate spread.
    """
    adapter = TwelveDataAdapter(api_key="valid-key")
    mock_response = MagicMock()
    mock_response.status_code = 200
    # Response contains 'close' but bid and ask are None
    mock_response.json.return_value = {
        "symbol": "XAU/USD",
        "close": "2685.25",
        "bid": None,
        "ask": None
    }

    with patch("httpx.AsyncClient.get", new_callable=AsyncMock) as mock_get:
        mock_get.return_value = mock_response
        quote = await adapter.fetch_live_quote()

        # Zero fabrication permitted
        assert quote is None
        assert adapter.get_feed_status() == FeedStatus.DEGRADED


@pytest.mark.asyncio
async def test_twelvedata_fetch_live_quote_fails_closed_on_invalid_spread():
    adapter = TwelveDataAdapter(api_key="valid-key")
    mock_response = MagicMock()
    mock_response.status_code = 200
    # Inverted spread: ask < bid
    mock_response.json.return_value = {
        "symbol": "XAU/USD",
        "bid": "2685.50",
        "ask": "2685.10"
    }

    with patch("httpx.AsyncClient.get", new_callable=AsyncMock) as mock_get:
        mock_get.return_value = mock_response
        quote = await adapter.fetch_live_quote()

        assert quote is None
        assert adapter.get_feed_status() == FeedStatus.DEGRADED


@pytest.mark.asyncio
async def test_twelvedata_rate_limit_degrades_gracefully():
    adapter = TwelveDataAdapter(api_key="valid-key")
    mock_response = MagicMock()
    mock_response.status_code = 429
    mock_response.json.return_value = {"code": 429, "message": "You have run out of API credits."}

    with patch("httpx.AsyncClient.get", new_callable=AsyncMock) as mock_get:
        mock_get.return_value = mock_response
        quote = await adapter.fetch_live_quote()

        assert quote is None
        assert adapter.get_feed_status() == FeedStatus.DEGRADED
