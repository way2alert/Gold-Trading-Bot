import aiosqlite
from typing import Optional
from backend.core.logger import logger

DEFAULT_DB_PATH = "xauusd_trader_paper.db"

INIT_SQL = """
CREATE TABLE IF NOT EXISTS circuit_breaker_state (
    key TEXT PRIMARY KEY,
    is_tripped INTEGER NOT NULL DEFAULT 0,
    trip_reason TEXT,
    tripped_at_utc TEXT,
    requires_manual_reset INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS circuit_breaker_events (
    event_id TEXT PRIMARY KEY,
    key TEXT NOT NULL,
    action TEXT NOT NULL,  -- 'TRIP' or 'RESET'
    reason TEXT,
    timestamp_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS daily_metrics (
    date_utc TEXT PRIMARY KEY,
    starting_equity REAL NOT NULL,
    trades_count INTEGER NOT NULL DEFAULT 0,
    consecutive_losses INTEGER NOT NULL DEFAULT 0,
    realized_pnl REAL NOT NULL DEFAULT 0.0,
    peak_drawdown_pct REAL NOT NULL DEFAULT 0.0,
    is_halted INTEGER NOT NULL DEFAULT 0,
    halt_reason TEXT
);

CREATE TABLE IF NOT EXISTS paper_positions (
    position_id TEXT PRIMARY KEY,
    symbol TEXT NOT NULL,
    direction TEXT NOT NULL,
    lots REAL NOT NULL,
    entry_price REAL NOT NULL,
    sl_price REAL NOT NULL,
    tp_price REAL NOT NULL,
    spread_at_open_points REAL NOT NULL,
    slippage_at_open_points REAL NOT NULL,
    commission REAL NOT NULL,
    swap REAL NOT NULL DEFAULT 0.0,
    status TEXT NOT NULL,
    opened_at_utc TEXT NOT NULL,
    closed_at_utc TEXT,
    exit_price REAL,
    exit_reason TEXT,
    realized_pnl REAL,
    idempotency_key TEXT UNIQUE,
    is_simulation_only INTEGER NOT NULL DEFAULT 1,
    breakeven_trigger_distance REAL,
    trail_distance REAL,
    peak_favorable_price REAL
);

-- DATABASE-LEVEL CONCURRENCY CONSTRAINT:
-- Guarantees that at the database engine level, only ONE position per symbol can be in 'OPEN' status.
CREATE UNIQUE INDEX IF NOT EXISTS idx_single_open_position ON paper_positions (symbol) WHERE status = 'OPEN';

CREATE TABLE IF NOT EXISTS signal_audit_log (
    decision_id TEXT PRIMARY KEY,
    timestamp_utc TEXT NOT NULL,
    trace_id TEXT,
    symbol TEXT NOT NULL,
    final_direction TEXT NOT NULL,
    candidate_direction TEXT NOT NULL,
    payload_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_events (
    event_id TEXT PRIMARY KEY,
    timestamp_utc TEXT NOT NULL,
    category TEXT NOT NULL,
    action TEXT NOT NULL,
    severity TEXT NOT NULL,
    details_json TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_audit_events_ts ON audit_events (timestamp_utc DESC);
"""


class DatabaseManager:
    """
    Asynchronous SQLite Database Manager.
    Guarantees thread-safe, transactional persistence of circuit breaker flags,
    daily equity drawdowns, and paper positions.
    """
    def __init__(self, db_path: str = DEFAULT_DB_PATH):
        self.db_path = db_path
        self._conn: Optional[aiosqlite.Connection] = None

    async def connect(self) -> None:
        """Connects to SQLite database and applies schema migrations."""
        if self._conn is None:
            self._conn = await aiosqlite.connect(self.db_path)
            self._conn.row_factory = aiosqlite.Row
            await self._conn.execute("PRAGMA journal_mode = WAL;")
            await self._conn.execute("PRAGMA synchronous = NORMAL;")
            await self._conn.executescript(INIT_SQL)
            await self._ensure_position_trailing_columns()
            await self._conn.commit()
            logger.info(f"Database connected and schema initialized at {self.db_path}")

    async def _ensure_position_trailing_columns(self) -> None:
        """Idempotently migrates existing paper_positions tables with trailing-stop columns."""
        if self._conn is None:
            return
        async with self._conn.execute("PRAGMA table_info(paper_positions)") as cursor:
            cols = {row["name"] for row in await cursor.fetchall()}
        migrations = (
            ("breakeven_trigger_distance", "REAL"),
            ("trail_distance", "REAL"),
            ("peak_favorable_price", "REAL"),
        )
        for col_name, col_type in migrations:
            if col_name not in cols:
                await self._conn.execute(f"ALTER TABLE paper_positions ADD COLUMN {col_name} {col_type}")

    async def disconnect(self) -> None:
        """Closes the active database connection."""
        if self._conn is not None:
            await self._conn.close()
            self._conn = None
            logger.info("Database connection closed.")

    @property
    def connection(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("Database connection has not been initialized. Call connect() first.")
        return self._conn
