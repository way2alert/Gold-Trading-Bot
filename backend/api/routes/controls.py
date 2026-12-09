"""
Authenticated Emergency Control & Circuit Breaker Reset Routes.
Project: XAUUSD AI TRADER v2.1 (Sub-Phase 6.2)

SAFETY INVARIANTS:
1. Emergency Halt persists state to SQLite FIRST before any position liquidation attempt.
2. If position liquidation fails, system REMAINS HALTED and reports the unresolved position.
3. Manual reset is restricted: NEVER allows clearing daily loss (1.5%), daily trades (3),
   feed disconnect, economic calendar blackout, or unverified specification protections.
4. Constant-time token verification via verify_control_auth dependency.
5. All control actions are recorded in immutable SQLite audit logs.
"""
from datetime import datetime, timezone
from typing import Optional
from pydantic import BaseModel, Field
from fastapi import APIRouter, Depends, HTTPException, status

from backend.core.logger import logger
from backend.storage.models import ExitReason
from backend.risk.circuit_breaker import CircuitBreakerType
from backend.telemetry.broadcaster import telemetry_broadcaster
from backend.telemetry.events import CircuitBreakerEvent, SystemAlertEvent
from backend.api.dependencies import (
    verify_control_auth,
    get_system_container,
    SystemStateContainer
)

router = APIRouter(prefix="/api/controls", tags=["Emergency Controls"])


class EmergencyHaltRequest(BaseModel):
    """Payload for manual emergency halt."""
    reason: str = Field(..., min_length=3, description="Operational justification for triggering emergency halt")
    force_close_position: Optional[bool] = Field(
        default=True,
        description="Deprecated parameter. Emergency Halt unconditionally mandates position liquidation."
    )


class ResetBreakerRequest(BaseModel):
    """Payload for authenticated manual circuit breaker reset."""
    breaker_type: str = Field(..., description="Target circuit breaker key to reset")
    reason: str = Field(..., min_length=5, description="Mandatory audit explanation for reset")


# Allowed breakers for manual reset
ALLOWED_MANUAL_RESETS = {
    CircuitBreakerType.MANUAL_EMERGENCY_STOP.value,
    CircuitBreakerType.CONSECUTIVE_LOSS_LIMIT.value,
}

# Explicitly forbidden breakers for manual reset
FORBIDDEN_MANUAL_RESETS = {
    CircuitBreakerType.DAILY_LOSS_LIMIT.value: "Daily drawdown limit (1.5%) is invariant and only resets on UTC day boundary.",
    CircuitBreakerType.MAX_DAILY_TRADES_LIMIT.value: "Max daily trades limit (3) is invariant and only resets on UTC day boundary.",
    CircuitBreakerType.MARKET_FEED_COMPROMISED.value: "Market feed breaker clears automatically when verified healthy market data resumes.",
    CircuitBreakerType.ECONOMIC_CALENDAR_COMPROMISED.value: "Economic calendar breaker clears automatically when news feed sync succeeds.",
    CircuitBreakerType.INVALID_INSTRUMENT_SPEC.value: "Instrument specification breaker cannot be reset while broker specifications are UNVERIFIED.",
}


@router.post("/emergency-halt")
async def trigger_emergency_halt(
    payload: EmergencyHaltRequest,
    auth: bool = Depends(verify_control_auth),
    container: SystemStateContainer = Depends(get_system_container)
) -> dict:
    """
    Emergency Halt Controller:
    1. Persists halt state in SQLite BEFORE attempting liquidation.
    2. Unconditionally liquidates active paper position if one exists.
    3. If liquidation fails or returns None, the system REMAINS HALTED and reports the unresolved position.
    4. Records the entire event in SQLite audit logs and broadcasts telemetry alert.
    """
    # Invariant Guard: Emergency Halt unconditionally mandates position liquidation.
    # Rejecting any attempt to bypass liquidation ensures safety invariants are maintained.
    if payload.force_close_position is False:
        logger.warning("[Security] Emergency halt rejected: Attempted to bypass mandatory liquidation.")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Safety Invariant Violation: Emergency Halt unconditionally mandates position liquidation. Skipping liquidation via force_close_position=False is strictly prohibited."
        )

    now_utc = datetime.now(timezone.utc)
    today_utc = now_utc.strftime("%Y-%m-%d")

    liquidation_attempted = False
    liquidation_successful = True
    closed_position_id: Optional[str] = None
    unresolved_position_id: Optional[str] = None
    liquidation_error: Optional[str] = None
    halt_message = "Emergency halt successfully engaged."

    # Step 1 & 2: Under shared execution lock, atomically persist halt and liquidate
    async with container.execution_lock:
        try:
            await container.repo.persist_emergency_halt(
                reason=payload.reason,
                date_utc=today_utc,
                tripped_at_utc=now_utc
            )
        except Exception as exc:
            logger.critical(f"[Control] Failed to persist emergency halt to database: {exc}")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Database failure persisting emergency halt: {exc}. Fail-closed policy enforced."
            )

        # Unconditionally attempt liquidation of active paper position if one exists
        open_pos = container.paper_broker.active_position
        if open_pos is None:
            open_pos = await container.repo.get_open_paper_position(container.spec.symbol)

        if open_pos:
            liquidation_attempted = True
            unresolved_position_id = open_pos.position_id
            try:
                close_result = await container.paper_broker.close_position_manually(
                    exit_reason=ExitReason.EMERGENCY_STOP,
                    lock_already_acquired=True
                )
                if close_result is not None:
                    closed_position_id = close_result.position_id
                    unresolved_position_id = None
                    liquidation_successful = True
                    halt_message = f"Emergency halt successfully engaged and active position {closed_position_id} liquidated."
                    logger.info(
                        f"[Control] Emergency liquidation successful: Closed position {closed_position_id}."
                    )
                else:
                    liquidation_successful = False
                    liquidation_error = "Close operation returned None (no open position found)."
                    halt_message = f"EMERGENCY HALT ACTIVE, but liquidation failed: {liquidation_error}. Position {unresolved_position_id} remains UNRESOLVED!"
                    logger.critical(
                        f"[Control] Emergency liquidation failed: {liquidation_error}. Position {open_pos.position_id} remains UNRESOLVED!"
                    )
            except Exception as exc:
                liquidation_successful = False
                liquidation_error = str(exc)
                halt_message = f"EMERGENCY HALT ACTIVE, but liquidation failed: {liquidation_error}. Position {unresolved_position_id} remains UNRESOLVED!"
                logger.critical(
                    f"[Control] Exception during emergency liquidation: {exc}. Position {open_pos.position_id} remains UNRESOLVED!"
                )
        else:
            liquidation_attempted = False
            liquidation_successful = True
            halt_message = "Emergency halt successfully engaged. No active position required liquidation."

    # Step 3: Record audit log in SQLite
    audit_severity = "CRITICAL" if (liquidation_attempted and not liquidation_successful) else "WARNING"
    audit_details = {
        "reason": payload.reason,
        "circuit_breaker": CircuitBreakerType.MANUAL_EMERGENCY_STOP.value,
        "liquidation_attempted": liquidation_attempted,
        "liquidation_successful": liquidation_successful,
        "closed_position_id": closed_position_id,
        "unresolved_position_id": unresolved_position_id,
        "liquidation_error": liquidation_error,
        "timestamp_utc": now_utc.isoformat()
    }
    await container.repo.log_audit_event(
        category="CONTROL",
        action="EMERGENCY_HALT",
        severity=audit_severity,
        details=audit_details
    )

    # Step 4: Broadcast telemetry alerts
    try:
        cb_event = CircuitBreakerEvent(
            breaker_name=CircuitBreakerType.MANUAL_EMERGENCY_STOP.value,
            is_tripped=True,
            reason=f"Operator Emergency Halt: {payload.reason}",
            auto_resets_on_utc_midnight=False
        )
        alert_event = SystemAlertEvent(
            severity=audit_severity,
            component="OperatorControl",
            message=f"EMERGENCY HALT TRIGGERED: {payload.reason}." + (
                f" WARNING: Liquidation failed for {unresolved_position_id}!" if unresolved_position_id else ""
            )
        )
        await telemetry_broadcaster.broadcast(cb_event)
        await telemetry_broadcaster.broadcast(alert_event)
    except Exception as exc:
        logger.warning(f"[Control] Failed to broadcast telemetry alert: {exc}")

    return {
        "status": "HALTED",
        "message": halt_message,
        "circuit_breaker": CircuitBreakerType.MANUAL_EMERGENCY_STOP.value,
        "is_tripped": True,
        "liquidation_attempted": liquidation_attempted,
        "liquidation_successful": liquidation_successful,
        "closed_position_id": closed_position_id,
        "unresolved_position_id": unresolved_position_id,
        "liquidation_error": liquidation_error,
        "timestamp_utc": now_utc.isoformat()
    }


@router.post("/reset-breaker")
async def reset_circuit_breaker(
    payload: ResetBreakerRequest,
    auth: bool = Depends(verify_control_auth),
    container: SystemStateContainer = Depends(get_system_container)
) -> dict:
    """
    Authenticated Manual Circuit Breaker Reset:
    1. Validates operator authentication.
    2. Strictly verifies that the requested breaker is permitted for manual reset.
    3. Blocks manual clearing of daily loss, trade count, feed health, news, or spec guards.
    4. Resets the authorized breaker in SQLite and records an audit log.
    """
    target = payload.breaker_type.strip()

    # Invariant Guard: Check forbidden breakers
    if target in FORBIDDEN_MANUAL_RESETS:
        prohibition_reason = FORBIDDEN_MANUAL_RESETS[target]
        logger.warning(
            f"[Control] Manual reset rejected for breaker [{target}]: {prohibition_reason}"
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Safety Invariant Violation: Breaker [{target}] cannot be manually reset. {prohibition_reason}"
        )

    # Invariant Guard: Must be explicitly recognized and allowed
    if target not in ALLOWED_MANUAL_RESETS:
        logger.warning(f"[Control] Manual reset rejected: Unknown breaker [{target}].")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid breaker [{target}]. Resettable breakers are: {list(ALLOWED_MANUAL_RESETS)}."
        )

    # Execute reset under shared execution lock
    try:
        async with container.execution_lock:
            cb_type = CircuitBreakerType(target)
            await container.circuit_breakers.reset(cb_type, reason=payload.reason)

            # If manual emergency stop is reset, also clear daily metrics halt flag
            if cb_type == CircuitBreakerType.MANUAL_EMERGENCY_STOP:
                now_utc = datetime.now(timezone.utc)
                today_utc = now_utc.strftime("%Y-%m-%d")
                daily = await container.repo.get_or_create_daily_metrics(today_utc, starting_equity=10000.0)
                if daily.is_halted:
                    daily.is_halted = False
                    daily.halt_reason = None
                    await container.repo.save_daily_metrics(daily)

        # Log audit event in SQLite
        await container.repo.log_audit_event(
            category="CONTROL",
            action="RESET_BREAKER",
            severity="INFO",
            details={
                "breaker_type": target,
                "reason": payload.reason,
                "timestamp_utc": datetime.now(timezone.utc).isoformat()
            }
        )

        # Broadcast telemetry update
        cb_event = CircuitBreakerEvent(
            breaker_name=target,
            is_tripped=False,
            reason=f"Operator Manual Reset: {payload.reason}"
        )
        await telemetry_broadcaster.broadcast(cb_event)

        return {
            "status": "RESET_SUCCESS",
            "breaker_type": target,
            "is_tripped": False,
            "reason": payload.reason,
            "timestamp_utc": datetime.now(timezone.utc).isoformat()
        }
    except Exception as exc:
        logger.error(f"[Control] Database error executing circuit breaker reset: {exc}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to reset circuit breaker in persistent storage: {exc}."
        )
