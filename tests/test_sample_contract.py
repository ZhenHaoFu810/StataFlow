"""Sample membership across factor expansion and multiple estimator families."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from stataflow import areg, ivreghdfe, ivregress_2sls, logit, ppmlhdfe, reghdfe, regress, xtreg_fe
from stataflow.compat.stata.factor_variables import expand_factor_terms
from stataflow.results.result import IVInfo, ResultSchema


def _factor_data() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "y": [1, 3, 4, 6, 4, 9, -5],
            "x": [0, 1, 2, 0, 1, 2, 3],
            "g": [0, 0, 0, 1, 1, 1, np.nan],
            "j": [0, 1, 0, 1, 0, 1, 1],
            "z": [0, 2, 2, 0, 1, 3, 4],
        },
        index=[0, 0, 2, 3, 4, 5, 5],
    )


@pytest.mark.parametrize(
    "estimate, expected",
    [
        (lambda d: regress(d, "y", ["x", "i.g"]), 1.5),
        (lambda d: xtreg_fe(d, "y", ["x", "i.g"], fe="j"), 1.5),
        (lambda d: areg(d, "y", ["x", "i.g"], absorb="j"), 1.5),
        (lambda d: reghdfe(d, "y", ["x", "i.g"], absorb="j"), 1.5),
        (lambda d: ivregress_2sls(d, "y", ["i.g"], ["x"], ["z"]), 1.8),
        (lambda d: ivreghdfe(d, "y", ["i.g"], ["x"], ["z"], absorb="j"), 1.4),
    ],
    ids=["regress", "xtreg", "areg", "reghdfe", "ivregress", "ivreghdfe"],
)
def test_factor_sample_matches_stata_across_types(estimate, expected):
    """A missing indicator is not the base level, even with duplicate index labels."""
    data = _factor_data()
    clean = estimate(data.dropna())
    for dtype in ("float64", "Int64", "category"):
        result = estimate(data.astype({"g": dtype}))
        assert result.sample.nobs == 6
        assert result.sample.sample_mask == [True] * 6 + [False]
        assert next(c.beta for c in result.coefficients if c.name == "x") == pytest.approx(expected)
        np.testing.assert_allclose(result.variance.values, clean.variance.values, atol=1e-12)


@pytest.mark.parametrize("term", ["i.g", "i.g##c.x", "i.g#c.x", "i.g##i.j"])
def test_omitted_factor_still_screens_missing_rows(term):
    """A factor can contribute no columns and still determine eligibility."""
    data = _factor_data()
    data["g"] = [1.0] * 6 + [np.nan]
    result = regress(data, "y", [term] if term == "i.g##c.x" else ["x", term])
    assert result.sample.sample_mask == [True] * 6 + [False]
    if term == "i.g##i.j":
        assert "1.j" in result.variance.row_names


@pytest.mark.parametrize("method", ["reghdfe", "ivreghdfe", "ppmlhdfe"])
def test_singletons_cannot_supply_the_base(method):
    rng = np.random.default_rng(773)
    data = pd.DataFrame(
        {
            "y": rng.poisson(4, 180) + 1,
            "g": rng.integers(1, 4, 180),
            "x": rng.normal(size=180),
            "id": np.arange(180) // 10,
        }
    )
    data["z"] = data.x + rng.normal(size=len(data))
    data.loc[0, ["id", "g"]] = [1000, 0]

    def fit(d):
        if method == "ivreghdfe":
            return ivreghdfe(d, "y", ["i.g"], ["x"], ["z"], absorb="id")
        wrapper = reghdfe if method == "reghdfe" else ppmlhdfe
        return wrapper(d, "y", ["i.g##c.x"], absorb="id")

    result = fit(data)
    clean = fit(data.iloc[1:])
    assert result.sample.sample_mask == [False] + [True] * 179
    assert result.variance.row_names == clean.variance.row_names
    assert result.variance.row_names[0] == ("x" if method == "ivreghdfe" else "1b.g")
    np.testing.assert_allclose(result.variance.values, clean.variance.values, atol=1e-11)
    assert "0b.g" not in result.variance.row_names
    if method == "reghdfe":
        keep = reghdfe(data, "y", ["i.g"], absorb="id", keepsingletons=True)
        assert keep.sample.nobs == 180 and keep.variance.row_names[0] == "0b.g"


def test_separated_ppml_groups_cannot_supply_the_base():
    d = pd.DataFrame({"id": np.arange(100) // 10, "g": np.arange(100) % 3 + 1, "y": 1 + np.arange(100) % 5})
    d.loc[d.id == 0, ["g", "y"]] = [0, 0]
    fit = ppmlhdfe(d, "y", ["i.g"], absorb="id")
    assert fit.sample.nobs == 90
    assert fit.variance.row_names[0] == "1b.g"


def test_instrument_factor_without_variation_still_screens():
    """Exclude missing instruments even if their active expansion is empty."""
    data = _factor_data()
    data["g"] = [1.0] * 6 + [np.nan]
    result = ivregress_2sls(data, "y", [], ["x"], ["z", "i.g"])
    assert result.sample.sample_mask == [True] * 6 + [False]


def test_discrete_groups_and_generated_missing_values():
    """Record mutually exclusive levels for discrete counterfactuals."""
    data = pd.DataFrame({"g": [0, 1, 2, np.nan], "x": [0.1, 1.3, 4.1, 2.8]})
    expanded, names = expand_factor_terms(data, ["i.g##c.x"])
    assert expanded.attrs["stataflow_factor_groups"] == {"g": ["1.g", "2.g"]}
    assert expanded.loc[3, [name for name in names if name != "x"]].isna().all()
    assert list(data.columns) == ["g", "x"]


def test_levels_are_selected_from_positive_weight_sample():
    """The base level must be observed among positive-weight complete cases."""
    d = _factor_data().dropna()
    d["g"] = [0, 1, 1, 2, 2, 2]
    d["w"] = [0, 1, 2, 1, 2, 3]
    for weights in ("w", d["w"].to_numpy()):
        result = regress(d, "y", ["i.g"], aweight=weights)
        assert result.sample.nobs == 5
        assert result.variance.row_names == ["1b.g", "2.g", "_cons"]


@pytest.mark.parametrize("name", ["_stataflow_row_id", "_stataflow_weights"])
def test_scratch_column_names_are_valid_regressors(name):
    d = _factor_data().dropna().rename(columns={"x": name})
    d["w"] = np.arange(1, len(d) + 1)
    renamed = d.rename(columns={name: "x"})
    fit = reghdfe(d, "y", [name], absorb="j", aweight="w")
    ref = reghdfe(renamed, "y", ["x"], absorb="j", aweight="w")
    assert fit.coefficients[0].beta == pytest.approx(ref.coefficients[0].beta)
    np.testing.assert_allclose(fit.variance.values, ref.variance.values, atol=1e-13)


def test_unused_numeric_categories_do_not_determine_base():
    """Ignore levels absent from the estimation sample."""
    d = _factor_data()
    d["g"] = pd.Categorical(d["g"], categories=[-1, 0, 1, 2])
    result = regress(d, "y", ["i.g"])
    assert result.variance.row_names == ["0b.g", "1.g", "_cons"]
    assert result.sample.nobs == 6


def test_glm_and_count_models_retain_single_level_sample_screen():
    """Models must see the original eligibility after categorical expansion."""
    rng = np.random.default_rng(702)
    d = pd.DataFrame({"x": rng.normal(size=100), "g": [1.0] * 99 + [np.nan], "id": np.arange(100) // 10})
    d["y"] = rng.binomial(1, 0.5, size=len(d))
    for result in (logit(d, "y", ["x", "i.g"]), ppmlhdfe(d, "y", ["x", "i.g"], absorb="id")):
        assert result.sample.sample_mask == [True] * 99 + [False]


def test_iv_test_identity_survives_serialization_and_old_payloads():
    """Distinguish reported score, Sargan and Hansen tests across round trips."""
    result = ResultSchema()
    result.iv = IVInfo(overidentification_label="Score chi2")
    payload = result.to_dict()
    assert ResultSchema.from_dict(payload).iv.overidentification_label == "Score chi2"
    del payload["iv"]["overidentification_label"]
    assert ResultSchema.from_dict(payload).iv.overidentification_label is None
