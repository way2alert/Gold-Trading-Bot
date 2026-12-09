"""
Sub-Phase 7.5: Higher-Timeframe Strategy Candidate Rules Engine.
Project: XAUUSD AI TRADER v2.1
Mode: STRICTLY RESEARCH / ISOLATED SIMULATION ONLY

Preserves:
- Zero-lookahead evaluation on completed candles only.
- Strict Convention B Stop Loss anchoring (BUY SL at Bid, SELL SL at Ask).
- ATR distance preservation.
- Full isolation from the frozen Phase 3 deterministic strategy.
"""
from typing import Optional
from datetime import datetime, timezone
from backend.core.types import FeedStatus
from backend.indicators.schemas import IndicatorSnapshot
from backend.macro.schemas import NewsFilterDecision
from backend.strategy.schemas import SignalDirection, RuleOutcome
from backend.strategy.htf_schemas import (
    HTFEvaluationResult,
    HTFStrategyConfig,
    HTFSessionFilterMode
)


class HTFRulesEngine:
    """Isolated rules engine for Higher-Timeframe strategy candidates."""

    @classmethod
    def evaluate(
        cls,
        snap_macro: Optional[IndicatorSnapshot],
        snap_signal: Optional[IndicatorSnapshot],
        current_time_utc: datetime,
        config: HTFStrategyConfig,
        feed_status: FeedStatus = FeedStatus.ONLINE,
        signal_bid: float = 0.0,
        signal_ask: float = 0.0,
        signal_spread_usd: float = 0.0,
        news_decision: Optional[NewsFilterDecision] = None,
    ) -> HTFEvaluationResult:
        """
        Evaluates higher-timeframe multi-timeframe rules.
        - snap_macro: e.g. H1 snapshot for macro trend confirmation.
        - snap_signal: e.g. M15 snapshot for trigger indicators and ATR sizing.
        - news_decision: optional EconomicNewsFilter decision for live/paper fail-closed macro gating.
        """
        rule_outcomes: list[RuleOutcome] = []
        rejection_reasons: list[str] = []

        # ----------------------------------------------------------------------
        # Guard 1: Feed Health Status Check
        # ----------------------------------------------------------------------
        if feed_status != FeedStatus.ONLINE:
            reason = f"Precondition failed: Feed status is {feed_status.value} (must be ONLINE)."
            rejection_reasons.append(reason)
            rule_outcomes.append(RuleOutcome(rule_name="Market Feed Health", passed=False, detail=reason))
            return HTFEvaluationResult(
                candidate_direction=SignalDirection.NO_TRADE,
                rule_outcomes=rule_outcomes,
                rejection_reasons=rejection_reasons
            )
        rule_outcomes.append(RuleOutcome(rule_name="Market Feed Health", passed=True, detail="Feed is ONLINE."))

        # ----------------------------------------------------------------------
        # Guard 1b: Macroeconomic News Blackout & Feed Fail-Closed Check
        # ----------------------------------------------------------------------
        if news_decision is not None:
            if not news_decision.can_open_new_trade:
                reason = f"Macro news gate failed: {news_decision.reason}"
                rejection_reasons.append(reason)
                rule_outcomes.append(
                    RuleOutcome(
                        rule_name="Macroeconomic News Blackout",
                        passed=False,
                        detail=news_decision.reason,
                    )
                )
                return HTFEvaluationResult(
                    candidate_direction=SignalDirection.NO_TRADE,
                    rule_outcomes=rule_outcomes,
                    rejection_reasons=rejection_reasons,
                )
            rule_outcomes.append(
                RuleOutcome(
                    rule_name="Macroeconomic News Blackout",
                    passed=True,
                    detail=news_decision.reason,
                )
            )

        # ----------------------------------------------------------------------
        # Guard 2: Session Filter Check
        # ----------------------------------------------------------------------
        ts = current_time_utc.astimezone(timezone.utc)
        hour = ts.hour
        session_mode = config.session_mode
        
        in_session = True
        session_detail = "All sessions active."
        
        if session_mode == HTFSessionFilterMode.LONDON:
            # London: 07:00 to 15:59 UTC
            in_session = 7 <= hour < 16
            session_detail = f"London Session (07:00-16:00 UTC). Current hour: {hour}:00 UTC."
        elif session_mode == HTFSessionFilterMode.NEW_YORK:
            # New York: 12:00 to 20:59 UTC
            in_session = 12 <= hour < 21
            session_detail = f"New York Session (12:00-21:00 UTC). Current hour: {hour}:00 UTC."
        elif session_mode == HTFSessionFilterMode.LONDON_NY_OVERLAP:
            # Overlap: 12:00 to 15:59 UTC
            in_session = 12 <= hour < 16
            session_detail = f"London/NY Overlap Window (12:00-16:00 UTC). Current hour: {hour}:00 UTC."

        if not in_session:
            reason = f"Session filter lockout: Current time {ts.strftime('%H:%M')} UTC outside permitted {session_mode.value} window."
            rejection_reasons.append(reason)
            rule_outcomes.append(RuleOutcome(rule_name="Session Window Filter", passed=False, detail=reason))
            return HTFEvaluationResult(
                candidate_direction=SignalDirection.NO_TRADE,
                rule_outcomes=rule_outcomes,
                rejection_reasons=rejection_reasons
            )
        rule_outcomes.append(RuleOutcome(rule_name="Session Window Filter", passed=True, detail=session_detail))

        # ----------------------------------------------------------------------
        # Guard 3: Indicator Snapshots Presence & Warm-Up Check
        # ----------------------------------------------------------------------
        if snap_macro is None or snap_signal is None:
            reason = "Precondition failed: Missing indicator snapshot for macro or signal timeframe."
            rejection_reasons.append(reason)
            rule_outcomes.append(RuleOutcome(rule_name="Indicator Presence", passed=False, detail=reason))
            return HTFEvaluationResult(
                candidate_direction=SignalDirection.NO_TRADE,
                rule_outcomes=rule_outcomes,
                rejection_reasons=rejection_reasons
            )

        missing_indicators = []
        if snap_macro.ema_200 is None:
            missing_indicators.append(f"{config.confirmation_timeframe.value} EMA200")
        if snap_signal.ema_20 is None or snap_signal.ema_50 is None:
            missing_indicators.append(f"{config.signal_timeframe.value} EMA20/50")
        if snap_signal.rsi_14 is None:
            missing_indicators.append(f"{config.signal_timeframe.value} RSI14")
        if snap_signal.macd_line is None or snap_signal.macd_signal is None or snap_signal.macd_hist is None:
            missing_indicators.append(f"{config.signal_timeframe.value} MACD")
        if snap_signal.atr_14 is None:
            missing_indicators.append(f"{config.signal_timeframe.value} ATR14")
        if snap_signal.adx_14 is None:
            missing_indicators.append(f"{config.signal_timeframe.value} ADX14")

        if missing_indicators:
            reason = f"Precondition failed: Indicators not fully warmed up: {', '.join(missing_indicators)}."
            rejection_reasons.append(reason)
            rule_outcomes.append(RuleOutcome(rule_name="Indicator Warm-Up", passed=False, detail=reason))
            return HTFEvaluationResult(
                candidate_direction=SignalDirection.NO_TRADE,
                rule_outcomes=rule_outcomes,
                rejection_reasons=rejection_reasons
            )
        rule_outcomes.append(RuleOutcome(rule_name="Indicator Warm-Up", passed=True, detail="All required indicators available."))

        # ----------------------------------------------------------------------
        # Rule Evaluation: BUY Candidate
        # ----------------------------------------------------------------------
        buy_outcomes: list[RuleOutcome] = []
        buy_rejections: list[str] = []

        # 1. Macro Trend Confirmation: Price > Macro EMA200
        macro_bull = snap_macro.close > snap_macro.ema_200
        buy_outcomes.append(RuleOutcome(
            rule_name=f"Macro Trend ({config.confirmation_timeframe.value} EMA200)",
            passed=macro_bull,
            detail=f"Close ({snap_macro.close:.2f}) {'>' if macro_bull else '<='} EMA200 ({snap_macro.ema_200:.2f})"
        ))
        if not macro_bull:
            buy_rejections.append("Macro Close is below EMA200 (Bearish Macro)")

        # 2. Signal Timeframe Fast Trend: Price > EMA20 > EMA50
        signal_bull = (snap_signal.close > snap_signal.ema_20) and (snap_signal.ema_20 > snap_signal.ema_50)
        buy_outcomes.append(RuleOutcome(
            rule_name=f"Signal Fast Trend ({config.signal_timeframe.value} EMA20/50)",
            passed=signal_bull,
            detail=f"Close ({snap_signal.close:.2f}) > EMA20 ({snap_signal.ema_20:.2f}) > EMA50 ({snap_signal.ema_50:.2f})"
        ))
        if not signal_bull:
            buy_rejections.append("Signal Timeframe EMA20/50 Bullish Alignment not met")

        # 3. Momentum: RSI14 in Bullish Acceptance Zone
        rsi_bull = config.rsi_bullish_min <= snap_signal.rsi_14 <= config.rsi_bullish_max
        buy_outcomes.append(RuleOutcome(
            rule_name=f"RSI Momentum ({config.signal_timeframe.value} RSI14)",
            passed=rsi_bull,
            detail=f"RSI14 ({snap_signal.rsi_14:.1f}) in [{config.rsi_bullish_min:.1f}, {config.rsi_bullish_max:.1f}]"
        ))
        if not rsi_bull:
            buy_rejections.append(f"RSI ({snap_signal.rsi_14:.1f}) outside bullish bounds")

        # 4. MACD Momentum Confirmation
        macd_bull = (snap_signal.macd_line > snap_signal.macd_signal) and (snap_signal.macd_hist > 0)
        buy_outcomes.append(RuleOutcome(
            rule_name=f"MACD Confirmation ({config.signal_timeframe.value})",
            passed=macd_bull,
            detail=f"MACD Line ({snap_signal.macd_line:.3f}) > Signal ({snap_signal.macd_signal:.3f}) and Hist ({snap_signal.macd_hist:.3f}) > 0"
        ))
        if not macd_bull:
            buy_rejections.append("MACD is not bullishly aligned")

        # 5. Trend Strength: ADX14 >= threshold
        adx_pass = snap_signal.adx_14 >= config.adx_threshold
        buy_outcomes.append(RuleOutcome(
            rule_name=f"ADX Trend Strength ({config.signal_timeframe.value} ADX14)",
            passed=adx_pass,
            detail=f"ADX14 ({snap_signal.adx_14:.1f}) >= {config.adx_threshold:.1f}"
        ))
        if not adx_pass:
            buy_rejections.append(f"ADX ({snap_signal.adx_14:.1f}) < {config.adx_threshold:.1f}")

        # ----------------------------------------------------------------------
        # Rule Evaluation: SELL Candidate
        # ----------------------------------------------------------------------
        sell_outcomes: list[RuleOutcome] = []
        sell_rejections: list[str] = []

        # 1. Macro Trend Confirmation: Price < Macro EMA200
        macro_bear = snap_macro.close < snap_macro.ema_200
        sell_outcomes.append(RuleOutcome(
            rule_name=f"Macro Trend ({config.confirmation_timeframe.value} EMA200)",
            passed=macro_bear,
            detail=f"Close ({snap_macro.close:.2f}) {'<' if macro_bear else '>='} EMA200 ({snap_macro.ema_200:.2f})"
        ))
        if not macro_bear:
            sell_rejections.append("Macro Close is above EMA200 (Bullish Macro)")

        # 2. Signal Timeframe Fast Trend: Price < EMA20 < EMA50
        signal_bear = (snap_signal.close < snap_signal.ema_20) and (snap_signal.ema_20 < snap_signal.ema_50)
        sell_outcomes.append(RuleOutcome(
            rule_name=f"Signal Fast Trend ({config.signal_timeframe.value} EMA20/50)",
            passed=signal_bear,
            detail=f"Close ({snap_signal.close:.2f}) < EMA20 ({snap_signal.ema_20:.2f}) < EMA50 ({snap_signal.ema_50:.2f})"
        ))
        if not signal_bear:
            sell_rejections.append("Signal Timeframe EMA20/50 Bearish Alignment not met")

        # 3. Momentum: RSI14 in Bearish Acceptance Zone
        rsi_bear = config.rsi_bearish_min <= snap_signal.rsi_14 <= config.rsi_bearish_max
        sell_outcomes.append(RuleOutcome(
            rule_name=f"RSI Momentum ({config.signal_timeframe.value} RSI14)",
            passed=rsi_bear,
            detail=f"RSI14 ({snap_signal.rsi_14:.1f}) in [{config.rsi_bearish_min:.1f}, {config.rsi_bearish_max:.1f}]"
        ))
        if not rsi_bear:
            sell_rejections.append(f"RSI ({snap_signal.rsi_14:.1f}) outside bearish bounds")

        # 4. MACD Momentum Confirmation
        macd_bear = (snap_signal.macd_line < snap_signal.macd_signal) and (snap_signal.macd_hist < 0)
        sell_outcomes.append(RuleOutcome(
            rule_name=f"MACD Confirmation ({config.signal_timeframe.value})",
            passed=macd_bear,
            detail=f"MACD Line ({snap_signal.macd_line:.3f}) < Signal ({snap_signal.macd_signal:.3f}) and Hist ({snap_signal.macd_hist:.3f}) < 0"
        ))
        if not macd_bear:
            sell_rejections.append("MACD is not bearishly aligned")

        # 5. Trend Strength: ADX14 >= threshold (same as buy)
        sell_outcomes.append(RuleOutcome(
            rule_name=f"ADX Trend Strength ({config.signal_timeframe.value} ADX14)",
            passed=adx_pass,
            detail=f"ADX14 ({snap_signal.adx_14:.1f}) >= {config.adx_threshold:.1f}"
        ))
        if not adx_pass:
            sell_rejections.append(f"ADX ({snap_signal.adx_14:.1f}) < {config.adx_threshold:.1f}")

        # ----------------------------------------------------------------------
        # Stop-Loss & Take-Profit Target Calculation (Convention B)
        # ----------------------------------------------------------------------
        atr_stop_distance = round(config.atr_sl_multiplier * snap_signal.atr_14, 2)
        atr_profit_distance = round(config.atr_tp_multiplier * snap_signal.atr_14, 2)

        # Decision
        if len(buy_rejections) == 0:
            # BUY Signal Approved
            sl_price = round(signal_bid - atr_stop_distance, 2)
            tp_price = round(signal_bid + atr_profit_distance, 2)
            return HTFEvaluationResult(
                candidate_direction=SignalDirection.BUY,
                rule_outcomes=rule_outcomes + buy_outcomes,
                rejection_reasons=[],
                suggested_entry_price=signal_bid,
                suggested_sl_price=sl_price,
                suggested_tp_price=tp_price,
                atr_signal_tf=snap_signal.atr_14,
                signal_spread_usd=signal_spread_usd
            )
        elif len(sell_rejections) == 0:
            # SELL Signal Approved (Convention B: SL anchored to Ask)
            sl_price = round(signal_ask + atr_stop_distance, 2)
            tp_price = round(signal_bid - atr_profit_distance, 2)
            return HTFEvaluationResult(
                candidate_direction=SignalDirection.SELL,
                rule_outcomes=rule_outcomes + sell_outcomes,
                rejection_reasons=[],
                suggested_entry_price=signal_bid,
                suggested_sl_price=sl_price,
                suggested_tp_price=tp_price,
                atr_signal_tf=snap_signal.atr_14,
                signal_spread_usd=signal_spread_usd
            )
        else:
            return HTFEvaluationResult(
                candidate_direction=SignalDirection.NO_TRADE,
                rule_outcomes=rule_outcomes + buy_outcomes + sell_outcomes,
                rejection_reasons=buy_rejections + sell_rejections,
                suggested_entry_price=None,
                suggested_sl_price=None,
                suggested_tp_price=None,
                atr_signal_tf=snap_signal.atr_14,
                signal_spread_usd=signal_spread_usd
            )
