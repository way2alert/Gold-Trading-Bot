"""
Strictly Read-Only Daily 60-Day Observation Campaign Monitor CLI.
Project: XAUUSD AI TRADER v2.1
Mode: STRICTLY READ-ONLY (?mode=ro SQLite + snapshot JSON read)

Usage in PowerShell:
  .\\.venv\\Scripts\\python.exe scripts\\check_60d_status.py
  .\\.venv\\Scripts\\python.exe scripts\\check_60d_status.py --watch 30
  .\\.venv\\Scripts\\python.exe scripts\\check_60d_status.py --json
"""
import argparse
import json
import os
import sqlite3
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.api.routes.analytics import _estimate_completion_date_utc, _read_external_daemon_snapshot
from backend.observation.models import ObservationConfig


def _fmt_ist(iso_utc: Optional[str]) -> str:
    if not iso_utc:
        return "--"
    try:
        dt = datetime.fromisoformat(str(iso_utc).replace("Z", "+00:00"))
        ist = dt.astimezone(timezone(timedelta(hours=5, minutes=30)))
        return ist.strftime("%Y-%m-%d %H:%M:%S IST")
    except Exception:
        return str(iso_utc)


def _ascii_bar(pct: float, width: int = 30) -> str:
    clamped = max(0.0, min(100.0, pct))
    filled = int(round((clamped / 100.0) * width))
    return "[" + ("#" * filled) + ("-" * (width - filled)) + f"] {clamped:5.1f}%"


def collect_60d_status(db_path: Path, cfg: Optional[ObservationConfig] = None) -> dict[str, Any]:
    """Collects full 60-day observation campaign snapshot strictly read-only."""
    obs_cfg = cfg or ObservationConfig(allow_mt5_readonly_feed=True)
    if not db_path.is_file():
        return {"error": f"Database not found: {db_path}", "db_path": str(db_path)}

    conn = sqlite3.connect(f"file:{db_path.resolve()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        meta_rows = conn.execute("SELECT key, value FROM observation_metadata").fetchall()
        metadata = {str(r["key"]): str(r["value"]) for r in meta_rows}

        daily_rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM observation_daily_audit ORDER BY observation_day_index ASC, calendar_date_utc ASC"
            ).fetchall()
        ]

        closed_pos = conn.execute(
            "SELECT COUNT(*) AS n, COALESCE(SUM(realized_pnl), 0.0) AS pnl "
            "FROM paper_positions WHERE status = 'CLOSED'"
        ).fetchone()
        open_pos = conn.execute(
            "SELECT position_id, direction, lots, entry_price, sl_price, tp_price, opened_at_utc "
            "FROM paper_positions WHERE status = 'OPEN'"
        ).fetchall()
        tripped = [
            dict(r)
            for r in conn.execute(
                "SELECT key, trip_reason FROM circuit_breaker_state WHERE is_tripped = 1"
            ).fetchall()
        ]
    finally:
        conn.close()

    ext = _read_external_daemon_snapshot(str(db_path))
    ext_public = {k: v for k, v in ext.items() if k != "raw"} if ext else None

    target_days = int(metadata.get("target_valid_days", obs_cfg.target_valid_days))
    valid_days = sum(1 for r in daily_rows if int(r.get("is_valid_for_60d_goal", 0)) == 1)
    remaining_days = max(0, target_days - valid_days)
    progress_pct = round((valid_days / target_days) * 100.0, 2) if target_days > 0 else 0.0
    eta_utc = _estimate_completion_date_utc(remaining_days)

    latest = daily_rows[-1] if daily_rows else {}
    obs_rt = (ext or {}).get("observation_runtime") or {}
    cal_date = latest.get("calendar_date_utc") or obs_rt.get("calendar_date_utc")
    day_idx = latest.get("observation_day_index") or obs_rt.get("observation_day_index", 0)

    quotes = int(latest.get("valid_quotes_count", 0) or 0)
    m1 = int(latest.get("m1_candles_count", 0) or 0)
    m15 = int(latest.get("m15_candles_count", 0) or 0)
    h1 = int(latest.get("h1_candles_count", 0) or 0)
    errs = int(latest.get("system_errors_count", 0) or 0)
    signals = int(latest.get("signals_generated", 0) or 0)
    accepted = int(latest.get("accepted_trades", 0) or 0)
    if obs_rt and cal_date and obs_rt.get("calendar_date_utc") == cal_date:
        quotes = max(quotes, int(obs_rt.get("valid_quotes_count", 0) or 0))
        m1 = max(m1, int(obs_rt.get("m1_candles_count", 0) or 0))
        m15 = max(m15, int(obs_rt.get("m15_candles_count", 0) or 0))
        h1 = max(h1, int(obs_rt.get("h1_candles_count", 0) or 0))
        errs = max(errs, int(obs_rt.get("system_errors_count", 0) or 0))
        signals = max(signals, int(obs_rt.get("signals_generated", 0) or 0))
        accepted = max(accepted, int(obs_rt.get("accepted_trades", 0) or 0))

    try:
        reasons = json.loads(latest.get("rejection_reasons_json") or "[]")
    except Exception:
        reasons = []

    return {
        "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "db_path": str(db_path),
        "campaign": {
            "start_date_utc": metadata.get("start_date_utc"),
            "valid_counter_started": metadata.get("valid_counter_started"),
            "feed_provenance": metadata.get("feed_provenance"),
            "valid_days": valid_days,
            "target_valid_days": target_days,
            "remaining_valid_days": remaining_days,
            "progress_pct": progress_pct,
            "estimated_completion_date_utc": eta_utc,
        },
        "daemon": ext_public,
        "today": {
            "calendar_date_utc": cal_date,
            "day_index": day_idx,
            "status": latest.get("status", "UNKNOWN"),
            "feed_status": (obs_rt.get("feed_status") if obs_rt else None) or latest.get("feed_status", "UNKNOWN"),
            "quotes": quotes,
            "quotes_required": obs_cfg.min_valid_quotes_per_day,
            "m1": m1,
            "m1_required": obs_cfg.min_m1_candles_per_day,
            "m15": m15,
            "h1": h1,
            "h1_required": obs_cfg.min_h1_candles_per_day,
            "errors": errs,
            "signals_generated": signals,
            "accepted_trades": accepted,
            "avg_spread_points": float(latest.get("avg_spread_points", 0.0) or 0.0),
            "max_spread_points": float(latest.get("max_spread_points", 0.0) or 0.0),
            "rejection_reasons": reasons,
        },
        "account": {
            "closed_trades": int(closed_pos["n"]) if closed_pos else 0,
            "realized_pnl": round(float(closed_pos["pnl"]), 2) if closed_pos else 0.0,
            "open_positions": [dict(r) for r in open_pos],
            "tripped_breakers": tripped,
        },
        "daily_rows": daily_rows,
    }


def render_report(data: dict[str, Any]) -> str:
    if "error" in data:
        return f"[ERROR] {data['error']}"

    c = data["campaign"]
    d = data.get("daemon") or {}
    t = data["today"]
    a = data["account"]

    lines: list[str] = []
    lines.append("=" * 88)
    lines.append("XAUUSD AI TRADER v2.1 - 60-DAY OBSERVATION CAMPAIGN MONITOR (READ-ONLY)")
    lines.append("=" * 88)
    lines.append(
        f"Campaign Progress : {_ascii_bar(c['progress_pct'])} | "
        f"{c['valid_days']} / {c['target_valid_days']} Valid Days "
        f"(Remaining: {c['remaining_valid_days']}d | ETA: {c['estimated_completion_date_utc']} UTC)"
    )
    lines.append(
        f"Start / Provenance: {c['start_date_utc']} | {c['feed_provenance']} | "
        f"Checked: {_fmt_ist(data['checked_at_utc'])}"
    )

    if d:
        if d.get("pid_alive"):
            alive_lbl = f"ALIVE (PID {d.get('pid')})"
        elif d.get("heartbeat_healthy"):
            alive_lbl = f"RUNNING (Heartbeat Fresh, PID {d.get('pid') or 'sandboxed'})"
        else:
            alive_lbl = f"STOPPED/STALE ({d.get('daemon_status')})"
        bid = d.get("last_valid_bid")
        ask = d.get("last_valid_ask")
        qa = f"{bid:.2f}/{ask:.2f}" if bid is not None and ask is not None else "--"
        lines.append(
            f"Live Daemon       : {alive_lbl} | Feed={d.get('feed_status')} | "
            f"XAUUSD={qa} ({d.get('last_spread_points', '--')} pts) | "
            f"QuoteAge={d.get('last_quote_age_ms', '--')}ms | SnapAge={d.get('snapshot_age_seconds', '--')}s"
        )
    else:
        lines.append("Live Daemon       : No lock/telemetry snapshot found.")

    lines.append("-" * 88)
    q_pct = min(100.0, (t["quotes"] / t["quotes_required"]) * 100.0) if t["quotes_required"] else 100.0
    m1_pct = min(100.0, (t["m1"] / t["m1_required"]) * 100.0) if t["m1_required"] else 100.0
    h1_pct = min(100.0, (t["h1"] / t["h1_required"]) * 100.0) if t["h1_required"] else 100.0
    lines.append(f"TODAY (Day {t['day_index']} - {t['calendar_date_utc']} UTC) [{t['status']} | {t['feed_status']}]")
    lines.append(f"  Valid Quotes    : {t['quotes']:>9,} / {t['quotes_required']:<6,} ({q_pct:5.1f}%) {'[PASS]' if t['quotes'] >= t['quotes_required'] else '[IN PROGRESS]'}")
    lines.append(f"  M1 Candles      : {t['m1']:>9,} / {t['m1_required']:<6,} ({m1_pct:5.1f}%) {'[PASS]' if t['m1'] >= t['m1_required'] else '[IN PROGRESS]'}")
    lines.append(f"  H1 Candles      : {t['h1']:>9,} / {t['h1_required']:<6,} ({h1_pct:5.1f}%) {'[PASS]' if t['h1'] >= t['h1_required'] else '[IN PROGRESS]'}")
    lines.append(
        f"  Errors & Spread : SystemErrors={t['errors']} {'[PASS]' if t['errors'] == 0 else '[FAIL]'} | "
        f"AvgSpread={t['avg_spread_points']:.1f} pts | MaxSpread={t['max_spread_points']:.1f} pts | "
        f"H1Eval={t['signals_generated']} Trades={t['accepted_trades']} | State={','.join(t['rejection_reasons']) or 'NONE'}"
    )
    lines.append(
        f"Paper Account     : ClosedTrades={a['closed_trades']} | RealizedPnL=${a['realized_pnl']:+.2f} | "
        f"OpenPos={len(a['open_positions'])} | TrippedBreakers={len(a['tripped_breakers'])}"
    )

    lines.append("-" * 88)
    lines.append(
        f"{'Date UTC':<12} {'Day':>3} {'Status':<26} {'Valid':>5} {'Quotes':>9} "
        f"{'M1':>5} {'H1':>3} {'Sig/Tr':>7} {'Avg/MaxSp':>11} {'PnL':>8}"
    )
    for r in data["daily_rows"]:
        st = r["status"]
        v_str = "YES" if int(r["is_valid_for_60d_goal"]) == 1 else "NO"
        sig_tr = f"{r['signals_generated']}/{r['accepted_trades']}"
        sp_str = f"{float(r['avg_spread_points']):.1f}/{float(r['max_spread_points']):.0f}"
        pnl_str = f"${float(r['realized_pnl']):+.2f}"
        lines.append(
            f"{r['calendar_date_utc']:<12} {r['observation_day_index']:>3} {st:<26} {v_str:>5} "
            f"{int(r['valid_quotes_count']):>9,} {int(r['m1_candles_count']):>5} {int(r['h1_candles_count']):>3} "
            f"{sig_tr:>7} {sp_str:>11} {pnl_str:>8}"
        )
    lines.append("=" * 88)
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Read-only 60-day observation campaign monitor.")
    parser.add_argument("--db-path", default="data/paper_trading.db", help="Path to paper trading SQLite DB.")
    parser.add_argument("--json", action="store_true", help="Output raw JSON summary.")
    parser.add_argument("--watch", type=int, default=0, help="Refresh interval in seconds (0 = run once).")
    args = parser.parse_args()

    db_path = Path(args.db_path)
    if not db_path.is_absolute():
        db_path = PROJECT_ROOT / db_path

    while True:
        payload = collect_60d_status(db_path)
        if args.json:
            print(json.dumps(payload, indent=2, default=str))
            return
        if args.watch > 0:
            os.system("cls" if os.name == "nt" else "clear")
        print(render_report(payload))
        if args.watch <= 0:
            return
        time.sleep(max(2, args.watch))


if __name__ == "__main__":
    main()
