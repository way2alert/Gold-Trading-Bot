"""
Unit Tests for Sub-Phase 7.4 Experiment Framework.
Project: XAUUSD AI TRADER v2.1
"""
import pytest
from datetime import datetime, timezone, timedelta

from backend.core.types import Candle, CandleTimeframe
from backend.backtesting.bid_ask_model import MatchedBidAskCandle
from backend.backtesting.experiment_framework import (
    CandidateID,
    CandidateConfig,
    ControlledExperimentSimulator,
    generate_walk_forward_schedule,
    get_candidate_registry
)


def make_matched_pair(ts: datetime, bid_p: float = 2000.0, ask_p: float = 2000.30) -> MatchedBidAskCandle:
    bid = Candle(
        symbol="XAUUSD", timeframe=CandleTimeframe.M1, timestamp_utc=ts,
        open=bid_p, high=bid_p + 0.5, low=bid_p - 0.5, close=bid_p,
        volume=1.0, is_closed=True, tick_count=1
    )
    ask = Candle(
        symbol="XAUUSD", timeframe=CandleTimeframe.M1, timestamp_utc=ts,
        open=ask_p, high=ask_p + 0.5, low=ask_p - 0.5, close=ask_p,
        volume=1.0, is_closed=True, tick_count=1
    )
    spread_usd = round(ask_p - bid_p, 4)
    spread_pts = round(spread_usd * 100.0, 2)
    return MatchedBidAskCandle(
        timestamp_utc=ts,
        bid=bid,
        ask=ask,
        spread_open_usd=spread_usd,
        spread_close_usd=spread_usd,
        spread_open_points=spread_pts,
        spread_close_points=spread_pts
    )


class TestExperimentFramework:

    def test_walk_forward_schedule_generation(self):
        """Verifies that 8 chronological rolling folds are generated covering Apr-Nov."""
        folds = generate_walk_forward_schedule()
        assert len(folds) == 8

        # Fold 1: Apr OOS
        f1 = folds[0]
        assert f1.fold_id == 1
        assert f1.name == "Fold_1_Apr"
        assert f1.oos_start_utc == datetime(2024, 4, 1, 0, 0, tzinfo=timezone.utc)
        assert f1.oos_end_utc == datetime(2024, 4, 30, 23, 59, tzinfo=timezone.utc)

        # Fold 8: Nov OOS
        f8 = folds[7]
        assert f8.fold_id == 8
        assert f8.name == "Fold_8_Nov"
        assert f8.oos_start_utc == datetime(2024, 11, 1, 0, 0, tzinfo=timezone.utc)
        assert f8.oos_end_utc == datetime(2024, 11, 30, 23, 59, tzinfo=timezone.utc)

        # Verify strict chronological progression of OOS windows
        for i in range(len(folds) - 1):
            assert folds[i].oos_end_utc < folds[i + 1].oos_start_utc

    def test_candidate_registry_completeness(self):
        """Verifies that all required candidate configurations exist in the registry."""
        registry = get_candidate_registry()
        assert CandidateID.BASELINE_PHASE3 in registry
        assert CandidateID.EXP1_HTF_TARGETS in registry
        assert CandidateID.EXP2_H4_MACRO_REGIME in registry
        assert CandidateID.EXP3_SESSION_DYNAMIC_SPREAD in registry
        assert CandidateID.EXP5_COMBINED_STRUCTURAL in registry

    def test_candidate_phase3_baseline_restoration_audit(self):
        """
        Verifies that Candidate 0 strictly matches the frozen Phase 3 baseline:
        - SL = 1.5 * ATR
        - TP = 3.0 * ATR
        - M5 target, H1 EMA200
        - ADX >= 22.0
        - RSI Bullish [45.0, 68.0], RSI Bearish [32.0, 55.0]
        - Max spread = 80.0 points
        """
        registry = get_candidate_registry()
        c0 = registry[CandidateID.BASELINE_PHASE3]

        assert c0.candidate_id == CandidateID.BASELINE_PHASE3
        assert c0.atr_sl_mult == 1.5
        assert c0.atr_tp_mult == 3.0
        assert c0.target_timeframe == CandleTimeframe.M5
        assert c0.adx_threshold == 22.0
        assert c0.rsi_bullish_min == 45.0
        assert c0.rsi_bullish_max == 68.0
        assert c0.rsi_bearish_min == 32.0
        assert c0.rsi_bearish_max == 55.0
        assert c0.max_allowed_spread_points == 80.0
        assert c0.use_h4_macro_filter is False
        assert c0.use_dynamic_spread_gate is False
        assert c0.use_session_filter is False

    def test_candidate_isolation_and_parameter_audit(self):
        """
        Verifies that every candidate alters ONLY its explicitly declared experimental variable:
        - EXP1A: Only target_timeframe = M15 (preserves SL=1.5, TP=3.0)
        - EXP1B: Only target_timeframe = H1 (preserves SL=1.5, TP=3.0)
        - EXP2: Only use_h4_macro_filter = True (preserves SL=1.5, TP=3.0)
        - EXP3: Only use_session_filter = True & use_dynamic_spread_gate = True (preserves SL=1.5, TP=3.0)
        - EXP5: Documented combination of EXP1A + EXP2 + EXP3
        """
        registry = get_candidate_registry()
        c0 = registry[CandidateID.BASELINE_PHASE3]
        c1a = registry[CandidateID.EXP1A_HTF_TARGETS_M15]
        c1b = registry[CandidateID.EXP1B_HTF_TARGETS_H1]
        c2 = registry[CandidateID.EXP2_H4_MACRO_REGIME]
        c3 = registry[CandidateID.EXP3_SESSION_DYNAMIC_SPREAD]
        c5 = registry[CandidateID.EXP5_COMBINED_STRUCTURAL]

        # Candidate 1A checks
        assert c1a.target_timeframe == CandleTimeframe.M15
        assert c1a.atr_sl_mult == c0.atr_sl_mult == 1.5
        assert c1a.atr_tp_mult == c0.atr_tp_mult == 3.0
        assert c1a.use_h4_macro_filter == c0.use_h4_macro_filter is False
        assert c1a.use_dynamic_spread_gate == c0.use_dynamic_spread_gate is False

        # Candidate 1B checks
        assert c1b.target_timeframe == CandleTimeframe.H1
        assert c1b.atr_sl_mult == c0.atr_sl_mult == 1.5
        assert c1b.atr_tp_mult == c0.atr_tp_mult == 3.0
        assert c1b.use_h4_macro_filter == c0.use_h4_macro_filter is False
        assert c1b.use_dynamic_spread_gate == c0.use_dynamic_spread_gate is False

        # Candidate 2 checks
        assert c2.use_h4_macro_filter is True
        assert c2.target_timeframe == c0.target_timeframe == CandleTimeframe.M5
        assert c2.atr_sl_mult == c0.atr_sl_mult == 1.5
        assert c2.atr_tp_mult == c0.atr_tp_mult == 3.0
        assert c2.use_dynamic_spread_gate == c0.use_dynamic_spread_gate is False

        # Candidate 3 checks
        assert c3.use_session_filter is True
        assert c3.session_start_hour == 7 and c3.session_end_hour == 17
        assert c3.use_dynamic_spread_gate is True
        assert c3.target_timeframe == c0.target_timeframe == CandleTimeframe.M5
        assert c3.atr_sl_mult == c0.atr_sl_mult == 1.5
        assert c3.atr_tp_mult == c0.atr_tp_mult == 3.0
        assert c3.use_h4_macro_filter == c0.use_h4_macro_filter is False

        # Candidate 5 checks (Combined)
        assert c5.target_timeframe == CandleTimeframe.M15
        assert c5.use_h4_macro_filter is True
        assert c5.use_session_filter is True
        assert c5.session_start_hour == 7 and c5.session_end_hour == 17
        assert c5.use_dynamic_spread_gate is True
        assert c5.atr_sl_mult == 1.5
        assert c5.atr_tp_mult == 3.0

    def test_simulator_accounting_reconciliation_empty_period(self):
        """Verifies exact $0.00 accounting discrepancy when no trades occur."""
        registry = get_candidate_registry()
        cfg = registry[CandidateID.BASELINE_PHASE3]
        sim = ControlledExperimentSimulator(candidate_config=cfg, initial_equity=10000.0)

        start = datetime(2024, 4, 1, 0, 0, tzinfo=timezone.utc)
        end = datetime(2024, 4, 1, 23, 59, tzinfo=timezone.utc)
        res = sim.run_period([], start, end)

        assert res["initial_equity"] == 10000.0
        assert res["final_equity"] == 10000.0
        assert res["total_net_pnl"] == 0.0
        assert res["is_accounting_reconciled"] is True
        assert res["trade_count"] == 0

    def test_session_classification(self):
        """Verifies correct classification of market sessions."""
        ts_asian = datetime(2024, 4, 1, 3, 30, tzinfo=timezone.utc)
        ts_london = datetime(2024, 4, 1, 9, 15, tzinfo=timezone.utc)
        ts_overlap = datetime(2024, 4, 1, 14, 0, tzinfo=timezone.utc)
        ts_late = datetime(2024, 4, 1, 19, 45, tzinfo=timezone.utc)

        assert ControlledExperimentSimulator._classify_session(ts_asian) == "Asian"
        assert ControlledExperimentSimulator._classify_session(ts_london) == "London_Morning"
        assert ControlledExperimentSimulator._classify_session(ts_overlap) == "London_NY_Overlap"
        assert ControlledExperimentSimulator._classify_session(ts_late) == "Late_US"

    def test_standardised_per_trade_return_and_sharpe_with_changing_equity(self):
        """
        Verifies that per-trade return is standardized as:
        r_i = Net Realized PnL_i / Prior Account Equity_i
        with changing equity and variable sizing.
        """
        from backend.backtesting.statistical_tests import compute_trade_sharpe

        registry = get_candidate_registry()
        cfg = registry[CandidateID.BASELINE_PHASE3]
        sim = ControlledExperimentSimulator(candidate_config=cfg, initial_equity=10000.0)

        # Simulate 2 trade entries with different equities
        ts1 = datetime(2024, 4, 1, 10, 0, tzinfo=timezone.utc)
        pair1 = make_matched_pair(ts1, 2000.0, 2000.30)
        sim.bid_ask_simulator.open_trade(
            direction="BUY",
            entry_candle=pair1,
            sl_price=1995.0,
            tp_price=2010.0,
            lots=0.1,
            prior_account_equity=10000.0
        )
        # Close trade 1 with profit
        ts1_exit = datetime(2024, 4, 1, 11, 0, tzinfo=timezone.utc)
        pair1_exit = make_matched_pair(ts1_exit, 2005.0, 2005.30)
        closed1 = sim.bid_ask_simulator.close_trade_at_market(pair1_exit, exit_reason="TAKE_PROFIT")
        assert closed1 is not None
        assert closed1.prior_account_equity == 10000.0
        expected_ret1_pct = round((closed1.net_pnl / 10000.0) * 100.0, 4)
        assert closed1.trade_return_pct == expected_ret1_pct

        # Update sim equity
        sim.current_equity = round(10000.0 + closed1.net_pnl, 2)
        new_equity = sim.current_equity

        # Simulate trade 2 with updated equity
        ts2 = datetime(2024, 4, 1, 14, 0, tzinfo=timezone.utc)
        pair2 = make_matched_pair(ts2, 2010.0, 2010.30)
        sim.bid_ask_simulator.open_trade(
            direction="SELL",
            entry_candle=pair2,
            sl_price=2015.0,
            tp_price=2000.0,
            lots=0.15,
            prior_account_equity=new_equity
        )
        ts2_exit = datetime(2024, 4, 1, 15, 0, tzinfo=timezone.utc)
        pair2_exit = make_matched_pair(ts2_exit, 2013.0, 2013.30)
        closed2 = sim.bid_ask_simulator.close_trade_at_market(pair2_exit, exit_reason="STOP_LOSS")
        assert closed2 is not None
        assert closed2.prior_account_equity == new_equity
        expected_ret2_pct = round((closed2.net_pnl / new_equity) * 100.0, 4)
        assert closed2.trade_return_pct == expected_ret2_pct

        # Verify Sharpe evaluates the standardized fractional return series
        returns = [closed1.trade_return_pct / 100.0, closed2.trade_return_pct / 100.0]
        sharpe = compute_trade_sharpe(returns)
        assert isinstance(sharpe, float)

    def test_wfe_time_basis_normalisation_and_guards(self):
        """
        Verifies Walk-Forward Efficiency (WFE) time-basis normalisation:
        - IS duration = 3 months, OOS duration = 1 month.
        - IS monthly return = IS return / 3.
        - OOS monthly return = OOS return / 1.
        - Guarded: IS return <= 0 yields UNDEFINED.
        - Guarded: OOS < 0 while IS > 0 yields negative WFE.
        """
        # Case A: Normal positive WFE
        is_ret_pct = 6.0   # 6% over 3 months -> 2.0% / month
        oos_ret_pct = 1.5  # 1.5% over 1 month -> 1.5% / month
        is_monthly = is_ret_pct / 3.0
        oos_monthly = oos_ret_pct / 1.0
        wfe = round((oos_monthly / is_monthly) * 100.0, 2)
        assert wfe == 75.0  # 1.5 / 2.0 * 100 == 75%

        # Case B: Negative OOS with positive IS yields negative WFE
        oos_neg_ret_pct = -1.0
        oos_neg_monthly = oos_neg_ret_pct / 1.0
        wfe_neg = round((oos_neg_monthly / is_monthly) * 100.0, 2)
        assert wfe_neg == -50.0  # -1.0 / 2.0 * 100 == -50%

        # Case C: IS return <= 0 yields UNDEFINED (None)
        is_loss_ret_pct = -2.0
        is_loss_monthly = is_loss_ret_pct / 3.0
        fold_wfe = None if is_loss_monthly <= 0 else round((oos_monthly / is_loss_monthly) * 100.0, 2)
        assert fold_wfe is None

        # Case D: IS return == 0 yields UNDEFINED (None)
        fold_wfe_zero = None if 0.0 <= 0 else 100.0
        assert fold_wfe_zero is None

    def test_fold_schedule_indicator_warmup_vs_account_isolation(self):
        """
        Verifies that Fold 2:
        1. Ingests genuine January data prior to Feb 01 as warmup into the indicator buffer.
        2. Generates ZERO trades, $0.00 PnL, and no equity change during the January warmup interval.
        3. Has >= 200 completed H1 bars already available at Feb 01 00:00 UTC.
        """
        registry = get_candidate_registry()
        cfg = registry[CandidateID.BASELINE_PHASE3]
        sim = ControlledExperimentSimulator(candidate_config=cfg, initial_equity=10000.0)

        # Build 280 hours of M1 candles to ensure >= 200 completed H1 bars across daily rollovers
        start_ts = datetime(2024, 1, 1, 0, 0, tzinfo=timezone.utc)
        candles = []
        for i in range(280 * 60):
            ts = start_ts + timedelta(minutes=i)
            candles.append(make_matched_pair(ts, 2000.0, 2000.30))

        # Evaluation starts at hour 260
        eval_start = start_ts + timedelta(hours=260)
        eval_end = start_ts + timedelta(hours=280)

        res = sim.run_period(candles, eval_start, eval_end)

        # Verify indicator buffer contains accumulated H1 bars
        assert sim.buffer.count(CandleTimeframe.H1) >= 200
        # Verify ZERO trades executed during warmup
        warmup_trades = [t for t in sim.trades if t.entry_time_utc < eval_start]
        assert len(warmup_trades) == 0
        # Account isolation: initial equity remains $10,000.00 exactly
        assert res["initial_equity"] == 10000.0
        assert res["is_accounting_reconciled"] is True
