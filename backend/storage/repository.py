from typing import Optional, Any
from datetime import datetime, timezone
import json
import uuid
import aiosqlite

from backend.storage.database import DatabaseManager
from backend.storage.models import (
    PaperPositionRecord,
    PositionStatus,
    ExitReason,
    CircuitBreakerRecord,
    DailyMetricsRecord
)
from backend.core.logger import logger


class StorageRepository:
    """Data Access Repository for SQLite persistence."""
    def __init__(self, db: DatabaseManager):
        self.db = db

    # =========================================================================
    # Circuit Breaker Persistence
    # =========================================================================
    async def get_circuit_breaker(self, key: str) -> Optional[CircuitBreakerRecord]:
        async with self.db.connection.execute(
            "SELECT key, is_tripped, trip_reason, tripped_at_utc, requires_manual_reset FROM circuit_breaker_state WHERE key = ?",
            (key,)
        ) as cursor:
            row = await cursor.fetchone()
            if not row:
                return None
            tripped_at = datetime.fromisoformat(row["tripped_at_utc"]) if row["tripped_at_utc"] else None
            return CircuitBreakerRecord(
                key=row["key"],
                is_tripped=bool(row["is_tripped"]),
                trip_reason=row["trip_reason"],
                tripped_at_utc=tripped_at,
                requires_manual_reset=bool(row["requires_manual_reset"])
            )

    async def set_circuit_breaker(self, record: CircuitBreakerRecord) -> None:
        tripped_str = record.tripped_at_utc.isoformat() if record.tripped_at_utc else None
        await self.db.connection.execute(
            """
            INSERT INTO circuit_breaker_state (key, is_tripped, trip_reason, tripped_at_utc, requires_manual_reset)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET
                is_tripped = excluded.is_tripped,
                trip_reason = excluded.trip_reason,
                tripped_at_utc = excluded.tripped_at_utc,
                requires_manual_reset = excluded.requires_manual_reset
            """,
            (
                record.key,
                1 if record.is_tripped else 0,
                record.trip_reason,
                tripped_str,
                1 if record.requires_manual_reset else 0
            )
        )
        # Log event audit
        await self.db.connection.execute(
            """
            INSERT INTO circuit_breaker_events (event_id, key, action, reason, timestamp_utc)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                f"ev-{uuid.uuid4().hex[:8]}",
                record.key,
                "TRIP" if record.is_tripped else "RESET",
                record.trip_reason,
                tripped_str or datetime.now(timezone.utc).isoformat()
            )
        )
        await self.db.connection.commit()

    async def get_all_tripped_circuit_breakers(self) -> list[CircuitBreakerRecord]:
        async with self.db.connection.execute(
            "SELECT key, is_tripped, trip_reason, tripped_at_utc, requires_manual_reset FROM circuit_breaker_state WHERE is_tripped = 1"
        ) as cursor:
            rows = await cursor.fetchall()
            results = []
            for row in rows:
                tripped_at = datetime.fromisoformat(row["tripped_at_utc"]) if row["tripped_at_utc"] else None
                results.append(
                    CircuitBreakerRecord(
                        key=row["key"],
                        is_tripped=True,
                        trip_reason=row["trip_reason"],
                        tripped_at_utc=tripped_at,
                        requires_manual_reset=bool(row["requires_manual_reset"])
                    )
                )
            return results

    async def reset_circuit_breaker(self, key: str, reason: str = "Manual / Scheduled Reset") -> None:
        now_str = datetime.now(timezone.utc).isoformat()
        await self.db.connection.execute(
            "UPDATE circuit_breaker_state SET is_tripped = 0, trip_reason = NULL, tripped_at_utc = NULL WHERE key = ?",
            (key,)
        )
        await self.db.connection.execute(
            """
            INSERT INTO circuit_breaker_events (event_id, key, action, reason, timestamp_utc)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                f"ev-{uuid.uuid4().hex[:8]}",
                key,
                "RESET",
                reason,
                now_str
            )
        )
        await self.db.connection.commit()

    async def get_all_circuit_breaker_states(self) -> list[CircuitBreakerRecord]:
        """Retrieves all persisted circuit breaker records (both tripped and untripped)."""
        async with self.db.connection.execute(
            "SELECT key, is_tripped, trip_reason, tripped_at_utc, requires_manual_reset FROM circuit_breaker_state"
        ) as cursor:
            rows = await cursor.fetchall()
            results = []
            for row in rows:
                tripped_at = datetime.fromisoformat(row["tripped_at_utc"]) if row["tripped_at_utc"] else None
                results.append(
                    CircuitBreakerRecord(
                        key=row["key"],
                        is_tripped=bool(row["is_tripped"]),
                        trip_reason=row["trip_reason"],
                        tripped_at_utc=tripped_at,
                        requires_manual_reset=bool(row["requires_manual_reset"])
                    )
                )
            return results

    # =========================================================================
    # Atomic Emergency Halt Persistence (Sub-Phase 6.2)
    # =========================================================================
    async def persist_emergency_halt(
        self,
        reason: str,
        date_utc: str,
        starting_equity: float = 10000.0,
        tripped_at_utc: Optional[datetime] = None
    ) -> None:
        """
        Atomically persists MANUAL_EMERGENCY_STOP, circuit breaker audit event,
        and daily_metrics halt flag within a single explicit SQLite transaction.
        Rolls back immediately on any database error to guarantee fail-closed integrity.
        Preserves existing daily metrics (starting_equity, trades_count, etc.) on conflict.
        """
        now = tripped_at_utc or datetime.now(timezone.utc)
        now_iso = now.isoformat()
        cb_key = "MANUAL_EMERGENCY_STOP"
        trip_reason = f"Operator Emergency Halt: {reason}"
        event_id = f"ev-{uuid.uuid4().hex[:8]}"

        conn = self.db.connection
        try:
            # 1. Update/Insert circuit_breaker_state
            await conn.execute(
                """
                INSERT INTO circuit_breaker_state (key, is_tripped, trip_reason, tripped_at_utc, requires_manual_reset)
                VALUES (?, 1, ?, ?, 1)
                ON CONFLICT(key) DO UPDATE SET
                    is_tripped = 1,
                    trip_reason = excluded.trip_reason,
                    tripped_at_utc = excluded.tripped_at_utc,
                    requires_manual_reset = 1
                """,
                (cb_key, trip_reason, now_iso)
            )

            # 2. Insert into circuit_breaker_events
            await conn.execute(
                """
                INSERT INTO circuit_breaker_events (event_id, key, action, reason, timestamp_utc)
                VALUES (?, ?, 'TRIP', ?, ?)
                """,
                (event_id, cb_key, reason, now_iso)
            )

            # 3. Update/Insert daily_metrics (preserves existing daily metrics values)
            await conn.execute(
                """
                INSERT INTO daily_metrics (
                    date_utc, starting_equity, trades_count, consecutive_losses,
                    realized_pnl, peak_drawdown_pct, is_halted, halt_reason
                )
                VALUES (?, ?, 0, 0, 0.0, 0.0, 1, ?)
                ON CONFLICT(date_utc) DO UPDATE SET
                    is_halted = 1,
                    halt_reason = excluded.halt_reason
                """,
                (date_utc, starting_equity, reason)
            )

            # 4. Atomic Commit
            await conn.commit()
            logger.critical(
                f"[Repository] Atomic Emergency Halt Persisted: Breaker={cb_key}, "
                f"Date={date_utc}, Reason='{reason}'."
            )
        except Exception as exc:
            await conn.rollback()
            logger.critical(
                f"[Repository] Failed to atomically persist emergency halt. Rolled back. Error: {exc}"
            )
            raise

    # =========================================================================
    # Daily Metrics & Loss Ledger
    # =========================================================================
    async def get_compounded_starting_equity(
        self,
        date_utc: str,
        fallback_initial_equity: float = 10000.0,
    ) -> float:
        """Chains starting equity from the most recent prior UTC day's ending equity."""
        async with self.db.connection.execute(
            "SELECT starting_equity, realized_pnl FROM daily_metrics WHERE date_utc < ? ORDER BY date_utc DESC LIMIT 1",
            (date_utc,),
        ) as cursor:
            prev_row = await cursor.fetchone()
        if prev_row is not None:
            return round(float(prev_row["starting_equity"]) + float(prev_row["realized_pnl"]), 2)
        return float(fallback_initial_equity)

    async def get_or_create_daily_metrics(self, date_utc: str, starting_equity: float) -> DailyMetricsRecord:
        async with self.db.connection.execute(
            "SELECT date_utc, starting_equity, trades_count, consecutive_losses, realized_pnl, peak_drawdown_pct, is_halted, halt_reason FROM daily_metrics WHERE date_utc = ?",
            (date_utc,)
        ) as cursor:
            row = await cursor.fetchone()
            if row:
                return DailyMetricsRecord(
                    date_utc=row["date_utc"],
                    starting_equity=float(row["starting_equity"]),
                    trades_count=int(row["trades_count"]),
                    consecutive_losses=int(row["consecutive_losses"]),
                    realized_pnl=float(row["realized_pnl"]),
                    peak_drawdown_pct=float(row["peak_drawdown_pct"]),
                    is_halted=bool(row["is_halted"]),
                    halt_reason=row["halt_reason"]
                )

        # Create new record for today, compounding from prior day's ending equity when available
        compounded_eq = await self.get_compounded_starting_equity(date_utc, fallback_initial_equity=starting_equity)
        new_record = DailyMetricsRecord(date_utc=date_utc, starting_equity=compounded_eq)
        await self.save_daily_metrics(new_record)
        return new_record

    async def get_current_compounded_equity(
        self,
        date_utc: str,
        fallback_initial_equity: float,
    ) -> float:
        """Returns persisted compounded equity (starting_equity + realized_pnl), chaining across UTC rollovers."""
        metrics = await self.get_or_create_daily_metrics(date_utc, starting_equity=fallback_initial_equity)
        return round(metrics.starting_equity + metrics.realized_pnl, 2)

    async def save_daily_metrics(self, record: DailyMetricsRecord) -> None:
        await self.db.connection.execute(
            """
            INSERT INTO daily_metrics (date_utc, starting_equity, trades_count, consecutive_losses, realized_pnl, peak_drawdown_pct, is_halted, halt_reason)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(date_utc) DO UPDATE SET
                starting_equity = excluded.starting_equity,
                trades_count = excluded.trades_count,
                consecutive_losses = excluded.consecutive_losses,
                realized_pnl = excluded.realized_pnl,
                peak_drawdown_pct = excluded.peak_drawdown_pct,
                is_halted = excluded.is_halted,
                halt_reason = excluded.halt_reason
            """,
            (
                record.date_utc,
                record.starting_equity,
                record.trades_count,
                record.consecutive_losses,
                record.realized_pnl,
                record.peak_drawdown_pct,
                1 if record.is_halted else 0,
                record.halt_reason
            )
        )
        await self.db.connection.commit()

    async def increment_daily_trade_count(self, date_utc: str, starting_equity: float) -> DailyMetricsRecord:
        """
        Atomically increments the daily trade count upon order acceptance/fill.
        Guarantees that rejected orders do NOT increment the count, and
        the count persists across restarts.
        """
        compounded_eq = await self.get_compounded_starting_equity(date_utc, fallback_initial_equity=starting_equity)
        await self.db.connection.execute(
            """
            INSERT INTO daily_metrics (date_utc, starting_equity, trades_count, consecutive_losses, realized_pnl, peak_drawdown_pct, is_halted)
            VALUES (?, ?, 1, 0, 0.0, 0.0, 0)
            ON CONFLICT(date_utc) DO UPDATE SET
                trades_count = trades_count + 1
            """,
            (date_utc, compounded_eq)
        )
        await self.db.connection.commit()
        return await self.get_or_create_daily_metrics(date_utc, compounded_eq)

    # =========================================================================
    # Paper Positions Persistence
    # =========================================================================
    async def create_paper_position(self, pos: PaperPositionRecord) -> None:
        await self.db.connection.execute(
            """
            INSERT INTO paper_positions (
                position_id, symbol, direction, lots, entry_price, sl_price, tp_price,
                spread_at_open_points, slippage_at_open_points, commission, swap,
                status, opened_at_utc, idempotency_key, is_simulation_only,
                breakeven_trigger_distance, trail_distance, peak_favorable_price
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                pos.position_id,
                pos.symbol,
                pos.direction,
                pos.lots,
                pos.entry_price,
                pos.sl_price,
                pos.tp_price,
                pos.spread_at_open_points,
                pos.slippage_at_open_points,
                pos.commission,
                pos.swap,
                pos.status.value,
                pos.opened_at_utc.isoformat(),
                pos.idempotency_key,
                1 if pos.is_simulation_only else 0,
                pos.breakeven_trigger_distance,
                pos.trail_distance,
                pos.peak_favorable_price,
            )
        )
        await self.db.connection.commit()

    async def update_position_trailing_state(
        self,
        position_id: str,
        sl_price: float,
        peak_favorable_price: Optional[float],
    ) -> None:
        """Persists updated trailing SL and peak favorable price for an open position."""
        await self.db.connection.execute(
            """
            UPDATE paper_positions
            SET sl_price = ?, peak_favorable_price = ?
            WHERE position_id = ? AND status = ?
            """,
            (sl_price, peak_favorable_price, position_id, PositionStatus.OPEN.value),
        )
        await self.db.connection.commit()

    async def get_open_paper_position(self, symbol: str = "XAUUSD") -> Optional[PaperPositionRecord]:
        async with self.db.connection.execute(
            """
            SELECT position_id, symbol, direction, lots, entry_price, sl_price, tp_price,
                   spread_at_open_points, slippage_at_open_points, commission, swap,
                   status, opened_at_utc, closed_at_utc, exit_price, exit_reason, realized_pnl,
                   idempotency_key, is_simulation_only,
                   breakeven_trigger_distance, trail_distance, peak_favorable_price
            FROM paper_positions
            WHERE symbol = ? AND status = ?
            LIMIT 1
            """,
            (symbol, PositionStatus.OPEN.value)
        ) as cursor:
            row = await cursor.fetchone()
            if not row:
                return None
            return self._row_to_position(row)

    async def close_paper_position(
        self,
        position_id: str,
        exit_price: float,
        exit_reason: ExitReason,
        realized_pnl: float,
        closed_at_utc: datetime
    ) -> None:
        await self.db.connection.execute(
            """
            UPDATE paper_positions
            SET status = ?, exit_price = ?, exit_reason = ?, realized_pnl = ?, closed_at_utc = ?
            WHERE position_id = ?
            """,
            (
                PositionStatus.CLOSED.value,
                exit_price,
                exit_reason.value,
                realized_pnl,
                closed_at_utc.isoformat(),
                position_id
            )
        )
        await self.db.connection.commit()

    async def get_all_positions(self) -> list[PaperPositionRecord]:
        async with self.db.connection.execute(
            "SELECT * FROM paper_positions ORDER BY opened_at_utc DESC"
        ) as cursor:
            rows = await cursor.fetchall()
            return [self._row_to_position(r) for r in rows]

    async def has_idempotency_key(self, idempotency_key: str) -> bool:
        async with self.db.connection.execute(
            "SELECT 1 FROM paper_positions WHERE idempotency_key = ? LIMIT 1",
            (idempotency_key,)
        ) as cursor:
            row = await cursor.fetchone()
            return row is not None

    def _row_to_position(self, row: aiosqlite.Row) -> PaperPositionRecord:
        opened_at = datetime.fromisoformat(row["opened_at_utc"])
        closed_at = datetime.fromisoformat(row["closed_at_utc"]) if row["closed_at_utc"] else None
        exit_reason = ExitReason(row["exit_reason"]) if row["exit_reason"] else None
        return PaperPositionRecord(
            position_id=row["position_id"],
            symbol=row["symbol"],
            direction=row["direction"],
            lots=float(row["lots"]),
            entry_price=float(row["entry_price"]),
            sl_price=float(row["sl_price"]),
            tp_price=float(row["tp_price"]),
            spread_at_open_points=float(row["spread_at_open_points"]),
            slippage_at_open_points=float(row["slippage_at_open_points"]),
            commission=float(row["commission"]),
            swap=float(row["swap"]),
            status=PositionStatus(row["status"]),
            opened_at_utc=opened_at,
            closed_at_utc=closed_at,
            exit_price=float(row["exit_price"]) if row["exit_price"] is not None else None,
            exit_reason=exit_reason,
            realized_pnl=float(row["realized_pnl"]) if row["realized_pnl"] is not None else None,
            idempotency_key=row["idempotency_key"],
            is_simulation_only=bool(row["is_simulation_only"]),
            breakeven_trigger_distance=(
                float(row["breakeven_trigger_distance"])
                if "breakeven_trigger_distance" in row.keys() and row["breakeven_trigger_distance"] is not None
                else None
            ),
            trail_distance=(
                float(row["trail_distance"])
                if "trail_distance" in row.keys() and row["trail_distance"] is not None
                else None
            ),
            peak_favorable_price=(
                float(row["peak_favorable_price"])
                if "peak_favorable_price" in row.keys() and row["peak_favorable_price"] is not None
                else None
            ),
        )

    # =========================================================================
    # Audit Log Persistence & Retrieval
    # =========================================================================
    async def log_audit_event(
        self,
        category: str,
        action: str,
        severity: str,
        details: dict,
        event_id: Optional[str] = None,
        timestamp_utc: Optional[datetime] = None
    ) -> str:
        """Appends an immutable audit event to the SQLite audit log table."""
        eid = event_id or f"aud-{uuid.uuid4().hex[:12]}"
        ts = (timestamp_utc or datetime.now(timezone.utc)).isoformat()
        await self.db.connection.execute(
            """
            INSERT INTO audit_events (event_id, timestamp_utc, category, action, severity, details_json)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (eid, ts, category, action, severity, json.dumps(details))
        )
        await self.db.connection.commit()
        return eid

    async def get_audit_logs(
        self,
        limit: int = 50,
        offset: int = 0,
        category: Optional[str] = None
    ) -> list[dict]:
        """Queries historical audit events with optional category filter and pagination."""
        query = "SELECT event_id, timestamp_utc, category, action, severity, details_json FROM audit_events"
        params: list[object] = []
        if category:
            query += " WHERE category = ?"
            params.append(category)
        query += " ORDER BY timestamp_utc DESC LIMIT ? OFFSET ?"
        params.extend([limit, offset])

        async with self.db.connection.execute(query, tuple(params)) as cursor:
            rows = await cursor.fetchall()
            return [
                {
                    "event_id": r["event_id"],
                    "timestamp_utc": r["timestamp_utc"],
                    "category": r["category"],
                    "action": r["action"],
                    "severity": r["severity"],
                    "details": json.loads(r["details_json"])
                }
                for r in rows
            ]

    # =========================================================================
    # Signal Audit Log Persistence & Retrieval
    # =========================================================================
    async def save_signal_decision(self, decision: Any) -> None:
        """Persists a SignalDecision evaluation record to signal_audit_log."""
        payload_json = decision.model_dump_json() if hasattr(decision, "model_dump_json") else json.dumps(decision)
        ts_iso = decision.timestamp_utc.isoformat() if hasattr(decision.timestamp_utc, "isoformat") else str(decision.timestamp_utc)
        final_dir = decision.final_direction.value if hasattr(decision.final_direction, "value") else str(decision.final_direction)
        cand_dir = decision.candidate_direction.value if hasattr(decision.candidate_direction, "value") else str(decision.candidate_direction)
        await self.db.connection.execute(
            """
            INSERT OR REPLACE INTO signal_audit_log (
                decision_id, timestamp_utc, trace_id, symbol, final_direction, candidate_direction, payload_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                decision.decision_id,
                ts_iso,
                decision.trace_id,
                decision.symbol,
                final_dir,
                cand_dir,
                payload_json
            )
        )
        await self.db.connection.commit()

    async def get_signal_history(
        self,
        limit: int = 50,
        offset: int = 0
    ) -> list[dict]:
        """Queries evaluated Candidate C strategy signal decisions (newest first)."""
        async with self.db.connection.execute(
            """
            SELECT decision_id, timestamp_utc, trace_id, symbol, final_direction, candidate_direction, payload_json
            FROM signal_audit_log
            ORDER BY timestamp_utc DESC
            LIMIT ? OFFSET ?
            """,
            (limit, offset)
        ) as cursor:
            rows = await cursor.fetchall()
            results = []
            for r in rows:
                try:
                    payload = json.loads(r["payload_json"])
                except Exception:
                    payload = {}
                results.append({
                    "decision_id": r["decision_id"],
                    "timestamp_utc": r["timestamp_utc"],
                    "trace_id": r["trace_id"],
                    "symbol": r["symbol"],
                    "final_direction": r["final_direction"],
                    "candidate_direction": r["candidate_direction"],
                    "payload": payload,
                })
            return results
