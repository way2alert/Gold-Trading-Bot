"""
Trade Preview & Guarded Paper Trading Routes.
Project: XAUUSD AI TRADER v2.1 (Phase B3)
Mode: STRICT PAPER / SIMULATION ONLY

INVARIANTS & CONDITIONAL APPROVAL CONSTRAINTS:
1. Trade Preview uses ONLY trusted backend RiskManager, SimulationSizingModel, and FeedMonitor.
2. Manual Paper BUY/SELL is ENABLED ONLY in physically isolated PAPER SANDBOX mode
   (data/paper_sandbox.db) — NEVER contaminates Candidate C observation or paper_trading.db.
3. All manual sandbox orders pass FeedMonitor, spread gate (<=80 pts), RiskManager,
   ExecutionBridge, and PaperBroker with full duplicate idempotency protection.
4. Manual Position Close uses existing PaperBroker.close_position_manually under execution_lock.
5. Zero live brokers, real-money execution, or Strategy/Risk parameter overrides.
"""
from datetime import datetime, timezone
from typing import Any, Literal, Optional
from pydantic import BaseModel, Field
from fastapi import APIRouter, Depends, HTTPException, Query, status

from backend.core.logger import logger
from backend.core.types import CandleTimeframe, FeedStatus
from backend.indicators.calculator import IndicatorCalculator
from backend.storage.models import ExitReason, PositionStatus
from backend.strategy.candidate_c_coordinator import CANDIDATE_C_FROZEN_CONFIG
from backend.strategy.schemas import SignalDecision, SignalDirection
from backend.telemetry.broadcaster import telemetry_broadcaster
from backend.telemetry.events import PositionUpdateEvent, TradeClosedEvent
from backend.api.dependencies import (
    SystemStateContainer,
    SandboxStateContainer,
    get_system_container,
    verify_control_auth,
)

router = APIRouter(prefix="/api", tags=["Paper Trading & Preview"])


class TradePreviewRequest(BaseModel):
    direction: Literal["BUY", "SELL"]
    sl_price: Optional[float] = Field(default=None, gt=0.0)
    tp_price: Optional[float] = Field(default=None, gt=0.0)
    mode: Literal["PAPER_SANDBOX", "PRIMARY_PREVIEW"] = "PAPER_SANDBOX"


class PaperOrderRequest(BaseModel):
    direction: Literal["BUY", "SELL"]
    sl_price: Optional[float] = Field(default=None, gt=0.0)
    tp_price: Optional[float] = Field(default=None, gt=0.0)
    idempotency_key: str = Field(..., min_length=6, max_length=128)
    confirmed: bool = Field(default=False)
    mode: str = Field(default="PAPER_SANDBOX")


class ClosePositionRequest(BaseModel):
    target_mode: Literal["PAPER_SANDBOX", "PRIMARY_PAPER"] = "PAPER_SANDBOX"
    confirmed: bool = Field(default=False)
    reason: str = Field(default="Manual operator close", min_length=3, max_length=200)


def _build_preview_prices(
    container: SystemStateContainer,
    direction: Literal["BUY", "SELL"],
    sl_price: Optional[float],
    tp_price: Optional[float],
) -> tuple[Optional[float], Optional[float], Optional[float], Optional[float], Optional[str]]:
    """
    Derives authoritative Convention B entry/SL/TP prices from live quote and H1 ATR14.
    Never fabricates quotes or ATR when unavailable.
    """
    fm = container.feed_monitor
    quote = fm.last_valid_quote if fm else None
    if quote is None or fm.status != FeedStatus.ONLINE or quote.is_stale:
        status_str = fm.status.value if fm else "DISCONNECTED"
        return None, None, None, None, f"Feed gate blocked preview: market feed status is {status_str} (requires ONLINE)."

    if quote.spread_points > fm.max_allowed_spread_points:
        return (
            None,
            None,
            None,
            None,
            f"Spread gate blocked preview: {quote.spread_points:.1f} pts exceeds {fm.max_allowed_spread_points:.1f} pts limit.",
        )

    # Entry follows frozen BUY@ASK / SELL@BID convention
    entry_price = round(quote.ask if direction == "BUY" else quote.bid, 2)

    snap_h1 = (
        IndicatorCalculator.compute_snapshot(container.candle_buffer, CandleTimeframe.H1, container.spec.symbol)
        if container.candle_buffer is not None
        else None
    )
    atr_h1 = snap_h1.atr_14 if (snap_h1 and snap_h1.atr_14 is not None) else None

    if sl_price is not None and tp_price is not None:
        return entry_price, round(sl_price, 2), round(tp_price, 2), atr_h1, None

    if atr_h1 is None or atr_h1 <= 0:
        return (
            entry_price,
            None,
            None,
            None,
            "H1 ATR14 unavailable (insufficient H1 bars for automatic Convention B SL/TP). Provide explicit SL & TP or wait for H1 bars.",
        )

    sl_dist = round(CANDIDATE_C_FROZEN_CONFIG.atr_sl_multiplier * atr_h1, 2)
    tp_dist = round(CANDIDATE_C_FROZEN_CONFIG.atr_tp_multiplier * atr_h1, 2)

    # Convention B anchoring: BUY SL anchored to Bid, SELL SL anchored to Ask
    if direction == "BUY":
        calc_sl = round(quote.bid - sl_dist, 2)
        calc_tp = round(quote.bid + tp_dist, 2)
    else:
        calc_sl = round(quote.ask + sl_dist, 2)
        calc_tp = round(quote.bid - tp_dist, 2)

    return entry_price, round(sl_price or calc_sl, 2), round(tp_price or calc_tp, 2), atr_h1, None


async def _evaluate_preview_internal(
    container: SystemStateContainer,
    target: Any,
    direction: Literal["BUY", "SELL"],
    sl_price: Optional[float],
    tp_price: Optional[float],
    mode_label: str,
) -> dict[str, Any]:
    now_utc = datetime.now(timezone.utc)
    today_utc = now_utc.strftime("%Y-%m-%d")
    fm = container.feed_monitor
    quote = fm.last_valid_quote if fm else None

    account_equity = await target.risk_manager.get_current_equity(now_utc)

    entry_px, calc_sl, calc_tp, atr_h1, precheck_err = _build_preview_prices(
        container, direction, sl_price, tp_price
    )

    if precheck_err or calc_sl is None or calc_tp is None or entry_px is None or quote is None:
        return {
            "mode": mode_label,
            "symbol": container.spec.symbol,
            "direction": direction,
            "entry_price": entry_px,
            "sl_price": calc_sl,
            "tp_price": calc_tp,
            "atr_h1": round(atr_h1, 2) if atr_h1 is not None else None,
            "position_size_lots": None,
            "estimated_monetary_risk_usd": None,
            "risk_percentage": None,
            "spread_points": quote.spread_points if quote else None,
            "spread_gate_passed": bool(quote and quote.spread_points <= (fm.max_allowed_spread_points if fm else 80.0)),
            "feed_status": fm.status.value if fm else "DISCONNECTED",
            "is_approved": False,
            "rejection_reason": "PRECHECK_FAILED",
            "message": precheck_err or "Market preconditions not met.",
            "timestamp_utc": now_utc.isoformat(),
        }

    assumptions = target.paper_broker.assumptions
    entry_slip_usd = round(assumptions.SIMULATION_SLIPPAGE_POINTS * container.spec.tick_size, 2)
    exit_slip_usd = round(
        getattr(assumptions, "SIMULATION_EXIT_SLIPPAGE_POINTS", assumptions.SIMULATION_SLIPPAGE_POINTS)
        * container.spec.tick_size,
        2,
    )
    nominal_stop_dist = round(
        (quote.bid - calc_sl) if direction == "BUY" else (calc_sl - quote.ask),
        4,
    )

    approval = await target.risk_manager.validate_new_trade(
        account_equity=account_equity,
        direction=direction,
        entry_price=entry_px,
        sl_price=calc_sl,
        tp_price=calc_tp,
        current_time_utc=now_utc,
        signal_spread_usd=max(0.0, float(quote.spread)),
        entry_slippage_usd=entry_slip_usd,
        exit_slippage_usd=exit_slip_usd,
        commission_per_lot=assumptions.SIMULATION_COMMISSION_PER_LOT,
        nominal_stop_distance_usd=nominal_stop_dist,
        entry_price_is_executable=True,
    )

    return {
        "mode": mode_label,
        "symbol": container.spec.symbol,
        "direction": direction,
        "account_equity": account_equity,
        "entry_price": entry_px,
        "sl_price": calc_sl,
        "tp_price": calc_tp,
        "atr_h1": round(atr_h1, 2) if atr_h1 is not None else None,
        "position_size_lots": approval.approved_lots,
        "estimated_monetary_risk_usd": round(approval.risk_capital_currency, 2) if approval.is_approved else None,
        "risk_percentage": round(approval.effective_risk_percentage, 3) if approval.is_approved else None,
        "max_allowed_risk_pct": 0.5,
        "spread_points": quote.spread_points,
        "spread_gate_passed": quote.spread_points <= (fm.max_allowed_spread_points if fm else 80.0),
        "feed_status": fm.status.value,
        "is_approved": approval.is_approved,
        "rejection_reason": approval.rejection_reason.value if approval.rejection_reason else None,
        "message": approval.message,
        "timestamp_utc": now_utc.isoformat(),
    }


@router.post("/trade/preview")
async def preview_paper_trade(
    payload: TradePreviewRequest,
    container: SystemStateContainer = Depends(get_system_container),
) -> dict[str, Any]:
    """
    Computes server-side Trade Preview strictly via RiskManager & SimulationSizingModel.
    Read-only; creates no orders and alters no risk/observation state.
    """
    if payload.mode == "PAPER_SANDBOX":
        if container.sandbox_container is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="PAPER SANDBOX container is not initialized.",
            )
        target: Any = container.sandbox_container
    else:
        target = container

    return await _evaluate_preview_internal(
        container=container,
        target=target,
        direction=payload.direction,
        sl_price=payload.sl_price,
        tp_price=payload.tp_price,
        mode_label=payload.mode,
    )


@router.post("/trade/paper-order", dependencies=[Depends(verify_control_auth)])
async def submit_sandbox_paper_order(
    payload: PaperOrderRequest,
    container: SystemStateContainer = Depends(get_system_container),
) -> dict[str, Any]:
    """
    Submits a guarded manual paper order STRICTLY inside isolated PAPER SANDBOX mode.
    NEVER touches primary observation database or Candidate C strategy evaluation.
    """
    if payload.mode != "PAPER_SANDBOX":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Safety Invariant Violation: Manual paper orders are permitted ONLY in isolated PAPER_SANDBOX mode.",
        )

    if not payload.confirmed:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Explicit operator confirmation (`confirmed=true`) is required before submitting a paper order.",
        )

    sb: Optional[SandboxStateContainer] = container.sandbox_container
    if sb is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="PAPER SANDBOX container is unavailable.",
        )

    fm = container.feed_monitor
    if fm is None or not fm.can_simulate_fills() or fm.last_valid_quote is None:
        status_val = fm.status.value if fm else "DISCONNECTED"
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Order rejected: Market feed status is {status_val} (must be ONLINE and fresh).",
        )

    quote = fm.last_valid_quote
    if quote.spread_points > fm.max_allowed_spread_points:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Spread gate rejected order: {quote.spread_points:.1f} pts exceeds {fm.max_allowed_spread_points:.1f} pts.",
        )

    # Duplicate submission prevention
    if await sb.repo.has_idempotency_key(payload.idempotency_key):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Duplicate submission rejected: idempotency_key '{payload.idempotency_key}' was already processed.",
        )

    entry_px, calc_sl, calc_tp, atr_h1, precheck_err = _build_preview_prices(
        container, payload.direction, payload.sl_price, payload.tp_price
    )
    if precheck_err or entry_px is None or calc_sl is None or calc_tp is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=precheck_err or "Unable to determine valid Entry/SL/TP levels.",
        )

    now_utc = datetime.now(timezone.utc)
    today_utc = now_utc.strftime("%Y-%m-%d")
    account_equity = await sb.risk_manager.get_current_equity(now_utc)

    direction_enum = SignalDirection(payload.direction)
    decision = SignalDecision(
        decision_id=f"sbx-{payload.idempotency_key[:16]}",
        timestamp_utc=now_utc,
        symbol=container.spec.symbol,
        final_direction=direction_enum,
        candidate_direction=direction_enum,
        feed_status=fm.status,
        suggested_entry_price=entry_px,
        suggested_sl_price=calc_sl,
        suggested_tp_price=calc_tp,
        atr_14_m5=atr_h1,
        idempotency_key=payload.idempotency_key,
    )

    result = await sb.execution_bridge.process_signal(
        decision=decision,
        current_quote=quote,
        account_equity=account_equity,
    )
    if result is None or not result.success:
        msg = result.message if result else "Order rejected by ExecutionBridge / RiskManager."
        await sb.repo.log_audit_event(
            category="SANDBOX_ORDER",
            action="MANUAL_ORDER_REJECTED",
            severity="WARNING",
            details={"direction": payload.direction, "reason": msg, "idempotency_key": payload.idempotency_key},
        )
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=msg)

    pos = result.position
    await sb.repo.log_audit_event(
        category="SANDBOX_ORDER",
        action="MANUAL_ORDER_FILLED",
        severity="INFO",
        details={
            "mode": "PAPER_SANDBOX",
            "position_id": pos.position_id if pos else None,
            "direction": payload.direction,
            "lots": pos.lots if pos else None,
            "fill_price": result.fill_price,
            "sl_price": calc_sl,
            "tp_price": calc_tp,
            "idempotency_key": payload.idempotency_key,
        },
    )

    return {
        "mode": "PAPER_SANDBOX",
        "success": True,
        "message": result.message,
        "fill_price": result.fill_price,
        "commission": result.commission,
        "is_simulation_only": True,
        "position": {
            "position_id": pos.position_id,
            "symbol": pos.symbol,
            "direction": pos.direction,
            "lots": pos.lots,
            "entry_price": pos.entry_price,
            "sl_price": pos.sl_price,
            "tp_price": pos.tp_price,
            "commission": pos.commission,
            "status": pos.status.value,
            "opened_at_utc": pos.opened_at_utc.isoformat(),
        } if pos else None,
    }


@router.post("/trade/close-position", dependencies=[Depends(verify_control_auth)])
async def close_paper_position(
    payload: ClosePositionRequest,
    container: SystemStateContainer = Depends(get_system_container),
) -> dict[str, Any]:
    """
    Safely closes the active open paper position via existing PaperBroker.close_position_manually
    under shared execution_lock.
    """
    if not payload.confirmed:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Explicit operator confirmation (`confirmed=true`) is required to close a paper position.",
        )

    if payload.target_mode == "PAPER_SANDBOX":
        if container.sandbox_container is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="PAPER SANDBOX container is not initialized.",
            )
        target: Any = container.sandbox_container
    else:
        target = container

    fm = container.feed_monitor
    async with target.execution_lock:
        open_pos = target.paper_broker.active_position
        if open_pos is None:
            open_pos = await target.repo.get_open_paper_position(container.spec.symbol)
        if open_pos is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"No open paper position found in {payload.target_mode}.",
            )

        # Sync latest valid market quote onto PaperBroker so exit valuation uses current BID/ASK
        if fm and fm.last_valid_quote is not None and fm.status == FeedStatus.ONLINE:
            target.paper_broker._last_quote = fm.last_valid_quote

        close_res = await target.paper_broker.close_position_manually(
            exit_reason=ExitReason.MANUAL_CLOSE,
            lock_already_acquired=True,
        )

    if close_res is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Failed to close position: PaperBroker returned None.",
        )

    await target.repo.log_audit_event(
        category="ORDER" if payload.target_mode == "PRIMARY_PAPER" else "SANDBOX_ORDER",
        action="MANUAL_CLOSE",
        severity="INFO",
        details={
            "mode": payload.target_mode,
            "position_id": close_res.position_id,
            "direction": close_res.direction,
            "exit_price": close_res.exit_price,
            "realized_pnl": close_res.realized_pnl,
            "reason": payload.reason,
        },
    )

    if payload.target_mode == "PRIMARY_PAPER":
        try:
            await telemetry_broadcaster.broadcast(
                TradeClosedEvent(
                    trade_id=close_res.position_id,
                    direction=close_res.direction,
                    entry_price=close_res.entry_price,
                    exit_price=close_res.exit_price,
                    lots=close_res.lots,
                    gross_pnl=close_res.gross_pnl,
                    total_friction=round(close_res.commission + abs(close_res.swap), 2),
                    net_pnl=close_res.realized_pnl,
                    exit_reason=close_res.exit_reason.value,
                    holding_duration_minutes=0.0,
                )
            )
            await telemetry_broadcaster.broadcast(PositionUpdateEvent(has_open_position=False))
        except Exception:
            pass

    return {
        "mode": payload.target_mode,
        "success": True,
        "position_id": close_res.position_id,
        "direction": close_res.direction,
        "lots": close_res.lots,
        "entry_price": close_res.entry_price,
        "exit_price": close_res.exit_price,
        "exit_reason": close_res.exit_reason.value,
        "gross_pnl": close_res.gross_pnl,
        "commission": close_res.commission,
        "realized_pnl": close_res.realized_pnl,
        "closed_at_utc": close_res.closed_at_utc.isoformat(),
        "is_simulation_only": True,
    }


@router.get("/sandbox/state")
async def get_sandbox_state(
    container: SystemStateContainer = Depends(get_system_container),
) -> dict[str, Any]:
    """Returns isolated PAPER SANDBOX state, active position, and trade history."""
    sb = container.sandbox_container
    if sb is None:
        return {"available": False, "mode": "PAPER_SANDBOX", "active_position": None, "history": []}

    now_utc = datetime.now(timezone.utc)
    today_utc = now_utc.strftime("%Y-%m-%d")
    daily = await sb.repo.get_or_create_daily_metrics(today_utc, starting_equity=10000.0)
    active = sb.paper_broker.active_position or await sb.repo.get_open_paper_position(container.spec.symbol)
    all_pos = await sb.repo.get_all_positions()
    closed = [p for p in all_pos if p.status == PositionStatus.CLOSED][:20]

    active_dict = None
    if active:
        active_dict = {
            "position_id": active.position_id,
            "symbol": active.symbol,
            "direction": active.direction,
            "lots": active.lots,
            "entry_price": active.entry_price,
            "sl_price": active.sl_price,
            "tp_price": active.tp_price,
            "commission": active.commission,
            "opened_at_utc": active.opened_at_utc.isoformat(),
            "status": active.status.value,
        }

    return {
        "available": True,
        "mode": "PAPER_SANDBOX",
        "isolated_db_path": sb.db_path,
        "equity": round(daily.starting_equity + daily.realized_pnl, 2),
        "daily_metrics": {
            "starting_equity": daily.starting_equity,
            "realized_pnl": daily.realized_pnl,
            "trades_count": daily.trades_count,
            "consecutive_losses": daily.consecutive_losses,
            "is_halted": daily.is_halted,
        },
        "active_position": active_dict,
        "closed_history": [
            {
                "position_id": p.position_id,
                "direction": p.direction,
                "lots": p.lots,
                "entry_price": p.entry_price,
                "exit_price": p.exit_price,
                "realized_pnl": p.realized_pnl,
                "exit_reason": p.exit_reason.value if p.exit_reason else None,
                "opened_at_utc": p.opened_at_utc.isoformat(),
                "closed_at_utc": p.closed_at_utc.isoformat() if p.closed_at_utc else None,
            }
            for p in closed
        ],
    }
