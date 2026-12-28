"""PPML fixed-effect projection, estimation sample and postestimation contracts."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from stataflow import PPMLHDFE, AbsorbingOLS, ppmlhdfe


def _panel(seed: int = 811) -> pd.DataFrame:
    """Make a weighted two-way panel with nontrivial exposure and zero counts."""
    rng = np.random.default_rng(seed)
    firm = np.repeat(np.arange(30), 12)
    year = np.tile(np.arange(12), 30)
    n = len(year)
    x = rng.normal(size=n)
    z = rng.normal(scale=2.2, size=n)
    o = rng.normal(scale=0.4, size=n)
    w = 0.5 + rng.random(n) * 1.5
    mu = np.exp(
        0.4 + 0.42 * x - 0.13 * z + o + rng.normal(scale=0.25, size=30)[firm] + rng.normal(scale=0.2, size=12)[year]
    )
    return pd.DataFrame(
        dict(
            y=rng.poisson(mu),
            x=x,
            z=z,
            o=o,
            exposure=np.exp(o),
            w=w,
            firm=firm,
            year=year,
            industry=firm // 3,
            period=year % 2,
        )
    )


def _screened_panel() -> pd.DataFrame:
    data = _panel()
    data.loc[data.firm == 0, "y"] = 0
    data.loc[15, "x"] = np.nan
    data.loc[24, "w"] = 0
    data.loc[28, "w"] = np.nan
    data.loc[36, ["o", "exposure"]] = np.nan
    data.loc[47, "firm"] = np.nan
    return data


def test_wrapper_ols_uses_stata_robust_alias_and_core_fisher_stays_available():
    data = _panel()
    raw = ppmlhdfe(data, "y", ["x", "z"], absorb="firm")
    alias = ppmlhdfe(data, "y", ["x", "z"], absorb="firm", vce="ols")
    fisher = PPMLHDFE(data, "y", ["x", "z"], absorb="firm").fit(vce="ols")
    assert raw.model.vcetype == alias.model.vcetype == "robust"
    np.testing.assert_allclose(raw.variance.values, alias.variance.values)
    assert not np.allclose(raw.variance.values, fisher.variance.values)
    assert raw.fit.rank == raw.fit.df_model == 2
    assert fisher.fit.df_a == raw.fit.df_a == 30


@pytest.mark.parametrize("arg", ["offset", "exposure"])
@pytest.mark.parametrize("eform", [False, True])
def test_margins_keep_absorbed_effects_offsets_weights_and_jacobian(arg, eform):
    data = _screened_panel()
    opt = {arg: "o" if arg == "offset" else "exposure"}
    model = PPMLHDFE(data, "y", ["x", "z"], ["firm", "year"], weights="w", tol=1e-12, **opt)
    result = model.fit(eform=eform)
    sample = data.loc[result.sample.sample_mask]
    x = np.column_stack([sample.x, sample.z, np.ones(len(sample))])
    b = np.array([c.beta for c in result.coefficients])
    v = np.array(result.variance.values)
    if eform:
        v /= np.outer(b, b)
        b = np.log(b)
    mu = result.predict("mu")
    np.testing.assert_allclose(result.predict("xb"), x @ b + sample.o)
    np.testing.assert_allclose(sample.w @ mu, sample.w @ sample.y, rtol=1e-10)
    fixed = np.log(mu) - x @ b
    for kind in ("dydx", "atmeans"):
        design = x if kind == "dydx" else np.average(x, axis=0, weights=sample.w, keepdims=True)

        def effects(beta, design=design):
            return beta[:2] * np.average(np.exp(design @ beta + fixed), weights=sample.w)

        step = 1e-5 * np.eye(3)
        jac = np.column_stack([(effects(b + d) - effects(b - d)) / 2e-5 for d in step])
        margins = model.margins(kind)
        np.testing.assert_allclose(list(margins.params.values()), effects(b), rtol=1e-10)
        np.testing.assert_allclose(list(margins.bse.values()), np.sqrt(np.diag(jac @ v @ jac.T)), rtol=1e-8)


def test_no_offset_atmeans_does_not_choose_first_observation_fixed_effect():
    model = PPMLHDFE(_panel(), "y", ["x"], ["firm"])
    model.fit()
    with pytest.raises(NotImplementedError, match="atmeans.*offset"):
        model.margins("atmeans")


def test_repeated_fit_preserves_the_first_results_predictions():
    data = _panel()
    data.loc[1, "industry"] = np.nan
    model = PPMLHDFE(data, "y", ["x", "z"], ["firm"])
    first = model.fit(vce="cluster", cluster="industry")
    old = {kind: first.predict(kind) for kind in ("mu", "xb", "residuals")}
    second = model.fit()
    assert first.sample.nobs + 1 == second.sample.nobs
    for kind, values in old.items():
        np.testing.assert_array_equal(first.predict(kind), values)


def test_zero_weights_are_excluded_before_exposure_and_separation():
    data = _panel()
    data.loc[0, ["w", "exposure"]] = 0
    data.loc[1:11, "y"] = 0
    result = ppmlhdfe(data, "y", ["x"], absorb="firm", exposure="exposure", pweight="w")
    assert result.sample.sample_mask == data.firm.ne(0).tolist()
    assert "Separation observations dropped: 11" in result.diagnostics.warnings


@pytest.mark.parametrize("label", ["y", "x", "w", "o"])
def test_nonfinite_inputs_are_rejected(label):
    data = _panel().astype({"y": float})
    data.loc[0, label] = np.inf
    with pytest.raises(ValueError, match="finite"):
        ppmlhdfe(data, "y", ["x"], absorb="firm", offset="o", pweight="w")


@pytest.mark.parametrize("arg", [{"alpha": 0}, {"alpha": np.nan}, {"eform": "False"}])
def test_bad_inference_options_raise(arg):
    model = PPMLHDFE(_panel(), "y", ["x"], ["firm"])
    with pytest.raises(ValueError, match="alpha|eform"):
        model.fit(**arg)


@pytest.mark.parametrize("arg", [{"tolerance": True}, {"tolerance": "1e-6"}, {"separation": False}])
def test_bad_estimation_options_raise(arg):
    with pytest.raises(ValueError, match="tol|separation"):
        ppmlhdfe(_panel(), "y", ["x"], absorb="firm", **arg)


@pytest.mark.parametrize("cluster", [[], ["firm", "firm"], ["firm", "single"]])
def test_invalid_two_way_clusters_never_fall_back_to_a_different_vce(cluster):
    data = _panel().assign(single=1)
    with pytest.raises(ValueError, match="cluster"):
        ppmlhdfe(data, "y", ["x"], absorb="firm", vce="cluster", cluster=cluster)


def test_zero_only_indicator_does_not_return_a_diverging_coefficient():
    data = _panel()
    data["bad"] = (data.y == 0) * (np.arange(len(data)) % 2)
    with pytest.raises(RuntimeError, match="separation"):
        ppmlhdfe(data, "y", ["x", "z", "bad"], absorb=["firm", "year"])


def test_slope_only_absorption_is_not_treated_as_a_categorical_intercept():
    with pytest.raises(NotImplementedError, match="slope"):
        ppmlhdfe(_panel(), "y", ["x"], absorb="firm#c.year")


def test_singular_cluster_wald_is_unavailable():
    result = ppmlhdfe(_panel(), "y", ["x", "z"], absorb="firm", vce="cluster", cluster="period")
    assert result.fit.model_stat is result.fit.model_pvalue is None
    assert any("Wald" in text for text in result.diagnostics.warnings)


def test_two_way_cluster_psd_adjustment_and_no_constant_use_same_slopes():
    data = _panel()
    options = dict(absorb="firm year", vce="cluster", cluster=["firm", "year"], tolerance=1e-12)
    full = ppmlhdfe(data, "y", ["x", "z"], **options)
    slopes = ppmlhdfe(data, "y", ["x", "z"], noconstant=True, **options)
    np.testing.assert_allclose(np.array(full.variance.values)[:-1, :-1], slopes.variance.values, rtol=1e-10)
    assert np.linalg.eigvalsh(full.variance.values)[0] >= -1e-14
    assert any("positive semidefinite" in text for text in full.diagnostics.warnings)


def test_high_cardinality_weighted_fit_avoids_entity_dummies(monkeypatch):
    def reject_lsdv(*args, **kwargs):
        pytest.fail("PPML must not build the dense dummy design")

    monkeypatch.setattr(AbsorbingOLS, "_fit_lsdv", reject_lsdv)
    rng = np.random.default_rng(92)
    firm = np.repeat(np.arange(2500), 5)
    year = np.tile(np.arange(5), 2500)
    n = len(firm)
    data = pd.DataFrame(
        dict(
            firm=firm,
            year=year,
            x=rng.normal(size=n),
            y=1 + rng.poisson(2, size=n),
            w=rng.uniform(0.2, 2.1, size=n),
        )
    )
    result = ppmlhdfe(data, "y", ["x"], absorb="firm year", pweight="w", tolerance=1e-11)
    assert result.fit.df_a == 2504
    score = data.w * result.predict("residuals")
    np.testing.assert_allclose(score.groupby(firm).sum(), 0, atol=1e-8)
    np.testing.assert_allclose(score.groupby(year).sum(), 0, atol=1e-8)
    assert abs(score @ data.x) < 1e-8


def test_probability_weights_and_large_count_units_preserve_slope_inference():
    data = _panel()
    options = dict(absorb="firm year", vce="cluster", cluster=["firm", "year"], pweight="w", offset="o")
    base = ppmlhdfe(data, "y", ["x", "z"], **options)
    scaled = ppmlhdfe(data.assign(y=data.y * 1e12, w=data.w * 7), "y", ["x", "z"], **options)
    np.testing.assert_allclose(scaled.predict("mu"), base.predict("mu") * 1e12, rtol=1e-10)
    np.testing.assert_allclose(scaled.variance.values, base.variance.values, rtol=1e-10)
    assert scaled.coefficients[-1].beta == pytest.approx(base.coefficients[-1].beta + np.log(1e12))


def test_factor_interactions_change_the_entire_counterfactual_design():
    data = _panel()
    data["g"] = (np.arange(len(data)) % 5).clip(max=2)
    result = ppmlhdfe(data, "y", ["i.g##c.x", "z"], absorb="firm year", exposure="exposure", pweight="w", eform=True)
    b = {row.name: np.log(row.beta) for row in result.coefficients}
    changes = {level: b[f"{level}.g"] + b[f"{level}.g#c.x"] * data.x for level in (1, 2)}
    mu = result.predict("mu")
    reference = mu * np.exp(-sum(changes[level] * (data.g == level) for level in changes))
    ame = result.margins()
    assert set(ame.params) == {"1.g", "2.g", "x", "z"}
    for level, shift in changes.items():
        effect = np.average(reference * np.expm1(shift), weights=data.w)
        assert ame.params[f"{level}.g"] == pytest.approx(effect)
    derivative = b["x"] + sum(b[f"{level}.g#c.x"] * (data.g == level) for level in changes)
    assert ame.params["x"] == pytest.approx(np.average(mu * derivative, weights=data.w))


def test_no_offset_atmeans_is_defined_for_a_single_constant_fixed_effect():
    data = _panel().assign(firm=1)
    result = ppmlhdfe(data, "y", ["x"], absorb="firm")
    b = {row.name: row.beta for row in result.coefficients}
    mean_effect = np.exp(data.x.mean() * b["x"] + b["_cons"]) * b["x"]
    assert result.margins("atmeans").params["x"] == pytest.approx(mean_effect)


def test_ppml_wrapper_rejects_a_string_in_place_of_a_regressor_list():
    with pytest.raises(ValueError, match="regressor|list"):
        ppmlhdfe(_panel(), "y", "xz", absorb="firm")


@pytest.mark.parametrize("value", [0.0, -1.0])
def test_exposure_validation_uses_the_cluster_complete_sample(value):
    """The same observation can be excluded or eligible depending on the fitted VCE."""
    data = _panel().astype(float)
    data.loc[0, "industry"] = np.nan
    data.loc[0, "exposure"] = value
    model = PPMLHDFE(data, "y", ["x", "z"], "firm", exposure="exposure", tol=1e-12)
    result = model.fit(vce="cluster", cluster="industry")
    assert result.sample.nobs == 359 and not result.sample.sample_mask[0]
    assert result.fit.model_stat == pytest.approx(363.110873614, rel=1e-6)
    assert result.fit.ll == pytest.approx(-544.40353815, rel=1e-6)
    with pytest.raises(ValueError, match="exposure"):
        model.fit()


def test_exposure_validation_includes_raw_factor_sources():
    data = _panel().astype(float)
    data["category"] = (data.index % 3).astype(float)
    data.loc[0, "category"] = np.nan
    data.loc[0, "exposure"] = 0
    fitted = ppmlhdfe(data, "y", ["x", "i.category"], absorb="firm", exposure="exposure")
    assert fitted.sample.nobs == 359 and not fitted.sample.sample_mask[0]
