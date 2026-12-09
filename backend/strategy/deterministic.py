from typing import Optional
from backend.core.types import FeedStatus
from backend.indicators.schemas import IndicatorSnapshot
from backend.macro.schemas import NewsFilterDecision
from backend.strategy.schemas import (
    SignalDirection,
    RuleOutcome
)


class DeterministicEvaluationResult:
    """Intermediate result of the deterministic rules engine evaluation."""
    def __init__(
        self,
        candidate_direction: SignalDirection,
        rule_outcomes: list[RuleOutcome],
        rejection_reasons: list[str],
        suggested_entry_price: Optional[float] = None,
        suggested_sl_price: Optional[float] = None,
        suggested_tp_price: Optional[float] = None,
        atr_14_m5: Optional[float] = None,
        signal_spread_usd: float = 0.0,
    ):
        self.candidate_direction = candidate_direction
        self.rule_outcomes = rule_outcomes
        self.rejection_reasons = rejection_reasons
        self.suggested_entry_price = suggested_entry_price
        self.suggested_sl_price = suggested_sl_price
        self.suggested_tp_price = suggested_tp_price
        self.atr_14_m5 = atr_14_m5
        self.signal_spread_usd = signal_spread_usd


class DeterministicRuleEngine:
    """
    Deterministic Multi-Timeframe Signal Engine (H1, M15, M5).
    
    Invariants:
    1. Multi-timeframe trend hierarchy:
       - H1 and M15 EMA 200 dictate macro trend bias.
       - M5 EMA 20/50, RSI 14, MACD, and ADX determine tactical execution.
    2. Strict consensus: All configured rules for a direction must pass.
       If any rule fails, returns NO_TRADE with explicit rejection reasons.
    3. Upstream guards: Validates feed status, candle completeness, indicator warm-up,
       and macroeconomic news blackout before evaluating setups.
    4. Proposed SL and TP are dynamically calibrated using M5 ATR 14:
       SL = 1.5 * ATR, TP = 3.0 * ATR (1:2 Risk/Reward).
    """

    @classmethod
    def evaluate(
        cls,
        snap_h1: Optional[IndicatorSnapshot],
        snap_m15: Optional[IndicatorSnapshot],
        snap_m5: Optional[IndicatorSnapshot],
        feed_status: FeedStatus = FeedStatus.ONLINE,
        news_decision: Optional[NewsFilterDecision] = None,
        adx_threshold: float = 22.0,
        rsi_bullish_min: float = 45.0,
        rsi_bullish_max: float = 68.0,
        rsi_bearish_min: float = 32.0,
        rsi_bearish_max: float = 55.0,
        atr_sl_multiplier: float = 1.5,
        atr_tp_multiplier: float = 3.0,
        signal_spread_usd: float = 0.0,
        ask_close: Optional[float] = None,
    ) -> DeterministicEvaluationResult:
        """Evaluates multi-timeframe indicator snapshots and returns candidate direction."""
        rule_outcomes: list[RuleOutcome] = []
        rejection_reasons: list[str] = []

        # ----------------------------------------------------------------------
        # Guard 1: Feed Health Status Check
        # ----------------------------------------------------------------------
        if feed_status != FeedStatus.ONLINE:
            reason = f"Precondition failed: Market feed status is {feed_status.value} (must be ONLINE)."
            rejection_reasons.append(reason)
            rule_outcomes.append(RuleOutcome(rule_name="Market Feed Health", passed=False, detail=reason))
            return DeterministicEvaluationResult(
                candidate_direction=SignalDirection.NO_TRADE,
                rule_outcomes=rule_outcomes,
                rejection_reasons=rejection_reasons
            )

        rule_outcomes.append(RuleOutcome(rule_name="Market Feed Health", passed=True, detail="Feed is ONLINE."))

        # ----------------------------------------------------------------------
        # Guard 2: Macroeconomic News Filter Check
        # ----------------------------------------------------------------------
        if news_decision and not news_decision.can_open_new_trade:
            reason = f"Precondition failed: Macroeconomic filter lockout: {news_decision.reason}"
            rejection_reasons.append(reason)
            rule_outcomes.append(RuleOutcome(rule_name="Macroeconomic News Window", passed=False, detail=reason))
            return DeterministicEvaluationResult(
                candidate_direction=SignalDirection.NO_TRADE,
                rule_outcomes=rule_outcomes,
                rejection_reasons=rejection_reasons
            )

        rule_outcomes.append(RuleOutcome(rule_name="Macroeconomic News Window", passed=True, detail="No active news blackout."))

        # ----------------------------------------------------------------------
        # Guard 3: Indicator Readiness & Warm-Up Check
        # ----------------------------------------------------------------------
        if snap_h1 is None or snap_m15 is None or snap_m5 is None:
            reason = "Precondition failed: Missing indicator snapshots for one or more timeframes (H1, M15, M5)."
            rejection_reasons.append(reason)
            rule_outcomes.append(RuleOutcome(rule_name="Multi-Timeframe Data Presence", passed=False, detail=reason))
            return DeterministicEvaluationResult(
                candidate_direction=SignalDirection.NO_TRADE,
                rule_outcomes=rule_outcomes,
                rejection_reasons=rejection_reasons
            )

        # Check required individual indicators
        missing_indicators = []
        if snap_h1.ema_200 is None:
            missing_indicators.append("H1 EMA200")
        if snap_m15.ema_200 is None:
            missing_indicators.append("M15 EMA200")
        if snap_m5.ema_20 is None or snap_m5.ema_50 is None:
            missing_indicators.append("M5 EMA20/50")
        if snap_m5.rsi_14 is None:
            missing_indicators.append("M5 RSI14")
        if snap_m5.macd_line is None or snap_m5.macd_signal is None or snap_m5.macd_hist is None:
            missing_indicators.append("M5 MACD")
        if snap_m5.atr_14 is None:
            missing_indicators.append("M5 ATR14")
        if snap_m5.adx_14 is None:
            missing_indicators.append("M5 ADX14")

        if missing_indicators:
            reason = f"Precondition failed: Indicators not fully warmed up or missing: {', '.join(missing_indicators)}."
            rejection_reasons.append(reason)
            rule_outcomes.append(RuleOutcome(rule_name="Indicator Warm-Up Check", passed=False, detail=reason))
            return DeterministicEvaluationResult(
                candidate_direction=SignalDirection.NO_TRADE,
                rule_outcomes=rule_outcomes,
                rejection_reasons=rejection_reasons
            )

        rule_outcomes.append(RuleOutcome(rule_name="Indicator Warm-Up Check", passed=True, detail="All required indicators available."))

        # ----------------------------------------------------------------------
        # Rule Evaluation: Candidate BUY Setup
        # ----------------------------------------------------------------------
        buy_outcomes: list[RuleOutcome] = []
        buy_rejections: list[str] = []

        # 1. H1 Trend: Price > EMA 200
        h1_bull = snap_h1.close > snap_h1.ema_200
        buy_outcomes.append(RuleOutcome(
            rule_name="H1 Macro Trend (EMA200)",
            passed=h1_bull,
            detail=f"H1 Close ({snap_h1.close:.2f}) {'>' if h1_bull else '<='} H1 EMA200 ({snap_h1.ema_200:.2f})"
        ))
        if not h1_bull:
            buy_rejections.append("H1 Close is below EMA200 (Bearish Macro)")

        # 2. M15 Intermediate Trend: Price > EMA 200
        m15_bull = snap_m15.close > snap_m15.ema_200
        buy_outcomes.append(RuleOutcome(
            rule_name="M15 Intermediate Trend (EMA200)",
            passed=m15_bull,
            detail=f"M15 Close ({snap_m15.close:.2f}) {'>' if m15_bull else '<='} M15 EMA200 ({snap_m15.ema_200:.2f})"
        ))
        if not m15_bull:
            buy_rejections.append("M15 Close is below EMA200 (Bearish Intermediate)")

        # 3. M5 Fast/Slow Moving Average: EMA 20 > EMA 50
        m5_ma_bull = snap_m5.ema_20 > snap_m5.ema_50
        buy_outcomes.append(RuleOutcome(
            rule_name="M5 Tactical Moving Average (EMA20 > EMA50)",
            passed=m5_ma_bull,
            detail=f"M5 EMA20 ({snap_m5.ema_20:.2f}) {'>' if m5_ma_bull else '<='} M5 EMA50 ({snap_m5.ema_50:.2f})"
        ))
        if not m5_ma_bull:
            buy_rejections.append("M5 EMA20 is not above EMA50")

        # 4. M5 Trend Strength: ADX >= threshold
        m5_adx_pass = snap_m5.adx_14 >= adx_threshold
        buy_outcomes.append(RuleOutcome(
            rule_name="M5 Trend Strength (ADX >= 22)",
            passed=m5_adx_pass,
            detail=f"M5 ADX ({snap_m5.adx_14:.2f}) {'>=' if m5_adx_pass else '<'} {adx_threshold:.1f}"
        ))
        if not m5_adx_pass:
            buy_rejections.append(f"M5 ADX ({snap_m5.adx_14:.2f}) below threshold {adx_threshold:.1f} (Market Choppy)")

        # 5. M5 Momentum: RSI in [45, 68]
        m5_rsi_bull = rsi_bullish_min <= snap_m5.rsi_14 <= rsi_bullish_max
        buy_outcomes.append(RuleOutcome(
            rule_name="M5 Momentum (RSI 45-68)",
            passed=m5_rsi_bull,
            detail=f"M5 RSI ({snap_m5.rsi_14:.2f}) {'within' if m5_rsi_bull else 'outside'} [{rsi_bullish_min}, {rsi_bullish_max}]"
        ))
        if not m5_rsi_bull:
            buy_rejections.append(f"M5 RSI ({snap_m5.rsi_14:.2f}) outside bullish range [{rsi_bullish_min}, {rsi_bullish_max}]")

        # 6. M5 MACD: Histogram > 0 and MACD Line > Signal Line
        m5_macd_bull = snap_m5.macd_hist > 0.0 and snap_m5.macd_line > snap_m5.macd_signal
        buy_outcomes.append(RuleOutcome(
            rule_name="M5 MACD Bullish Expansion",
            passed=m5_macd_bull,
            detail=f"Hist: {snap_m5.macd_hist:.4f} (>0), Line: {snap_m5.macd_line:.4f} > Signal: {snap_m5.macd_signal:.4f}"
        ))
        if not m5_macd_bull:
            buy_rejections.append("M5 MACD is not bullishly expanding (Hist <= 0 or Line <= Signal)")

        # Check if all BUY rules passed
        if all(o.passed for o in buy_outcomes):
            entry = snap_m5.close
            atr = snap_m5.atr_14
            sl = round(entry - (atr_sl_multiplier * atr), 2)
            tp = round(entry + (atr_tp_multiplier * atr), 2)
            return DeterministicEvaluationResult(
                candidate_direction=SignalDirection.BUY,
                rule_outcomes=rule_outcomes + buy_outcomes,
                rejection_reasons=[],
                suggested_entry_price=entry,
                suggested_sl_price=sl,
                suggested_tp_price=tp,
                atr_14_m5=atr,
                signal_spread_usd=signal_spread_usd
            )

        # ----------------------------------------------------------------------
        # Rule Evaluation: Candidate SELL Setup
        # ----------------------------------------------------------------------
        sell_outcomes: list[RuleOutcome] = []
        sell_rejections: list[str] = []

        # 1. H1 Trend: Price < EMA 200
        h1_bear = snap_h1.close < snap_h1.ema_200
        sell_outcomes.append(RuleOutcome(
            rule_name="H1 Macro Trend (EMA200)",
            passed=h1_bear,
            detail=f"H1 Close ({snap_h1.close:.2f}) {'<' if h1_bear else '>='} H1 EMA200 ({snap_h1.ema_200:.2f})"
        ))
        if not h1_bear:
            sell_rejections.append("H1 Close is above EMA200 (Bullish Macro)")

        # 2. M15 Intermediate Trend: Price < EMA 200
        m15_bear = snap_m15.close < snap_m15.ema_200
        sell_outcomes.append(RuleOutcome(
            rule_name="M15 Intermediate Trend (EMA200)",
            passed=m15_bear,
            detail=f"M15 Close ({snap_m15.close:.2f}) {'<' if m15_bear else '>='} M15 EMA200 ({snap_m15.ema_200:.2f})"
        ))
        if not m15_bear:
            sell_rejections.append("M15 Close is above EMA200 (Bullish Intermediate)")

        # 3. M5 Fast/Slow Moving Average: EMA 20 < EMA 50
        m5_ma_bear = snap_m5.ema_20 < snap_m5.ema_50
        sell_outcomes.append(RuleOutcome(
            rule_name="M5 Tactical Moving Average (EMA20 < EMA50)",
            passed=m5_ma_bear,
            detail=f"M5 EMA20 ({snap_m5.ema_20:.2f}) {'<' if m5_ma_bear else '>='} M5 EMA50 ({snap_m5.ema_50:.2f})"
        ))
        if not m5_ma_bear:
            sell_rejections.append("M5 EMA20 is not below EMA50")

        # 4. M5 Trend Strength: ADX >= threshold
        sell_outcomes.append(RuleOutcome(
            rule_name="M5 Trend Strength (ADX >= 22)",
            passed=m5_adx_pass,
            detail=f"M5 ADX ({snap_m5.adx_14:.2f}) {'>=' if m5_adx_pass else '<'} {adx_threshold:.1f}"
        ))
        if not m5_adx_pass:
            sell_rejections.append(f"M5 ADX ({snap_m5.adx_14:.2f}) below threshold {adx_threshold:.1f} (Market Choppy)")

        # 5. M5 Momentum: RSI in [32, 55]
        m5_rsi_bear = rsi_bearish_min <= snap_m5.rsi_14 <= rsi_bearish_max
        sell_outcomes.append(RuleOutcome(
            rule_name="M5 Momentum (RSI 32-55)",
            passed=m5_rsi_bear,
            detail=f"M5 RSI ({snap_m5.rsi_14:.2f}) {'within' if m5_rsi_bear else 'outside'} [{rsi_bearish_min}, {rsi_bearish_max}]"
        ))
        if not m5_rsi_bear:
            sell_rejections.append(f"M5 RSI ({snap_m5.rsi_14:.2f}) outside bearish range [{rsi_bearish_min}, {rsi_bearish_max}]")

        # 6. M5 MACD: Histogram < 0 and MACD Line < Signal Line
        m5_macd_bear = snap_m5.macd_hist < 0.0 and snap_m5.macd_line < snap_m5.macd_signal
        sell_outcomes.append(RuleOutcome(
            rule_name="M5 MACD Bearish Expansion",
            passed=m5_macd_bear,
            detail=f"Hist: {snap_m5.macd_hist:.4f} (<0), Line: {snap_m5.macd_line:.4f} < Signal: {snap_m5.macd_signal:.4f}"
        ))
        if not m5_macd_bear:
            sell_rejections.append("M5 MACD is not bearishly expanding (Hist >= 0 or Line >= Signal)")

        # Check if all SELL rules passed
        if all(o.passed for o in sell_outcomes):
            entry = snap_m5.close
            atr = snap_m5.atr_14
            # Convention B (Symmetric Executable-Side Stop Loss Model):
            # Anchor SELL Stop Loss to Ask quote (Ask_close + atr_sl_multiplier * atr)
            # to preserve identical 1.5 * ATR market room.
            ask_entry = ask_close if ask_close is not None else (
                round(entry + signal_spread_usd, 2) if signal_spread_usd > 0.0 else entry
            )
            sl = round(ask_entry + (atr_sl_multiplier * atr), 2)
            tp = round(entry - (atr_tp_multiplier * atr), 2)
            return DeterministicEvaluationResult(
                candidate_direction=SignalDirection.SELL,
                rule_outcomes=rule_outcomes + sell_outcomes,
                rejection_reasons=[],
                suggested_entry_price=entry,
                suggested_sl_price=sl,
                suggested_tp_price=tp,
                atr_14_m5=atr,
                signal_spread_usd=signal_spread_usd
            )

        # Neither BUY nor SELL passed all rules
        combined_rejections = [
            f"BUY failed: {'; '.join(buy_rejections)}",
            f"SELL failed: {'; '.join(sell_rejections)}"
        ]
        return DeterministicEvaluationResult(
            candidate_direction=SignalDirection.NO_TRADE,
            rule_outcomes=rule_outcomes + buy_outcomes + sell_outcomes,
            rejection_reasons=combined_rejections
        )
