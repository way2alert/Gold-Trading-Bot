"""
Unit tests for PaperPerformanceTracker.
Project: XAUUSD AI TRADER v2.1
Mode: STRICT PAPER / SIMULATION ONLY
"""
import pytest
from datetime import datetime, timezone, timedelta
from backend.storage.database import DatabaseManager
from backend.storage.repository import StorageRepository
from backend.storage.models import PaperPositionRecord, PositionStatus, ExitReason
from backend.reporting.paper_performance_tracker import PaperPerformanceTracker


@pytest.mark.asyncio
async def test_empty_database_report(tmp_path):
    test_db = str(tmp_path / "empty_paper.db")
    db = DatabaseManager(test_db)
    await db.connect()
    await db.disconnect()

    tracker = PaperPerformanceTracker(db_path=test_db, initial_equity=10000.0)
    report = await tracker.generate_report()

    assert report.total_trades == 0
    assert report.closed_trades == 0
    assert report.win_rate_pct == 0.0
    assert report.net_pnl == 0.0
    assert report.profit_factor == 0.0

    md = tracker.format_markdown(report)
    assert "CONSOLIDATED PAPER OBSERVATION PERFORMANCE REPORT" in md


@pytest.mark.asyncio
async def test_populated_performance_metrics(tmp_path):
    test_db = str(tmp_path / "populated_paper.db")
    db = DatabaseManager(test_db)
    await db.connect()
    repo = StorageRepository(db)

    base_time = datetime(2026, 11, 28, 9, 0, 0, tzinfo=timezone.utc)  # London session

    # Trade 1: BUY Win in London session (+150.0)
    pos1 = PaperPositionRecord(
        position_id="pos-1",
        symbol="XAUUSD",
        direction="BUY",
        lots=0.10,
        entry_price=2680.00,
        sl_price=2675.00,
        tp_price=2695.00,
        spread_at_open_points=25.0,
        slippage_at_open_points=5.0,
        commission=0.70,
        status=PositionStatus.CLOSED,
        opened_at_utc=base_time,
        closed_at_utc=base_time + timedelta(hours=2),
        exit_price=2695.00,
        exit_reason=ExitReason.TAKE_PROFIT,
        realized_pnl=150.00,
        idempotency_key="idemp-1"
    )
    await repo.create_paper_position(pos1)
    await repo.close_paper_position("pos-1", 2695.00, ExitReason.TAKE_PROFIT, 150.00, pos1.closed_at_utc)

    # Trade 2: SELL Loss in NY session (-50.0)
    ny_time = datetime(2026, 11, 28, 14, 0, 0, tzinfo=timezone.utc)  # NY session
    pos2 = PaperPositionRecord(
        position_id="pos-2",
        symbol="XAUUSD",
        direction="SELL",
        lots=0.10,
        entry_price=2690.00,
        sl_price=2695.00,
        tp_price=2680.00,
        spread_at_open_points=25.0,
        slippage_at_open_points=5.0,
        commission=0.70,
        status=PositionStatus.CLOSED,
        opened_at_utc=ny_time,
        closed_at_utc=ny_time + timedelta(hours=1),
        exit_price=2695.00,
        exit_reason=ExitReason.STOP_LOSS,
        realized_pnl=-50.00,
        idempotency_key="idemp-2"
    )
    await repo.create_paper_position(pos2)
    await repo.close_paper_position("pos-2", 2695.00, ExitReason.STOP_LOSS, -50.00, pos2.closed_at_utc)

    await db.disconnect()

    tracker = PaperPerformanceTracker(db_path=test_db, initial_equity=10000.0)
    report = await tracker.generate_report()

    assert report.total_trades == 2
    assert report.closed_trades == 2
    assert report.winning_trades == 1
    assert report.losing_trades == 1
    assert report.win_rate_pct == 50.0
    assert report.gross_profit == 150.00
    assert report.gross_loss == 50.00
    assert report.net_pnl == 100.00
    assert report.profit_factor == 3.00
    assert report.expectancy_per_trade == 50.00
    assert report.current_equity == 10100.00

    # Directional verification
    assert report.buy_trades == 1
    assert report.sell_trades == 1
    assert report.long_metrics.wins == 1
    assert report.short_metrics.losses == 1

    # Session verification
    assert report.london_session.trade_count == 1
    assert report.london_session.net_pnl == 150.00
    assert report.ny_session.trade_count == 1
    assert report.ny_session.net_pnl == -50.00

    md = tracker.format_markdown(report)
    assert "$10,100.00" in md
    assert "**Profit Factor:** `3.00`" in md
