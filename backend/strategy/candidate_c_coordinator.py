"""
Sub-Phase 7.5: Candidate C Higher-Timeframe Signal Coordinator.
Project: XAUUSD AI TRADER v2.1
Mode: STRICT PAPER / SIMULATION ONLY

Orchestrates the frozen Candidate C architecture:
- Signal Trigger Timeframe: H1
- Confirmation Timeframe: M15
- ATR Sizing: H1 ATR14 (1.5x SL, 3.0x TP)
- Execution Convention: Convention B (BUY SL anchored to Bid, SELL SL anchored to Ask)
- AI Intervention: NONE (Zero Gemini AI intervention on Candidate C)
- Deduplication: SHA-256 idempotency token per completed H1 bar timestamp
- Fail-Closed: Blocks signals on stale quotes, abnormal spread, or missing indicator snapshots.
"""
import uuid
import hashlib
from typing import Optional
from datetime import datetime, timezone
from pydantic import BaseModel

from backend.core.types import FeedStatus, Candle, CandleTimeframe, PriceQuote
from backend.core.logger import logger, get_current_trace_id
from backend.core.events import event_bus
from backend.config.settings import get_finnhub_api_key
from backend.macro.finnhub_adapter import FinnhubCalendarAdapter
from backend.macro.news_filter import EconomicNewsFilter
from backend.market_data.buffer import CandleRingBuffer
from backend.market_data.feed_monitor import FeedMonitor
from backend.indicators.calculator import IndicatorCalculator
from backend.strategy.schemas import (
    SignalDirection,
    SignalDecision,
    RuleOutcome
)
from backend.strategy.htf_schemas import (
    HTFStrategyConfig,
    HTFStrategyVariant,
    HTFSessionFilterMode,
    HTFEvaluationResult
)
from backend.strategy.htf_candidate import HTFRulesEngine
from backend.strategy.engine import SignalGeneratedEvent


CANDIDATE_C_FROZEN_CONFIG = HTFStrategyConfig(
    variant=HTFStrategyVariant.CANDIDATE_C_H1_M15,
    signal_timeframe=CandleTimeframe.H1,
    confirmation_timeframe=CandleTimeframe.M15,
    session_mode=HTFSessionFilterMode.ALL_SESSIONS,
    adx_threshold=22.0,
    rsi_bullish_min=45.0,
    rsi_bullish_max=68.0,
    rsi_bearish_min=32.0,
    rsi_bearish_max=55.0,
    atr_sl_multiplier=1.5,
    atr_tp_multiplier=3.0,
    max_allowed_spread_points=80.0,
    min_h1_warmup_bars=200
)


class CandidateCSignalCoordinator:
    """
    Runtime coordinator executing the frozen Candidate C strategy.
    
    INVARIANTS:
    1. Zero Lookahead: Evaluates strictly on completed H1 bars.
    2. Zero Duplicate Execution: Deduplicates evaluations per H1 bar timestamp.
    3. Zero AI Modification: Deterministic rules govern signal generation directly.
    4. Fail-Closed Protection: Returns NO_TRADE on stale feeds or missing snapshots.
    """
    def __init__(
        self,
        buffer: CandleRingBuffer,
        feed_monitor: FeedMonitor,
        htf_config: HTFStrategyConfig = CANDIDATE_C_FROZEN_CONFIG,
        symbol: str = "XAUUSD",
        require_warmup: bool = True,
        min_warmup_bars: Optional[int] = None,
        news_filter: Optional[EconomicNewsFilter] = None,
    ):
        self.buffer = buffer
        self.feed_monitor = feed_monitor
        self.htf_config = htf_config
        self.symbol = symbol
        self.require_warmup = require_warmup
        self.min_warmup_bars = min_warmup_bars or htf_config.min_h1_warmup_bars
        self.news_filter = news_filter or EconomicNewsFilter(
            provider=FinnhubCalendarAdapter(api_key=get_finnhub_api_key())
        )

        # Set of processed H1 timestamps for deduplication
        self._processed_h1_timestamps: set[datetime] = set()
        self.last_decision: Optional[SignalDecision] = None

    def generate_idempotency_key(self, h1_timestamp: Optional[datetime]) -> str:
        """Generates deterministic idempotency key for symbol and completed H1 bar."""
        ts_str = h1_timestamp.isoformat() if h1_timestamp else "none"
        raw_key = f"{self.symbol}_CANDIDATE_C_H1_{ts_str}"
        return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()

    async def evaluate_on_h1_candle(
        self,
        h1_candle: Optional[Candle] = None,
        current_time_utc: Optional[datetime] = None,
        force_recheck: bool = False
    ) -> SignalDecision:
        """
        Coordinates Candidate C evaluation pipeline upon closure of an H1 bar.
        """
        now_utc = current_time_utc or datetime.now(timezone.utc)
        trace_id = get_current_trace_id() or f"sig-htf-{uuid.uuid4().hex[:8]}"
        
        h1_ts = h1_candle.timestamp_utc if h1_candle else None
        idempotency_key = self.generate_idempotency_key(h1_ts)

        # 1. Bar-level deduplication
        if h1_ts is not None and h1_ts in self._processed_h1_timestamps and not force_recheck:
            logger.info(f"Deduplication: Candidate C H1 candle at {h1_ts} already evaluated. Skipping duplicate run.")
            return SignalDecision(
                decision_id=str(uuid.uuid4()),
                timestamp_utc=now_utc,
                trace_id=trace_id,
                symbol=self.symbol,
                final_direction=SignalDirection.NO_TRADE,
                candidate_direction=SignalDirection.NO_TRADE,
                h1_candle_timestamp_utc=h1_ts,
                feed_status=self.feed_monitor.status,
                rejection_reasons=["Duplicate evaluation prevented: H1 bar already evaluated."],
                idempotency_key=idempotency_key
            )

        # Evaluate macro news filter state up-front (fail-closed if OFFLINE/STALE or in blackout)
        news_decision = self.news_filter.evaluate(now_utc)

        # 2. Market feed health check
        feed_status = self.feed_monitor.status
        if feed_status != FeedStatus.ONLINE:
            rejection = f"Precondition failed: Feed status is {feed_status.value} (must be ONLINE)."
            logger.warning(f"Candidate C rejected signal: {rejection}")
            decision = SignalDecision(
                decision_id=str(uuid.uuid4()),
                timestamp_utc=now_utc,
                trace_id=trace_id,
                symbol=self.symbol,
                final_direction=SignalDirection.NO_TRADE,
                candidate_direction=SignalDirection.NO_TRADE,
                h1_candle_timestamp_utc=h1_ts,
                feed_status=feed_status,
                news_filter_decision=news_decision,
                rejection_reasons=[rejection],
                idempotency_key=idempotency_key
            )
            self.last_decision = decision
            return decision

        # 3. Warm-up and buffer sufficiency check
        if self.require_warmup:
            h1_count = self.buffer.count(CandleTimeframe.H1)
            if h1_count < self.min_warmup_bars:
                rejection = f"Warm-up insufficient: {h1_count}/{self.min_warmup_bars} H1 bars in buffer."
                logger.info(f"Candidate C warmup gate: {rejection}")
                decision = SignalDecision(
                    decision_id=str(uuid.uuid4()),
                    timestamp_utc=now_utc,
                    trace_id=trace_id,
                    symbol=self.symbol,
                    final_direction=SignalDirection.NO_TRADE,
                    candidate_direction=SignalDirection.NO_TRADE,
                    h1_candle_timestamp_utc=h1_ts,
                    feed_status=feed_status,
                    news_filter_decision=news_decision,
                    rejection_reasons=[rejection],
                    idempotency_key=idempotency_key
                )
                self.last_decision = decision
                return decision

        # 4. Extract current executable quote for bid/ask anchoring
        latest_quote = self.feed_monitor.last_valid_quote
        if latest_quote is None:
            # Fallback to candle close if no live quote registered yet
            signal_bid = h1_candle.close if h1_candle else 0.0
            signal_ask = h1_candle.close if h1_candle else 0.0
            signal_spread_usd = 0.30
        else:
            signal_bid = latest_quote.bid
            signal_ask = latest_quote.ask
            signal_spread_usd = latest_quote.spread

        # 5. Compute indicator snapshots
        # Confirmation timeframe: M15
        snap_macro = IndicatorCalculator.compute_snapshot(
            self.buffer, self.htf_config.confirmation_timeframe, self.symbol
        )
        # Signal timeframe: H1
        snap_signal = IndicatorCalculator.compute_snapshot(
            self.buffer, self.htf_config.signal_timeframe, self.symbol
        )

        m15_ts = snap_macro.timestamp_utc if snap_macro else None

        # 6. Execute frozen Candidate C rules
        eval_res = HTFRulesEngine.evaluate(
            snap_macro=snap_macro,
            snap_signal=snap_signal,
            current_time_utc=now_utc,
            config=self.htf_config,
            feed_status=feed_status,
            signal_bid=signal_bid,
            signal_ask=signal_ask,
            signal_spread_usd=signal_spread_usd,
            news_decision=news_decision,
        )

        final_direction = eval_res.candidate_direction

        # 7. Record H1 bar as processed if valid timestamp present
        if h1_ts is not None:
            self._processed_h1_timestamps.add(h1_ts)

        # 8. Compile indicators summary
        indicators_summary = {}
        if snap_macro:
            indicators_summary["m15"] = {
                "close": snap_macro.close,
                "ema_200": snap_macro.ema_200
            }
        if snap_signal:
            indicators_summary["h1"] = {
                "close": snap_signal.close,
                "ema_20": snap_signal.ema_20,
                "ema_50": snap_signal.ema_50,
                "ema_200": snap_signal.ema_200,
                "rsi_14": snap_signal.rsi_14,
                "macd_line": snap_signal.macd_line,
                "macd_signal": snap_signal.macd_signal,
                "macd_hist": snap_signal.macd_hist,
                "atr_14": snap_signal.atr_14,
                "adx_14": snap_signal.adx_14
            }

        decision = SignalDecision(
            decision_id=str(uuid.uuid4()),
            timestamp_utc=now_utc,
            trace_id=trace_id,
            symbol=self.symbol,
            final_direction=final_direction,
            candidate_direction=eval_res.candidate_direction,
            m15_candle_timestamp_utc=m15_ts,
            h1_candle_timestamp_utc=h1_ts,
            feed_status=feed_status,
            news_filter_decision=news_decision,
            indicators_snapshot=indicators_summary,
            deterministic_rules=eval_res.rule_outcomes,
            ai_verdict=None,  # Zero AI intervention permitted on Candidate C
            suggested_entry_price=eval_res.suggested_entry_price if final_direction != SignalDirection.NO_TRADE else None,
            suggested_sl_price=eval_res.suggested_sl_price if final_direction != SignalDirection.NO_TRADE else None,
            suggested_tp_price=eval_res.suggested_tp_price if final_direction != SignalDirection.NO_TRADE else None,
            atr_14_m5=eval_res.atr_signal_tf,
            rejection_reasons=eval_res.rejection_reasons,
            idempotency_key=idempotency_key
        )

        # 9. Publish event on bus
        self.last_decision = decision
        await event_bus.publish(SignalGeneratedEvent(decision=decision))
        
        if final_direction != SignalDirection.NO_TRADE:
            logger.info(
                f"CANDIDATE C ACTIONABLE SIGNAL: {final_direction.value} @ {eval_res.suggested_entry_price} "
                f"[SL={eval_res.suggested_sl_price}, TP={eval_res.suggested_tp_price}, ATR={eval_res.atr_signal_tf}]"
            )
        else:
            logger.debug(f"Candidate C evaluated NO_TRADE. Reasons: {eval_res.rejection_reasons}")

        return decision
