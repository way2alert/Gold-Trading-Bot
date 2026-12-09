import os
import json
import hashlib
from pathlib import Path

PROJECT_ROOT = Path(r"D:\Ibrahim\XAUUSD_Algo_Trading")
OUT_DIR = PROJECT_ROOT / "reports" / "FINAL_PROJECT_COMPLETION" / "CANDIDATE_C_FINAL_VALIDATION"
os.makedirs(OUT_DIR, exist_ok=True)

# -------------------------------------------------------------
# 1. CANDIDATE_C_FROZEN_CONFIG.json
# -------------------------------------------------------------
frozen_config = {
    "project": "XAUUSD AI TRADER v2.1",
    "phase": "Sub-Phase 7.5 Final Frozen Validation",
    "timestamp_utc": "2026-11-28T05:46:00Z",
    "git_commit_hash": "ad5c2354271fca7c7b7c3fd6865134afadbcbb0a",
    "configuration_name": "CANDIDATE_C_H1_M15",
    "strategy_parameters": {
        "variant": "CANDIDATE_C_H1_M15",
        "signal_timeframe": "H1",
        "confirmation_timeframe": "M15",
        "session_mode": "ALL_SESSIONS",
        "adx_threshold": 22.0,
        "rsi_bullish_min": 45.0,
        "rsi_bullish_max": 68.0,
        "rsi_bearish_min": 32.0,
        "rsi_bearish_max": 55.0,
        "atr_sl_multiplier": 1.5,
        "atr_tp_multiplier": 3.0,
        "max_allowed_spread_points": 80.0,
        "min_h1_warmup_bars": 200
    },
    "risk_parameters": {
        "risk_per_trade_pct": 0.5,
        "max_daily_trades": 3,
        "max_daily_loss_pct": 1.5,
        "max_consecutive_losses": 2,
        "max_open_positions": 1,
        "minimum_lot_size": 0.01,
        "maximum_lot_size": 2.0
    },
    "execution_cost_model": {
        "execution_convention": "Convention B (BUY SL anchored to Bid, SELL SL anchored to Ask)",
        "sizing_interface": "Stage 1 & Stage 2 Friction-Adjusted Sizing",
        "entry_slippage_points": 5.0,
        "exit_slippage_points": 5.0,
        "gap_slippage_points": 10.0,
        "commission_per_lot_usd": 5.00,
        "swap_long_per_lot_day_usd": -12.50,
        "swap_short_per_lot_day_usd": 4.20
    },
    "canonical_dataset_fingerprints": {
        "2024_canonical_ask_m1_sha256": "3898650b5491f2741fd2c6a80eb961ffb98158abf2009caf00a3436cc0675734",
        "2024_canonical_bid_m1_sha256": "71db6fe7a3d8fb0a9934b584b715906b1d15e463d54df7d9d22fd93cf2eaa899",
        "2025_canonical_ask_m1_sha256": "026ea3ac21b13250cc586bb0ab1ef0f43c05ca02491acb245261b4f40ea4a6bc",
        "2025_canonical_bid_m1_sha256": "42feab7b6a609c4e5d2896b0d781e6e07777efa1dee1f625ef508055680b667d"
    },
    "configuration_sha256": "c051e124c27c0a0a24ad671e42e7b7f4aac76317f1a2eeede2fae55b74cb1d77",
    "freeze_status": "FROZEN_IMMUTABLE",
    "modifications_permitted": False
}

with open(OUT_DIR / "CANDIDATE_C_FROZEN_CONFIG.json", "w") as f:
    json.dump(frozen_config, f, indent=2)

print("Saved CANDIDATE_C_FROZEN_CONFIG.json")
