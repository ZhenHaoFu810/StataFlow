"""Offline Stata 17 regression checks for IV inference and reporting."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from scipy.stats import chi2, norm

from stataflow.compat.stata import ivreghdfe, ivregress_2sls
from stataflow.estimators import IVAbsorbingOLS
from stataflow.estimators._stock_yogo import stock_yogo_critical_values
from stataflow.results.result import ResultSchema


def _iv_sample() -> pd.DataFrame:
    data = pd.DataFrame(np.random.default_rng(7).normal(size=(60, 5)), columns=list("xwzqe"))
    data["x"] += data.z + data.q
    data["y"] = 0.1 * data.x + 0.1 * data.w + data.e
    data["g"] = np.repeat(np.arange(12), 5)
    return data


@pytest.mark.parametrize(
    "vce, wald, excluded_f, excluded_p, denominator",
    [
        ("ols", 4.347451869106949, 42.7418809425618, 5.36389161085533e-12, 56),
        ("robust", 3.919786520376196, 54.121100131986, 8.23553150072227e-14, 56),
        ("cluster g", 4.407743348837991, 73.5361865213219, 4.30478946423630e-7, 11),
    ],
)
def test_first_stage_is_separate_from_structural_inference(vce, wald, excluded_f, excluded_p, denominator):
    """Reference values from e(chi2) and estat firststage's r(singleresults)."""
    data = _iv_sample()
    args = (data, "y", ["w"], ["x"], ["z", "q"])
    plain = ivregress_2sls(*args, vce=vce)
    result = ivregress_2sls(*args, vce=vce, first=True)
    assert plain.fit == result.fit
    assert plain.coefficients == result.coefficients
    assert plain.variance == result.variance
    assert not plain.iv.first_stage
    assert result.fit.model_test == "Wald chi2"
    assert result.fit.model_stat == pytest.approx(wald, rel=1e-10)
    assert result.fit.model_df_num == result.fit.df_model == 2
    assert result.fit.model_pvalue == pytest.approx(chi2.sf(wald, 2), rel=1e-10)
    assert result.fit.df_resid is result.fit.model_df_den is None
    assert result.fit.f_stat is result.fit.f_pvalue is None
    for row in result.coefficients:
        assert row.t_stat == pytest.approx(row.beta / row.std_err)
        assert row.p_value == pytest.approx(2 * norm.sf(abs(row.t_stat)), rel=1e-10)
        assert row.ci_low == pytest.approx(row.beta - norm.ppf(0.975) * row.std_err)
        assert row.ci_high == pytest.approx(row.beta + norm.ppf(0.975) * row.std_err)
    assert "P>|z|" in result.summary()
    stage = result.first_stage["x"]
    assert result.iv.first_stage == [{"name": "x", **stage}]
    assert stage["f_stat"] == pytest.approx(excluded_f, rel=1e-10)
    assert stage["f_pvalue"] == pytest.approx(excluded_p, rel=1e-9, abs=0)
    assert (stage["df"], stage["df_r"]) == (2, denominator)
    assert stage["partial_r2"] == pytest.approx(0.604194861276952, rel=1e-10)
    assert stage["shea_r2"] == pytest.approx(stage["partial_r2"])


@pytest.mark.parametrize(
    "vce, label, statistic, pvalue",
    [
        ("ols", "Sargan", 0.1283217001179038, 0.7201785436231809),
        ("robust", "Robust score", 0.1743127560335509, 0.6763070264035109),
        ("cluster g", None, None, None),
    ],
)
def test_2sls_overid_is_scale_invariant_and_serialized(vce, label, statistic, pvalue):
    """Stata reports no cluster-robust overidentification test after 2SLS."""
    data = _iv_sample()
    for multiplier in (1.0, 10.0, -0.01):
        result = ivregress_2sls(data.assign(y=multiplier * data.y), "y", ["w"], ["x"], ["z", "q"], vce=vce)
        restored = ResultSchema.from_json(result.to_json())
        assert restored.iv == result.iv
        assert restored.fit == result.fit
        assert restored.iv.overidentification_label == label
        assert restored.diagnostics.hansen_j is None
        assert not hasattr(result, "hansen_j")
        summary = restored.summary()
        assert "Hansen J" not in summary
        if label:
            assert label in summary
            assert restored.iv.overidentification_stat == pytest.approx(statistic, rel=1e-10)
            assert restored.iv.overidentification_pvalue == pytest.approx(pvalue, rel=1e-10)
            assert restored.iv.overidentification_df == 1
        else:
            assert restored.iv.overidentification_stat is restored.iv.overidentification_pvalue is None
            assert restored.iv.overidentification_df is None
            assert "estat overid" in summary and "cluster" in summary
        if vce == "ols":
            assert "Basmann" in summary
            assert result.sargan == result.iv.overidentification_stat
            assert result.iv.basmann_stat == pytest.approx(0.1200236140134519, rel=1e-10)
            assert result.iv.basmann_pvalue == pytest.approx(0.729008879652379, rel=1e-10)
        else:
            assert result.iv.basmann_stat is result.iv.basmann_pvalue is None


def test_omitted_instruments_do_not_create_overidentification():
    data = _iv_sample()
    data["twice_z"] = 2 * data.z
    result = ivregress_2sls(data, "y", ["w"], ["x"], ["z", "twice_z"], first=True)
    assert result.iv.overidentification_stat is None
    assert result.iv.overidentification_label is None
    assert result.first_stage["x"]["df"] == 1
    assert result.first_stage["x"]["df_r"] == 57
    assert "twice_z" in result.diagnostics.warnings[0]


def test_ivregress_noconstant_and_negative_structural_r2():
    data = _iv_sample()
    result = ivregress_2sls(data, "y", ["w"], ["x"], ["z", "q"], noconstant=True, first=True)
    assert result.fit.model_stat is result.fit.model_pvalue is None
    assert result.fit.r2 is result.fit.r2_adj is None
    assert result.first_stage["x"]["r2"] is None
    assert result.first_stage["x"]["partial_r2"] == pytest.approx(0.600077966573828)
    assert result.iv.overidentification_stat == pytest.approx(0.1490441002260612)
    data["y"] -= 0.1838 * data.x + 0.225 * data.w
    result = ivregress_2sls(data, "y", ["w"], ["x"], ["z", "q"])
    assert result.fit.mss < 0
    assert result.fit.r2 is result.fit.r2_adj is None
    assert result.fit.model_stat == pytest.approx(1.744915215063941e-6, rel=1e-8, abs=0)


def test_rank_deficient_cluster_tests_use_independent_restrictions():
    """Stata uses the model df for chi2 but the estimable rank for the first stage."""
    data = _iv_sample()
    data["g"] %= 2
    result = ivregress_2sls(data, "y", ["w"], ["x"], ["z", "q"], vce="cluster g", first=True)
    assert result.fit.rank == 1
    assert result.fit.model_df_num == 2
    assert result.fit.model_stat == pytest.approx(9.188111430444639, rel=1e-10)
    stage = result.first_stage["x"]
    assert stage["df"] == stage["df_r"] == 1
    assert stage["f_stat"] == pytest.approx(840.66582007836666, rel=1e-10)


def test_absorbed_gmm_hansen_j_and_robust_vce():
    data = _iv_sample()
    for multiplier in (1, 10):
        result = ivreghdfe(
            data.assign(y=multiplier * data.y),
            "y",
            ["w"],
            ["x"],
            ["z", "q"],
            absorb="g",
            vce="robust",
            estimator="gmm2s",
        )
        row = next(c for c in result.coefficients if c.name == "x")
        assert row.std_err == pytest.approx(multiplier * 0.15602648786409165, rel=1e-10)
        assert result.iv.overidentification_label == "Hansen J"
        assert result.iv.overidentification_stat == pytest.approx(0.01927713964417329, rel=1e-10)
        assert result.iv.overidentification_pvalue == pytest.approx(0.8895748941087904, rel=1e-10)
        assert result.iv.overidentification_pvalue == result.diagnostics.hansen_j_pvalue
        assert "Hansen J" in ResultSchema.from_json(result.to_json()).summary()


@pytest.mark.parametrize(
    "vce, excluded_f, excluded_p, denominator",
    [
        ("ols", 31.92263842412947, 2.3391917441142e-9, 45),
        ("robust", 61.72475159700766, 1.2638994783483e-13, 45),
        ("cluster g", 111.95584453959657, 4.8717424043436e-8, 11),
        ("cluster h", 40.491147283646875, 3.1650786500437e-5, 9),
    ],
)
def test_absorbed_first_stage_uses_finite_sample_f(vce, excluded_f, excluded_p, denominator):
    """Stata e(first) uses N-L-sdofminus for nonclustered F and G-1 for clustered F."""
    data = _iv_sample()
    data["h"] = np.arange(1, len(data) + 1) % 10
    args = (data, "y", ["w"], ["x"], ["z", "q"])
    result = ivreghdfe(*args, absorb="g", vce=vce, first=True)
    plain = ivreghdfe(*args, absorb="g", vce=vce)
    assert plain.fit == result.fit
    assert plain.coefficients == result.coefficients
    assert plain.variance == result.variance
    assert not plain.iv.first_stage
    stage = result.first_stage["x"]
    assert stage["f_stat"] == pytest.approx(excluded_f, rel=1e-10)
    assert stage["f_pvalue"] == pytest.approx(excluded_p, rel=1e-10, abs=0)
    assert (stage["df"], stage["df_r"]) == (2, denominator)
    assert stage["f_stat"] == pytest.approx(plain.iv.weak_identification_stat, rel=1e-10)
    assert stage["shea_r2"] == pytest.approx(0.58656910705703, rel=1e-10)
    assert ResultSchema.from_json(result.to_json()).iv.first_stage == [{"name": "x", **stage}]


def _multiple_endogenous_sample():
    data = _iv_sample()
    i = np.arange(1, len(data) + 1)
    data["j"], data["v"] = np.sin(i / 3), np.cos(i / 4)
    data["u"] = data.w + data.v + data.z + np.sin(10 * i)
    data["h"] = i % 10
    return data


@pytest.mark.parametrize(
    "vce, weak_f",
    [
        ("ols", 7.373884488768124),
        ("robust", 9.44366985772589),
        ("cluster g", 8.275058812704289),
        ("cluster h", 10.290385766690664),
    ],
)
def test_absorbed_multiple_endogenous_uses_rank_test(vce, weak_f):
    """Shea R-squared and joint rank tests differ from each marginal first stage."""
    data = _multiple_endogenous_sample()
    result = ivreghdfe(data, "y", ["w"], ["x", "u"], ["z", "q", "j", "v"], absorb="g", vce=vce, first=True)
    assert result.first_stage["x"]["shea_r2"] == pytest.approx(0.49083904869896, rel=1e-10)
    assert result.first_stage["u"]["shea_r2"] == pytest.approx(0.4812524114233, rel=1e-10)
    assert result.iv.weak_identification_stat == pytest.approx(weak_f, rel=1e-10)
    assert result.iddf == 3
    assert result.iv.underidentification_pvalue == pytest.approx(chi2.sf(result.idstat, 3), rel=1e-10)


@pytest.mark.parametrize(
    "vce, se, rss, rmse, label",
    [
        ("ols", 0.145326644086839, 42.3247581996357, 0.959220224517037, "Sargan"),
        ("robust", 0.156060918924866, 42.3556484001172, 0.959570198172046, "Hansen J"),
        ("cluster g", 0.133970257995496, 42.6203152377705, 0.864710835327519, "Hansen J"),
        ("cluster h", 0.148775287683329, 42.1227217567205, 0.956928075947927, "Hansen J"),
    ],
)
def test_absorbed_gmm_reports_structural_residuals_and_model_rank(vce, se, rss, rmse, label):
    """Three exclusions prevent the instrument count from matching model degrees of freedom by chance."""
    data = _multiple_endogenous_sample()
    result = ivreghdfe(data, "y", ["w"], ["x"], ["z", "q", "j"], absorb="g", estimator="gmm2s", vce=vce)
    assert next(c.std_err for c in result.coefficients if c.name == "x") == pytest.approx(se, rel=1e-10)
    assert result.fit.rss == pytest.approx(rss, rel=1e-10)
    assert result.fit.rmse == pytest.approx(rmse, rel=1e-10)
    residuals = result.predict(type="residuals")
    np.testing.assert_allclose(pd.Series(residuals).groupby(data.g).mean(), 0, atol=1e-12)
    assert residuals @ residuals == pytest.approx(rss, rel=1e-10)
    restored = ResultSchema.from_json(result.to_json())
    assert restored.iv.overidentification_label == label
    assert label in restored.summary() and label in restored.to_html()
    if label == "Sargan":
        assert restored.diagnostics.hansen_j is None
        assert "Hansen J" not in restored.summary()


def test_absorbed_noconstant_keeps_all_fixed_effects():
    data = _iv_sample()
    args = (data, "y", ["w"], ["x"], ["z", "q"])
    reference = ivreghdfe(*args, absorb="g", vce="robust", first=True)
    explicit = ivreghdfe(*args, absorb="g", vce="robust", first=True, noconstant=True)
    assert explicit.model.has_constant is False
    assert explicit.fit == reference.fit
    assert explicit.coefficients == reference.coefficients
    assert explicit.first_stage == reference.first_stage


def test_iv_heterogeneous_slopes_and_out_of_sample_are_explicitly_unsupported():
    data = _iv_sample()
    args = (data, "y", ["w"], ["x"], ["z", "q"])
    with pytest.raises(NotImplementedError, match="slope"):
        ivreghdfe(*args, absorb="g##c.w")
    result = ivreghdfe(*args, absorb="g")
    with pytest.raises(NotImplementedError, match="newdata"):
        result.predict(newdata=data)


def test_absorbed_omitted_instrument_and_exact_identification():
    data = _iv_sample()
    data["twice_z"] = 2 * data.z
    result = ivreghdfe(data, "y", ["w"], ["x"], ["z", "twice_z"], absorb="g", first=True)
    assert result.iv.excluded_instruments == ["z"]
    assert result.first_stage["x"]["df"] == 1
    assert result.iv.overidentification_label is result.iv.overidentification_stat is None
    assert "twice_z" in result.diagnostics.warnings[0]


@pytest.mark.parametrize("estimator", ["2sls", "gmm2s", "liml"])
def test_absorbed_one_cluster_is_rejected(estimator):
    data = _iv_sample()
    data["one"] = 1
    with pytest.raises(ValueError, match="at least 2 clusters"):
        ivreghdfe(data, "y", ["w"], ["x"], ["z", "q"], absorb="g", vce="cluster one", estimator=estimator)


def test_stock_yogo_uses_distinct_tables_and_marks_missing_entries():
    assert stock_yogo_critical_values("2sls", 2, 4) == {"10%": 16.87, "15%": 9.93, "20%": 7.54, "25%": 6.28}
    assert stock_yogo_critical_values("2sls", 1, 3)["25%"] == 7.80
    assert stock_yogo_critical_values("liml", 1, 3)["25%"] == 3.32
    assert all(np.isnan(value) for value in stock_yogo_critical_values("2sls", 3, 5).values())
    assert all(np.isnan(value) for value in stock_yogo_critical_values("liml", 1, 3, fuller=1).values())


def test_stock_yogo_critical_values_only_apply_to_iid_errors():
    data = _multiple_endogenous_sample()
    args = (data, "y", ["w"], ["x", "u"], ["z", "q", "j", "v"])
    result = ivreghdfe(*args, absorb="g")
    assert result.iv.weak_identification_critical_value == 16.87
    assert any("16.87" in warning for warning in result.diagnostics.warnings)
    for mode in ("robust", "cluster g"):
        result = ivreghdfe(*args, absorb="g", vce=mode)
        assert result.iv.weak_identification_critical_value is None
        assert not any("Stock-Yogo" in warning for warning in result.diagnostics.warnings)


def _iv_panel() -> pd.DataFrame:
    rng = np.random.default_rng(293)
    g = np.repeat(np.arange(40), 12)
    year = np.tile(np.arange(12), 40)
    w, z, q, u, e = rng.normal(size=(5, len(g)))
    x = 0.4 * w + 0.7 * z + 0.1 * q + u
    y = 0.15 * x + 0.1 * w + 0.1 * u + e + rng.normal(size=40)[g] + np.sin(year)
    return pd.DataFrame(dict(y=y, w=w, z=z, q=q, x=x, g=g, year=year))


@pytest.mark.parametrize("absorb", [["g"], ["g", "year"]])
def test_iv_absorbs_before_rank_checks_and_keeps_compact_prediction_state(absorb):
    """The retained prediction design scales with regressors, independently of FE levels."""
    data = _iv_panel()
    data["redundant"] = data.g % 3
    model = IVAbsorbingOLS(data, "y", ["w", "redundant"], ["x"], ["z", "q"], absorb)
    result = model.fit(vce="cluster", cluster="g", first=True)
    assert result.variance.row_names == ["x", "w"]
    assert "redundant" in result.diagnostics.warnings[0]
    assert model._design_matrix.shape == (len(data), 2)
    resid = result.predict(type="residuals")
    for group in absorb:
        np.testing.assert_allclose(pd.Series(resid).groupby(data[group]).mean(), 0, atol=1e-10)
    np.testing.assert_allclose(result.predict(type="xbd") + resid, data.y, atol=1e-12)
    np.testing.assert_allclose(result.predict(type="xb") + result.predict(type="d"), result.predict(type="xbd"))
    np.testing.assert_allclose(result.predict(type="dresiduals"), data.y - result.predict(type="xb"))
    assert result.fit.rss == pytest.approx(resid @ resid, rel=1e-10)


def test_shifted_absorbed_instrument_keeps_first_stage_variation():
    data = _iv_panel()
    data["z"] += 2e12

    def fit(d):
        return IVAbsorbingOLS(d, "y", ["w"], ["x"], ["z"], ["g", "year"]).fit(first=True)

    reference = fit(data.assign(z=data.z - 2e12))
    actual = fit(data)
    np.testing.assert_allclose(actual.variance.values, reference.variance.values, rtol=1e-10)
    np.testing.assert_allclose(actual.predict("residuals"), reference.predict("residuals"), atol=1e-10)


def test_iv_absorbed_singletons_and_duplicate_index_keep_original_row_positions():
    data = _iv_panel()
    data.index = np.arange(len(data)) // 3
    data.iloc[0, data.columns.get_loc("z")] = np.nan
    data.iloc[1, data.columns.get_loc("g")] = 1000
    result = ivreghdfe(data, "y", ["w"], ["x"], ["z", "q"], absorb="g")
    assert result.sample.sample_mask == [False, False] + [True] * (len(data) - 2)
    assert len(result.predict()) == len(data) - 2


@pytest.mark.parametrize("variable", ["x", "z", "w"])
@pytest.mark.parametrize("estimator", ["ivregress", "2sls", "gmm2s", "liml"])
def test_rescaling_iv_variables_preserves_rank_and_inference(variable, estimator):
    """Changing one variable's units must not change which restrictions are estimable."""
    data = _iv_sample()
    fit = ivregress_2sls if estimator == "ivregress" else ivreghdfe
    options = {} if estimator == "ivregress" else {"absorb": "g", "estimator": estimator}
    reference = fit(data, "y", ["w"], ["x"], ["z", "q"], vce="robust", first=True, **options)
    scaled = data.copy()
    scaled[variable] *= 1e8
    result = fit(scaled, "y", ["w"], ["x"], ["z", "q"], vce="robust", first=True, **options)
    assert result.fit.rank == reference.fit.rank
    assert result.fit.model_stat == pytest.approx(reference.fit.model_stat, rel=1e-9)
    assert result.fit.model_pvalue == pytest.approx(reference.fit.model_pvalue, rel=1e-9)
    assert result.first_stage["x"]["df"] == 2
    for key in ("f_stat", "f_pvalue", "partial_r2", "shea_r2"):
        assert result.first_stage["x"][key] == pytest.approx(reference.first_stage["x"][key], rel=1e-9, abs=0)
    if estimator != "ivregress":
        assert result.idstat == pytest.approx(reference.idstat, rel=1e-9)
        assert result.widstat == pytest.approx(reference.widstat, rel=1e-9)
    assert result.iv.overidentification_stat == pytest.approx(reference.iv.overidentification_stat, rel=1e-9)
    for original, row in zip(reference.coefficients, result.coefficients, strict=True):
        multiplier = 1e8 if row.name == variable else 1.0
        assert row.beta * multiplier == pytest.approx(original.beta, rel=1e-9)
        assert row.std_err * multiplier == pytest.approx(original.std_err, rel=1e-9)


@pytest.mark.parametrize(
    "controls, excluded", [(["w"], ["x"]), (["w"], ["z", "x"]), (["x", "w"], ["z"]), (["w"], ["z", "y"])]
)
def test_ivregress_rejects_conflicting_variable_roles(controls, excluded):
    with pytest.raises(ValueError, match="endogenous|dependent"):
        ivregress_2sls(_iv_sample(), "y", controls, ["x"], excluded)


@pytest.mark.parametrize("excluded", [["z", "w"], ["z", "z"]])
def test_ivregress_deduplicates_the_instrument_list(excluded):
    args = (_iv_sample(), "y", ["w"], ["x"])
    reference = ivregress_2sls(*args, ["z"], first=True)
    result = ivregress_2sls(*args, excluded, first=True)
    assert result.coefficients == reference.coefficients
    assert result.first_stage == reference.first_stage
    assert result.iv.excluded_instruments == ["z"]
    assert result.iv.overidentification_stat is None


@pytest.mark.parametrize("absorbed", [False, True])
@pytest.mark.parametrize("noconstant", [False, True])
def test_zero_first_stage_never_turns_roundoff_into_a_structural_coefficient(absorbed, noconstant):
    data = _iv_sample()
    design = np.column_stack([data.z, data.q, data.w, np.ones(len(data))])
    if absorbed:
        design = np.column_stack([design, pd.get_dummies(data.g, drop_first=True, dtype=float)])
    data["orthogonal"] = data.x - design @ np.linalg.lstsq(design, data.x, rcond=None)[0]
    fit = ivreghdfe if absorbed else ivregress_2sls
    options = {"absorb": "g"} if absorbed else {}
    with pytest.raises(ValueError, match="Underidentified"):
        fit(
            data,
            "y",
            [] if noconstant else ["w"],
            ["orthogonal"],
            ["z"] if noconstant else ["z", "q"],
            noconstant=noconstant,
            vce="robust",
            **options,
        )


def _two_way_sample(seed: int) -> pd.DataFrame:
    data = _iv_panel()
    rng = np.random.default_rng(seed)
    data["z"] = rng.normal(size=len(data))
    data["h"] = rng.integers(0, 8, len(data))
    return data


@pytest.mark.parametrize(
    "seed, lm, weak_f, j, f_stat",
    [
        (3, 2.126319567982251, 1.449408262526507, 0.3098058542402981, 1.178576739223758),
        (9, 2.544146306254707, 1.968733272376983, None, 3.010290580033251),
        (33, 4.342330891048023, 1.995451181534674, 1.871808394823177, 2.099067113659522),
        (36, 2.123546043472987, 1.578195929040454, None, 1.391197684457804),
    ],
)
def test_iv_two_way_reduces_indefinite_moments_without_negative_statistics(seed, lm, weak_f, j, f_stat):
    args = (_two_way_sample(seed), "y", ["w"], ["x"], ["z", "q"])
    opts = dict(absorb="g", vce="cluster", cluster=["h", "year"], first=True)
    result = ivreghdfe(*args, **opts)
    assert result.idstat == pytest.approx(lm, rel=1e-10)
    assert result.widstat == pytest.approx(weak_f, rel=1e-10)
    assert result.fit.f_stat == pytest.approx(f_stat, rel=1e-10)
    if seed != 9:
        assert result.first_stage["x"]["f_stat"] is result.first_stage["x"]["f_pvalue"] is None
        assert any("first-stage" in message.lower() for message in result.diagnostics.warnings)
        plain = ivreghdfe(*args, **{**opts, "first": False})
        assert any("identification" in message.lower() for message in plain.diagnostics.warnings)
    if j is None:
        assert result.iv.overidentification_stat is None
        assert result.diagnostics.hansen_j is None
        assert any("moment" in message for message in result.diagnostics.warnings)
        with pytest.raises(ValueError, match="GMM"):
            ivreghdfe(*args, **opts, estimator="gmm2s")
    else:
        assert result.iv.overidentification_stat == pytest.approx(j, rel=1e-10)
    if seed == 36:
        assert result.fit.rank == 1
        row = next(c for c in result.coefficients if c.name == "w")
        assert np.isnan(row.std_err) and np.isnan(row.p_value)
