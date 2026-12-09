import sys
import time
from pathlib import Path
from datetime import datetime, timezone

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.core.logger import logger
from backend.core.types import CandleTimeframe
from backend.strategy.htf_schemas import HTFStrategyConfig, HTFStrategyVariant, HTFSessionFilterMode
from backend.backtesting.schemas import BacktestConfiguration, BacktestMode, TimestampConvention
from backend.backtesting.data_loader import HistoricalDataLoader
from backend.backtesting.htf_engine import HTFBacktestEngine

print("Loading 2024 data...")
t0 = time.time()
pairs_2024, summary_2024 = HistoricalDataLoader.load_bid_ask_pairs(
    bid_source=PROJECT_ROOT / "data/historical/dukascopy_archive/normalized_csv/annual/xauusd_m1_bid_20240101_20241231.csv",
    ask_source=PROJECT_ROOT / "data/historical/dukascopy_archive/normalized_csv/annual/xauusd_m1_ask_20240101_20241231.csv",
    symbol="XAUUSD",
    timeframe=CandleTimeframe.M1,
    timestamp_convention=TimestampConvention.START_OF_BAR,
    required_h1_warmup=200,
    dataset_identifier="XAUUSD_2024_CANONICAL"
)
t_load = time.time() - t0
print(f"Loaded {len(pairs_2024)} pairs in {t_load:.2f}s")

dt_eval_is = datetime(2024, 1, 15, 0, 0, tzinfo=timezone.utc)
dt_end_is = datetime(2024, 8, 31, 23, 59, tzinfo=timezone.utc)
pairs_is = [p for p in pairs_2024 if p.timestamp_utc <= dt_end_is]
print(f"In-sample pairs: {len(pairs_is)}")

cfg = BacktestConfiguration(
    mode=BacktestMode.HISTORICAL_STRATEGY,
    symbol="XAUUSD",
    initial_equity=10000.0,
    require_h1_warmup=True,
    min_h1_warmup_bars=200,
    max_allowed_spread_points=80.0,
    spread_points=30.0,
    entry_slippage_points=5.0,
    exit_slippage_points=5.0,
    gap_slippage_points=10.0,
    commission_per_lot=5.00,
    swap_long_per_lot_day=-12.50,
    swap_short_per_lot_day=4.20,
    risk_per_trade_pct=0.5,
    max_daily_trades=3,
    max_daily_loss_pct=1.5,
    max_consecutive_losses=2,
    use_gemini_filter=False
)

htf_cfg = HTFStrategyConfig(
    variant=HTFStrategyVariant.CANDIDATE_B_M15_H1,
    signal_timeframe=CandleTimeframe.M15,
    confirmation_timeframe=CandleTimeframe.H1,
    session_mode=HTFSessionFilterMode.ALL_SESSIONS
)

eng = HTFBacktestEngine(config=cfg, htf_config=htf_cfg)
t1 = time.time()
print("Starting Candidate B run...")
rep = eng.run(pairs_is, quality_report=summary_2024["bid_quality"], eval_start_utc=dt_eval_is)
t_run = time.time() - t1
print(f"Candidate B run completed in {t_run:.2f}s!")
print(f"Trades: {len(rep.trades)}, Net PnL: ${rep.metrics.net_pnl:.2f}, Final Equity: ${rep.metrics.final_equity:.2f}")
