"""Tests for factor-aware GLM margins."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from scipy.special import expit, ndtr

from stataflow import Logit, Poisson, Probit
from stataflow.compat.stata.factor_variables import expand_factor_terms


def _binary_data() -> pd.DataFrame:
    rng = np.random.default_rng(20260612)
    n = 400
    group = rng.integers(0, 2, n)
    x = rng.normal(size=n)
    probability = 1.0 / (1.0 + np.exp(-(-0.4 + 0.9 * group + 0.55 * x)))
    return pd.DataFrame({"y": rng.binomial(1, probability), "g": group, "x": x})


def test_factor_expansion_marks_simple_indicators_as_discrete():
    data, columns = expand_factor_terms(_binary_data(), ["i.g", "x"])

    assert columns == ["1.g", "x"]
    assert data.attrs["stataflow_discrete_columns"] == ["1.g"]
    assert not data.attrs["stataflow_unsupported_factor_margins"]


def test_glm_margins_rejects_interactions_without_main_effects():
    data, columns = expand_factor_terms(_binary_data(), ["i.g#c.x"])
    model = Logit(data, "y", columns)
    model.fit()

    with pytest.raises(NotImplementedError, match="main effects"):
        model.margins()


@pytest.mark.parametrize("mode", ["dydx", "atmeans"])
def test_three_level_margins_compare_each_level_to_same_base(mode):
    data = pd.DataFrame(
        {
            "g": np.repeat([0, 1, 2], 10),
            "y": (np.tile(np.arange(10), 3) < np.repeat([2, 5, 8], 10)).astype(int),
        }
    )
    expanded, terms = expand_factor_terms(data, ["i.g"])
    model = Logit(expanded, "y", terms)
    model.fit()
    margins = model.margins(type=mode)
    assert margins.params == pytest.approx({"1.g": 0.3, "2.g": 0.6}, rel=1e-8)
    assert margins.bse == pytest.approx({"1.g": np.sqrt(0.041), "2.g": np.sqrt(0.032)}, rel=1e-8)


@pytest.mark.parametrize("estimator,link", [(Logit, expit), (Probit, ndtr), (Poisson, np.exp)])
@pytest.mark.parametrize("mode", ["dydx", "atmeans"])
def test_factor_continuous_margins_include_all_columns_of_jacobian(estimator, link, mode):
    """Differentiate the entire counterfactual prediction as an independent check."""
    data = _binary_data()
    data["g"] = np.arange(len(data)) % 3
    data.loc[0, "x"] = np.nan
    expanded, terms = expand_factor_terms(data, ["ib1.g##c.x"])
    model = estimator(expanded, "y", terms)
    result = model.fit(vce="robust")
    effects = model.margins(type=mode)
    assert list(effects.params) == ["0.g", "2.g", "x"]
    assert effects.nobs == len(data) - 1
    beta = np.array([row.beta for row in result.coefficients])
    predictors = expanded.loc[result.sample.sample_mask, ["0.g", "2.g", "x"]].to_numpy()
    if mode == "atmeans":
        predictors = predictors.mean(axis=0, keepdims=True)
    g0, g2, x = predictors.T

    def evaluate(b):
        def prediction(a, c, value):
            return link(b[0] * a + b[1] * c + b[2] * value + b[3] * a * value + b[4] * c * value + b[5])

        step = 1e-4
        base = prediction(0, 0, x)
        slopes = (prediction(g0, g2, x + step) - prediction(g0, g2, x - step)) / (2 * step)
        return np.array([(prediction(1, 0, x) - base).mean(), (prediction(0, 1, x) - base).mean(), slopes.mean()])

    h = 1e-4
    jac = np.column_stack([(evaluate(beta + d) - evaluate(beta - d)) / (2 * h) for d in np.eye(len(beta)) * h])
    se = np.sqrt(np.diag(jac @ result.variance.values @ jac.T))
    np.testing.assert_allclose(list(effects.params.values()), evaluate(beta), rtol=1e-6, atol=0)
    np.testing.assert_allclose(list(effects.bse.values()), se, rtol=1e-6, atol=0)


def test_glm_margins_rejects_unknown_type():
    data, columns = expand_factor_terms(_binary_data(), ["i.g", "x"])
    model = Logit(data, "y", columns)
    model.fit()

    with pytest.raises(ValueError, match="dydx.*atmeans"):
        model.margins(type="invalid")
