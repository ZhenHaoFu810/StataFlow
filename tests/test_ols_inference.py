"""Offline regress checks for analytic weighting, model tests and numerical stability."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from stataflow import OLS, regress
from stataflow.estimators._sample import normalize_aweights, numeric_weights


def _ols_sample() -> pd.DataFrame:
    rng = np.random.default_rng(89127)
    n = 120
    x, z, u, e = rng.normal(size=(4, n))
    i = np.arange(n)
    g = i // 10
    w = 0.25 + rng.lognormal(0, 0.5, n)
    y = 3 + 1.2 * x - 0.25 * z + 0.1 * u + (0.5 + abs(x)) * 0.3 * e
    return pd.DataFrame(dict(y=y, x=x, z=z, u=u, g=g, t=i % 10, g2=g % 2, g3=g % 3, g4=g % 4, w=w)).astype(float)


@pytest.mark.parametrize("dtype", ["Int64", "Float64"])
def test_numeric_weights_preserve_nullable_missing_entries(dtype):
    weights = pd.Series([1, 2, pd.NA, 0], dtype=dtype)
    for obj in (weights, weights.array, weights.to_numpy(dtype=object)):
        actual = numeric_weights(obj, 4)
        assert actual.dtype == np.float64
        np.testing.assert_allclose(actual, [1, 2, np.nan, 0], equal_nan=True)


def test_weight_validation_and_normalization():
    for values in (1.0, [[1], [2]], [1, 2, 3], [1, np.inf], [-np.inf, 0]):
        with pytest.raises(ValueError, match="weights"):
            numeric_weights(values, 2)
    values = np.array([1e308, 1e308, 5e307])
    with np.errstate(over="raise"):
        normalized = normalize_aweights(values)
    np.testing.assert_allclose(normalized, [1.2, 1.2, 0.6], rtol=1e-14)
    assert normalized.sum() == pytest.approx(3)
    assert values[0] == 1e308
    for invalid in ([], [0, 1], [-1, 2], [np.nan, 2], [np.inf]):
        with pytest.raises(ValueError, match="weights"):
            normalize_aweights(np.asarray(invalid))


@pytest.mark.parametrize(
    "vce, expected_f, expected_p, expected_x_p",
    [
        ("ols", 457.915285464394, 4.1469146365625e-64, 2.2125465234359e-61),
        ("robust", 215.486040618138, 2.9635875671033e-47, 1.0466223155931e-42),
        ("cluster g", 246.37193485069, 2.3030885160631e-10, 8.1507657142248e-11),
    ],
)
def test_aweight_upper_tails_and_scale_invariance(vce, expected_f, expected_p, expected_x_p):
    data = _ols_sample()
    for weights in ("w", data.w * 1e306):
        result = regress(data, "y", ["x", "z", "u"], aweight=weights, vce=vce)
        assert result.fit.f_stat == pytest.approx(expected_f, rel=1e-10)
        assert result.fit.f_pvalue == pytest.approx(expected_p, rel=1e-10, abs=0)
        assert result.fit.model_pvalue == result.fit.f_pvalue
        assert result.coefficients[0].p_value == pytest.approx(expected_x_p, rel=1e-10, abs=0)
        assert result.fit.rmse == pytest.approx(0.350082509316525, rel=1e-11)


@pytest.mark.parametrize("noconstant", [False, True])
@pytest.mark.parametrize("groups", [2, 3, 4])
def test_small_cluster_covariance_rank_controls_joint_f(groups, noconstant):
    data = _ols_sample()
    result = regress(data, "y", ["x", "z", "u"], vce=f"cluster g{groups}", noconstant=noconstant)
    fit = result.fit
    assert fit.rank == groups - 1
    assert fit.df_model == fit.model_df_num == groups - 1 - int(not noconstant)
    assert fit.df_resid == fit.model_df_den == groups - 1
    if groups == 4 and noconstant:
        assert fit.f_stat == pytest.approx(22.7621746904681, rel=1e-10)
        assert not result.diagnostics.warnings
    else:
        assert fit.f_stat is fit.f_pvalue is fit.model_stat is fit.model_pvalue is None
        assert any("rank" in message and "F" in message for message in result.diagnostics.warnings)
        assert "Prob > F" not in result.summary()
    assert all(row.std_err > 0 and row.p_value > 0 for row in result.coefficients)


def test_ols_without_intercept_uses_uncentered_adjustment():
    data = _ols_sample()
    result = regress(data, "y", ["x", "z", "u"], vce="cluster g", aweight="w", noconstant=True)
    assert result.fit.r2_adj == pytest.approx(0.0589482690637484, rel=1e-11)
    assert result.fit.f_stat == pytest.approx(2.06162134318431, rel=1e-11)
    assert result.fit.df_resid == 11
    assert result.fit.rmse == pytest.approx(3.02118229364657, rel=1e-11)


def test_ols_preserves_intercept_and_coefficients_under_shifts():
    data = _ols_sample()
    data["shifted"] = data.x + 1e7
    data["one"] = 1.0
    result = regress(data, "y", ["shifted", "z", "u", "one"])
    assert result.variance.row_names == ["shifted", "z", "u", "_cons"]
    assert result.coefficients[0].beta == pytest.approx(1.21192537579463, rel=1e-9)
    assert result.fit.f_stat == pytest.approx(444.655035584295, rel=1e-9)
    assert "one" in result.diagnostics.warnings[0] and "_cons" not in result.diagnostics.warnings[0]


def test_ols_analytic_weights_use_complete_cases_and_positional_indices():
    data = _ols_sample()
    data["nullable"] = pd.Series(1 + data.g, dtype="Int64")
    data.loc[[0, 1], "nullable"] = pd.NA
    data.loc[2, "nullable"] = 0
    data.loc[3, ["y", "nullable"]] = [np.nan, -1]
    data.loc[4, "g"] = np.nan
    data.index = np.arange(len(data)) // 2
    result = regress(data, "y", ["x", "u"], aweight="nullable", vce="cluster g")
    filtered = regress(data.iloc[5:], "y", ["x", "u"], aweight="nullable", vce="cluster g")
    assert result.sample.sample_mask == [False] * 5 + [True] * (len(data) - 5)
    np.testing.assert_allclose(result.variance.values, filtered.variance.values, rtol=1e-12, atol=0)
    np.testing.assert_allclose(result.predict(), filtered.predict(), rtol=1e-12, atol=0)


def test_regress_nullable_weights_screen_factor_levels_before_expansion():
    data = _ols_sample()
    weights = pd.Series(1 + data.g, dtype="Int64")
    weights.iloc[0] = pd.NA
    weights.iloc[1] = 0
    data.loc[:1, "g3"] = -1
    data["nullable"] = weights
    expected = regress(data.iloc[2:], "y", ["x", "i.g3"], aweight="nullable")
    for provided in ("nullable", weights, weights.to_numpy(dtype=object)):
        actual = regress(data, "y", ["x", "i.g3"], aweight=provided)
        assert actual.sample.sample_mask == [False, False] + [True] * (len(data) - 2)
        assert actual.variance.row_names == expected.variance.row_names
        np.testing.assert_allclose(actual.variance.values, expected.variance.values, rtol=1e-12, atol=0)


def test_ols_rejects_ambiguous_or_unsupported_weight_combinations():
    data = _ols_sample()
    with pytest.raises(ValueError, match="weight_type"):
        OLS(data, "y", ["x"], weights=data.w).fit()
    with pytest.raises(NotImplementedError, match="two-way"):
        regress(data, "y", ["x"], vce="cluster", cluster=["g", "t"], aweight="w")


def test_perfect_fit_and_constant_outcomes_omit_unavailable_inference():
    data = _ols_sample()
    data["exact"] = 1 + 2 * data.x
    data["constant"] = 1
    for outcome in ("exact", "constant"):
        result = regress(data, outcome, ["x"])
        assert result.fit.f_stat is result.fit.f_pvalue is None
        assert result.fit.rank == 0
        assert result.fit.rmse == result.fit.rss == 0.0
        assert result.fit.r2 == (1.0 if outcome == "exact" else None)
        for row in result.coefficients:
            assert np.isnan([row.std_err, row.t_stat, row.p_value, row.ci_low, row.ci_high]).all()
    intercept = regress(data, "y", [])
    assert intercept.fit.f_stat == 0.0 and intercept.fit.f_pvalue is None


def test_ols_margins_reject_unknown_mode_and_exclude_intercept():
    model = OLS(_ols_sample(), "y", ["x", "z"])
    model.fit(vce="robust")
    assert list(model.margins().params) == ["x", "z"]
    with pytest.raises(ValueError, match="atmeans"):
        model.margins("unknown")


def test_weighted_cluster_sandwich_matches_independent_grouped_scores():
    data = _ols_sample()
    result = regress(data, "y", ["x", "z"], aweight=data.w, vce="cluster g")
    X = np.column_stack((data.x, data.z, np.ones(len(data))))
    weights = data.w.to_numpy()
    bread = np.linalg.inv(X.T @ (weights[:, None] * X))
    beta = bread @ X.T @ (weights * data.y.to_numpy())
    errors = data.y.to_numpy() - X @ beta
    scores = pd.DataFrame(X * (weights * errors)[:, None]).groupby(data.g).sum().to_numpy()
    G = len(scores)
    correction = (len(data) - 1) / (len(data) - len(beta)) * G / (G - 1)
    expected = correction * bread @ scores.T @ scores @ bread
    np.testing.assert_allclose(result.variance.values, expected, rtol=1e-11, atol=0)
    np.testing.assert_allclose(result.predict(type="residuals"), errors, rtol=1e-10, atol=1e-14)
