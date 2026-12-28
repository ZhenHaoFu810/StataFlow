"""Unit tests for postestimation helpers."""

from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from stataflow import Logit, Poisson, Probit
from stataflow.compat.stata.factor_variables import expand_factor_terms
from stataflow.postestimation import (
    estat_ic,
    estat_summarize,
    estat_vce,
    predict_residuals,
    predict_xb,
)


@pytest.fixture(scope="module")
def factor_margins_data():
    """Seeded 800-row sample used for the Stata 17 margins reference values."""
    rng = np.random.default_rng(20260612)
    group = rng.integers(0, 2, 800)
    x = rng.normal(size=len(group))
    probability = 1 / (1 + np.exp(-(-0.4 + 0.9 * group + 0.55 * x)))
    mean_count = np.exp(0.2 + 0.45 * group + 0.25 * x)
    data = pd.DataFrame(
        {
            "g": group,
            "x": x,
            "binary": rng.binomial(1, probability),
            "count": rng.poisson(mean_count),
        }
    )
    return expand_factor_terms(data, ["i.g", "x"])


# Stata 17: fit each model on i.g and x, then margins, dydx(*) [atmeans].
# Each pair contains the marginal effect and its delta-method standard error.
@pytest.mark.parametrize(
    "estimator,outcome,mode,factor,continuous",
    [
        (Logit, "binary", "dydx", (0.199499927346, 0.033482683767), (0.130997696013, 0.015874415946)),
        (Logit, "binary", "atmeans", (0.214413740912, 0.035835515073), (0.147335603470, 0.020440739905)),
        (Probit, "binary", "dydx", (0.200543905393, 0.033456011062), (0.130845536403, 0.015768409128)),
        (Probit, "binary", "atmeans", (0.212488604838, 0.035326591413), (0.143877374675, 0.019401351144)),
        (Poisson, "count", "dydx", (0.709426455085, 0.088575559042), (0.407714087154, 0.046875223786)),
        (Poisson, "count", "atmeans", (0.686961097102, 0.086082612204), (0.383832912486, 0.041553368861)),
    ],
)
def test_glm_margins_match_stata(factor_margins_data, estimator, outcome, mode, factor, continuous):
    data, columns = factor_margins_data
    model = estimator(data, outcome, columns)
    model.fit()
    margins = model.margins(type=mode)
    assert margins.nobs == len(data)
    assert list(margins.params) == list(margins.bse) == ["1.g", "x"]
    for term, reference in [("1.g", factor), ("x", continuous)]:
        np.testing.assert_allclose(
            [margins.params[term], margins.bse[term]],
            reference,
            rtol=1e-6,
            atol=0,
        )


class TestEstatSummarize:
    def test_basic_summary(self):
        data = pd.DataFrame(
            {
                "y": [1.0, 2.0, 3.0, 4.0, 5.0],
                "x1": [2.0, 4.0, 6.0, 8.0, 10.0],
            }
        )
        result = SimpleNamespace(
            sample=SimpleNamespace(mask=pd.Series([True, True, True, True, True])),
            coefficients=[SimpleNamespace(name="x1")],
        )
        summary = estat_summarize(result, data, dep_var="y")
        assert "y" in summary
        assert "x1" in summary
        assert summary["y"]["N"] == 5.0
        assert summary["y"]["mean"] == 3.0

    def test_missing_sample_mask_fallback(self):
        """When result.sample.mask is missing, estat_summarize should use all rows."""
        data = pd.DataFrame(
            {
                "y": [1.0, 2.0, 3.0, 4.0, 5.0],
                "x1": [2.0, 4.0, 6.0, 8.0, 10.0],
            }
        )
        # Result with no sample attribute at all
        result = SimpleNamespace(
            coefficients=[SimpleNamespace(name="x1")],
        )
        summary = estat_summarize(result, data, dep_var="y")
        assert "y" in summary
        assert summary["y"]["N"] == 5.0
        assert summary["y"]["mean"] == 3.0

    def test_sample_attribute_but_no_mask(self):
        """When result.sample exists but has no mask attribute."""
        data = pd.DataFrame(
            {
                "y": [10.0, 20.0, 30.0],
                "x1": [1.0, 2.0, 3.0],
            }
        )
        result = SimpleNamespace(
            sample=SimpleNamespace(),  # no mask
            coefficients=[SimpleNamespace(name="x1")],
        )
        summary = estat_summarize(result, data, dep_var="y")
        assert summary["y"]["N"] == 3.0
        assert summary["y"]["mean"] == 20.0

    def test_mask_filters_rows(self):
        data = pd.DataFrame(
            {
                "y": [1.0, 2.0, 3.0, 4.0, 5.0],
                "x1": [2.0, 4.0, 6.0, 8.0, 10.0],
            }
        )
        mask = pd.Series([True, True, False, False, True])
        result = SimpleNamespace(
            sample=SimpleNamespace(sample_mask=mask),
            coefficients=[SimpleNamespace(name="x1")],
        )
        summary = estat_summarize(result, data, dep_var="y")
        assert summary["y"]["N"] == 3.0
        assert summary["y"]["mean"] == pytest.approx(8.0 / 3.0)

    def test_custom_variables(self):
        data = pd.DataFrame(
            {
                "a": [1.0, 2.0, 3.0],
                "b": [4.0, 5.0, 6.0],
                "c": [7.0, 8.0, 9.0],
            }
        )
        result = SimpleNamespace(
            sample=SimpleNamespace(mask=pd.Series([True, True, True])),
        )
        summary = estat_summarize(result, data, variables=["a", "b"])
        assert "a" in summary
        assert "b" in summary
        assert "c" not in summary

    def test_missing_column_skipped(self):
        data = pd.DataFrame(
            {
                "y": [1.0, 2.0, 3.0],
            }
        )
        result = SimpleNamespace(
            sample=SimpleNamespace(mask=pd.Series([True, True, True])),
            coefficients=[SimpleNamespace(name="missing_var")],
        )
        summary = estat_summarize(result, data, dep_var="y")
        assert "y" in summary
        assert "missing_var" not in summary


class TestEstatIc:
    def test_basic_ic(self):
        result = SimpleNamespace(
            fit=SimpleNamespace(ll=-100.0, df_model=2, has_constant=True),
            sample=SimpleNamespace(nobs=100),
        )
        ic = estat_ic(result)
        assert ic["N"] == 100.0
        assert ic["ll"] == -100.0
        assert ic["k"] == 3.0  # df_model + 1 for constant
        expected_aic = -2.0 * (-100.0) + 2.0 * 3.0
        expected_bic = -2.0 * (-100.0) + 3.0 * np.log(100.0)
        assert ic["aic"] == pytest.approx(expected_aic)
        assert ic["bic"] == pytest.approx(expected_bic)

    def test_no_constant(self):
        result = SimpleNamespace(
            fit=SimpleNamespace(ll=-50.0, df_model=2, has_constant=False),
            sample=SimpleNamespace(nobs=50),
        )
        ic = estat_ic(result)
        assert ic["k"] == 2.0  # df_model + 0

    def test_model_has_constant_fallback(self):
        """When fit.has_constant is missing, fall back to model.has_constant."""
        result = SimpleNamespace(
            fit=SimpleNamespace(ll=-50.0, df_model=2),
            model=SimpleNamespace(has_constant=True),
            sample=SimpleNamespace(nobs=50),
        )
        ic = estat_ic(result)
        assert ic["k"] == 3.0

    def test_missing_ll_returns_empty(self):
        result = SimpleNamespace(
            fit=SimpleNamespace(ll=np.nan, df_model=2),
            sample=SimpleNamespace(nobs=50),
        )
        ic = estat_ic(result)
        assert ic == {}

    def test_no_ll_attribute_returns_empty(self):
        result = SimpleNamespace(
            fit=SimpleNamespace(df_model=2),
            sample=SimpleNamespace(nobs=50),
        )
        ic = estat_ic(result)
        assert ic == {}


class TestEstatVce:
    def test_basic_vce(self):
        result = SimpleNamespace(
            variance=SimpleNamespace(values=np.array([[1.0, 0.5], [0.5, 2.0]])),
        )
        vce = estat_vce(result)
        assert np.allclose(vce, np.array([[1.0, 0.5], [0.5, 2.0]]))

    def test_missing_variance(self):
        result = SimpleNamespace()
        assert estat_vce(result) is None

    def test_missing_values(self):
        result = SimpleNamespace(variance=SimpleNamespace())
        assert estat_vce(result) is None


class TestPredictHelpers:
    def test_predict_xb(self):
        beta = np.array([1.0, 2.0])
        X = np.array([[1.0, 0.0], [0.0, 1.0], [1.0, 1.0]])
        xb = predict_xb(beta, X)
        assert np.allclose(xb, np.array([1.0, 2.0, 3.0]))

    def test_predict_residuals(self):
        y = np.array([1.0, 2.0, 3.0])
        xb = np.array([0.5, 2.0, 2.5])
        resid = predict_residuals(y, xb)
        assert np.allclose(resid, np.array([0.5, 0.0, 0.5]))
