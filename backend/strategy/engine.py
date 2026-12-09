import uuid
import hashlib
from typing import Optional
from datetime import datetime, timezone
from pydantic import BaseModel, Field

from backend.core.types import FeedStatus, CandleTimeframe
from backend.core.logger import logger, get_current_trace_id
from backend.core.events import event_bus
from backend.market_data.buffer import CandleRingBuffer
from backend.market_data.feed_monitor import FeedMonitor
from backend.macro.news_filter import EconomicNewsFilter
from backend.indicators.calculator import IndicatorCalculator
from backend.strategy.schemas import (
    SignalDirection,
    SignalDecision,
    AIVerdict,
    AIVerdictStatus
)
from backend.strategy.deterministic import DeterministicRuleEngine
from backend.strategy.ai_filter import GeminiAIFilter


class SignalGeneratedEvent(BaseModel):
    """Dispatched whenever a complete signal evaluation cycle concludes."""
    decision: SignalDecision


class SignalEngineCoordinator:
    """
    Orchestrator uniting Market Feed Sentinel, Macro News Filter,
    Multi-Timeframe Deterministic Rules, and Gemini AI Qualitative Validator.
    
    Invariants & Safety Constraints:
    1. Zero Lookahead: Only evaluates completed H1, M15, and M5 candles.
    2. Bar-Level Deduplication: Prevents multiple signal generation attempts on the
       same completed M5 candle using unique SHA-256 idempotency tokens.
    3. Fail-Closed Cascade:
       Feed Stale -> NO_TRADE
       News Blackout -> NO_TRADE
       Rule Failure -> NO_TRADE
       AI Veto / Timeout / Malformed -> NO_TRADE
    4. Actionable Signals (BUY/SELL) require BOTH 100% deterministic rule consensus
       AND explicit qualitative confirmation from Gemini.
    """
    def __init__(
        self,
        buffer: CandleRingBuffer,
        feed_monitor: FeedMonitor,
        news_filter: EconomicNewsFilter,
        ai_filter: GeminiAIFilter,
        symbol: str = "XAUUSD"
    ):
        self.buffer = buffer
        self.feed_monitor = feed_monitor
        self.news_filter = news_filter
        self.ai_filter = ai_filter
        self.symbol = symbol

        # Set of evaluated M5 candle timestamps to prevent duplicate evaluations
        self._processed_m5_timestamps: set[datetime] = set()

    def generate_idempotency_key(self, m5_timestamp: Optional[datetime]) -> str:
        """Generates deterministic idempotency key for symbol and M5 bar timestamp."""
        ts_str = m5_timestamp.isoformat() if m5_timestamp else "none"
        raw_key = f"{self.symbol}_M5_{ts_str}"
        return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()

    async def evaluate_latest_bars(
        self,
        current_time_utc: Optional[datetime] = None,
        force_recheck: bool = False
    ) -> SignalDecision:
        """
        Coordinates full signal evaluation pipeline across completed candles.
        """
        now_utc = current_time_utc or datetime.now(timezone.utc)
        trace_id = get_current_trace_id() or f"sig-{uuid.uuid4().hex[:8]}"

        # 1. Compute multi-timeframe indicator snapshots
        snap_h1 = IndicatorCalculator.compute_snapshot(self.buffer, CandleTimeframe.H1, self.symbol)
        snap_m15 = IndicatorCalculator.compute_snapshot(self.buffer, CandleTimeframe.M15, self.symbol)
        snap_m5 = IndicatorCalculator.compute_snapshot(self.buffer, CandleTimeframe.M5, self.symbol)

        m5_ts = snap_m5.timestamp_utc if snap_m5 else None
        m15_ts = snap_m15.timestamp_utc if snap_m15 else None
        h1_ts = snap_h1.timestamp_utc if snap_h1 else None

        idempotency_key = self.generate_idempotency_key(m5_ts)

        # 2. Check for duplicate processing on the same M5 bar
        if m5_ts is not None and m5_ts in self._processed_m5_timestamps and not force_recheck:
            logger.info(f"Deduplication: M5 candle at {m5_ts} already evaluated. Skipping duplicate run.")
            return SignalDecision(
                decision_id=str(uuid.uuid4()),
                timestamp_utc=now_utc,
                trace_id=trace_id,
                symbol=self.symbol,
                final_direction=SignalDirection.NO_TRADE,
                candidate_direction=SignalDirection.NO_TRADE,
                m5_candle_timestamp_utc=m5_ts,
                m15_candle_timestamp_utc=m15_ts,
                h1_candle_timestamp_utc=h1_ts,
                feed_status=self.feed_monitor.status,
                news_filter_decision=None,
                rejection_reasons=["Duplicate evaluation prevented: M5 bar already processed."],
                idempotency_key=idempotency_key
            )

        # 3. Query Feed Health & Macro News Filter
        feed_status = self.feed_monitor.status
        news_decision = self.news_filter.evaluate(now_utc)

        # 4. Evaluate Deterministic Rules
        det_result = DeterministicRuleEngine.evaluate(
            snap_h1=snap_h1,
            snap_m15=snap_m15,
            snap_m5=snap_m5,
            feed_status=feed_status,
            news_decision=news_decision
        )

        candidate_direction = det_result.candidate_direction
        final_direction = SignalDirection.NO_TRADE
        ai_verdict: Optional[AIVerdict] = None
        rejection_reasons = list(det_result.rejection_reasons)

        # 5. Route Candidate to Gemini AI Qualitative Validator if Actionable
        if candidate_direction in (SignalDirection.BUY, SignalDirection.SELL):
            logger.info(
                f"Deterministic candidate {candidate_direction.value} detected. "
                f"Routing to Gemini AI Qualitative Validator for structural audit..."
            )
            ai_verdict = await self.ai_filter.audit_candidate(
                candidate_direction=candidate_direction,
                snap_h1=snap_h1,
                snap_m15=snap_m15,
                snap_m5=snap_m5,
                proposed_sl=det_result.suggested_sl_price,
                proposed_tp=det_result.suggested_tp_price
            )

            if ai_verdict.is_confirmed and ai_verdict.status == AIVerdictStatus.CONFIRMED:
                final_direction = candidate_direction
                logger.info(f"Gemini AI CONFIRMED {candidate_direction.value} signal: {ai_verdict.qualitative_notes}")
            else:
                final_direction = SignalDirection.NO_TRADE
                rejection_reasons.extend(ai_verdict.rejection_reasons)
                logger.warning(
                    f"Gemini AI {ai_verdict.status.value} candidate {candidate_direction.value}. "
                    f"Reasons: {', '.join(ai_verdict.rejection_reasons)}"
                )
        else:
            # Deterministic candidate is NO_TRADE; skip AI
            ai_verdict = AIVerdict(
                status=AIVerdictStatus.SKIPPED,
                is_confirmed=False,
                qualitative_notes="Deterministic candidate is NO_TRADE. AI audit skipped.",
                model_name=self.ai_filter.model_name
            )

        # 6. Mark M5 candle as processed
        if m5_ts is not None:
            self._processed_m5_timestamps.add(m5_ts)

        # 7. Compile Indicator Snapshot Summary for Telemetry
        indicators_summary = {}
        if snap_m5:
            indicators_summary["m5"] = {
                "close": snap_m5.close,
                "ema_20": snap_m5.ema_20,
                "ema_50": snap_m5.ema_50,
                "rsi_14": snap_m5.rsi_14,
                "macd_hist": snap_m5.macd_hist,
                "atr_14": snap_m5.atr_14,
                "adx_14": snap_m5.adx_14
            }
        if snap_m15:
            indicators_summary["m15"] = {"close": snap_m15.close, "ema_200": snap_m15.ema_200}
        if snap_h1:
            indicators_summary["h1"] = {"close": snap_h1.close, "ema_200": snap_h1.ema_200}

        # 8. Assemble Full SignalDecision Audit Record
        decision = SignalDecision(
            decision_id=str(uuid.uuid4()),
            timestamp_utc=now_utc,
            trace_id=trace_id,
            symbol=self.symbol,
            final_direction=final_direction,
            candidate_direction=candidate_direction,
            m5_candle_timestamp_utc=m5_ts,
            m15_candle_timestamp_utc=m15_ts,
            h1_candle_timestamp_utc=h1_ts,
            feed_status=feed_status,
            news_filter_decision=news_decision,
            indicators_snapshot=indicators_summary,
            deterministic_rules=det_result.rule_outcomes,
            ai_verdict=ai_verdict,
            suggested_entry_price=det_result.suggested_entry_price if final_direction != SignalDirection.NO_TRADE else None,
            suggested_sl_price=det_result.suggested_sl_price if final_direction != SignalDirection.NO_TRADE else None,
            suggested_tp_price=det_result.suggested_tp_price if final_direction != SignalDirection.NO_TRADE else None,
            atr_14_m5=det_result.atr_14_m5,
            rejection_reasons=rejection_reasons,
            idempotency_key=idempotency_key
        )

        # 9. Broadcast signal event to the system
        await event_bus.publish(SignalGeneratedEvent(decision=decision))
        return decision
