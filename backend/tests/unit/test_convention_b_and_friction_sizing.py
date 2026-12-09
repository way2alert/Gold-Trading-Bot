"""
Focused Unit Tests for Convention B and Friction-Adjusted Risk Sizing.
Sub-Phase 7.4 Implementation - Step 1.
Project: XAUUSD AI TRADER v2.1
"""
import pytest
from datetime import datetime, timezone

from backend.config.instrument_specs import InstrumentSpec
from backend.core.types import FeedStatus, CandleTimeframe
from backend.indicators.schemas import IndicatorSnapshot
from backend.strategy.schemas import SignalDirection
from backend.strategy.deterministic import DeterministicRuleEngine
from backend.risk.sizing import SimulationSizingModel
from backend.risk.schemas import SizingRejectionReason
from backend.storage.database import DatabaseManager
from backend.storage.repository import StorageRepository
from backend.risk.circuit_breaker import PersistentCircuitBreakerManager
from backend.risk.manager import RiskManager, RiskRejectionReason


def make_snapshot(
    timeframe: CandleTimeframe,
    close: float,
    ema_20: float = 2650.0,
    ema_50: float = 2640.0,
    ema_200: float = 2600.0,
    rsi_14: float = 55.0,
    macd_line: float = 1.5,
    macd_signal: float = 1.0,
    macd_hist: float = 0.5,
    atr_14: float = 2.0,
    adx_14: float = 28.0,
) -> IndicatorSnapshot:
    """Helper to create indicator snapshots."""
    return IndicatorSnapshot(
        symbol="XAUUSD",
        timeframe=timeframe,
        timestamp_utc=datetime(2026, 11, 23, 14, 0, 0, tzinfo=timezone.utc),
        close=close,
        ema_20=ema_20,
        ema_50=ema_50,
        ema_200=ema_200,
        rsi_14=rsi_14,
        macd_line=macd_line,
        macd_signal=macd_signal,
        macd_hist=macd_hist,
        atr_14=atr_14,
        adx_14=adx_14,
        candle_count=210,
        is_warmed_up=True
    )


@pytest.fixture
def xauusd_spec() -> InstrumentSpec:
    return InstrumentSpec(
        symbol="XAUUSD",
        contract_size=100.0,
        tick_size=0.01,
        tick_value=1.00,
        min_lot=0.01,
        max_lot=20.00,
        lot_step=0.01
    )


# -----------------------------------------------------------------------------
# 1. Strategy Convention B Tests
# -----------------------------------------------------------------------------

def test_convention_b_buy_stop_remains_bid_anchored():
    """Verify BUY setup stop loss remains strictly anchored to Bid close minus 1.5 * ATR."""
    h1 = make_snapshot(CandleTimeframe.H1, close=2680.0, ema_200=2620.0)
    m15 = make_snapshot(CandleTimeframe.M15, close=2675.0, ema_200=2640.0)
    m5 = make_snapshot(
        CandleTimeframe.M5,
        close=2650.0,
        ema_20=2648.0,
        ema_50=2640.0,
        rsi_14=58.0,
        macd_line=1.2,
        macd_signal=0.8,
        macd_hist=0.4,
        atr_14=2.0,
        adx_14=26.5
    )

    # Evaluate with 25 pt spread ($0.25)
    result = DeterministicRuleEngine.evaluate(
        h1, m15, m5,
        feed_status=FeedStatus.ONLINE,
        signal_spread_usd=0.25
    )

    assert result.candidate_direction == SignalDirection.BUY
    assert result.suggested_entry_price == 2650.0
    # BUY SL = Bid close - 1.5 * ATR = 2650.00 - 3.00 = 2647.00
    assert result.suggested_sl_price == 2647.00
    # BUY TP = Bid close + 3.0 * ATR = 2650.00 + 6.00 = 2656.00
    assert result.suggested_tp_price == 2656.00
    assert result.signal_spread_usd == 0.25


def test_convention_b_sell_stop_uses_ask_anchoring():
    """Verify SELL setup stop loss is strictly anchored to Ask close (Bid close + spread) + 1.5 * ATR."""
    h1 = make_snapshot(CandleTimeframe.H1, close=2600.0, ema_200=2650.0)
    m15 = make_snapshot(CandleTimeframe.M15, close=2610.0, ema_200=2640.0)
    m5 = make_snapshot(
        CandleTimeframe.M5,
        close=2650.0,
        ema_20=2640.0,
        ema_50=2645.0,
        rsi_14=42.0,
        macd_line=-1.2,
        macd_signal=-0.8,
        macd_hist=-0.4,
        atr_14=2.0,
        adx_14=30.0
    )

    # 1. With 25 pt spread ($0.25)
    result = DeterministicRuleEngine.evaluate(
        h1, m15, m5,
        feed_status=FeedStatus.ONLINE,
        signal_spread_usd=0.25
    )

    assert result.candidate_direction == SignalDirection.SELL
    assert result.suggested_entry_price == 2650.0
    # Convention B: Ask close = 2650.00 + 0.25 = 2650.25
    # SL = 2650.25 + 1.5 * 2.0 = 2653.25
    assert result.suggested_sl_price == 2653.25
    # TP remains Bid close - 3.0 * ATR = 2650.00 - 6.00 = 2644.00
    assert result.suggested_tp_price == 2644.00

    # 2. With explicit ask_close
    result_explicit = DeterministicRuleEngine.evaluate(
        h1, m15, m5,
        feed_status=FeedStatus.ONLINE,
        ask_close=2650.80
    )
    # SL = 2650.80 + 3.00 = 2653.80
    assert result_explicit.suggested_sl_price == 2653.80
    assert result_explicit.suggested_tp_price == 2644.00

    # 3. Backward compatibility (spread = 0.0)
    result_legacy = DeterministicRuleEngine.evaluate(
        h1, m15, m5,
        feed_status=FeedStatus.ONLINE,
        signal_spread_usd=0.0
    )
    assert result_legacy.suggested_sl_price == 2653.00


# -----------------------------------------------------------------------------
# 2. Friction-Adjusted Position Sizing Tests
# -----------------------------------------------------------------------------

def test_convention_b_buy_sell_friction_sizing_symmetry(xauusd_spec):
    """
    Verify exact cash loss and sizing symmetry between BUY and SELL under Convention B.
    Equity = $10,000, Risk = 0.5% ($50.00).
    Nominal stop = $3.00, Spread = $0.25, Dual slippage = $0.10, Commission = $5.00/lot.
    Price loss = $3.35 -> $335/lot + $5 commission = $340.00/lot.
    Quantized lots = floor(50 / 340 / 0.01) * 0.01 = 0.14 lots ($47.60 risk).
    """
    model = SimulationSizingModel(xauusd_spec)

    # BUY
    buy_res = model.calculate_friction_adjusted_lots(
        account_equity=10000.0,
        entry_price=2650.00,
        stop_loss_price=2647.00,
        direction="BUY",
        signal_spread_usd=0.25,
        entry_slippage_usd=0.05,
        exit_slippage_usd=0.05,
        commission_per_lot=5.00,
        risk_percentage=0.005
    )
    assert buy_res.is_approved is True
    assert buy_res.quantized_lots == 0.14
    # Effective cash risk: 0.14 * 340.0 = $47.60
    assert round(buy_res.quantized_lots * 340.0, 2) == 47.60

    # SELL (Convention B: SL = 2653.25)
    sell_res = model.calculate_friction_adjusted_lots(
        account_equity=10000.0,
        entry_price=2650.00,
        stop_loss_price=2653.25,
        direction="SELL",
        signal_spread_usd=0.25,
        entry_slippage_usd=0.05,
        exit_slippage_usd=0.05,
        commission_per_lot=5.00,
        risk_percentage=0.005
    )
    assert sell_res.is_approved is True
    assert sell_res.quantized_lots == 0.14
    assert round(sell_res.quantized_lots * 340.0, 2) == 47.60

    # Both must match exactly!
    assert buy_res.quantized_lots == sell_res.quantized_lots


def test_signal_spread_included_exactly_once(xauusd_spec):
    """
    CRITICAL INVARIANT: Spread must NOT be double-counted on SELL under Convention B.
    Entry = 2650.00, SL = 2653.25 (which already includes $0.25 spread).
    Total price risk must be $3.35 ($3.00 nom + $0.25 spread + $0.10 slip), NOT $3.60!
    """
    model = SimulationSizingModel(xauusd_spec)
    sell_res = model.calculate_friction_adjusted_lots(
        account_equity=10000.0,
        entry_price=2650.00,
        stop_loss_price=2653.25,
        direction="SELL",
        signal_spread_usd=0.25,
        entry_slippage_usd=0.05,
        exit_slippage_usd=0.05,
        commission_per_lot=5.00
    )
    # Total price loss per lot should be $335 + $5 = $340.00
    # If spread was double-counted: $3.00 + 0.25 + 0.25 + 0.10 = $3.60 -> $365/lot -> 50/365 = 0.13 lots.
    assert sell_res.quantized_lots == 0.14


def test_entry_gap_included_correctly(xauusd_spec):
    """
    Verify entry gap expands cash risk per lot and reduces position size.
    Base = $340.00/lot. With $0.15 adverse entry gap:
    Price loss = $3.35 + $0.15 = $3.50 -> $350 + $5 = $355.00/lot.
    50 / 355 = 0.1408 -> 0.14 lots ($49.70).
    """
    model = SimulationSizingModel(xauusd_spec)
    res = model.calculate_friction_adjusted_lots(
        account_equity=10000.0,
        entry_price=2650.00,
        stop_loss_price=2647.00,
        direction="BUY",
        signal_spread_usd=0.25,
        entry_gap_usd=0.15,
        entry_slippage_usd=0.05,
        exit_slippage_usd=0.05,
        commission_per_lot=5.00
    )
    assert res.is_approved is True
    assert res.quantized_lots == 0.14
    # Cash loss = 0.14 * 355.0 = $49.70 <= $50.00 budget
    assert round(res.quantized_lots * 355.0, 2) == 49.70


def test_slippage_and_commission_included_exactly_once(xauusd_spec):
    """Verify entry slippage, exit slippage, and commission are each included exactly once."""
    model = SimulationSizingModel(xauusd_spec)
    # Test with zero slippage and zero commission
    res_zero = model.calculate_friction_adjusted_lots(
        account_equity=10000.0,
        entry_price=2650.00,
        stop_loss_price=2647.00,
        direction="BUY",
        signal_spread_usd=0.25,
        entry_slippage_usd=0.0,
        exit_slippage_usd=0.0,
        commission_per_lot=0.0
    )
    # Price loss = 3.25 -> $325.00/lot. Lots = 50 / 325 = 0.15 lots.
    assert res_zero.quantized_lots == 0.15

    # Test with standard slippage (0.05 each) and commission ($5.00)
    res_std = model.calculate_friction_adjusted_lots(
        account_equity=10000.0,
        entry_price=2650.00,
        stop_loss_price=2647.00,
        direction="BUY",
        signal_spread_usd=0.25,
        entry_slippage_usd=0.05,
        exit_slippage_usd=0.05,
        commission_per_lot=5.00
    )
    # Price loss = 3.35 -> $335 + $5 = $340.00/lot. Lots = 0.14 lots.
    assert res_std.quantized_lots == 0.14


# -----------------------------------------------------------------------------
# 3. Stage 2 Risk Revalidation Tests
# -----------------------------------------------------------------------------

def test_stage2_revalidation_downsizes_on_adverse_movement(xauusd_spec):
    """
    CRITICAL REQUIREMENT: Stage 2 revalidation must downsize lots if adverse movement causes
    planned risk to exceed the 0.5% budget. Never increase position size!
    """
    model = SimulationSizingModel(xauusd_spec)
    initial_approved_lots = 0.14
    equity = 10000.0  # Budget = $50.00

    # Scenario: At T+1 open, price gapped adversely:
    # BUY SL = 2647.00. Normal entry was 2650.25.
    # Open jumps to Ask = 2651.00 (75 cent adverse jump!).
    # Entry fill = 2651.05. Exit fill = 2646.95.
    # Price loss = 4.10 -> $410 + $5 = $415.00/lot.
    # 0.14 * 415.0 = $58.10 > $50.00 budget!
    # Max allowed lots = floor(50 / 415) = 0.12 lots ($49.80).
    res = model.revalidate_risk_at_fill(
        account_equity=equity,
        direction="BUY",
        initial_approved_lots=initial_approved_lots,
        actual_entry_quote=2651.00,
        sl_price=2647.00,
        entry_slippage_usd=0.05,
        exit_slippage_usd=0.05,
        commission_per_lot=5.00
    )
    assert res.is_approved is True
    # Downsized from 0.14 to 0.12 lots
    assert res.quantized_lots == 0.12
    assert "downsized" in res.message.lower()


def test_stage2_revalidation_never_increases_position_size(xauusd_spec):
    """Verify Stage 2 never increases size even if entry price is favorable."""
    model = SimulationSizingModel(xauusd_spec)
    initial_approved_lots = 0.14
    equity = 10000.0

    # Favorable entry: Ask open = 2649.50 (lower price than signal time).
    # Cash loss drops to $265/lot. Budget allows 0.18 lots.
    # Invariant: NEVER increase size past initial_approved_lots!
    res = model.revalidate_risk_at_fill(
        account_equity=equity,
        direction="BUY",
        initial_approved_lots=initial_approved_lots,
        actual_entry_quote=2649.50,
        sl_price=2647.00,
        entry_slippage_usd=0.05,
        exit_slippage_usd=0.05,
        commission_per_lot=5.00
    )
    assert res.is_approved is True
    # Must remain capped at initial 0.14 lots
    assert res.quantized_lots == 0.14


def test_stage2_revalidation_rejects_when_min_lot_exceeds_budget(xauusd_spec):
    """Verify Stage 2 strictly rejects if downsized lots < min_lot (0.01)."""
    model = SimulationSizingModel(xauusd_spec)
    equity = 1000.0  # Risk budget = 0.5% = $5.00.
    initial_lots = 0.01

    # Massive gap: Ask open = 2655.00 vs SL 2647.00.
    # Price loss = $8.10 -> $815.00/lot.
    # Min lot 0.01 risks $8.15 > $5.00 budget!
    res = model.revalidate_risk_at_fill(
        account_equity=equity,
        direction="BUY",
        initial_approved_lots=initial_lots,
        actual_entry_quote=2655.00,
        sl_price=2647.00,
        entry_slippage_usd=0.05,
        exit_slippage_usd=0.05,
        commission_per_lot=5.00
    )
    assert res.is_approved is False
    assert res.rejection_reason == SizingRejectionReason.MIN_LOT_EXCEEDS_RISK_BUDGET
    assert "rejected" in res.message.lower()


# -----------------------------------------------------------------------------
# 4. Risk Manager Integration Tests
# -----------------------------------------------------------------------------

@pytest.fixture
async def full_risk_setup(tmp_path, xauusd_spec):
    db_file = str(tmp_path / "test_risk_manager.db")
    db = DatabaseManager(db_file)
    await db.connect()
    repo = StorageRepository(db)
    cb_manager = PersistentCircuitBreakerManager(repo)
    rm = RiskManager(
        repo=repo,
        circuit_breakers=cb_manager,
        spec=xauusd_spec,
        max_risk_pct_per_trade=0.005,
        max_daily_loss_pct=0.015,
        max_daily_trades=3,
        max_consecutive_losses=2
    )
    yield rm, repo
    await db.disconnect()


@pytest.mark.asyncio
async def test_risk_manager_friction_sizing_approval(full_risk_setup):
    """Verify RiskManager applies friction sizing and produces approved result."""
    rm, _ = full_risk_setup
    result = await rm.validate_new_trade(
        account_equity=10000.0,
        direction="BUY",
        entry_price=2650.00,
        sl_price=2647.00,
        tp_price=2656.00,
        signal_spread_usd=0.25,
        entry_slippage_usd=0.05,
        exit_slippage_usd=0.05,
        commission_per_lot=5.00
    )
    assert result.is_approved is True
    assert result.approved_lots == 0.14


@pytest.mark.asyncio
async def test_risk_manager_pre_fill_revalidation_integration(full_risk_setup):
    """Verify RiskManager.revalidate_pre_fill_risk executes correctly."""
    rm, _ = full_risk_setup
    res = rm.revalidate_pre_fill_risk(
        account_equity=10000.0,
        direction="BUY",
        initial_approved_lots=0.14,
        actual_entry_quote=2651.00,
        sl_price=2647.00,
        entry_slippage_usd=0.05,
        exit_slippage_usd=0.05,
        commission_per_lot=5.00
    )
    assert res.is_approved is True
    assert res.quantized_lots == 0.12
