"""
Advanced Statistical Testing and Quantitative Validation Engine.
Project: XAUUSD AI TRADER v2.1
Sub-Phase: 7.4 Walk-Forward Validation & Statistical Rigor

Components:
1. Ljung-Box Q-Test for serial dependence across raw, absolute, and squared returns.
2. Politis-Romano Stationary Block Bootstrap with geometric block-length continuation.
3. Deflated Sharpe Ratio (DSR) & Probabilistic Sharpe Ratio (PSR) correcting for
   multiple testing, skewness, and fat tails (Bailey & López de Prado 2014).
4. Rigorous statistical reporting distinguishing statistical significance from economic viability.
"""
from typing import Optional, Union, Any
import math
from datetime import datetime, timezone
from pydantic import BaseModel, Field
import numpy as np


# ==============================================================================
# Pure Python / NumPy Mathematical Special Functions (Zero External C-Dependency)
# ==============================================================================

def norm_cdf(z: float) -> float:
    """
    Standard normal cumulative distribution function Phi(z).
    Exact to floating-point machine precision (~1e-15).
    """
    if math.isnan(z):
        return float("nan")
    return 0.5 * math.erfc(-z / math.sqrt(2.0))


def norm_ppf(p: float) -> float:
    """
    Percent-point function (inverse of Phi) for standard normal distribution.
    Peter Acklam's rational approximation (error < 1.15e-9).
    """
    if math.isnan(p):
        return float("nan")
    if p <= 0.0:
        return float("-inf")
    if p >= 1.0:
        return float("inf")

    a = [
        -3.969683028665376e+01,  2.209460984245205e+02, -2.759285104469687e+02,
         1.383577518672690e+02, -3.066479806614716e+01,  2.506628277459239e+00
    ]
    b = [
        -5.447609879822406e+01,  1.615858368580409e+02, -1.556989798598866e+02,
         6.680131188771972e+01, -1.328068155288572e+01
    ]
    c = [
        -7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e+00,
        -2.549732539343734e+00,  4.374664141464968e+00,  2.938163982698783e+00
    ]
    d = [
         7.784695709041462e-03,  3.224671290700398e-01,  2.445134137142996e+00,
         3.754408661907416e+00
    ]

    p_low = 0.02425
    p_high = 1.0 - p_low

    if p < p_low:
        q = math.sqrt(-2.0 * math.log(p))
        return (
            (((((c[0]*q + c[1])*q + c[2])*q + c[3])*q + c[4])*q + c[5]) /
            ((((d[0]*q + d[1])*q + d[2])*q + d[3])*q + 1.0)
        )
    elif p <= p_high:
        q = p - 0.5
        r = q * q
        return (
            (((((a[0]*r + a[1])*r + a[2])*r + a[3])*r + a[4])*r + a[5]) * q /
            (((((b[0]*r + b[1])*r + b[2])*r + b[3])*r + b[4])*r + 1.0)
        )
    else:
        q = math.sqrt(-2.0 * math.log(1.0 - p))
        return -(
            (((((c[0]*q + c[1])*q + c[2])*q + c[3])*q + c[4])*q + c[5]) /
            ((((d[0]*q + d[1])*q + d[2])*q + d[3])*q + 1.0)
        )


def gamma_inc_q(a: float, x: float) -> float:
    """
    Regularized upper incomplete gamma function Q(a, x) = 1 - P(a, x).
    Used for exact Chi-Square survival probability.
    """
    if math.isnan(x) or math.isnan(a):
        return float("nan")
    if x <= 0.0:
        return 1.0
    if a <= 0.0:
        return 0.0

    if x < a + 1.0:
        # Series expansion for P(a, x)
        ap = a
        sum_val = 1.0 / a
        del_val = sum_val
        for _ in range(300):
            ap += 1.0
            del_val *= x / ap
            sum_val += del_val
            if abs(del_val) < abs(sum_val) * 1e-15:
                break
        p = sum_val * math.exp(-x + a * math.log(x) - math.lgamma(a))
        return max(0.0, min(1.0, 1.0 - p))
    else:
        # Legendre continued fraction for Q(a, x)
        b = x + 1.0 - a
        c = 1.0 / 1e-30
        d = 1.0 / b
        h = d
        for i in range(1, 300):
            an = -i * (i - a)
            b += 2.0
            d = an * d + b
            if abs(d) < 1e-30:
                d = 1e-30
            c = b + an / c
            if abs(c) < 1e-30:
                c = 1e-30
            d = 1.0 / d
            del_val = d * c
            h *= del_val
            if abs(del_val - 1.0) < 1e-15:
                break
        q = math.exp(-x + a * math.log(x) - math.lgamma(a)) * h
        return max(0.0, min(1.0, q))


def chi2_survival(q: float, df: int) -> float:
    """Computes p-value P(X >= q) for Chi-Square distribution with df degrees of freedom."""
    if df <= 0 or math.isnan(q):
        return float("nan")
    if q <= 0.0:
        return 1.0
    return gamma_inc_q(df / 2.0, q / 2.0)


# ==============================================================================
# 1. Ljung-Box Test (Raw, Absolute, Squared Returns)
# ==============================================================================

def ljung_box_test(
    series: Union[list[float], np.ndarray],
    lags: list[int] = [5, 10, 15, 20]
) -> dict[str, Any]:
    """
    Performs Ljung-Box test for serial autocorrelation across specified lags.
    
    Q(m) = T * (T + 2) * sum_{k=1}^m [ rho_k^2 / (T - k) ] ~ Chi2(m)
    
    Tests:
    1. Raw returns: linear autocorrelation (AR / MA dependencies).
    2. Absolute returns |r_t|: magnitude / volatility memory.
    3. Squared returns r_t^2: second-order ARCH conditional heteroskedasticity.
    
    Handles insufficient samples and constant series safely without crashing.
    """
    arr = np.asarray(series, dtype=np.float64)
    arr = arr[~np.isnan(arr)]
    T = len(arr)

    # Edge Case: Insufficient observations
    max_lag = max(lags) if lags else 0
    if T < 3 or T <= max_lag:
        return {
            "is_valid": False,
            "sample_size": T,
            "error": f"Insufficient sample size ({T}) for requested max lag ({max_lag}). Requires T > max_lag.",
            "results_by_lag": {}
        }

    # Edge Case: Constant series
    var_raw = float(np.var(arr))
    if var_raw <= 1e-12:
        return {
            "is_valid": False,
            "sample_size": T,
            "error": "Degenerate series with zero variance (all returns identical).",
            "results_by_lag": {}
        }

    def _calc_q_stats(x: np.ndarray, label: str) -> dict[int, dict[str, Any]]:
        n = len(x)
        x_mean = np.mean(x)
        denom = np.sum((x - x_mean) ** 2)
        if denom <= 1e-12:
            return {lag: {"q_stat": 0.0, "df": lag, "p_value": 1.0, "reject_null": False} for lag in lags}

        # Calculate sample autocorrelations rho_1 ... rho_max_lag
        rhos = []
        for k in range(1, max_lag + 1):
            num = np.sum((x[:-k] - x_mean) * (x[k:] - x_mean))
            rhos.append(num / denom)

        res = {}
        for m in lags:
            if m > n - 1:
                res[m] = {"q_stat": float("nan"), "df": m, "p_value": float("nan"), "reject_null": False}
                continue

            q = float(n * (n + 2) * sum((rhos[k - 1] ** 2) / (n - k) for k in range(1, m + 1)))
            p_val = chi2_survival(q, m)
            reject = (p_val < 0.05) if not math.isnan(p_val) else False

            interpretation = (
                f"Statistically significant serial dependence detected at lag {m} (p={p_val:.4f} < 0.05). Reject H0."
                if reject else
                f"No statistically significant serial dependence detected at lag {m} (p={p_val:.4f} >= 0.05). Cannot reject H0."
            )
            res[m] = {
                "series_type": label,
                "q_stat": round(q, 4),
                "df": m,
                "p_value": round(p_val, 5),
                "reject_null": reject,
                "interpretation": interpretation
            }
        return res

    raw_results = _calc_q_stats(arr, "raw_returns")
    abs_results = _calc_q_stats(np.abs(arr), "absolute_returns")
    sq_results = _calc_q_stats(arr ** 2, "squared_returns")

    # Overall Independence Assessment
    any_raw_dep = any(r.get("reject_null", False) for r in raw_results.values())
    any_abs_dep = any(r.get("reject_null", False) for r in abs_results.values())
    any_sq_dep = any(r.get("reject_null", False) for r in sq_results.values())

    return {
        "is_valid": True,
        "sample_size": T,
        "raw_returns": raw_results,
        "absolute_returns": abs_results,
        "squared_returns": sq_results,
        "has_linear_dependence": any_raw_dep,
        "has_volatility_clustering": (any_abs_dep or any_sq_dep),
        "statistical_disclaimer": (
            "STATISTICAL DISCLAIMER: A non-significant Ljung-Box test fails to reject linear independence, "
            "but does NOT prove trade independence. Nonlinear dependencies, regime shifts, or volatility "
            "clustering may still exist. Furthermore, statistical significance does not imply economic viability."
        )
    }


def compute_trade_sharpe(pnls: Union[list[float], np.ndarray]) -> float:
    """
    Computes pure per-trade Sharpe ratio: S_trade = mean(r_t) / std(r_t, ddof=1).
    Primary measure of risk-adjusted trade return. No arbitrary frequency scaling.
    """
    arr = np.asarray(pnls, dtype=np.float64)
    arr = arr[~np.isnan(arr)]
    if len(arr) < 2:
        return 0.0
    s = float(np.std(arr, ddof=1))
    if s < 1e-12:
        return 0.0
    return float(np.mean(arr) / s)


def compute_annualized_sharpe_estimate(
    pnls: Union[list[float], np.ndarray],
    trades_per_year: float,
    independence_assumed: bool = True
) -> dict[str, Any]:
    """
    Computes assumption-dependent annualised Sharpe ratio estimate:
    S_ann = S_trade * sqrt(N_annual).
    
    CRITICAL DISCLOSURE:
    Annualisation by multiplying per-trade Sharpe by sqrt(N_annual) is strictly valid
    ONLY under the assumption that trade returns are independent and identically distributed (IID).
    If trade returns exhibit serial correlation or volatility clustering (as tested by Ljung-Box),
    this scaling is biased and overstates/understates true risk-adjusted performance.
    """
    s_trade = compute_trade_sharpe(pnls)
    if trades_per_year <= 0 or s_trade == 0.0:
        s_ann = 0.0
    else:
        s_ann = s_trade * math.sqrt(trades_per_year)
        
    return {
        "per_trade_sharpe": round(s_trade, 4),
        "assumed_trades_per_year": round(trades_per_year, 1),
        "annualized_sharpe_estimate": round(s_ann, 4),
        "is_assumption_dependent": True,
        "disclosure": "Assumes IID trade returns with observation frequency N_annual. Conventional estimate only."
    }


# ==============================================================================
# 2. Politis-Romano Stationary Block Bootstrap
# ==============================================================================

def stationary_block_bootstrap(
    trade_returns: Union[list[float], np.ndarray],
    initial_equity: float = 10000.0,
    block_length: float = 7.0,
    num_resamples: int = 10000,
    seed: int = 42,
    pnl_is_dollars: bool = True,
    annualization_factor: Optional[float] = None
) -> dict[str, Any]:
    """
    Executes Politis & Romano (1994) Stationary Block Bootstrap on trade returns.
    
    Guarantees:
    1. Stationary Resampling: Block length L is drawn geometrically with mean b (p = 1 / b).
    2. Circular Wrapping: Indices wrap modulo N to prevent end-point attenuation.
    3. Preserves Local Dependence: Retains short-term streakiness and volatility clustering.
    4. Deterministic Reproducibility: Seeded via fixed NumPy random state.
    5. Frequency Consistency: Does not conflate sample size sqrt(N) with annualization.
       Per-trade Sharpe is computed when annualization_factor is None.
    6. Equity & Ruin Safety: For cash PnL, equity is clamped at 0 on ruin;
       for percentage returns, compounding is multiplicative.
    
    Outputs empirical percentile confidence intervals (90%, 95%) for:
    - Net Realized P&L ($)
    - Maximum Drawdown ($ and %)
    - Trade-based Sharpe Ratio
    """
    arr = np.asarray(trade_returns, dtype=np.float64)
    arr = arr[~np.isnan(arr)]
    N = len(arr)

    if N < 2:
        return {
            "is_valid": False,
            "sample_size": N,
            "error": "Insufficient trade count (N < 2) for bootstrap resampling."
        }

    # Warning on small sample size
    warning = None
    if N < 30:
        warning = f"INSUFFICIENT SAMPLE SIZE: Strategy executed only {N} trades. Bootstrap intervals have elevated sampling variance."

    b = max(1.0, float(block_length))
    p = 1.0 / b

    rng = np.random.RandomState(seed)

    boot_net_pnls = np.empty(num_resamples, dtype=np.float64)
    boot_max_dd_pcts = np.empty(num_resamples, dtype=np.float64)
    boot_max_dd_usds = np.empty(num_resamples, dtype=np.float64)
    boot_sharpes = np.empty(num_resamples, dtype=np.float64)

    for i in range(num_resamples):
        # Generate stationary resample of length N
        resampled = np.empty(N, dtype=np.float64)
        current_idx = rng.randint(0, N)

        for t in range(N):
            if t > 0:
                # With probability p start new block; with (1-p) continue consecutively circular
                if rng.rand() < p:
                    current_idx = rng.randint(0, N)
                else:
                    current_idx = (current_idx + 1) % N
            resampled[t] = arr[current_idx]

        # Calculate metrics for synthetic sequence
        if pnl_is_dollars:
            total_pnl = float(np.sum(resampled))
            boot_net_pnls[i] = total_pnl

            # Cash Equity Curve with Ruin Protection
            cum_eq = initial_equity + np.cumsum(resampled)
            all_eq = np.empty(N + 1, dtype=np.float64)
            all_eq[0] = initial_equity
            all_eq[1:] = np.maximum(0.0, cum_eq)

            peaks = np.maximum.accumulate(all_eq)
            dds_usd = peaks - all_eq
            dds_pct = (dds_usd / np.maximum(1e-6, peaks)) * 100.0

            boot_max_dd_usds[i] = float(np.max(dds_usd))
            boot_max_dd_pcts[i] = float(np.max(dds_pct))
        else:
            # Multiplicative Compounding for Percentage Returns
            cum_factors = np.cumprod(np.maximum(0.0, 1.0 + resampled))
            all_eq = np.empty(N + 1, dtype=np.float64)
            all_eq[0] = initial_equity
            all_eq[1:] = initial_equity * cum_factors
            total_pnl = float(all_eq[-1] - initial_equity)
            boot_net_pnls[i] = total_pnl

            peaks = np.maximum.accumulate(all_eq)
            dds_usd = peaks - all_eq
            dds_pct = (dds_usd / np.maximum(1e-6, peaks)) * 100.0

            boot_max_dd_usds[i] = float(np.max(dds_usd))
            boot_max_dd_pcts[i] = float(np.max(dds_pct))

        # Sharpe ratio: frequency consistent (does not conflate sqrt(N) sample size with annualization)
        std_r = float(np.std(resampled, ddof=1))
        if std_r > 1e-12:
            base_sr = float(np.mean(resampled)) / std_r
            if annualization_factor is not None and annualization_factor > 0:
                boot_sharpes[i] = base_sr * annualization_factor
            else:
                boot_sharpes[i] = base_sr
        else:
            boot_sharpes[i] = 0.0

    def _get_ci(vals: np.ndarray, decimals: int = 2) -> dict[str, float]:
        return {
            "mean": round(float(np.mean(vals)), decimals),
            "median": round(float(np.median(vals)), decimals),
            "std": round(float(np.std(vals)), decimals),
            "ci_90_lower": round(float(np.percentile(vals, 5.0)), decimals),
            "ci_90_upper": round(float(np.percentile(vals, 95.0)), decimals),
            "ci_95_lower": round(float(np.percentile(vals, 2.5)), decimals),
            "ci_95_upper": round(float(np.percentile(vals, 97.5)), decimals),
        }

    return {
        "is_valid": True,
        "sample_size": N,
        "sample_size_warning": warning,
        "average_block_length": b,
        "num_resamples": num_resamples,
        "seed": seed,
        "pnl_is_dollars": pnl_is_dollars,
        "annualization_factor": annualization_factor,
        "net_pnl_ci": _get_ci(boot_net_pnls, decimals=2 if pnl_is_dollars else 4),
        "max_drawdown_pct_ci": _get_ci(boot_max_dd_pcts, decimals=2),
        "max_drawdown_usd_ci": _get_ci(boot_max_dd_usds, decimals=2),
        "sharpe_ci": _get_ci(boot_sharpes, decimals=4)
    }


def evaluate_bootstrap_block_sensitivity(
    trade_returns: Union[list[float], np.ndarray],
    initial_equity: float = 10000.0,
    block_lengths: list[int] = [5, 7, 10, 15],
    num_resamples: int = 5000,
    seed: int = 42,
    pnl_is_dollars: bool = True,
    annualization_factor: Optional[float] = None
) -> dict[str, Any]:
    """
    Evaluates sensitivity of bootstrap confidence intervals across multiple average block lengths
    (5, 7, 10, 15 trades) to quantify robustness against varying autocorrelation horizons.
    """
    sensitivity_results = {}
    for b in block_lengths:
        res = stationary_block_bootstrap(
            trade_returns=trade_returns,
            initial_equity=initial_equity,
            block_length=float(b),
            num_resamples=num_resamples,
            seed=seed,
            pnl_is_dollars=pnl_is_dollars,
            annualization_factor=annualization_factor
        )
        if res.get("is_valid"):
            sensitivity_results[f"block_length_{b}"] = {
                "block_length": b,
                "net_pnl_95_ci": [res["net_pnl_ci"]["ci_95_lower"], res["net_pnl_ci"]["ci_95_upper"]],
                "max_dd_pct_95_ci": [res["max_drawdown_pct_ci"]["ci_95_lower"], res["max_drawdown_pct_ci"]["ci_95_upper"]],
                "sharpe_95_ci": [res["sharpe_ci"]["ci_95_lower"], res["sharpe_ci"]["ci_95_upper"]]
            }

    return {
        "tested_block_lengths": block_lengths,
        "sensitivity": sensitivity_results,
        "methodology": "Politis-Romano Stationary Block Bootstrap sensitivity analysis."
    }


# ==============================================================================
# 3. Deflated Sharpe Ratio (DSR) & Probabilistic Sharpe Ratio (PSR)
# ==============================================================================

def deflated_sharpe_ratio(
    returns: Union[list[float], np.ndarray],
    k: int = 1,
    var_sharpe: Optional[float] = None,
    benchmark_sr: float = 0.0,
    tested_sharpes: Optional[list[float]] = None
) -> dict[str, Any]:
    """
    Computes Probabilistic Sharpe Ratio (PSR) and Deflated Sharpe Ratio (DSR).
    Reference: Bailey and Lopez de Prado (2014), Journal of Portfolio Management.
    
    Parameters:
    - returns: Array of periodic returns or trade net returns.
    - k: Number of independent/correlated strategy trials tested (k >= 1).
    - var_sharpe: Variance of estimated Sharpe ratios across the k trials.
                  If tested_sharpes is provided, var_sharpe is computed directly from it.
    - benchmark_sr: Threshold Sharpe ratio for PSR (default 0.0).
    - tested_sharpes: Optional list of Sharpe ratios from tested candidate models.
    
    Mathematical Formulation:
    PSR(SR*) = Phi( (SR - SR*) / SE_SR )
    DSR = PSR(SR_0)
    where SR_0 = sqrt(V) * [ (1 - gamma) * Phi^-1(1 - 1/k) + gamma * Phi^-1(1 - 1/(k*e)) ]
    and gamma = 0.5772156649 (Euler-Mascheroni constant).
    """
    arr = np.asarray(returns, dtype=np.float64)
    arr = arr[~np.isnan(arr)]
    T = len(arr)

    # Edge cases: insufficient sample or degenerate
    if T < 3:
        return {
            "is_valid": False,
            "sample_size": T,
            "error": "Insufficient observations (T < 3) to compute higher moments for DSR."
        }

    std_r = float(np.std(arr, ddof=1))
    if std_r <= 1e-12:
        return {
            "is_valid": False,
            "sample_size": T,
            "error": "Degenerate returns distribution with zero standard deviation."
        }

    mean_r = float(np.mean(arr))
    sr = mean_r / std_r

    # Higher moments (Sample Skewness and Kurtosis)
    diffs = arr - mean_r
    m3 = float(np.mean(diffs ** 3))
    m4 = float(np.mean(diffs ** 4))
    skew = m3 / (std_r ** 3)
    kurt = m4 / (std_r ** 4)  # Pearson kurtosis (normal = 3.0)

    # Mertens (2002) asymptotic variance under non-normality:
    denom = 1.0 - (skew * sr) + (((kurt - 1.0) / 4.0) * (sr ** 2))
    if denom <= 0.0:
        se_sr = 1.0 / math.sqrt(T - 1)
    else:
        se_sr = math.sqrt(denom / (T - 1))

    # 1. Probabilistic Sharpe Ratio against benchmark_sr
    z_psr = (sr - benchmark_sr) / max(1e-12, se_sr)
    psr_val = norm_cdf(z_psr)

    # 2. Deflated Sharpe Ratio correcting for k multiple testing trials
    if tested_sharpes is not None and len(tested_sharpes) >= 2:
        k_trials = len(tested_sharpes)
        v_sr = float(np.var(tested_sharpes, ddof=1))
    else:
        k_trials = max(1, int(k))
        v_sr = var_sharpe if (var_sharpe is not None and var_sharpe > 0) else (1.0 / max(1, T - 1))

    if k_trials == 1:
        sr_0 = benchmark_sr
    else:
        euler_mascheroni = 0.5772156649015329
        p1 = 1.0 - (1.0 / k_trials)
        p2 = 1.0 - (1.0 / (k_trials * math.e))
        z1 = norm_ppf(p1)
        z2 = norm_ppf(p2)
        sr_0 = math.sqrt(v_sr) * ((1.0 - euler_mascheroni) * z1 + euler_mascheroni * z2)

    z_dsr = (sr - sr_0) / max(1e-12, se_sr)
    dsr_val = norm_cdf(z_dsr)

    is_significant = (dsr_val >= 0.95)

    interpretation = (
        f"Statistically significant edge at 5% level after multiple-testing correction (DSR={dsr_val:.4f} >= 0.95, k={k_trials})."
        if is_significant else
        f"NOT statistically significant after selection bias correction (DSR={dsr_val:.4f} < 0.95, k={k_trials}). Likely data-mining artifact."
    )

    return {
        "is_valid": True,
        "sample_size": T,
        "estimated_sharpe": round(sr, 4),
        "skewness": round(skew, 4),
        "kurtosis": round(kurt, 4),
        "sharpe_std_error": round(se_sr, 4),
        "benchmark_sharpe": round(benchmark_sr, 4),
        "probabilistic_sharpe_ratio": round(psr_val, 5),
        "multiple_testing_trials_k": k_trials,
        "expected_max_sharpe_null_sr0": round(sr_0, 4),
        "deflated_sharpe_ratio": round(dsr_val, 5),
        "is_statistically_significant_5pct": is_significant,
        "interpretation": interpretation,
        "viability_warning": (
            "ECONOMIC VIABILITY WARNING: A statistically significant DSR proves only that the Sharpe ratio "
            "exceeds random trial expectation under assumptions; it does NOT guarantee profitability after "
            "real-world broker execution friction, slippage, and swap costs."
        )
    }


# ==============================================================================
# 4. Comprehensive Statistical Audit Reporter
# ==============================================================================

def generate_statistical_audit_report(
    trade_pnls: Union[list[float], np.ndarray],
    initial_equity: float = 10000.0,
    k_trials: int = 1,
    pnl_is_dollars: bool = False
) -> dict[str, Any]:
    """
    Compiles full statistical audit including:
    1. Ljung-Box test across raw, absolute, and squared returns.
    2. Politis-Romano stationary block bootstrap confidence intervals.
    3. Block-length sensitivity analysis.
    4. Deflated Sharpe Ratio calculation with multiple-testing correction.
    """
    arr = np.asarray(trade_pnls, dtype=np.float64)
    arr = arr[~np.isnan(arr)]

    lb = ljung_box_test(arr, lags=[5, 10, 15, 20])
    boot = stationary_block_bootstrap(arr, initial_equity=initial_equity, block_length=7.0, pnl_is_dollars=pnl_is_dollars)
    sens = evaluate_bootstrap_block_sensitivity(arr, initial_equity=initial_equity, block_lengths=[5, 7, 10, 15], pnl_is_dollars=pnl_is_dollars)
    dsr = deflated_sharpe_ratio(arr, k=k_trials)

    return {
        "audit_timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "total_trades": len(arr),
        "ljung_box_autocorrelation_audit": lb,
        "stationary_block_bootstrap_audit": boot,
        "bootstrap_block_length_sensitivity": sens,
        "deflated_sharpe_ratio_audit": dsr,
        "reporting_principles": [
            "1. Statistical significance does not equal economic profitability.",
            "2. Non-rejection of Ljung-Box H0 does not prove trade independence.",
            "3. High-frequency zero-return compression invalidates Gaussian annualization.",
            "4. Selection bias across multiple backtests requires Deflated Sharpe adjustments."
        ]
    }
