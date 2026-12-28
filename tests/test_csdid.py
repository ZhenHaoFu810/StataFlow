"""Panel pairing, first stages and inference for the three CSDID methods."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from scipy.stats import chi2

from stataflow import csdid
from stataflow.results.result import ResultSchema

METHODS = ("reg", "dripw", "drimp")


def _panel() -> pd.DataFrame:
    """Create a two-period panel with different covariate distributions."""
    unit = np.repeat(np.arange(12), 2)
    time = np.tile([1, 2], 12)
    x = np.repeat([-2, -1, 0, 1, 2, 3, -1, 0, 1, 1, 2, 2], 2)
    cohort = np.where(unit < 6, 0, 2)
    change = 1.5 + 0.3 * x + np.where(cohort == 2, 4.5, 0.0)
    y = unit**2 + (time == 2) * change
    return pd.DataFrame({"id": unit, "time": time, "cohort": cohort, "x": x, "y": y})


@pytest.mark.parametrize("method", METHODS)
def test_pairing_uses_only_complete_units_and_baseline_covariates(method):
    data = _panel()
    data.loc[data.time == 2, "x"] = 100 - data.loc[data.time == 2, "x"] ** 2
    data.loc[(data.id == 2) & (data.time == 2), "x"] = np.nan
    data.loc[(data.id == 9) & (data.time == 1), "y"] = np.nan
    data = data.sample(frac=1, random_state=49)
    data.index = np.zeros(len(data), dtype=int)

    model = csdid(data, "y", "id", "time", "cohort", method=method, xvars=["x"])
    result = model.estat("simple")
    expected = ~data.id.isin([2, 9])
    assert result.sample.sample_mask == expected.tolist()
    assert result.sample.nobs == 20
    assert result.sample.group_count == result.diagnostics.cluster_count == 10
    assert model._group_time_att[2, 2][1] == 5
    assert result.coefficients[0].beta == pytest.approx(4.5, abs=1e-12)
    assert result.coefficients[0].std_err == pytest.approx(0, abs=1e-12)


@pytest.mark.parametrize("method", METHODS)
@pytest.mark.parametrize("missing_side", [0, 2])
def test_no_shared_units_on_either_side_is_not_estimable(method, missing_side):
    data = _panel()
    keep = (data.cohort != missing_side) | (data.time == 1 + data.id % 2)
    with pytest.raises(ValueError, match="no group-time ATT|N=0|not estimable"):
        csdid(data[keep], "y", "id", "time", "cohort", method=method, xvars=["x"])


def test_reg_without_covariates_uses_paired_means_and_standard_errors():
    data = _panel()
    data.loc[(data.id == 8) & (data.time == 1), "y"] = np.nan
    data.loc[(data.id == 3) & (data.time == 2), "y"] = np.nan
    paired = data.pivot(index="id", columns="time", values="y").dropna()
    dy = paired[2] - paired[1]
    treat = dy[dy.index >= 6]
    control = dy[dy.index < 6]
    expected_var = treat.var(ddof=0) / len(treat) + control.var(ddof=0) / len(control)
    row = csdid(data, "y", "id", "time", "cohort").estat("simple").coefficients[0]
    assert row.beta == pytest.approx(treat.mean() - control.mean(), abs=1e-12)
    assert row.std_err == pytest.approx(np.sqrt(expected_var), abs=1e-12)


@pytest.mark.parametrize("method", METHODS)
def test_unsupported_options_and_unusable_covariates_are_explicit(method):
    data = _panel()
    with pytest.raises(ValueError, match="vce"):
        csdid(data, "y", "id", "time", "cohort", method=method, xvars=["x"], vce="robust")
    with pytest.raises(ValueError, match="xvars|covariate"):
        csdid(data, "y", "id", "time", "cohort", method=method, xvars=["missing"])
    with pytest.raises(ValueError, match="xvars|covariate"):
        csdid(data, "y", "id", "time", "cohort", method=method, xvars="x")
    with pytest.raises(ValueError, match="duplicate"):
        csdid(pd.concat([data, data.iloc[:1]]), "y", "id", "time", "cohort", method=method, xvars=["x"])


@pytest.mark.parametrize("method", ["dripw", "drimp"])
def test_separated_propensity_does_not_return_an_unadjusted_effect(method):
    data = _panel()
    data["x"] = data["x"] + 20 * (data["cohort"] == 2)
    with pytest.raises(ValueError, match="propensity|overlap|separat"):
        csdid(data, "y", "id", "time", "cohort", method=method, xvars=["x"])


@pytest.mark.parametrize("method", METHODS)
def test_permuting_rows_preserves_every_aggregate_and_covariance(method):
    rng = np.random.default_rng(159)
    units = np.repeat(np.arange(90), 6)
    time = np.tile(np.arange(6), 90)
    cohort = np.repeat(np.repeat([0, 2, 4], 30), 6)
    x = rng.normal(size=len(time)) + 0.2 * (cohort == 2)
    y = np.sin(x) + rng.normal(size=len(time)) + (cohort > 0) * (time >= cohort)
    data = pd.DataFrame({"id": units, "time": time, "cohort": cohort, "x": x, "y": y, "region": units // 3})
    data.loc[(units % 10 == 0) & (time == 3), "x"] = np.nan
    data.loc[(units % 7 == 0) & (time == 2), "y"] = np.nan
    models = [
        csdid(d, "y", "id", "time", "cohort", method=method, xvars=["x"], cluster="region", notyet=True)
        for d in [data, data.sample(frac=1, random_state=14), data.iloc[::-1]]
    ]
    for agg in ["simple", "event", "group", "calendar", "pretrend"]:
        base = models[0].estat(agg)
        for model in models[1:]:
            result = model.estat(agg)
            assert result.coefficients == base.coefficients
            assert result.variance == base.variance
            assert result.did == base.did


def test_reject_non_boolean_notyet_before_selecting_controls():
    with pytest.raises(ValueError, match="notyet.*bool"):
        csdid(_panel(), "y", "id", "time", "cohort", notyet="False")


def test_tuple_covariates_use_the_same_panel_columns_as_a_list():
    data = _panel()
    requested = csdid(data, "y", "id", "time", "cohort", xvars=("x",))
    expected = csdid(data, "y", "id", "time", "cohort", xvars=["x"])
    assert requested.estat("simple").coefficients == expected.estat("simple").coefficients


@pytest.mark.parametrize("name", ["id", "region", "y", "x", "cohort", "time"])
def test_nonfinite_and_complex_inputs_do_not_enter_panel_contrasts(name):
    data = _panel()
    data["region"] = data["id"] // 3
    if name in ("id", "region"):
        data[name] = data[name].replace(0, np.inf)
    else:
        data[name] = data[name].astype(complex) + 1j
    with pytest.raises(ValueError, match=f"finite.*'{name}'"):
        csdid(data, "y", "id", "time", "cohort", xvars=["x"], cluster="region")


def test_duplicate_input_column_label_is_rejected():
    data = _panel()
    data = pd.concat([data, data[["x"]]], axis=1)
    with pytest.raises(ValueError, match="duplicate.*column"):
        csdid(data, "y", "id", "time", "cohort", xvars=["x"])


def test_single_active_cluster_after_pairing_is_rejected():
    data = _panel()
    data["region"] = (data.id == 4).astype(int)
    data.loc[(data.id == 4) & (data.time == 2), "y"] = np.nan
    with pytest.raises(ValueError, match="at least two.*cluster"):
        csdid(data, "y", "id", "time", "cohort", cluster="region")


def test_singular_pretrend_does_not_produce_a_negative_or_spurious_wald_test():
    rng = np.random.default_rng(160)
    unit = np.repeat(np.arange(90), 6)
    time = np.tile(np.arange(1, 7), 90)
    data = pd.DataFrame(
        dict(id=unit, time=time, cohort=np.repeat([0, 4, 5], 180), region=unit % 3, y=rng.normal(size=len(unit)))
    )
    model = csdid(data, "y", "id", "time", "cohort", cluster="region")
    assert np.isfinite(model.estat("simple").coefficients[0].std_err)
    with pytest.raises(ValueError, match="pretrend.*singular|singular.*pretrend"):
        model.estat("pretrend")


def test_off_grid_periods_are_rejected_without_dropping_regular_sparse_panels():
    data = _panel()
    data["time"] *= 2
    data["cohort"] *= 2
    late = data[data.time == 4].copy()
    late["time"] = 8
    regular = csdid(pd.concat([data, late]), "y", "id", "time", "cohort")
    assert set(regular._group_time_att) == {(4, 4), (4, 8)}
    late["time"] = 7
    with pytest.raises(ValueError, match="time.*grid"):
        csdid(pd.concat([data, late]), "y", "id", "time", "cohort")


@pytest.mark.parametrize("method", METHODS)
def test_rank_deficient_outcome_model_never_falls_back_to_unadjusted_did(method):
    data = _panel()
    data["alias"] = 3 * data["x"] - 1
    with pytest.raises(ValueError, match="cohort 2, period 2: .*rank-deficient|singular"):
        csdid(data, "y", "id", "time", "cohort", method=method, xvars=["x", "alias"])


def test_influence_columns_reuse_the_categorical_panel_index():
    data = _panel()
    data["id"] = pd.Categorical("u" + data.id.astype(str))
    late = data[data.time == 2].assign(time=3)
    model = csdid(pd.concat([data, late]), "y", "id", "time", "cohort")
    assert isinstance(model._units, pd.CategoricalIndex)
    for pair in [(2, 2), (2, 3)]:
        assert model._rifgt[pair].index is model._units
        assert model._rifwt[pair].index is model._units
    assert model.estat("simple").coefficients[0].beta == pytest.approx(4.6)


@pytest.mark.parametrize(
    ("method", "att", "se"),
    [
        ("reg", 4.6232941450781100, 0.32540205122679355),
        ("dripw", 4.6304074398319672, 0.32769926525360149),
        ("drimp", 4.6272084393707873, 0.32367250165591260),
    ],
)
def test_nearly_collinear_control_regression_is_not_silently_reduced(method, att, se):
    """Stata 17 retains both columns at 1e-4 and drops one at 1e-5 in this panel."""
    data = _panel()
    data.loc[data.time == 2, "y"] += np.sin(data.id)
    data["z"] = data.x + 1e-4 * np.cos(3 * data.id)
    kwargs = dict(method=method, xvars=["x", "z"])
    row = csdid(data, "y", "id", "time", "cohort", **kwargs).estat("simple").coefficients[0]
    np.testing.assert_allclose([row.beta, row.std_err], [att, se], rtol=1e-6, atol=0)

    data["z"] = data.x + 1e-5 * np.cos(3 * data.id)
    with pytest.raises(ValueError, match="cohort 2, period 2: .*rank-deficient"):
        csdid(data, "y", "id", "time", "cohort", **kwargs)


@pytest.mark.parametrize("method", METHODS)
@pytest.mark.parametrize("scale", [1e6, 1e-6])
def test_control_rank_handles_disparate_units_without_hiding_omissions(method, scale):
    data = _panel()
    data.loc[data.time == 2, "y"] += np.sin(data.id)
    original = data.x
    data["x"] = original * scale
    data["z"] = (original + 1e-3 * np.cos(3 * data.id)) / scale
    kwargs = dict(method=method, xvars=["x", "z"])
    row = csdid(data, "y", "id", "time", "cohort", **kwargs).estat("simple").coefficients[0]
    unscaled = data.assign(x=original, z=data.z * scale)
    expected = csdid(unscaled, "y", "id", "time", "cohort", **kwargs).estat("simple").coefficients[0]
    np.testing.assert_allclose([row.beta, row.std_err], [expected.beta, expected.std_err], rtol=1e-6, atol=0)

    data["z"] = (original + 1e-4 * np.cos(3 * data.id)) / scale
    with pytest.raises(ValueError, match="rank-deficient"):
        csdid(data, "y", "id", "time", "cohort", **kwargs)


def test_wald_pretrend_labels_survive_text_html_and_json():
    data = _panel()
    prior = data[data.time == 1].assign(time=0)
    prior["y"] -= np.sin(prior.id)
    result = csdid(pd.concat([data, prior]), "y", "id", "time", "cohort").estat("pretrend")
    for version in (result, ResultSchema.from_json(result.to_json())):
        fit = version.fit
        assert fit.model_df_num == 1
        assert fit.model_pvalue == pytest.approx(chi2.sf(fit.model_stat, 1))
        assert "Wald chi2(1)" in version.summary()
        assert "Prob > chi2" in version.summary()
        assert "Wald chi2(1)" in version.to_html()
        assert "Prob > F" not in version.summary()
        assert "F(1," not in version.to_html()


def test_no_pretrend_comparisons_have_no_model_test():
    result = csdid(_panel(), "y", "id", "time", "cohort").estat("pretrend")
    assert result.did.pretrend_df == 0
    assert result.fit.model_test is result.fit.model_stat is result.fit.model_pvalue is None
    assert result.fit.f_stat is result.fit.f_pvalue is None
    assert "No pre-treatment comparisons" in result.summary()
    assert "Wald chi2" not in result.to_html()


def _integer_effects(shift: float = 7.0) -> pd.DataFrame:
    city = np.repeat(np.arange(1, 121), 6)
    year = np.tile(np.arange(2001, 2007), 120)
    cohort = np.repeat([0, 2004, 2005], 240)
    y = city + year + (2 * (city % 2) - 1) * (year - 2000)
    y = y + shift * ((cohort == 2004) & (year == 2005))
    return pd.DataFrame(dict(city=city, year=year, cohort=cohort, y=y))


def test_exact_zero_selection_keeps_full_cell_evidence_and_warns():
    model = csdid(_integer_effects(), "y", "city", "year", "cohort")
    assert len(model._group_time_att) == 10
    assert all(se > 0 for se in model._group_time_se.values())
    assert model._group_time_att[2004, 2004] == (0.0, 40)
    assert model._group_time_att[2004, 2005] == (7.0, 40)
    assert set(model.params) == {"Post_avg", 1}
    assert model.estat("group").variance.row_names == ["g2004"]
    assert model.estat("calendar").variance.row_names == ["t2005"]
    assert model.estat("pretrend").did.pretrend_df == 0
    for kind in ("event", "simple", "group", "calendar", "pretrend"):
        result = model.estat(kind)
        message = " ".join(result.diagnostics.warnings)
        assert "exact-zero" in message and "(2004, 2004)" in message and "(2005, 2006)" in message
        assert "(2004, 2005)" not in message
        assert "exact-zero" in result.summary() and "exact-zero" in result.to_html()
    row = model.estat("simple").coefficients[0]
    assert row.beta == 7
    assert row.std_err == pytest.approx(0.44721359549996, rel=1e-12)
    # Recovery recipe in the support matrix includes every estimable post cell.
    cells = [cell for (g, t), cell in model._group_time_att.items() if t >= g]
    mean = sum(att * count for att, count in cells) / sum(count for _, count in cells)
    assert mean == 1.4


def test_tiny_nonzero_effects_are_never_screened_by_a_tolerance():
    data = _integer_effects()
    small = 2.0**-25
    data.loc[(data.cohort == 2005) & (data.year == 2005), "y"] += small
    model = csdid(data, "y", "city", "year", "cohort")
    assert set(model.params) == {"Post_avg", 0, 1}
    assert model.params[0] == small
    assert model.estat("simple").coefficients[0].beta == pytest.approx((7 + small) / 2, abs=1e-12)


def test_all_zero_estimable_cells_remain_available_as_a_documented_extension():
    model = csdid(_integer_effects(0), "y", "city", "year", "cohort")
    assert len(model._group_time_att) == 10
    assert set(model.params) == {"Pre_avg", "Post_avg", -3, -2, -1, 0, 1, 2}
    for kind in ("event", "simple", "group", "calendar"):
        result = model.estat(kind)
        assert all(row.beta == 0 and row.std_err > 0 for row in result.coefficients)
        assert any("all zero" in msg and "Python extension" in msg for msg in result.diagnostics.warnings)
