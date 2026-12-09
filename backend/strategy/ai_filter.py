import time
import json
import asyncio
from typing import Optional, Literal, Any
from pydantic import BaseModel, Field

from backend.config.settings import settings
from backend.core.logger import logger
from backend.indicators.schemas import IndicatorSnapshot
from backend.strategy.schemas import (
    SignalDirection,
    MarketRegime,
    AIVerdict,
    AIVerdictStatus
)


class GeminiAuditResponse(BaseModel):
    """Strict structured JSON response schema returned by Gemini."""
    verdict: Literal["CONFIRM", "REJECT"]
    market_regime: MarketRegime
    structural_alignment_ok: bool
    rejection_reasons: list[str] = Field(default_factory=list)
    qualitative_notes: str = Field(default="")


SYSTEM_PROMPT = """You are a senior quantitative risk and technical structure auditor for automated XAUUSD trading.
You do NOT predict future prices and you do NOT estimate win probabilities.
Your sole duty is to inspect the multi-timeframe market snapshot and proposed deterministic trading candidate to detect:
1. Technical exhaustion or adverse divergence against higher timeframes.
2. Choppy / ranging market structure where trend continuation is false.
3. Volatility anomalies or unaligned momentum.

You must respond strictly with the JSON schema requested.
If there are structural red flags, output verdict 'REJECT', structural_alignment_ok false, and detail your rejection_reasons.
If multi-timeframe structure is clean and aligned, output verdict 'CONFIRM', structural_alignment_ok true.
"""


class GeminiAIFilter:
    """
    Asynchronous Gemini AI Qualitative Validator.
    
    SAFETY & INVARIANCE CONTRACT:
    1. Scope: Only validates pre-existing deterministic candidates (BUY/SELL).
       NEVER generates signals or modifies risk/lot-sizing.
    2. Zero Probabilistic Win Rates: AI confidence is NOT a calibrated probability;
       decisions are strictly qualitative structural confirmations or vetoes.
    3. Fail-Closed: Any timeout (>3.0s), API error, parse error, or ambiguous response
       instantly defaults to status=FAILED_CLOSED, is_confirmed=False.
    4. Environment-Only API Key: Key is never logged, serialized, or exposed to frontend.
    """
    def __init__(
        self,
        api_key: str = settings.GEMINI_API_KEY,
        model: str = settings.GEMINI_MODEL,
        timeout_sec: float = settings.GEMINI_TIMEOUT_SEC,
        mock_client: Optional[Any] = None,
    ):
        self.api_key = api_key
        self.model_name = model
        self.timeout_sec = timeout_sec
        self._mock_client = mock_client
        self._client: Optional[Any] = None

    def _get_client(self) -> Any:
        if self._mock_client:
            return self._mock_client
        if self._client is None and self.api_key:
            from google import genai
            self._client = genai.Client(api_key=self.api_key)
        return self._client

    async def audit_candidate(
        self,
        candidate_direction: SignalDirection,
        snap_h1: IndicatorSnapshot,
        snap_m15: IndicatorSnapshot,
        snap_m5: IndicatorSnapshot,
        proposed_sl: Optional[float] = None,
        proposed_tp: Optional[float] = None,
    ) -> AIVerdict:
        """
        Executes qualitative audit against Gemini with strict 3.0s timeout and fail-closed handling.
        """
        # 1. Non-actionable candidates are skipped immediately
        if candidate_direction == SignalDirection.NO_TRADE:
            return AIVerdict(
                status=AIVerdictStatus.SKIPPED,
                is_confirmed=False,
                qualitative_notes="Deterministic candidate is NO_TRADE. Audit skipped.",
                model_name=self.model_name
            )

        # 2. Check API key presence
        client = self._get_client()
        if client is None:
            logger.warning("Gemini API key is not configured. Failing closed.")
            return AIVerdict(
                status=AIVerdictStatus.FAILED_CLOSED,
                is_confirmed=False,
                rejection_reasons=["Gemini API key is not configured. Fail-closed rejection."],
                qualitative_notes="Fail-closed due to unconfigured API key.",
                model_name=self.model_name
            )

        # 3. Construct contextual snapshot payload
        payload = {
            "symbol": "XAUUSD",
            "candidate_direction": candidate_direction.value,
            "entry_price": snap_m5.close,
            "proposed_sl": proposed_sl,
            "proposed_tp": proposed_tp,
            "h1_snapshot": {
                "close": snap_h1.close,
                "ema_200": snap_h1.ema_200,
                "timestamp_utc": snap_h1.timestamp_utc.isoformat()
            },
            "m15_snapshot": {
                "close": snap_m15.close,
                "ema_200": snap_m15.ema_200,
                "timestamp_utc": snap_m15.timestamp_utc.isoformat()
            },
            "m5_snapshot": {
                "close": snap_m5.close,
                "ema_20": snap_m5.ema_20,
                "ema_50": snap_m5.ema_50,
                "rsi_14": snap_m5.rsi_14,
                "macd_line": snap_m5.macd_line,
                "macd_signal": snap_m5.macd_signal,
                "macd_hist": snap_m5.macd_hist,
                "atr_14": snap_m5.atr_14,
                "adx_14": snap_m5.adx_14,
                "timestamp_utc": snap_m5.timestamp_utc.isoformat()
            }
        }
        prompt_text = f"Audit this trading candidate:\n{json.dumps(payload, indent=2)}"

        start_time = time.perf_counter()

        # 4. Invoke API with strict timeout
        try:
            audit_response = await asyncio.wait_for(
                self._invoke_gemini(client, prompt_text),
                timeout=self.timeout_sec
            )
            elapsed_ms = (time.perf_counter() - start_time) * 1000.0

            if audit_response.verdict == "CONFIRM" and audit_response.structural_alignment_ok:
                return AIVerdict(
                    status=AIVerdictStatus.CONFIRMED,
                    is_confirmed=True,
                    market_regime=audit_response.market_regime,
                    structural_alignment_ok=True,
                    rejection_reasons=[],
                    qualitative_notes=audit_response.qualitative_notes,
                    execution_latency_ms=round(elapsed_ms, 2),
                    model_name=self.model_name
                )
            else:
                reasons = audit_response.rejection_reasons or ["AI vetoed candidate based on structural misalignment."]
                return AIVerdict(
                    status=AIVerdictStatus.REJECTED,
                    is_confirmed=False,
                    market_regime=audit_response.market_regime,
                    structural_alignment_ok=audit_response.structural_alignment_ok,
                    rejection_reasons=reasons,
                    qualitative_notes=audit_response.qualitative_notes,
                    execution_latency_ms=round(elapsed_ms, 2),
                    model_name=self.model_name
                )

        except asyncio.TimeoutError:
            elapsed_ms = (time.perf_counter() - start_time) * 1000.0
            logger.error(f"Gemini API audit timed out after {elapsed_ms:.1f}ms (> {self.timeout_sec}s). Failing closed.")
            return AIVerdict(
                status=AIVerdictStatus.FAILED_CLOSED,
                is_confirmed=False,
                rejection_reasons=[f"Gemini API timeout exceeded limit ({self.timeout_sec}s). Fail-closed rejection."],
                qualitative_notes="Timeout error during audit.",
                execution_latency_ms=round(elapsed_ms, 2),
                model_name=self.model_name
            )

        except Exception as exc:
            elapsed_ms = (time.perf_counter() - start_time) * 1000.0
            logger.error(f"Gemini API audit error: {exc}. Failing closed.")
            return AIVerdict(
                status=AIVerdictStatus.FAILED_CLOSED,
                is_confirmed=False,
                rejection_reasons=[f"AI audit failed closed: {str(exc)}"],
                qualitative_notes=f"Exception: {type(exc).__name__}",
                execution_latency_ms=round(elapsed_ms, 2),
                model_name=self.model_name
            )

    async def _invoke_gemini(self, client: Any, prompt_text: str) -> GeminiAuditResponse:
        """Helper to invoke client and parse response into GeminiAuditResponse."""
        if hasattr(client, "audit_candidate_mock"):
            # Mock client path for testing
            return await client.audit_candidate_mock(prompt_text)

        from google.genai import types

        config = types.GenerateContentConfig(
            system_instruction=SYSTEM_PROMPT,
            response_mime_type="application/json",
            response_schema=GeminiAuditResponse,
            temperature=0.1
        )

        # Use asyncio executor for synchronous client call if aio is not directly exposed
        loop = asyncio.get_running_loop()
        response = await loop.run_in_executor(
            None,
            lambda: client.models.generate_content(
                model=self.model_name,
                contents=prompt_text,
                config=config
            )
        )

        response_json = json.loads(response.text)
        return GeminiAuditResponse.model_validate(response_json)
