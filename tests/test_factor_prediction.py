"""Interactions retain their training levels when predicting from original variables."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from stataflow import Logit, Poisson, Probit, logit, regress, xtreg_fe
from stataflow.compat.stata.factor_variables import expand_factor_terms


def _data():
    rng = np.random.default_rng(88)
    g = rng.integers(1, 4, 150)
    x = rng.normal(size=len(g))
    y = 2 + g + x * g + rng.normal(size=len(g))
    return pd.DataFrame({"x": x, "g": g, "y": y, "d": rng.binomial(1, 0.45, len(y))})


@pytest.mark.parametrize("term", ["i.g##c.x", "i.g#c.x", "ib2.g##c.x", "c.x##c.x"])
@pytest.mark.parametrize("method", ["regress", "logit"])
def test_predict_original_columns_with_subset_of_levels(term, method):
    d = _data()
    rows = d.g == 3
    fit = regress(d, "y", [term]) if method == "regress" else logit(d, "d", [term])
    newdata = d.loc[rows, ["g", "x"]].copy()
    expected = fit.predict()[rows]
    np.testing.assert_allclose(fit.predict(newdata=newdata), expected, atol=1e-12)
    assert list(newdata.columns) == ["g", "x"]
    if "g" in term:
        with pytest.raises(ValueError, match="unseen|observed"):
            fit.predict(newdata=newdata.assign(g=4))


@pytest.mark.parametrize("method", ["regress", "logit", "xtreg"])
def test_original_factor_without_active_columns_still_controls_prediction(method):
    d = _data().assign(g=0, id=np.arange(150) // 10)
    command, y, options = {
        "regress": (regress, "y", {}),
        "logit": (logit, "d", {}),
        "xtreg": (xtreg_fe, "y", {"fe": "id"}),
    }[method]
    fit = command(d, y, ["x", "i.g"], **options)
    with pytest.raises(ValueError, match="unseen"):
        fit.predict(newdata=d.assign(g=4))
    raw = pd.DataFrame({"x": pd.Series([1, pd.NA, 3], dtype="Float64"), "g": [0, 0, np.nan]})
    predictions = fit.predict(newdata=raw)
    assert len(predictions) == 3 and np.isfinite(predictions[0])
    assert np.isnan(predictions[1:]).all()


@pytest.mark.parametrize("model", [Logit, Probit, Poisson])
def test_normalized_glm_weights_exclude_zero_and_nullable_missing(model):
    d = _data()
    weights = pd.Series(1.0, index=d.index, dtype="Float64")
    weights.loc[[0, 1]] = [0, pd.NA]
    fit = model(d, "d", ["x"], weights=weights).fit()
    reference = model(d.iloc[2:], "d", ["x"]).fit()
    assert fit.sample.sample_mask == [False, False] + [True] * (len(d) - 2)
    np.testing.assert_allclose(fit.variance.values, reference.variance.values, rtol=1e-10, atol=0)


@pytest.mark.parametrize("estimator", [Logit, Probit, Poisson])
def test_glm_extreme_weight_units_and_prediction_isolation(estimator):
    d = _data()
    result = estimator(d, "d", ["x"], weights=np.full(len(d), 1e308)).fit()
    plain = estimator(d, "d", ["x"]).fit()
    np.testing.assert_allclose(result.variance.values, plain.variance.values, rtol=1e-12)
    expected = plain.predict("mu")
    plain.predict("xb")[:] = 0
    np.testing.assert_array_equal(plain.predict("mu"), expected)


def test_probit_cannot_report_count_ratios():
    with pytest.raises(ValueError, match="eform"):
        Probit(_data(), "d", ["x"]).fit(eform=True)


@pytest.mark.parametrize("method", ["regress", "logit"])
@pytest.mark.parametrize("missing_level", [1, 0])
def test_empty_interaction_cells_do_not_report_unsupported_effects(method, missing_level):
    d = _data()
    d["g"] -= 1
    d["j"] = np.arange(len(d)) % 2
    d = d.loc[~((d.g == missing_level) & (d.j == 0))]
    fit = (regress if method == "regress" else logit)(d, "y" if method == "regress" else "d", ["i.g##i.j"])
    result = fit.margins()
    assert np.isnan(result.params["1.g"]) and np.isnan(result.params["1.j"])
    assert np.isnan(result.bse["1.g"]) and np.isnan(result.pvalues["1.j"])
    assert np.isnan(result.params["2.g"]) == (missing_level == 0)
    if missing_level:
        assert "1o.g#1o.j" in fit.variance.row_names
        if method == "regress":
            assert result.params["2.g"] == pytest.approx(1.634441213, rel=1e-6)
            assert result.bse["2.g"] == pytest.approx(0.407745991, rel=1e-6)


@pytest.mark.parametrize("method", ["regress", "logit"])
def test_no_within_level_slope_is_not_a_finite_contrast(method):
    d = _data()
    d.loc[d.g == 2, "x"] = 0.0
    fit = (regress if method == "regress" else logit)(d, "y" if method == "regress" else "d", ["i.g##c.x"])
    result = fit.margins()
    assert result.nonestimable == ("2.g",)
    assert np.isnan(result.params["2.g"])
    assert np.isfinite(result.params["3.g"]) and np.isfinite(result.params["x"])


def test_factor_base_is_consistent_across_terms():
    d = _data()
    reference = regress(d, "y", ["ib2.g##c.x"])
    for spec in (["ib2.g", "x", "i.g#c.x"], ["i.g", "x", "ib2.g#c.x"]):
        fit = regress(d, "y", spec)
        assert fit.variance.row_names == reference.variance.row_names
        np.testing.assert_allclose(fit.variance.values, reference.variance.values)
        assert fit.margins().params == pytest.approx(reference.margins().params)
    with pytest.raises(ValueError, match="conflicting base"):
        regress(d, "y", ["ib2.g", "ib1.g"])


def test_plain_variable_copy_and_eligibility_preserved():
    d = _data()
    df, cols = expand_factor_terms(d, ["c.x", "x"])
    assert cols == ["x"]
    df["x"] += 1
    assert (df["x"] != d["x"]).all()


def test_interaction_omission_depends_on_complete_specification():
    d = _data()
    _, cols = expand_factor_terms(d, ["i.g#c.x"])
    assert cols == ["1b.g#c.x", "2.g#c.x", "3.g#c.x"]
    _, cols = expand_factor_terms(d, ["i.g#c.x", "x"])
    assert cols == ["2.g#c.x", "3.g#c.x", "x"]
    _, cols = expand_factor_terms(d, ["x", "i.g#c.x"])
    assert cols == ["x", "2.g#c.x", "3.g#c.x"]


@pytest.mark.parametrize("bad", [-1, 1.5, np.inf])
def test_invalid_numeric_factor_levels_are_not_silently_recoded(bad):
    d = _data()
    d["g"] = d.g.astype(float)
    d.loc[2, "g"] = bad
    with pytest.raises(ValueError, match="nonnegative integers"):
        regress(d, "y", ["i.g"])


def test_numeric_categorical_respects_explicit_base():
    d = _data()
    expected = regress(d, "y", ["ib2.g"])
    actual = regress(d.assign(g=pd.Categorical(d.g, categories=[0, 1, 2, 3])), "y", ["ib2.g"])
    assert actual.variance.row_names == ["1.g", "2b.g", "3.g", "_cons"]
    np.testing.assert_allclose(actual.variance.values, expected.variance.values, atol=1e-13)
