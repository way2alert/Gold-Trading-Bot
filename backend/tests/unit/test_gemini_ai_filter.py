import pytest
import asyncio
from datetime import datetime, timezone
from backend.core.types import CandleTimeframe
from backend.indicators.schemas import IndicatorSnapshot
from backend.strategy.schemas import (
    SignalDirection,
    MarketRegime,
    AIVerdictStatus
)
from backend.strategy.ai_filter import (
    GeminiAIFilter,
    GeminiAuditResponse
)


class MockGeminiClient:
    """Mock client injecting controlled responses for unit tests."""
    def __init__(
        self,
        verdict: str = "CONFIRM",
        market_regime: MarketRegime = MarketRegime.TRENDING_BULLISH,
        structural_alignment_ok: bool = True,
        rejection_reasons: list[str] = None,
        qualitative_notes: str = "Structure confirmed.",
        delay_seconds: float = 0.0,
        raise_exception: Exception = None,
    ):
        self.verdict = verdict
        self.market_regime = market_regime
        self.structural_alignment_ok = structural_alignment_ok
        self.rejection_reasons = rejection_reasons or []
        self.qualitative_notes = qualitative_notes
        self.delay_seconds = delay_seconds
        self.raise_exception = raise_exception

    async def audit_candidate_mock(self, prompt_text: str) -> GeminiAuditResponse:
        if self.delay_seconds > 0:
            await asyncio.sleep(self.delay_seconds)
        if self.raise_exception:
            raise self.raise_exception
        return GeminiAuditResponse(
            verdict=self.verdict,
            market_regime=self.market_regime,
            structural_alignment_ok=self.structural_alignment_ok,
            rejection_reasons=self.rejection_reasons,
            qualitative_notes=self.qualitative_notes
        )


def make_dummy_snapshot(tf: CandleTimeframe, close: float = 2650.0) -> IndicatorSnapshot:
    return IndicatorSnapshot(
        symbol="XAUUSD",
        timeframe=tf,
        timestamp_utc=datetime.now(timezone.utc),
        close=close,
        ema_20=2648.0,
        ema_50=2640.0,
        ema_200=2600.0,
        rsi_14=55.0,
        macd_line=1.0,
        macd_signal=0.5,
        macd_hist=0.5,
        atr_14=3.0,
        adx_14=25.0,
        candle_count=210,
        is_warmed_up=True
    )


@pytest.mark.asyncio
async def test_gemini_filter_confirmed_verdict():
    """Verify successful qualitative audit confirmation from Gemini."""
    mock_client = MockGeminiClient(
        verdict="CONFIRM",
        market_regime=MarketRegime.TRENDING_BULLISH,
        structural_alignment_ok=True,
        qualitative_notes="Healthy momentum with no higher-timeframe resistance."
    )
    ai_filter = GeminiAIFilter(mock_client=mock_client)

    h1 = make_dummy_snapshot(CandleTimeframe.H1)
    m15 = make_dummy_snapshot(CandleTimeframe.M15)
    m5 = make_dummy_snapshot(CandleTimeframe.M5)

    verdict = await ai_filter.audit_candidate(SignalDirection.BUY, h1, m15, m5)

    assert verdict.status == AIVerdictStatus.CONFIRMED
    assert verdict.is_confirmed is True
    assert verdict.market_regime == MarketRegime.TRENDING_BULLISH
    assert verdict.structural_alignment_ok is True
    assert "Healthy momentum" in verdict.qualitative_notes


@pytest.mark.asyncio
async def test_gemini_filter_rejected_verdict():
    """Verify qualitative audit rejection when Gemini detects structural red flags."""
    mock_client = MockGeminiClient(
        verdict="REJECT",
        market_regime=MarketRegime.HIGH_VOLATILITY_ANOMALY,
        structural_alignment_ok=False,
        rejection_reasons=["Exhaustion pinbar into major daily resistance level."]
    )
    ai_filter = GeminiAIFilter(mock_client=mock_client)

    h1 = make_dummy_snapshot(CandleTimeframe.H1)
    m15 = make_dummy_snapshot(CandleTimeframe.M15)
    m5 = make_dummy_snapshot(CandleTimeframe.M5)

    verdict = await ai_filter.audit_candidate(SignalDirection.BUY, h1, m15, m5)

    assert verdict.status == AIVerdictStatus.REJECTED
    assert verdict.is_confirmed is False
    assert "Exhaustion pinbar" in verdict.rejection_reasons[0]


@pytest.mark.asyncio
async def test_gemini_filter_timeout_fail_closed():
    """
    CRITICAL SAFETY REQUIREMENT:
    Verify that response latency > 3.0s triggers timeout and fails closed.
    """
    mock_client = MockGeminiClient(delay_seconds=3.5)  # Latency > 3.0s limit
    ai_filter = GeminiAIFilter(timeout_sec=3.0, mock_client=mock_client)

    h1 = make_dummy_snapshot(CandleTimeframe.H1)
    m15 = make_dummy_snapshot(CandleTimeframe.M15)
    m5 = make_dummy_snapshot(CandleTimeframe.M5)

    verdict = await ai_filter.audit_candidate(SignalDirection.BUY, h1, m15, m5)

    assert verdict.status == AIVerdictStatus.FAILED_CLOSED
    assert verdict.is_confirmed is False
    assert any("timeout exceeded limit" in r for r in verdict.rejection_reasons)


@pytest.mark.asyncio
async def test_gemini_filter_api_exception_fail_closed():
    """Verify that network or API error immediately fails closed without crashing."""
    mock_client = MockGeminiClient(raise_exception=RuntimeError("Google API 503 Service Unavailable"))
    ai_filter = GeminiAIFilter(mock_client=mock_client)

    h1 = make_dummy_snapshot(CandleTimeframe.H1)
    m15 = make_dummy_snapshot(CandleTimeframe.M15)
    m5 = make_dummy_snapshot(CandleTimeframe.M5)

    verdict = await ai_filter.audit_candidate(SignalDirection.BUY, h1, m15, m5)

    assert verdict.status == AIVerdictStatus.FAILED_CLOSED
    assert verdict.is_confirmed is False
    assert any("503 Service Unavailable" in r for r in verdict.rejection_reasons)


@pytest.mark.asyncio
async def test_gemini_filter_missing_api_key_fail_closed():
    """Verify that unconfigured API key gracefully fails closed."""
    ai_filter = GeminiAIFilter(api_key="", mock_client=None)

    h1 = make_dummy_snapshot(CandleTimeframe.H1)
    m15 = make_dummy_snapshot(CandleTimeframe.M15)
    m5 = make_dummy_snapshot(CandleTimeframe.M5)

    verdict = await ai_filter.audit_candidate(SignalDirection.BUY, h1, m15, m5)

    assert verdict.status == AIVerdictStatus.FAILED_CLOSED
    assert verdict.is_confirmed is False
    assert any("not configured" in r for r in verdict.rejection_reasons)
