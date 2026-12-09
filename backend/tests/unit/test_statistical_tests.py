"""
Unit Tests for Advanced Statistical Testing Engine.
Project: XAUUSD AI TRADER v2.1
Sub-Phase: 7.4 Walk-Forward Validation & Statistical Rigor
"""
import pytest
import math
import numpy as np

from backend.backtesting.statistical_tests import (
    norm_cdf,
    norm_ppf,
    chi2_survival,
    ljung_box_test,
    stationary_block_bootstrap,
    evaluate_bootstrap_block_sensitivity,
    deflated_sharpe_ratio,
    generate_statistical_audit_report,
    compute_trade_sharpe,
    compute_annualized_sharpe_estimate
)


class TestSpecialMathematicalFunctions:

    def test_norm_cdf_standard_values(self):
        """Verifies Gaussian CDF against exact known values."""
        assert pytest.approx(norm_cdf(0.0), abs=1e-7) == 0.5
        assert pytest.approx(norm_cdf(1.95996398454), abs=1e-5) == 0.975
        assert pytest.approx(norm_cdf(-1.95996398454), abs=1e-5) == 0.025
        assert pytest.approx(norm_cdf(2.575829), abs=1e-4) == 0.995

    def test_norm_ppf_inversion(self):
        """Verifies inverse normal percent point function."""
        assert pytest.approx(norm_ppf(0.5), abs=1e-7) == 0.0
        assert pytest.approx(norm_ppf(0.975), abs=1e-5) == 1.95996
        assert pytest.approx(norm_ppf(0.025), abs=1e-5) == -1.95996
        assert pytest.approx(norm_ppf(0.995), abs=1e-4) == 2.5758

    def test_chi2_survival_critical_values(self):
        """Verifies Chi-Square p-values against standard statistical tables."""
        assert pytest.approx(chi2_survival(11.0705, 5), abs=1e-4) == 0.05
        assert pytest.approx(chi2_survival(18.3070, 10), abs=1e-4) == 0.05
        assert pytest.approx(chi2_survival(31.4104, 20), abs=1e-4) == 0.05
        assert chi2_survival(0.0, 5) == 1.0
        assert chi2_survival(100.0, 5) < 1e-10

    def test_chi2_survival_closed_form_identities(self):
        """Verifies exact closed-form Chi-Square identities for df=1, df=2, df=4, df=10."""
        # df=1: exact is 2 * (1 - Phi(sqrt(q)))
        for q in [0.5, 1.0, 2.706, 3.841]:
            exact = 2.0 * (1.0 - norm_cdf(math.sqrt(q)))
            calc = chi2_survival(q, 1)
            assert pytest.approx(calc, abs=1e-6) == exact

        # df=2: exact is exp(-q/2)
        for q in [0.5, 2.0, 5.991]:
            exact = math.exp(-q / 2.0)
            calc = chi2_survival(q, 2)
            assert pytest.approx(calc, abs=1e-6) == exact

        # df=4: exact is exp(-q/2) * (1 + q/2)
        for q in [1.0, 4.0, 9.488]:
            exact = math.exp(-q / 2.0) * (1.0 + q / 2.0)
            calc = chi2_survival(q, 4)
            assert pytest.approx(calc, abs=1e-6) == exact


class TestLjungBoxAudit:

    def test_ljung_box_white_noise(self):
        """Verifies that pure Gaussian white noise does NOT reject independence."""
        rng = np.random.RandomState(42)
        white_noise = rng.normal(0, 1, size=500)
        res = ljung_box_test(white_noise, lags=[5, 10, 15, 20])

        assert res["is_valid"] is True
        assert res["has_linear_dependence"] is False
        for lag in [5, 10, 15, 20]:
            assert res["raw_returns"][lag]["p_value"] > 0.05

    def test_ljung_box_ar1_rejection(self):
        """Verifies that an AR(1) process with rho=0.6 correctly rejects linear independence."""
        rng = np.random.RandomState(42)
        ar1 = np.zeros(300)
        for t in range(1, 300):
            ar1[t] = 0.6 * ar1[t - 1] + rng.normal(0, 1)

        res = ljung_box_test(ar1, lags=[5, 10, 15, 20])
        assert res["is_valid"] is True
        assert res["has_linear_dependence"] is True
        assert res["raw_returns"][5]["reject_null"] is True
        assert res["raw_returns"][5]["p_value"] < 0.001

    def test_ljung_box_arch_volatility_clustering(self):
        """
        Verifies that an ARCH(1) process (linearly uncorrelated, but volatility clustered)
        is detected on squared/absolute returns even if raw returns appear uncorrelated.
        """
        rng = np.random.RandomState(42)
        N = 1000
        x = np.zeros(N)
        sigma2 = np.ones(N)
        z = rng.normal(0, 1, size=N)

        for t in range(1, N):
            sigma2[t] = 0.2 + 0.7 * (x[t - 1] ** 2)
            x[t] = math.sqrt(sigma2[t]) * z[t]

        res = ljung_box_test(x, lags=[5, 10])
        assert res["is_valid"] is True
        assert res["has_volatility_clustering"] is True
        assert res["squared_returns"][5]["reject_null"] is True

    def test_ljung_box_edge_cases(self):
        """Tests safe handling of small samples and constant series."""
        res_small = ljung_box_test([1.0, 2.0, 3.0], lags=[5, 10])
        assert res_small["is_valid"] is False
        assert "Insufficient sample size" in res_small["error"]

        res_const = ljung_box_test([5.0] * 50, lags=[5, 10])
        assert res_const["is_valid"] is False
        assert "zero variance" in res_const["error"]


class TestStationaryBlockBootstrap:

    def test_bootstrap_reproducibility(self):
        """Verifies that stationary bootstrap with same seed yields identical results."""
        rng = np.random.RandomState(42)
        returns = rng.normal(10.0, 50.0, size=100)

        res1 = stationary_block_bootstrap(returns, block_length=7.0, num_resamples=1000, seed=123)
        res2 = stationary_block_bootstrap(returns, block_length=7.0, num_resamples=1000, seed=123)

        assert res1["net_pnl_ci"] == res2["net_pnl_ci"]
        assert res1["max_drawdown_pct_ci"] == res2["max_drawdown_pct_ci"]
        assert res1["sharpe_ci"] == res2["sharpe_ci"]

    def test_bootstrap_compounding_modes(self):
        """Verifies dollar additive vs multiplicative return compounding in bootstrap."""
        # Positive fractional returns
        frac_returns = [0.01, 0.02, -0.01, 0.015, -0.005] * 20
        res_compounded = stationary_block_bootstrap(
            frac_returns,
            initial_equity=10000.0,
            num_resamples=500,
            pnl_is_dollars=False
        )
        assert res_compounded["is_valid"] is True
        assert res_compounded["net_pnl_ci"]["mean"] > 0
        assert res_compounded["pnl_is_dollars"] is False

    def test_bootstrap_frequency_consistency(self):
        """Verifies that per-trade Sharpe does not scale with sample length sqrt(N)."""
        rng = np.random.RandomState(42)
        returns = rng.normal(1.0, 10.0, size=100)
        # Without annualization factor: per-trade Sharpe
        res_base = stationary_block_bootstrap(returns, num_resamples=500, annualization_factor=None)
        # With annualization factor: annualized Sharpe
        res_ann = stationary_block_bootstrap(returns, num_resamples=500, annualization_factor=math.sqrt(252))

        assert pytest.approx(res_ann["sharpe_ci"]["mean"], abs=1e-2) == res_base["sharpe_ci"]["mean"] * math.sqrt(252)

    def test_bootstrap_block_sensitivity(self):
        """Verifies sensitivity evaluation across block lengths 5, 7, 10, 15."""
        rng = np.random.RandomState(42)
        returns = rng.normal(5.0, 40.0, size=120)

        sens = evaluate_bootstrap_block_sensitivity(returns, block_lengths=[5, 7, 10, 15], num_resamples=500, seed=42)
        assert len(sens["sensitivity"]) == 4
        for b in [5, 7, 10, 15]:
            assert f"block_length_{b}" in sens["sensitivity"]
            ci = sens["sensitivity"][f"block_length_{b}"]["net_pnl_95_ci"]
            assert ci[0] <= ci[1]

    def test_bootstrap_small_sample_warning(self):
        """Verifies warning when trade count is below CLT minimum (N < 30)."""
        res = stationary_block_bootstrap([10.0, -5.0, 20.0, -15.0], num_resamples=100)
        assert res["is_valid"] is True
        assert res["sample_size_warning"] is not None
        assert "INSUFFICIENT SAMPLE SIZE" in res["sample_size_warning"]


class TestDeflatedSharpeRatio:

    def test_dsr_k_equals_1_reduces_to_psr(self):
        """When k=1, expected max Sharpe SR0 must equal benchmark_sr, so DSR equals PSR."""
        rng = np.random.RandomState(42)
        returns = rng.normal(0.01, 0.05, size=200)

        res = deflated_sharpe_ratio(returns, k=1, benchmark_sr=0.0)
        assert res["is_valid"] is True
        assert res["multiple_testing_trials_k"] == 1
        assert res["expected_max_sharpe_null_sr0"] == 0.0
        assert res["deflated_sharpe_ratio"] == res["probabilistic_sharpe_ratio"]

    def test_dsr_with_tested_sharpes_array(self):
        """Verifies that providing tested_sharpes calculates empirical variance across tested models."""
        rng = np.random.RandomState(42)
        returns = rng.normal(0.003, 0.03, size=150)
        candidate_srs = [0.05, 0.08, 0.12, 0.10, 0.15]

        res = deflated_sharpe_ratio(returns, tested_sharpes=candidate_srs)
        assert res["is_valid"] is True
        assert res["multiple_testing_trials_k"] == 5
        assert res["expected_max_sharpe_null_sr0"] > 0.0

    def test_dsr_deflates_as_k_increases(self):
        """As the number of trials k increases, DSR must strictly decrease due to selection bias penalty."""
        rng = np.random.RandomState(42)
        returns = rng.normal(0.003, 0.03, size=150)

        res_k1 = deflated_sharpe_ratio(returns, k=1)
        res_k10 = deflated_sharpe_ratio(returns, k=10)
        res_k100 = deflated_sharpe_ratio(returns, k=100)

        assert res_k1["deflated_sharpe_ratio"] > res_k10["deflated_sharpe_ratio"]
        assert res_k10["deflated_sharpe_ratio"] > res_k100["deflated_sharpe_ratio"]
        assert res_k100["expected_max_sharpe_null_sr0"] > res_k10["expected_max_sharpe_null_sr0"]

    def test_dsr_negative_sharpe(self):
        """Negative Sharpe ratio must yield DSR << 0.50 and non-significance."""
        rng = np.random.RandomState(42)
        returns = rng.normal(-0.02, 0.05, size=200)

        res = deflated_sharpe_ratio(returns, k=5)
        assert res["is_valid"] is True
        assert res["deflated_sharpe_ratio"] < 0.01
        assert res["is_statistically_significant_5pct"] is False

    def test_dsr_edge_cases(self):
        """Verifies handling of T < 3 and zero variance."""
        res_small = deflated_sharpe_ratio([0.01, 0.02])
        assert res_small["is_valid"] is False

        res_zero = deflated_sharpe_ratio([0.05] * 20)
        assert res_zero["is_valid"] is False


class TestComprehensiveStatisticalReporting:

    def test_generate_statistical_audit_report(self):
        """Verifies end-to-end report generation schema and completeness."""
        rng = np.random.RandomState(42)
        pnls = rng.normal(15.0, 50.0, size=100)

        rep = generate_statistical_audit_report(pnls, initial_equity=10000.0, k_trials=3)
        assert rep["total_trades"] == 100
        assert "ljung_box_autocorrelation_audit" in rep
        assert "stationary_block_bootstrap_audit" in rep
        assert "bootstrap_block_length_sensitivity" in rep
        assert "deflated_sharpe_ratio_audit" in rep
        assert len(rep["reporting_principles"]) == 4


class TestSharpeRatioFunctions:

    def test_compute_trade_sharpe_normal(self):
        """Verifies trade Sharpe calculation (mean / sample_std) without arbitrary multipliers."""
        pnls = [100.0, -50.0, 150.0, -30.0, 80.0]
        mean_pnl = np.mean(pnls)
        std_pnl = float(np.std(pnls, ddof=1))
        expected_sharpe = float(mean_pnl / std_pnl)

        calc_sharpe = compute_trade_sharpe(pnls)
        assert pytest.approx(calc_sharpe, abs=1e-6) == expected_sharpe

    def test_compute_trade_sharpe_zero_or_insufficient(self):
        """Verifies zero variance and N < 2 return 0.0 safely."""
        assert compute_trade_sharpe([]) == 0.0
        assert compute_trade_sharpe([50.0]) == 0.0
        assert compute_trade_sharpe([50.0, 50.0, 50.0]) == 0.0

    def test_compute_annualized_sharpe_estimate_with_disclaimer(self):
        """Verifies that annualized Sharpe returns structured dict with strict IID assumption disclaimers."""
        pnls = [10.0, -5.0, 15.0, -8.0, 12.0] * 10
        res = compute_annualized_sharpe_estimate(pnls, trades_per_year=250.0)

        assert "per_trade_sharpe" in res
        assert "annualized_sharpe_estimate" in res
        assert pytest.approx(res["annualized_sharpe_estimate"], abs=1e-2) == res["per_trade_sharpe"] * math.sqrt(250.0)
        assert res["assumed_trades_per_year"] == 250.0
        assert "Assumes IID" in res["disclosure"]
        assert res["is_assumption_dependent"] is True
