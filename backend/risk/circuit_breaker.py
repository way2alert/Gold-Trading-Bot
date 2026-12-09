from enum import Enum
from typing import Optional
from datetime import datetime, timezone
from backend.storage.models import CircuitBreakerRecord
from backend.storage.repository import StorageRepository
from backend.core.logger import logger


class CircuitBreakerType(str, Enum):
    """Categories of system safety circuit breakers."""
    DAILY_LOSS_LIMIT = "DAILY_LOSS_LIMIT"                     # 1.5% max daily drawdown reached
    CONSECUTIVE_LOSS_LIMIT = "CONSECUTIVE_LOSS_LIMIT"         # 2 consecutive losing trades reached
    MAX_DAILY_TRADES_LIMIT = "MAX_DAILY_TRADES_LIMIT"         # 3 trades per day reached
    MARKET_FEED_COMPROMISED = "MARKET_FEED_COMPROMISED"       # Data feed stale or disconnected
    ECONOMIC_CALENDAR_COMPROMISED = "ECONOMIC_CALENDAR_COMPROMISED" # Calendar offline or stale
    INVALID_INSTRUMENT_SPEC = "INVALID_INSTRUMENT_SPEC"       # Unverified or invalid instrument specifications
    MANUAL_EMERGENCY_STOP = "MANUAL_EMERGENCY_STOP"           # Operator kill switch


class PersistentCircuitBreakerManager:
    """
    Persistent Safety Circuit Breaker Manager.
    
    CRITICAL SAFETY GUARANTEES:
    1. Durability: All circuit breaker trips are immediately committed to persistent SQLite storage.
    2. Restart Immunity: Breaker states survive process termination and application crashes.
    3. Fail-Closed: When any critical circuit breaker is active, all new trade executions are blocked.
    """
    def __init__(self, repo: StorageRepository):
        self.repo = repo

    async def trip(
        self,
        breaker_type: CircuitBreakerType,
        reason: str,
        requires_manual_reset: Optional[bool] = None
    ) -> CircuitBreakerRecord:
        """Trips a circuit breaker and persists state immediately."""
        now_utc = datetime.now(timezone.utc)
        # MANUAL_EMERGENCY_STOP always requires manual reset
        if requires_manual_reset is None:
            requires_manual_reset = (breaker_type == CircuitBreakerType.MANUAL_EMERGENCY_STOP)

        record = CircuitBreakerRecord(
            key=breaker_type.value,
            is_tripped=True,
            trip_reason=reason,
            tripped_at_utc=now_utc,
            requires_manual_reset=requires_manual_reset
        )
        await self.repo.set_circuit_breaker(record)
        logger.critical(
            f"CIRCUIT BREAKER TRIPPED: [{breaker_type.value}]. Reason: {reason}. "
            f"Requires Manual Reset: {requires_manual_reset}."
        )
        return record

    async def is_tripped(self, breaker_type: Optional[CircuitBreakerType] = None) -> tuple[bool, Optional[str]]:
        """
        Checks if a specific circuit breaker is tripped, or if ANY breaker is tripped if breaker_type is None.
        Returns: (is_tripped, trip_reason)
        """
        if breaker_type is not None:
            record = await self.repo.get_circuit_breaker(breaker_type.value)
            if record and record.is_tripped:
                return True, record.trip_reason
            return False, None

        # Check all breakers
        tripped_list = await self.repo.get_all_tripped_circuit_breakers()
        if tripped_list:
            reasons = [f"[{b.key}]: {b.trip_reason}" for b in tripped_list]
            return True, " | ".join(reasons)
        return False, None

    async def get_all_statuses(self) -> dict[str, dict]:
        """
        Retrieves status dictionary for all known circuit breakers (both active and inactive).
        """
        persisted = {b.key: b for b in await self.repo.get_all_circuit_breaker_states()}
        statuses = {}
        for cb_type in CircuitBreakerType:
            record = persisted.get(cb_type.value)
            if record:
                statuses[cb_type.value] = {
                    "key": record.key,
                    "is_tripped": record.is_tripped,
                    "trip_reason": record.trip_reason,
                    "tripped_at_utc": record.tripped_at_utc.isoformat() if record.tripped_at_utc else None,
                    "requires_manual_reset": record.requires_manual_reset
                }
            else:
                statuses[cb_type.value] = {
                    "key": cb_type.value,
                    "is_tripped": False,
                    "trip_reason": None,
                    "tripped_at_utc": None,
                    "requires_manual_reset": (cb_type == CircuitBreakerType.MANUAL_EMERGENCY_STOP)
                }
        return statuses

    async def reset(self, breaker_type: CircuitBreakerType, reason: str = "Manual Reset") -> None:
        """Resets a specific circuit breaker and records audit log."""
        await self.repo.reset_circuit_breaker(breaker_type.value, reason=reason)
        logger.info(f"Circuit breaker [{breaker_type.value}] has been reset. Reason: {reason}")

    async def reset_daily_breakers_on_new_day(self, new_date_utc: str) -> list[str]:
        """
        Resets only calendar-day-scoped circuit breakers at the defined UTC day boundary.
        MANUAL_EMERGENCY_STOP and breakers requiring manual reset are NEVER cleared.
        """
        daily_scoped = [
            CircuitBreakerType.DAILY_LOSS_LIMIT.value,
            CircuitBreakerType.CONSECUTIVE_LOSS_LIMIT.value,
            CircuitBreakerType.MAX_DAILY_TRADES_LIMIT.value
        ]
        tripped = await self.repo.get_all_tripped_circuit_breakers()
        cleared = []
        for b in tripped:
            if b.key in daily_scoped and not b.requires_manual_reset:
                await self.repo.reset_circuit_breaker(b.key, reason=f"UTC day boundary rollover to {new_date_utc}")
                cleared.append(b.key)
                logger.info(f"UTC Day Boundary: Cleared daily circuit breaker [{b.key}] for date {new_date_utc}")
            elif b.requires_manual_reset:
                logger.warning(
                    f"UTC Day Boundary: Breaker [{b.key}] requires manual operator reset and remains ACTIVE."
                )
        return cleared

    async def reset_all(self, reason: str = "Manual Operator Reset All") -> None:
        """Clears all circuit breakers."""
        tripped = await self.repo.get_all_tripped_circuit_breakers()
        for b in tripped:
            await self.repo.reset_circuit_breaker(b.key, reason=reason)
        logger.info(f"All circuit breakers have been reset. Reason: {reason}")

    async def recover_on_boot(self) -> list[CircuitBreakerRecord]:
        """Loads and reports all tripped circuit breakers during startup."""
        tripped = await self.repo.get_all_tripped_circuit_breakers()
        if tripped:
            for b in tripped:
                logger.warning(
                    f"STARTUP RECOVERY: Circuit breaker [{b.key}] is ACTIVE from previous session. "
                    f"Tripped at: {b.tripped_at_utc}. Reason: {b.trip_reason}"
                )
        else:
            logger.info("STARTUP RECOVERY: All circuit breakers are clear.")
        return tripped
