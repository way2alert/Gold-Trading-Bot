"""
State, Positions, Circuit Breakers & Audit Log Routes.
Project: XAUUSD AI TRADER v2.1 (Sub-Phase 6.2)

INVARIANTS:
1. Purely observational / read-only endpoints.
2. Direct integration with existing SQLite persistence and repository models.
3. Fail-closed: Returns 500 on database failure without leaking sensitive internals.
"""
from datetime import datetime, timezone
from typing import Optional
from fastapi import APIRouter, Depends, Query, HTTPException, status

from backend.core.logger import logger
from backend.storage.models import PositionStatus
from backend.api.dependencies import SystemStateContainer, get_system_container

router = APIRouter(prefix="/api", tags=["State & Inspection"])


@router.get("/state")
async def get_system_state(
    container: SystemStateContainer = Depends(get_system_container)
) -> dict:
    """
    Returns consolidated real-time trading system state:
    operational status, feed status, active position, daily quotas, and circuit breakers.
    """
    try:
        now_utc = datetime.now(timezone.utc)
        today_utc = now_utc.strftime("%Y-%m-%d")

        # 1. Circuit breakers check
        is_tripped, trip_reason = await container.circuit_breakers.is_tripped()

        # 2. Daily metrics ledger
        daily = await container.repo.get_or_create_daily_metrics(today_utc, starting_equity=10000.0)

        # 3. Active paper position
        active_pos = container.paper_broker.active_position
        if active_pos is None:
            active_pos = await container.repo.get_open_paper_position(container.spec.symbol)

        active_pos_dict = None
        if active_pos:
            active_pos_dict = {
                "position_id": active_pos.position_id,
                "symbol": active_pos.symbol,
                "direction": active_pos.direction,
                "lots": active_pos.lots,
                "entry_price": active_pos.entry_price,
                "sl_price": active_pos.sl_price,
                "tp_price": active_pos.tp_price,
                "commission": active_pos.commission,
                "swap": active_pos.swap,
                "opened_at_utc": active_pos.opened_at_utc.isoformat(),
                "status": active_pos.status.value,
                "is_simulation_only": active_pos.is_simulation_only
            }

        return {
            "status": "HALTED" if is_tripped or daily.is_halted else "HEALTHY",
            "mode": "PAPER_SIMULATION_ONLY",
            "symbol": container.spec.symbol,
            "broker_specifications": "UNVERIFIED",
            "is_simulation_only": True,
            "has_open_position": active_pos is not None,
            "active_position": active_pos_dict,
            "circuit_breakers_tripped": is_tripped,
            "circuit_breaker_summary": trip_reason,
            "daily_metrics": {
                "date_utc": daily.date_utc,
                "starting_equity": daily.starting_equity,
                "realized_pnl": daily.realized_pnl,
                "trades_count": daily.trades_count,
                "max_trades_limit": 3,
                "consecutive_losses": daily.consecutive_losses,
                "max_consecutive_losses_limit": 2,
                "peak_drawdown_pct": daily.peak_drawdown_pct,
                "max_daily_loss_pct": 1.5,
                "is_halted": daily.is_halted,
                "halt_reason": daily.halt_reason
            },
            "timestamp_utc": now_utc.isoformat()
        }
    except Exception as exc:
        logger.error(f"[StateAPI] Database error retrieving state: {exc}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve trading state from persistent storage."
        )


@router.get("/positions/active")
async def get_active_position(
    container: SystemStateContainer = Depends(get_system_container)
) -> dict:
    """Returns the currently open paper position, if any."""
    try:
        pos = container.paper_broker.active_position
        if pos is None:
            pos = await container.repo.get_open_paper_position(container.spec.symbol)

        if not pos:
            return {
                "has_active_position": False,
                "position": None
            }

        return {
            "has_active_position": True,
            "position": {
                "position_id": pos.position_id,
                "symbol": pos.symbol,
                "direction": pos.direction,
                "lots": pos.lots,
                "entry_price": pos.entry_price,
                "sl_price": pos.sl_price,
                "tp_price": pos.tp_price,
                "spread_at_open_points": pos.spread_at_open_points,
                "slippage_at_open_points": pos.slippage_at_open_points,
                "commission": pos.commission,
                "swap": pos.swap,
                "status": pos.status.value,
                "opened_at_utc": pos.opened_at_utc.isoformat(),
                "idempotency_key": pos.idempotency_key,
                "is_simulation_only": pos.is_simulation_only
            }
        }
    except Exception as exc:
        logger.error(f"[PositionsAPI] Database error retrieving active position: {exc}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to query active paper position."
        )


@router.get("/positions/history")
async def get_position_history(
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    container: SystemStateContainer = Depends(get_system_container)
) -> dict:
    """Returns historical closed paper positions with full friction accounting."""
    try:
        all_positions = await container.repo.get_all_positions()
        # Filter for closed positions
        closed = [p for p in all_positions if p.status == PositionStatus.CLOSED]
        total_count = len(closed)
        paged = closed[offset:offset + limit]

        return {
            "total_count": total_count,
            "limit": limit,
            "offset": offset,
            "positions": [
                {
                    "position_id": p.position_id,
                    "symbol": p.symbol,
                    "direction": p.direction,
                    "lots": p.lots,
                    "entry_price": p.entry_price,
                    "exit_price": p.exit_price,
                    "sl_price": p.sl_price,
                    "tp_price": p.tp_price,
                    "spread_points": p.spread_at_open_points,
                    "slippage_points": p.slippage_at_open_points,
                    "commission": p.commission,
                    "swap": p.swap,
                    "realized_pnl": p.realized_pnl,
                    "status": p.status.value,
                    "exit_reason": p.exit_reason.value if p.exit_reason else None,
                    "opened_at_utc": p.opened_at_utc.isoformat(),
                    "closed_at_utc": p.closed_at_utc.isoformat() if p.closed_at_utc else None,
                    "is_simulation_only": p.is_simulation_only
                }
                for p in paged
            ]
        }
    except Exception as exc:
        logger.error(f"[PositionsAPI] Database error retrieving historical positions: {exc}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to query historical positions."
        )


@router.get("/circuit-breakers")
async def get_circuit_breakers(
    container: SystemStateContainer = Depends(get_system_container)
) -> dict:
    """Returns the persistent status of all 7 system circuit breakers."""
    try:
        statuses = await container.circuit_breakers.get_all_statuses()
        any_tripped = any(b["is_tripped"] for b in statuses.values())
        return {
            "any_tripped": any_tripped,
            "total_breakers": len(statuses),
            "circuit_breakers": statuses,
            "timestamp_utc": datetime.now(timezone.utc).isoformat()
        }
    except Exception as exc:
        logger.error(f"[CircuitBreakersAPI] Database error querying circuit breakers: {exc}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to query circuit breaker states."
        )


@router.get("/audit-logs")
async def get_audit_logs(
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    category: Optional[str] = Query(default=None),
    container: SystemStateContainer = Depends(get_system_container)
) -> dict:
    """Returns paginated audit log events from persistent SQLite storage."""
    try:
        logs = await container.repo.get_audit_logs(limit=limit, offset=offset, category=category)
        return {
            "limit": limit,
            "offset": offset,
            "category_filter": category,
            "count": len(logs),
            "events": logs
        }
    except Exception as exc:
        logger.error(f"[AuditLogsAPI] Database error querying audit logs: {exc}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to query audit logs from database."
        )
