"""
Account Summary, Performance Analytics, Risk Status, System Health, Logs & Config Routes.
Project: XAUUSD AI TRADER v2.1 (Phase B4)
Mode: STRICT PAPER / SIMULATION ONLY

INVARIANTS:
1. Read-only endpoints never mutate trading state, risk settings, or 0/60 observation records.
2. Strictly separates live paper simulation performance from frozen 2024/2025 historical backtests.
3. Never exposes API keys, secrets, or tokens in logs or configuration responses.
4. Distinguishes unavailable metrics (None) from zero values cleanly.
"""
import json
import os
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from backend.config.settings import settings, sync_windows_user_env, get_finnhub_api_key
from backend.config.simulation_assumptions import DEFAULT_SIMULATION_ASSUMPTIONS
from backend.core.logger import get_recent_logs, logger, redact_secrets
from backend.core.types import FeedStatus
from backend.daemon.lock import is_process_alive
from backend.reporting.paper_performance_tracker import PaperPerformanceTracker
from backend.reporting.statistical_evaluator import StatisticalEvaluator
from backend.reporting.decision_framework import StrategyDecisionFramework
from backend.observation.models import (
    ObservationConfig,
    ObservationDailySummary,
    ObservationLifecycleSummary,
)
from backend.observation.tracker import KNOWN_BULLION_HOLIDAYS, ObservationLifecycleTracker
from backend.storage.models import PositionStatus
from backend.strategy.candidate_c_coordinator import CANDIDATE_C_FROZEN_CONFIG
from backend.strategy.e4_d1_ema200_coordinator import (
    E4D1EMA200SignalCoordinator,
    FROZEN_E4_D1_EMA200_SPEC,
)
from backend.telemetry.broadcaster import telemetry_broadcaster
from backend.api.dependencies import SystemStateContainer, get_system_container

router = APIRouter(prefix="/api", tags=["Account, Analytics, Risk & Health"])


def _get_process_resource_usage() -> dict[str, Any]:
    """Safely collects current process memory & CPU without external dependencies."""
    memory_mb: Optional[float] = None
    cpu_seconds: Optional[float] = None
    try:
        cpu_seconds = round(time.process_time(), 2)
    except Exception:
        cpu_seconds = None

    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes

            class _PROCESS_MEMORY_COUNTERS(ctypes.Structure):
                _fields_ = [
                    ("cb", wintypes.DWORD),
                    ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            psapi = ctypes.WinDLL("psapi", use_last_error=True)
            kernel32.GetCurrentProcess.argtypes = []
            kernel32.GetCurrentProcess.restype = wintypes.HANDLE
            psapi.GetProcessMemoryInfo.argtypes = [
                wintypes.HANDLE,
                ctypes.POINTER(_PROCESS_MEMORY_COUNTERS),
                wintypes.DWORD,
            ]
            psapi.GetProcessMemoryInfo.restype = wintypes.BOOL

            counters = _PROCESS_MEMORY_COUNTERS()
            counters.cb = ctypes.sizeof(_PROCESS_MEMORY_COUNTERS)
            handle = kernel32.GetCurrentProcess()
            if psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
                memory_mb = round(counters.WorkingSetSize / (1024.0 * 1024.0), 2)
        except Exception:
            memory_mb = None

    return {
        "memory_mb": memory_mb,
        "cpu_seconds": cpu_seconds,
        "pid": os.getpid(),
    }


def _compute_unrealized_pnl(container: SystemStateContainer, pos: Any) -> tuple[Optional[float], str, Optional[float]]:
    """
    Computes mark-to-market unrealized P&L using frozen BUY@BID / SELL@ASK exit convention.
    Returns (unrealized_pnl, state, current_eval_price).
    """
    if pos is None:
        return 0.0, "NONE", None

    fm = container.feed_monitor
    quote = fm.last_valid_quote if fm else None
    if quote is None or fm.status != FeedStatus.ONLINE or quote.is_stale:
        return None, "UNAVAILABLE", None

    eval_price = quote.bid if pos.direction == "BUY" else quote.ask
    sign = 1.0 if pos.direction == "BUY" else -1.0
    delta = (eval_price - pos.entry_price) * sign
    ticks = delta / container.spec.tick_size
    gross = round(ticks * container.spec.tick_value * pos.lots, 2)
    net = round(gross - pos.commission - pos.swap, 2)
    return net, "ACTIVE", eval_price


@router.get("/account/summary")
async def get_account_summary(
    container: SystemStateContainer = Depends(get_system_container),
) -> dict[str, Any]:
    """
    Returns paper account balance, equity, available balance, realized/unrealized P&L,
    daily drawdown, and overall performance summary.
    """
    try:
        now_utc = datetime.now(timezone.utc)
        today_utc = now_utc.strftime("%Y-%m-%d")

        daily = await container.repo.get_or_create_daily_metrics(today_utc, starting_equity=10000.0)
        all_positions = await container.repo.get_all_positions()
        closed = [p for p in all_positions if p.status == PositionStatus.CLOSED and p.realized_pnl is not None]
        active_pos = container.paper_broker.active_position or await container.repo.get_open_paper_position(container.spec.symbol)

        initial_capital = 10000.0
        total_realized_pnl = round(sum(float(p.realized_pnl or 0.0) for p in closed), 2)
        balance = round(initial_capital + total_realized_pnl, 2)

        unrealized_pnl, unrealized_state, eval_price = _compute_unrealized_pnl(container, active_pos)
        equity = round(balance + (unrealized_pnl or 0.0), 2)
        available_balance = round(max(0.0, balance + min(0.0, unrealized_pnl or 0.0)), 2)

        daily_unrealized = unrealized_pnl if unrealized_pnl is not None else 0.0
        daily_pnl = round(daily.realized_pnl + daily_unrealized, 2)
        current_dd_usd = round(max(0.0, -daily_pnl), 2) if daily_pnl < 0 else 0.0
        current_dd_pct = round((current_dd_usd / daily.starting_equity) * 100.0, 2) if daily.starting_equity > 0 else 0.0

        wins = sum(1 for p in closed if (p.realized_pnl or 0.0) > 0)
        win_rate = round((wins / len(closed)) * 100.0, 2) if closed else 0.0
        return_pct = round(((equity - initial_capital) / initial_capital) * 100.0, 2)

        return {
            "mode": "PAPER_SIMULATION_ONLY",
            "starting_capital": initial_capital,
            "balance": balance,
            "equity": equity,
            "available_balance": available_balance,
            "realized_pnl": total_realized_pnl,
            "unrealized_pnl": unrealized_pnl,
            "unrealized_pnl_state": unrealized_state,
            "current_eval_price": eval_price,
            "daily_pnl": daily_pnl,
            "daily_realized_pnl": round(daily.realized_pnl, 2),
            "current_drawdown_usd": current_dd_usd,
            "current_drawdown_pct": max(current_dd_pct, round(daily.peak_drawdown_pct, 2)),
            "max_daily_loss_pct": 1.5,
            "return_pct": return_pct,
            "closed_trades": len(closed),
            "win_rate_pct": win_rate,
            "has_open_position": active_pos is not None,
            "timestamp_utc": now_utc.isoformat(),
        }
    except Exception as exc:
        logger.error(f"[AccountAPI] Database error generating account summary: {exc}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to compute paper account summary.",
        )


@router.get("/analytics/paper")
async def get_paper_analytics(
    container: SystemStateContainer = Depends(get_system_container),
) -> dict[str, Any]:
    """
    Computes live paper performance analytics strictly from SQLite paper_positions records.
    Clearly separated from historical backtest benchmarks.
    """
    try:
        tracker = PaperPerformanceTracker(db_path=container.db_path, initial_equity=10000.0)
        report = await tracker.generate_report()

        all_positions = await container.repo.get_all_positions()
        closed = [p for p in all_positions if p.status == PositionStatus.CLOSED and p.realized_pnl is not None]
        closed.sort(key=lambda x: x.closed_at_utc or x.opened_at_utc)

        running = 10000.0
        peak = 10000.0
        equity_curve = [{"trade_index": 0, "timestamp_utc": None, "equity": 10000.0, "drawdown_pct": 0.0}]
        for idx, p in enumerate(closed, start=1):
            running = round(running + float(p.realized_pnl or 0.0), 2)
            peak = max(peak, running)
            dd_pct = round(((peak - running) / peak) * 100.0, 2) if peak > 0 else 0.0
            equity_curve.append({
                "trade_index": idx,
                "timestamp_utc": (p.closed_at_utc or p.opened_at_utc).isoformat(),
                "equity": running,
                "drawdown_pct": dd_pct,
            })

        return {
            "data_category": "LIVE_PAPER_SIMULATION",
            "is_historical_backtest": False,
            "report": report.model_dump(mode="json"),
            "equity_curve": equity_curve,
        }
    except Exception as exc:
        logger.error(f"[AnalyticsAPI] Error computing paper analytics: {exc}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to compute paper analytics.",
        )


def _resolve_observation_config(container: SystemStateContainer) -> ObservationConfig:
    daemon_tracker = getattr(getattr(container, "daemon", None), "observation_tracker", None)
    if daemon_tracker is not None and getattr(daemon_tracker, "config", None) is not None:
        return daemon_tracker.config
    allow_mt5 = (
        (container.provider_name or "").strip().lower() == "mt5_readonly"
        or bool(getattr(settings, "ALLOW_MT5_OFFICIAL_OBSERVATION", False))
    )
    return ObservationConfig(allow_mt5_readonly_feed=allow_mt5)


async def _load_observation_readonly(
    container: SystemStateContainer,
    limit: int = 90,
) -> tuple[ObservationLifecycleSummary, list[ObservationDailySummary], dict[str, str]]:
    """
    Loads observation lifecycle summary, daily audit rows, and metadata strictly read-only.
    Never creates tables or mutates observation records on GET requests.
    """
    has_audit_table = False
    has_meta_table = False
    try:
        async with container.db.connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name IN ('observation_daily_audit', 'observation_metadata')"
        ) as cur:
            names = {str(r[0]) for r in await cur.fetchall()}
            has_audit_table = "observation_daily_audit" in names
            has_meta_table = "observation_metadata" in names
    except Exception:
        has_audit_table = False
        has_meta_table = False

    tracker = ObservationLifecycleTracker(
        db_path=container.db_path,
        config=_resolve_observation_config(container),
    )
    lifecycle = ObservationLifecycleSummary()
    records: list[ObservationDailySummary] = []
    metadata: dict[str, str] = {}

    if has_audit_table:
        lifecycle = await tracker.get_lifecycle_summary()
        records = await tracker.list_daily_summaries(limit=limit)
    if has_meta_table:
        metadata = await tracker.get_all_metadata()

    try:
        breakers = await container.circuit_breakers.get_all_statuses()
        lifecycle.active_circuit_breakers_count = sum(1 for b in breakers.values() if b.get("is_tripped"))
    except Exception:
        pass

    return lifecycle, records, metadata


def _read_external_daemon_snapshot(db_path: str) -> Optional[dict[str, Any]]:
    """Reads live telemetry snapshot JSON and daemon lock PID relative to db_path without mutations."""
    db_file = Path(db_path).resolve()
    tel_file = db_file.parent / "sifting_24h_telemetry.json"
    lock_file = db_file.with_suffix(".lock")

    pid: Optional[int] = None
    pid_alive = False
    if lock_file.is_file():
        try:
            lock_data = json.loads(lock_file.read_text(encoding="utf-8"))
            cand_pid = int(lock_data.get("pid", 0))
            if cand_pid > 0:
                pid = cand_pid
                pid_alive = is_process_alive(cand_pid)
        except Exception:
            pid = None
            pid_alive = False

    if not tel_file.is_file():
        if pid is None:
            return None
        return {"pid": pid, "pid_alive": pid_alive}

    try:
        raw = json.loads(tel_file.read_text(encoding="utf-8"))
    except Exception:
        return {"pid": pid, "pid_alive": pid_alive} if pid is not None else None

    snap_ts_str = raw.get("snapshot_timestamp_utc")
    age_sec: Optional[float] = None
    if snap_ts_str:
        try:
            snap_dt = datetime.fromisoformat(str(snap_ts_str).replace("Z", "+00:00"))
            age_sec = round(max(0.0, (datetime.now(timezone.utc) - snap_dt).total_seconds()), 1)
        except Exception:
            age_sec = None

    fm = raw.get("feed_monitor_telemetry") or {}
    obs_rt = raw.get("observation_runtime") or {}
    d_status = raw.get("daemon_status")
    hb_healthy = bool(pid_alive or (d_status == "RUNNING" and age_sec is not None and age_sec <= 120.0))
    return {
        "pid": pid,
        "pid_alive": pid_alive,
        "heartbeat_healthy": hb_healthy,
        "daemon_status": d_status,
        "snapshot_timestamp_utc": snap_ts_str,
        "snapshot_age_seconds": age_sec,
        "elapsed_seconds": raw.get("elapsed_seconds"),
        "m1_candles_accumulated": raw.get("m1_candles_accumulated"),
        "feed_status": fm.get("feed_status") or obs_rt.get("feed_status"),
        "last_valid_bid": fm.get("last_valid_bid"),
        "last_valid_ask": fm.get("last_valid_ask"),
        "last_spread_points": fm.get("last_spread_points"),
        "last_quote_age_ms": fm.get("last_quote_age_ms"),
        "last_heartbeat_timestamp_utc": fm.get("last_heartbeat_timestamp_utc"),
        "observation_runtime": obs_rt,
        "raw": raw,
    }


def _estimate_completion_date_utc(remaining_valid_days: int, from_date: Optional[date] = None) -> Optional[str]:
    """Estimates completion UTC date skipping Sat, Sun (<22:00 UTC), and bullion holidays."""
    if remaining_valid_days <= 0:
        return (from_date or datetime.now(timezone.utc).date()).isoformat()
    cur = (from_date or datetime.now(timezone.utc).date()) + timedelta(days=1)
    counted = 0
    guard = 0
    while counted < remaining_valid_days and guard < 400:
        d_str = cur.isoformat()
        if cur.weekday() < 5 and d_str not in KNOWN_BULLION_HOLIDAYS:
            counted += 1
        if counted < remaining_valid_days:
            cur += timedelta(days=1)
        guard += 1
    return cur.isoformat()


def _build_today_progress(
    records: list[ObservationDailySummary],
    obs_cfg: ObservationConfig,
    ext_snap: Optional[dict[str, Any]],
) -> dict[str, Any]:
    """Builds intraday qualification progress for the latest observation day against configured minimums."""
    latest = records[0] if records else None
    obs_rt = (ext_snap or {}).get("observation_runtime") or {}

    quotes = latest.valid_quotes_count if latest else 0
    m1 = latest.m1_candles_count if latest else 0
    m15 = latest.m15_candles_count if latest else 0
    h1 = latest.h1_candles_count if latest else 0
    errs = latest.system_errors_count if latest else 0
    avg_sp = latest.avg_spread_points if latest else 0.0
    max_sp = latest.max_spread_points if latest else 0.0
    signals = latest.signals_generated if latest else 0
    accepted = latest.accepted_trades if latest else 0
    rejected = latest.rejected_trades if latest else 0
    reasons = list(latest.rejection_reasons) if latest else []
    cal_date = latest.calendar_date_utc if latest else obs_rt.get("calendar_date_utc")
    day_idx = latest.observation_day_index if latest else obs_rt.get("observation_day_index", 0)
    day_status = latest.status.value if latest else "NOT_STARTED"
    feed_st = latest.feed_status if latest else (obs_rt.get("feed_status") or "UNKNOWN")
    data_src = latest.data_source if latest else (obs_rt.get("data_source") or "NONE")

    # Merge fresher external telemetry if it matches the latest UTC date
    if obs_rt and cal_date and obs_rt.get("calendar_date_utc") == cal_date:
        quotes = max(quotes, int(obs_rt.get("valid_quotes_count", 0) or 0))
        m1 = max(m1, int(obs_rt.get("m1_candles_count", 0) or 0))
        m15 = max(m15, int(obs_rt.get("m15_candles_count", 0) or 0))
        h1 = max(h1, int(obs_rt.get("h1_candles_count", 0) or 0))
        signals = max(signals, int(obs_rt.get("signals_generated", 0) or 0))
        accepted = max(accepted, int(obs_rt.get("accepted_trades", 0) or 0))
        rejected = max(rejected, int(obs_rt.get("rejected_trades", 0) or 0))
        errs = max(errs, int(obs_rt.get("system_errors_count", 0) or 0))
        if obs_rt.get("feed_status"):
            feed_st = str(obs_rt["feed_status"])

    q_req = obs_cfg.min_valid_quotes_per_day
    m1_req = obs_cfg.min_m1_candles_per_day
    h1_req = obs_cfg.min_h1_candles_per_day

    return {
        "calendar_date_utc": cal_date,
        "observation_day_index": day_idx,
        "status": day_status,
        "feed_status": feed_st,
        "data_source": data_src,
        "valid_quotes": {"count": quotes, "required": q_req, "met": quotes >= q_req, "pct": round(min(100.0, (quotes / q_req) * 100.0), 1) if q_req else 100.0},
        "m1_candles": {"count": m1, "required": m1_req, "met": m1 >= m1_req, "pct": round(min(100.0, (m1 / m1_req) * 100.0), 1) if m1_req else 100.0},
        "m15_candles": m15,
        "h1_candles": {"count": h1, "required": h1_req, "met": h1 >= h1_req, "pct": round(min(100.0, (h1 / h1_req) * 100.0), 1) if h1_req else 100.0},
        "system_errors_count": errs,
        "errors_zero_met": errs == 0,
        "avg_spread_points": round(float(avg_sp), 2),
        "max_spread_points": round(float(max_sp), 2),
        "signals_generated": signals,
        "accepted_trades": accepted,
        "rejected_trades": rejected,
        "rejection_reasons": reasons,
    }


@router.get("/observation/summary")
async def get_observation_summary(
    limit: int = Query(default=90, ge=1, le=365),
    container: SystemStateContainer = Depends(get_system_container),
) -> dict[str, Any]:
    """
    Returns read-only 60-day paper observation lifecycle summary, metadata,
    intraday qualification progress, ETA projection, and daily audit rows from SQLite.
    """
    try:
        lifecycle, records, metadata = await _load_observation_readonly(container, limit=limit)
        obs_cfg = _resolve_observation_config(container)
        ext_snap = _read_external_daemon_snapshot(container.db_path)
        today_progress = _build_today_progress(records, obs_cfg, ext_snap)
        ext_public = {k: v for k, v in ext_snap.items() if k != "raw"} if ext_snap else None
        policy_note = (
            "Official 60-day observation counting allows live_massive and audited MT5_READ_ONLY_TICK_FEED provenance; "
            "SIFTINGIO_INDICATIVE_SPOT and replay sources never increment valid_observation_days."
            if obs_cfg.allow_mt5_readonly_feed
            else (
                "Official 60-day observation counting permanently requires live_massive provenance; "
                "monitoring-only and replay sources never increment valid_observation_days."
            )
        )
        return {
            "read_only": True,
            "lifecycle": lifecycle.model_dump(mode="json"),
            "metadata": metadata,
            "total_records": len(records),
            "daily_records": [r.model_dump(mode="json") for r in records],
            "today_progress": today_progress,
            "campaign_projection": {
                "valid_days": lifecycle.valid_observation_days,
                "target_valid_days": lifecycle.target_valid_days,
                "remaining_valid_days": lifecycle.remaining_valid_days,
                "progress_percentage": lifecycle.progress_percentage,
                "estimated_completion_date_utc": _estimate_completion_date_utc(lifecycle.remaining_valid_days),
                "external_daemon": ext_public,
            },
            "policy_note": policy_note,
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        }
    except Exception as exc:
        logger.error(f"[ObservationAPI] Error reading observation summary: {exc}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve observation summary.",
        )


@router.get("/analytics/decision-report")
async def get_strategy_decision_report(
    container: SystemStateContainer = Depends(get_system_container),
) -> dict[str, Any]:
    """
    Evaluates Phase 9 StatisticalEvaluator and Phase 10 StrategyDecisionFramework (6 gates)
    strictly against live paper simulation records and 60-day observation state.
    """
    try:
        all_positions = await container.repo.get_all_positions()
        tracker = PaperPerformanceTracker(db_path=container.db_path, initial_equity=10000.0)
        perf_report = await tracker.generate_report()

        stat_eval = StatisticalEvaluator(positions=all_positions, initial_equity=10000.0)
        stat_report = stat_eval.evaluate()

        lifecycle, _, _ = await _load_observation_readonly(container, limit=365)
        lifecycle.active_circuit_breakers_count = len(perf_report.active_circuit_breakers)

        framework = StrategyDecisionFramework(
            lifecycle=lifecycle,
            performance=perf_report,
            statistical=stat_report,
        )
        decision = framework.evaluate()

        return {
            "read_only": True,
            "lifecycle": lifecycle.model_dump(mode="json"),
            "performance_summary": {
                "closed_trades": perf_report.closed_trades,
                "net_pnl": perf_report.net_pnl,
                "expectancy_per_trade": perf_report.expectancy_per_trade,
                "profit_factor": perf_report.profit_factor,
                "win_rate_pct": perf_report.win_rate_pct,
                "max_drawdown_pct": perf_report.max_drawdown_pct,
                "active_circuit_breakers": perf_report.active_circuit_breakers,
            },
            "statistical_evaluation": {
                "generated_at_utc": stat_report.generated_at_utc.isoformat(),
                "sample_size": stat_report.sample_size,
                "sample_size_classification": stat_report.sample_size_classification,
                "mean_trade_pnl": stat_report.mean_trade_pnl,
                "median_trade_pnl": stat_report.median_trade_pnl,
                "std_dev_pnl": stat_report.std_dev_pnl,
                "standard_error": stat_report.standard_error,
                "ci_95_lower": stat_report.ci_95_lower,
                "ci_95_upper": stat_report.ci_95_upper,
                "ci_crosses_zero": stat_report.ci_crosses_zero,
                "skewness": stat_report.skewness,
                "kurtosis": stat_report.kurtosis,
                "long_trades_count": stat_report.long_trades_count,
                "short_trades_count": stat_report.short_trades_count,
                "directional_balance_ratio": stat_report.directional_balance_ratio,
                "outliers_count": stat_report.outliers_count,
                "outlier_trades_pnl": stat_report.outlier_trades_pnl,
                "baseline_friction_usd": stat_report.baseline_friction_usd,
                "sensitivity_scenarios": [
                    {
                        "scenario_name": s.scenario_name,
                        "friction_multiplier": s.friction_multiplier,
                        "total_friction_usd": s.total_friction_usd,
                        "adjusted_net_pnl": s.adjusted_net_pnl,
                        "adjusted_expectancy": s.adjusted_expectancy,
                        "is_still_profitable": s.is_still_profitable,
                    }
                    for s in stat_report.sensitivity_scenarios
                ],
                "statistical_validity_warning": stat_report.statistical_validity_warning,
                "is_statistically_edge_proven": stat_report.is_statistically_edge_proven,
            },
            "decision_report": {
                "generated_at_utc": decision.generated_at_utc.isoformat(),
                "outcome": decision.outcome.value,
                "is_live_trading_prohibited": decision.is_live_trading_prohibited,
                "executive_justification": decision.executive_justification,
                "actionable_recommendations": decision.actionable_recommendations,
                "gates": [
                    {
                        "gate_id": g.gate_id,
                        "gate_name": g.gate_name,
                        "is_passed": g.is_passed,
                        "observed_value": g.observed_value,
                        "required_threshold": g.required_threshold,
                        "details": g.details,
                        "severity_on_failure": g.severity_on_failure,
                    }
                    for g in decision.gates
                ],
            },
        }
    except Exception as exc:
        logger.error(f"[DecisionAPI] Error computing strategy decision report: {exc}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to compute strategy decision report.",
        )


@router.get("/analytics/historical-baseline")
async def get_historical_baseline_analytics() -> dict[str, Any]:
    """
    Returns read-only frozen Candidate C historical backtest benchmark results (2024-2025).
    Explicitly marked as historical validation separate from forward paper observation.
    """
    gate_file = Path("data/historical/backtest_results/subphase_7_5/objective_acceptance_gate_results.json")
    cost_file = Path("data/historical/backtest_results/subphase_7_5/candidate_c_cost_sensitivity.json")

    candidates = []
    candidate_c = None
    cost_sensitivity = None

    if gate_file.is_file():
        try:
            candidates = json.loads(gate_file.read_text(encoding="utf-8"))
            for item in candidates:
                if item.get("candidate_id") == "CANDIDATE_C_H1_M15":
                    candidate_c = item
                    break
        except Exception:
            candidates = []

    if cost_file.is_file():
        try:
            cost_sensitivity = json.loads(cost_file.read_text(encoding="utf-8"))
        except Exception:
            cost_sensitivity = None

    e4_9yr_file = Path("data/historical/backtest_results/e4_d1_ema200_audit_9yr/e4_d1_ema200_audit_2017_2025.json")
    e4_2026_file = Path("data/historical/backtest_results/e4_d1_ema200_2026_oneshot/e4_d1_ema200_2026_oneshot.json")
    e4_summary: Optional[dict[str, Any]] = None
    if e4_9yr_file.is_file():
        try:
            raw_9yr = json.loads(e4_9yr_file.read_text(encoding="utf-8"))
            e4_2026_r1 = None
            if e4_2026_file.is_file():
                raw_2026 = json.loads(e4_2026_file.read_text(encoding="utf-8"))
                e4_2026_r1 = raw_2026.get("results", {}).get("2026", {}).get("r1")
            e4_summary = {
                "variant_id": raw_9yr.get("variant_id", "E4_PLUS_D1_EMA200"),
                "evaluated_years": raw_9yr.get("evaluated_years", []),
                "total_trades_17_25": raw_9yr.get("total_trades_17_25"),
                "total_net_pnl_17_25": raw_9yr.get("total_net_pnl_17_25"),
                "total_net_pnl_1_5x": raw_9yr.get("total_net_pnl_1_5x"),
                "total_net_pnl_2_0x": raw_9yr.get("total_net_pnl_2_0x"),
                "dsr_k1": raw_9yr.get("dsr_by_k", {}).get("k1", {}).get("deflated_sharpe_ratio"),
                "dsr_k5": raw_9yr.get("dsr_by_k", {}).get("k5", {}).get("deflated_sharpe_ratio"),
                "oos_2026_r1": e4_2026_r1,
            }
        except Exception:
            e4_summary = None

    phase_c_file = Path("data/historical/backtest_results/phase_c_research/phase_c_research_report.json")
    phase_c_2026_file = Path("data/historical/backtest_results/phase_c_2026_oneshot/phase_c_2026_oneshot.json")
    phase_c_winner: Optional[dict[str, Any]] = None
    if phase_c_file.is_file():
        try:
            raw_pc = json.loads(phase_c_file.read_text(encoding="utf-8"))
            c2_row = next(
                (v for v in raw_pc.get("variants", []) if v.get("spec", {}).get("variant_id") == "C2_E4_TRAIL_25X"),
                None,
            )
            c2_oos = None
            if phase_c_2026_file.is_file():
                raw_pc_oos = json.loads(phase_c_2026_file.read_text(encoding="utf-8"))
                c2_oos = next(
                    (v for v in raw_pc_oos.get("variants", []) if v.get("spec", {}).get("variant_id") == "C2_E4_TRAIL_25X"),
                    None,
                )
            if c2_row is not None:
                phase_c_winner = {
                    "variant_id": "C2_E4_TRAIL_25X",
                    "evaluated_years": raw_pc.get("eval_years", []),
                    "combined": c2_row.get("combined", {}),
                    "friction_1_5x_net_pnl": c2_row.get("friction_1_5x_net_pnl"),
                    "friction_2_0x_net_pnl": c2_row.get("friction_2_0x_net_pnl"),
                    "multiple_testing": c2_row.get("multiple_testing", {}),
                    "oos_2026": c2_oos,
                }
        except Exception:
            phase_c_winner = None

    return {
        "data_category": "HISTORICAL_BACKTEST_2024_2025",
        "is_historical_backtest": True,
        "available": candidate_c is not None or e4_summary is not None or phase_c_winner is not None,
        "note": "Frozen historical Dukascopy BID/ASK benchmarks. Strictly separate from forward paper simulation.",
        "candidate_c_summary": candidate_c,
        "e4_d1_ema200_summary": e4_summary,
        "phase_c_winner_summary": phase_c_winner,
        "all_candidates_comparison": candidates,
        "cost_sensitivity": cost_sensitivity,
    }


@router.get("/risk/status")
async def get_risk_status(
    container: SystemStateContainer = Depends(get_system_container),
) -> dict[str, Any]:
    """
    Returns read-only frozen risk rules, current utilization metrics, circuit breakers,
    and recent risk/signal rejection explanations.
    """
    try:
        now_utc = datetime.now(timezone.utc)
        today_utc = now_utc.strftime("%Y-%m-%d")
        daily = await container.repo.get_or_create_daily_metrics(today_utc, starting_equity=10000.0)
        breakers = await container.circuit_breakers.get_all_statuses()
        active_pos = container.paper_broker.active_position or await container.repo.get_open_paper_position(container.spec.symbol)

        fm = container.feed_monitor
        last_q = fm.last_valid_quote if fm else None
        current_spread = last_q.spread_points if last_q else None

        # Recent rejection explanations from signal audit log + audit events
        rejections: list[dict[str, Any]] = []
        strat_source = (
            container.strategy_coordinator.spec.variant_id
            if isinstance(container.strategy_coordinator, E4D1EMA200SignalCoordinator)
            else "CandidateC"
        )
        try:
            sigs = await container.repo.get_signal_history(limit=15, offset=0)
            for s in sigs:
                reasons = s.get("payload", {}).get("rejection_reasons", [])
                if reasons:
                    rejections.append({
                        "source": strat_source,
                        "timestamp_utc": s["timestamp_utc"],
                        "reasons": reasons,
                    })
        except Exception:
            pass

        try:
            audits = await container.repo.get_audit_logs(limit=15, offset=0)
            for ev in audits:
                if "REJECT" in ev.get("action", "") or ev.get("severity") in ("WARNING", "CRITICAL"):
                    rejections.append({
                        "source": ev.get("category", "SYSTEM"),
                        "timestamp_utc": ev["timestamp_utc"],
                        "reasons": [f"{ev['action']}: {json.dumps(ev.get('details', {}))}"],
                    })
        except Exception:
            pass

        rejections.sort(key=lambda r: r.get("timestamp_utc", ""), reverse=True)

        return {
            "read_only": True,
            "frozen_rules": {
                "max_risk_per_trade_pct": round(container.risk_manager.max_risk_pct_per_trade * 100.0, 2),
                "max_daily_loss_pct": round(container.risk_manager.max_daily_loss_pct * 100.0, 2),
                "max_daily_trades": container.risk_manager.max_daily_trades,
                "max_consecutive_losses": container.risk_manager.max_consecutive_losses,
                "max_open_positions": 1,
                "max_allowed_spread_points": fm.max_allowed_spread_points if fm else 80.0,
                "feed_stale_threshold_ms": fm.max_latency_ms if fm else 3000,
                "buy_execution": "Enter ASK / Exit BID",
                "sell_execution": "Enter BID / Exit ASK",
                "min_lot_budget_guard": "Reject minimum-lot (0.01) trades when risk exceeds 0.50%",
            },
            "utilization": {
                "daily_trades_used": daily.trades_count,
                "daily_trades_limit": container.risk_manager.max_daily_trades,
                "consecutive_losses": daily.consecutive_losses,
                "consecutive_losses_limit": container.risk_manager.max_consecutive_losses,
                "daily_drawdown_pct": round(daily.peak_drawdown_pct, 2),
                "daily_drawdown_limit_pct": round(container.risk_manager.max_daily_loss_pct * 100.0, 2),
                "open_positions": 1 if active_pos else 0,
                "open_positions_limit": 1,
                "current_spread_points": current_spread,
                "spread_gate_limit_points": fm.max_allowed_spread_points if fm else 80.0,
                "is_halted": daily.is_halted,
                "halt_reason": daily.halt_reason,
            },
            "circuit_breakers": breakers,
            "recent_rejections": rejections[:20],
            "timestamp_utc": now_utc.isoformat(),
        }
    except Exception as exc:
        logger.error(f"[RiskAPI] Error retrieving risk status: {exc}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve risk management status.",
        )


@router.get("/system/health")
async def get_system_health(
    request: Request,
    container: SystemStateContainer = Depends(get_system_container),
) -> dict[str, Any]:
    """
    Returns comprehensive operational system health, daemon status, WebSocket connectivity,
    database integrity check, resource usage, and read-only 0/60 observation state.
    """
    now_utc = datetime.now(timezone.utc)
    start_time = getattr(request.app.state, "start_time", now_utc)
    api_uptime_sec = round((now_utc - start_time).total_seconds(), 1)

    # Database quick health check (read-only SELECT 1)
    db_ok = False
    try:
        async with container.db.connection.execute("SELECT 1") as cur:
            row = await cur.fetchone()
            db_ok = bool(row and row[0] == 1)
    except Exception:
        db_ok = False

    # Read-only observation metadata/audit check (never modifies observation tables)
    obs_valid_days = 0
    obs_total_rows = 0
    obs_day1_status = None
    obs_latest_day_index = None
    obs_latest_status = None
    try:
        async with container.db.connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='observation_daily_audit'"
        ) as cur:
            has_obs = await cur.fetchone()
        if has_obs:
            async with container.db.connection.execute(
                "SELECT COUNT(*) FROM observation_daily_audit WHERE is_valid_for_60d_goal = 1"
            ) as cur:
                obs_valid_days = int((await cur.fetchone())[0])
            async with container.db.connection.execute(
                "SELECT COUNT(*) FROM observation_daily_audit"
            ) as cur:
                r = await cur.fetchone()
                obs_total_rows = int(r[0])
            async with container.db.connection.execute(
                "SELECT status FROM observation_daily_audit ORDER BY observation_day_index ASC, calendar_date_utc ASC LIMIT 1"
            ) as cur:
                day1_row = await cur.fetchone()
                obs_day1_status = day1_row[0] if day1_row else None
            async with container.db.connection.execute(
                "SELECT observation_day_index, status FROM observation_daily_audit ORDER BY observation_day_index DESC, calendar_date_utc DESC LIMIT 1"
            ) as cur:
                latest_row = await cur.fetchone()
                if latest_row:
                    obs_latest_day_index = int(latest_row[0])
                    obs_latest_status = latest_row[1]
    except Exception:
        pass

    # In-process daemon vs external daemon lock inspection
    daemon = container.daemon
    lock_path = Path(container.db_path).resolve().with_suffix(".lock")
    external_daemon_pid: Optional[int] = None
    lock_stale = False
    if lock_path.is_file():
        try:
            lock_data = json.loads(lock_path.read_text(encoding="utf-8"))
            pid = int(lock_data.get("pid", 0))
            if is_process_alive(pid):
                external_daemon_pid = pid
            else:
                lock_stale = True
        except Exception:
            lock_stale = True

    if daemon is not None and getattr(daemon, "is_running", False):
        daemon_status = "RUNNING_IN_PROCESS"
    elif external_daemon_pid is not None:
        daemon_status = f"RUNNING_EXTERNAL (PID {external_daemon_pid})"
    elif lock_stale:
        daemon_status = "STOPPED (STALE_LOCK_DETECTED)"
    else:
        daemon_status = "STANDALONE_API (DAEMON_NOT_STARTED)"

    # Provider & Feed stats
    fm = container.feed_monitor
    provider = container.market_provider
    feed_status = fm.status.value if fm else FeedStatus.DISCONNECTED.value
    last_q = fm.last_valid_quote if fm else None
    quote_age_ms = (
        round((now_utc.timestamp() - last_q.provider_timestamp_utc.timestamp()) * 1000.0, 2)
        if last_q is not None
        else None
    )

    provider_telemetry: dict[str, Any] = {}
    if provider is not None and hasattr(provider, "get_telemetry_summary"):
        try:
            provider_telemetry = provider.get_telemetry_summary()
        except Exception:
            provider_telemetry = {}

    # Optional recorded file telemetry resolved relative to container.db_path
    recorded_telemetry = None
    tel_file = Path(container.db_path).resolve().parent / "sifting_24h_telemetry.json"
    if tel_file.is_file():
        try:
            recorded_telemetry = json.loads(tel_file.read_text(encoding="utf-8"))
        except Exception:
            recorded_telemetry = None

    return {
        "api_health": "HEALTHY",
        "api_uptime_seconds": api_uptime_sec,
        "mode": "PAPER_SIMULATION_ONLY",
        "daemon_status": daemon_status,
        "external_daemon_pid": external_daemon_pid,
        "stale_lock_detected": lock_stale,
        "provider_name": container.provider_name,
        "provenance": getattr(provider, "PROVENANCE_SOURCE", None),
        "feed_status": feed_status,
        "ws_telemetry_subscribers": telemetry_broadcaster.subscriber_count,
        "ws_provider_connected": bool(feed_status == FeedStatus.ONLINE.value),
        "last_successful_quote_utc": last_q.provider_timestamp_utc.isoformat() if last_q else None,
        "quote_age_ms": quote_age_ms,
        "reconnect_count": provider_telemetry.get("reconnect_count", 0),
        "disconnect_count": provider_telemetry.get("disconnect_count", 0),
        "database_health": "CONNECTED" if db_ok else "ERROR",
        "database_path": container.db_path,
        "sandbox_database_path": container.sandbox_container.db_path if container.sandbox_container else None,
        "resource_usage": _get_process_resource_usage(),
        "last_error": getattr(daemon, "_last_error", None) if daemon else None,
        "last_error_time_utc": (
            daemon._last_error_time_utc.isoformat()
            if daemon and getattr(daemon, "_last_error_time_utc", None)
            else None
        ),
        "observation_status": {
            "valid_days": obs_valid_days,
            "target_days": 60,
            "audit_rows": obs_total_rows,
            "day1_status": obs_day1_status,
            "latest_day_index": obs_latest_day_index,
            "latest_status": obs_latest_status,
        },
        "last_recorded_telemetry_snapshot": recorded_telemetry,
        "timestamp_utc": now_utc.isoformat(),
    }


@router.get("/logs/application")
async def get_application_logs(
    limit: int = Query(default=100, ge=1, le=500),
    level: Optional[str] = Query(default="ALL"),
    container: SystemStateContainer = Depends(get_system_container),
) -> dict[str, Any]:
    """
    Returns redacted in-memory application logs alongside SQLite circuit breaker / audit events.
    Never exposes API keys, secrets, or credential tokens.
    """
    app_logs = get_recent_logs(limit=limit, level=level)
    audit_events: list[dict[str, Any]] = []
    try:
        audit_events = await container.repo.get_audit_logs(limit=min(limit, 100), offset=0)
    except Exception:
        audit_events = []

    return {
        "count": len(app_logs),
        "level_filter": level,
        "application_logs": app_logs,
        "audit_events": audit_events,
    }


@router.get("/config/readonly")
async def get_readonly_configuration(
    container: SystemStateContainer = Depends(get_system_container),
) -> dict[str, Any]:
    """
    Returns read-only system configuration and masked credential presence.
    NEVER returns actual API key values or secret tokens.
    """
    sync_windows_user_env()

    def _masked(val: str) -> str:
        return "CONFIGURED" if (val and val.strip()) else "NOT_CONFIGURED"

    def _effective_env(name: str, fallback: str = "") -> str:
        return (os.getenv(name) or fallback or "").strip()

    sifting_env = _effective_env("SIFTING_API_KEY", settings.SIFTING_API_KEY)
    massive_env = _effective_env("MASSIVE_API_KEY", settings.MASSIVE_API_KEY)
    twelvedata_env = _effective_env("TWELVEDATA_API_KEY", settings.TWELVEDATA_API_KEY)
    finnhub_env = get_finnhub_api_key()
    gemini_env = _effective_env("GEMINI_API_KEY", settings.GEMINI_API_KEY)
    dashboard_env = _effective_env("DASHBOARD_API_KEY", settings.DASHBOARD_API_KEY)

    cfg = CANDIDATE_C_FROZEN_CONFIG
    is_e4 = isinstance(container.strategy_coordinator, E4D1EMA200SignalCoordinator)
    e4_spec = container.strategy_coordinator.spec if is_e4 else FROZEN_E4_D1_EMA200_SPEC
    assumptions = DEFAULT_SIMULATION_ASSUMPTIONS

    return {
        "read_only": True,
        "binding": "127.0.0.1:8000 (Localhost Only)",
        "active_strategy": e4_spec.variant_id if is_e4 else cfg.variant.value,
        "runtime": {
            "app_env": settings.APP_ENV,
            "active_broker": settings.ACTIVE_BROKER,
            "enable_tradewill_adapter": settings.ENABLE_TRADEWILL_ADAPTER,
            "market_data_provider": (
                container.provider_name
                if container.provider_name and container.provider_name != "none"
                else settings.MARKET_DATA_PROVIDER
            ),
            "primary_db_path": container.db_path,
            "sandbox_db_path": container.sandbox_container.db_path if container.sandbox_container else None,
        },
        "credentials_status": {
            "SIFTING_API_KEY": _masked(sifting_env),
            "MASSIVE_API_KEY": _masked(massive_env),
            "TWELVEDATA_API_KEY": _masked(twelvedata_env),
            "FINNHUB_API_KEY": _masked(finnhub_env),
            "GEMINI_API_KEY": _masked(gemini_env),
            "DASHBOARD_API_KEY": "CONFIGURED_CUSTOM" if dashboard_env else "NOT_CONFIGURED",
        },
        "e4_d1_ema200_frozen": {
            "variant": e4_spec.variant_id,
            "signal_timeframe": "H1",
            "confirmation_timeframe": "H4+D1",
            "session_utc": [e4_spec.session_start_utc, e4_spec.session_end_utc],
            "h1_adx_min": e4_spec.h1_adx_min,
            "sl_atr_mult": e4_spec.sl_atr_mult,
            "trail_atr_mult": e4_spec.trail_atr_mult,
            "exit_mode": e4_spec.exit_mode,
            "pullback_mode": e4_spec.pullback_mode,
            "ai_intervention": "DISABLED",
        },
        "candidate_c_frozen": {
            "variant": cfg.variant.value,
            "signal_timeframe": cfg.signal_timeframe.value,
            "confirmation_timeframe": cfg.confirmation_timeframe.value,
            "adx_threshold": cfg.adx_threshold,
            "rsi_bullish": [cfg.rsi_bullish_min, cfg.rsi_bullish_max],
            "rsi_bearish": [cfg.rsi_bearish_min, cfg.rsi_bearish_max],
            "atr_sl_multiplier": cfg.atr_sl_multiplier,
            "atr_tp_multiplier": cfg.atr_tp_multiplier,
            "max_allowed_spread_points": cfg.max_allowed_spread_points,
            "min_h1_warmup_bars": cfg.min_h1_warmup_bars,
            "ai_intervention": "DISABLED",
        },
        "simulation_assumptions": {
            "label": assumptions.LABEL,
            "spread_points": assumptions.SIMULATION_SPREAD_POINTS,
            "slippage_points": assumptions.SIMULATION_SLIPPAGE_POINTS,
            "commission_per_lot": assumptions.SIMULATION_COMMISSION_PER_LOT,
            "broker_verified": assumptions.IS_BROKER_VERIFIED,
        },
    }
