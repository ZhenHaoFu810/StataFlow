"""Numerical checks for within estimators, absorbed predictions and clustered scores."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from scipy.stats import f as f_dist

from stataflow import PPMLHDFE, AbsorbingOLS, areg, reghdfe, xtreg_fe
from stataflow.estimators._vce_utils import compute_cluster_meat


def _panel(groups=20, periods=8):
    rng = np.random.default_rng(831)
    n = groups * periods
    firm = np.repeat(np.arange(groups), periods)
    year = np.tile(np.arange(periods), groups)
    x = rng.normal(size=n)
    return pd.DataFrame(
        {
            "firm": firm,
            "year": year,
            "industry": firm // 4,
            "x": x,
            "x2": rng.normal(size=n),
            "y": 2 * x + np.sin(firm) + np.cos(year) + rng.normal(size=n),
            "count": rng.poisson(np.exp(1.3 + 0.3 * x)),
            "w": rng.uniform(0.1, 3, n),
        }
    )


@pytest.mark.parametrize("technique,groups", [("map", 2), ("lsdv", 2), ("auto", 5001)])
def test_original_scale_predictions(technique, groups):
    """Keep the dependent variable, fitted values and residuals on one scale."""
    d = _panel(groups, 3)
    d["x"] = np.tile([0.0, 1.0, 2.0], groups)
    d["y"] = 10 + 10 * (d.firm % 2) + 2 * d.x + np.tile([1, -2, 1], groups)
    m = AbsorbingOLS(d, "y", ["x"], absorb=["firm"], technique=technique)
    r = m.fit()
    residuals = m.predict(type="residuals")
    fitted = m.predict(type="xbd")
    np.testing.assert_allclose(residuals, np.tile([1, -2, 1], groups), atol=1e-11)
    np.testing.assert_allclose(fitted + residuals, d.y)
    np.testing.assert_allclose(m.predict(type="xb") + m.predict(type="d"), fitted)
    np.testing.assert_allclose(m.predict(type="dresiduals"), residuals + m.predict(type="d"))
    assert residuals @ residuals == pytest.approx(r.fit.rss, rel=1e-12)
    assert r.fit.rss == pytest.approx(6 * groups)


@pytest.mark.parametrize("vce", ["ols", "robust", "cluster"])
def test_absorbed_fit_matches_dummy_regression_with_redundant_slope(vce):
    """Variables collinear only after absorption must be omitted in both solvers."""
    d = _panel()
    d["constant_by_firm"] = (d.firm % 3).astype(float)
    kwargs = {"cluster": "firm"} if vce == "cluster" else {}
    fits = []
    for technique in ("lsdv", "map"):
        model = AbsorbingOLS(d, "y", ["x", "constant_by_firm"], absorb=["firm", "year"], technique=technique)
        fits.append(model.fit(vce=vce, **kwargs))
    assert fits[0].variance.row_names == fits[1].variance.row_names == ["x", "_cons"]
    np.testing.assert_allclose(fits[0].variance.values, fits[1].variance.values, atol=1e-9)
    np.testing.assert_allclose(fits[0].predict("residuals"), fits[1].predict("residuals"), atol=1e-10)


@pytest.mark.parametrize("weighted", [False, True])
@pytest.mark.parametrize("vce", ["ols", "robust", "cluster"])
def test_ppml_no_constant_is_a_reparameterization(weighted, vce):
    """The first full set of categorical fixed effects spans the intercept."""
    d = _panel()
    kwargs = {"cluster": "firm"} if vce == "cluster" else {}
    models = [
        PPMLHDFE(
            d,
            "count",
            ["x"],
            absorb=["firm", "year"],
            add_constant=constant,
            weights="w" if weighted else None,
            tol=1e-12,
        )
        for constant in (True, False)
    ]
    fits = [m.fit(vce=vce, **kwargs) for m in models]
    assert fits[1].variance.row_names == ["x"]
    assert fits[1].fit.ll == pytest.approx(fits[0].fit.ll, rel=1e-9)
    assert fits[1].coefficients[0].std_err == pytest.approx(fits[0].coefficients[0].std_err, rel=1e-8)
    np.testing.assert_allclose(models[0].predict(type="mu"), models[1].predict(type="mu"), rtol=1e-9)
    weights = d.w.to_numpy() if weighted else np.ones(len(d))
    assert weights @ models[1].predict(type="mu") == pytest.approx(weights @ d["count"], rel=1e-8)


@pytest.mark.parametrize("estimate", [areg, reghdfe])
def test_zero_weights_excluded_before_absorption(estimate):
    """Zero weights affect singleton counts and must not enter the fit."""
    d = _panel()
    d.loc[0, "w"] = 0.0
    result = estimate(d, "y", ["x"], absorb="firm", aweight="w")
    clean = estimate(d.iloc[1:], "y", ["x"], absorb="firm", aweight="w")
    assert result.sample.sample_mask == [False] + [True] * (len(d) - 1)
    np.testing.assert_allclose(result.variance.values, clean.variance.values, atol=1e-11)


@pytest.mark.parametrize("vce,cluster", [("ols", None), ("robust", None), ("cluster", "industry")])
def test_within_constant_covariance_on_unbalanced_panel(vce, cluster):
    """Recover the mean fixed effect without an N by G indicator matrix."""
    d = _panel().drop([2, 4, 9, 22, 23, 37]).reset_index(drop=True)
    r = xtreg_fe(d, "y", ["x", "x2"], fe="firm", vce=vce, cluster=cluster)
    assert r.fit.model_df_num == 2
    assert r.fit.model_pvalue == pytest.approx(f_dist.sf(r.fit.model_stat, 2, r.fit.df_resid), rel=1e-10)
    dummies = pd.get_dummies(d.firm, dtype=float).to_numpy()
    design = np.column_stack([d.x, d.x2, dummies])
    y = d.y.to_numpy()
    beta = np.linalg.lstsq(design, y, rcond=None)[0]
    residuals = y - design @ beta
    bread = np.linalg.inv(design.T @ design)
    if vce == "ols":
        cov = bread * (residuals @ residuals) / (len(y) - len(beta))
    else:
        labels = d[cluster or "firm"].to_numpy()
        groups = np.unique(labels)
        scores = np.stack([design[labels == g].T @ residuals[labels == g] for g in groups])
        adjustment = (len(y) - 1) / (len(y) - 3) * len(groups) / (len(groups) - 1)
        cov = bread @ (scores.T @ scores) @ bread * adjustment
    transform = np.zeros((3, len(beta)))
    transform[:2, :2] = np.eye(2)
    transform[2, 2:] = dummies.mean(axis=0)
    np.testing.assert_allclose([c.beta for c in r.coefficients], transform @ beta, atol=1e-12)
    np.testing.assert_allclose(r.variance.values, transform @ cov @ transform.T, atol=1e-12)


def test_panel_constant_avoids_dense_entity_dummies(monkeypatch):
    """Instrument allocations rather than setting a platform-sensitive time limit."""
    d = _panel(40, 3)
    original = np.zeros

    def checked_zeros(shape, *args, **kwargs):
        if isinstance(shape, tuple) and shape == (len(d), d.firm.nunique()):
            pytest.fail("xtreg, fe allocated entity dummies")
        return original(shape, *args, **kwargs)

    monkeypatch.setattr(np, "zeros", checked_zeros)
    xtreg_fe(d, "y", ["x"], fe="firm", vce="robust")


def test_ppml_rejects_invalid_counts_and_iteration_options():
    """A constant/zero group must not mask an invalid Poisson response."""
    d = _panel()
    for option in ({"max_iter": 0}, {"tol": -1}, {"tol": np.nan}):
        with pytest.raises(ValueError, match="max_iter|tol"):
            PPMLHDFE(d, "count", ["x"], absorb=["firm"], **option).fit()
    d.loc[0, "count"] = -1
    with pytest.raises(ValueError, match="nonnegative|non-negative"):
        PPMLHDFE(d, "count", ["x"], absorb=["firm"]).fit()


def test_exponentiating_ppml_keeps_prediction_and_margins_on_model_scale():
    data = _panel()
    models = [PPMLHDFE(data, "count", ["x"], absorb=["firm"]) for _ in range(2)]
    raw = models[0].fit()
    exp = models[1].fit(eform=True)
    assert "IRR" in exp.summary() and "IRR" in exp.to_html()
    np.testing.assert_allclose(exp.predict("mu"), raw.predict("mu"))
    np.testing.assert_allclose(list(models[0].margins().bse.values()), list(models[1].margins().bse.values()))
    with pytest.raises(ValueError, match="atmeans"):
        models[1].margins("unknown")


def test_dkraay_screens_time_and_preserves_original_rows():
    """The time dimension is needed for the DK covariance, even if not an FE."""
    d = _panel()
    d.loc[4, "year"] = np.nan
    result = reghdfe(d, "y", ["x"], absorb="firm", vce="dkraay 2", timevar="year")
    clean = reghdfe(d.dropna(), "y", ["x"], absorb="firm", vce="dkraay 2", timevar="year")
    assert result.sample.sample_mask == d.year.notna().tolist()
    np.testing.assert_allclose(result.variance.values, clean.variance.values, atol=1e-11)


def test_weighted_absorbed_intercept_is_weighted_mean_residual():
    """For the reported slope, the weighted mean of y - xb must vanish."""
    d = _panel()
    for estimate in (areg, reghdfe):
        r = estimate(d, "y", ["x"], absorb="firm", aweight="w")
        assert np.average(d.y - r.predict("xb"), weights=d.w) == pytest.approx(0, abs=1e-10)


def test_within_distinguishes_idiosyncratic_and_composite_errors():
    d = _panel().drop([0, 8, 11])
    r = xtreg_fe(d, "y", ["x", "x2"], fe="firm")
    np.testing.assert_allclose(r.predict("ue"), d.y - r.predict("xb"))
    np.testing.assert_allclose(r.predict("residuals"), r.predict("ue"))
    np.testing.assert_allclose(r.predict("e") + r.predict("u"), r.predict("ue"))
    np.testing.assert_allclose(r.predict("xbu") + r.predict("e"), d.y)
    np.testing.assert_allclose(pd.Series(r.predict("e")).groupby(d.firm.to_numpy()).mean(), 0, atol=1e-12)
    assert r.predict("e") @ r.predict("e") == pytest.approx(r.fit.rss)
    with pytest.raises(NotImplementedError, match="sample"):
        r.predict("e", newdata=d)


@pytest.mark.parametrize("constant", [True, False])
@pytest.mark.parametrize("vce", ["ols", "robust", "cluster", "two_way"])
def test_weighted_map_covariance_and_fit(vce, constant):
    d = _panel().drop([1, 4, 9, 28, 29])
    d.loc[2, "w"] = 0
    d.loc[7, "x2"] = np.nan
    kwargs = {"vce": vce}
    if vce in {"cluster", "two_way"}:
        kwargs = {"vce": "cluster", "cluster": "firm" if vce == "cluster" else ["firm", "year"]}
    fits = [
        reghdfe(
            d, "y", ["x", "x2"], absorb=["firm", "year"], aweight="w", noconstant=not constant, technique=t, **kwargs
        )
        for t in ("lsdv", "map")
    ]
    assert fits[0].sample.sample_mask == fits[1].sample.sample_mask
    assert fits[0].variance.row_names == fits[1].variance.row_names
    np.testing.assert_allclose(fits[0].variance.values, fits[1].variance.values, atol=1e-11)
    for key in ("xb", "d", "residuals", "stdp"):
        np.testing.assert_allclose(fits[0].predict(key), fits[1].predict(key), atol=1e-10)
    for name in ("rss", "tss", "r2", "r2_adj", "df_resid", "df_a", "rmse", "model_stat"):
        assert getattr(fits[0].fit, name) == pytest.approx(getattr(fits[1].fit, name), rel=1e-9)


def test_dkraay_bandwidth_and_solver_options():
    d = _panel()

    def fit(vce):
        return reghdfe(d, "y", ["x"], absorb="firm", timevar="year", vce=vce)

    for malformed in ("dkraay_0", "dkraay 1.3", "dkraay 2 3", "dkraay3", "dkraay_-1", "dkraay_2_1"):
        with pytest.raises(ValueError, match="dkraay"):
            fit(malformed)
    for bw in [1, 3, 5]:
        np.testing.assert_allclose(fit(f"dkraay_{bw}").variance.values, fit(f"dkraay {bw}").variance.values)
    assert not np.isclose(fit("dkraay 1").variance.values[0][0], fit("dkraay 3").variance.values[0][0])
    nested = reghdfe(d, "y", ["x"], absorb=["firm", "year"], timevar="year", vce="dkraay 3")
    assert nested.fit.df_a == d.firm.nunique() - 1
    assert nested.diagnostics.cluster_count == d.year.nunique()
    with pytest.raises(ValueError, match="time periods"):
        reghdfe(d.assign(year=1), "y", ["x"], absorb="firm", timevar="year", vce="dkraay")
    with pytest.raises(ValueError, match="technique"):
        reghdfe(d, "y", ["x"], absorb="firm", technique="typo")


def test_disconnected_panels_have_one_redundant_dummy_per_component():
    d = _panel()
    d["year"] += 10 * (d.firm % 2)
    for solver in ("map", "lsdv"):
        r = reghdfe(d, "y", ["x"], absorb=["firm", "year"], technique=solver)
        assert r.fit.df_a == d.firm.nunique() + d.year.nunique() - 2
        assert r.fit.df_resid == len(d) - r.fit.df_a - 1
        assert r.fit.rmse == pytest.approx(np.sqrt(r.fit.rss / r.fit.df_resid))


def test_non_converged_projection_is_not_an_estimate():
    from stataflow.estimators._absorption import absorb_columns

    d = _panel().drop([1, 12, 17])
    with pytest.raises(RuntimeError, match="converge"):
        absorb_columns(d[["x"]].to_numpy(), [d.firm.to_numpy(), d.year.to_numpy()], max_iter=1)


@pytest.mark.parametrize("weighted", [False, True])
def test_saved_fixed_effects_sum_to_the_reported_combined_effect(weighted):
    d = _panel().drop([9, 21, 22])
    result = reghdfe(d, "y", ["x", "x2"], absorb=["firm", "year"], aweight="w" if weighted else None, savefe=True)
    total = np.zeros(len(d))
    for key, values in result.fixed_effects.items():
        contribution = d[key].map(values).to_numpy()
        assert np.average(contribution, weights=d.w if weighted else None) == pytest.approx(0.0, abs=1e-11)
        total += contribution
    np.testing.assert_allclose(total, result.predict("d"), atol=1e-11)


@pytest.mark.parametrize("terms", [[], ["firm"]])
def test_map_all_slopes_absorbed_is_an_intercept_only_fit(terms):
    d = _panel()
    reference = reghdfe(d, "y", terms, absorb="firm", technique="lsdv")
    fit = reghdfe(d, "y", terms, absorb="firm", technique="map")
    assert fit.variance.row_names == ["_cons"]
    np.testing.assert_allclose(fit.variance.values, reference.variance.values, atol=1e-11)
    np.testing.assert_allclose(fit.predict("xbd"), d.groupby("firm").y.transform("mean"), atol=1e-11)


@pytest.mark.parametrize("constant", [True, False])
def test_group_offsets_do_not_change_an_identifiable_slope(constant):
    d = _panel()
    ref = reghdfe(d, "y", ["x"], absorb="firm")
    d["x"] += 1e6 * (d.firm + 1)
    for t in ["map", "lsdv"]:
        result = reghdfe(d, "y", ["x"], absorb="firm", noconstant=not constant, technique=t)
        assert result.coefficients[0].name == "x"
        assert result.coefficients[0].beta == pytest.approx(ref.coefficients[0].beta, rel=1e-8)
        assert result.fit.rss == pytest.approx(ref.fit.rss, rel=1e-8)


@pytest.mark.parametrize("alpha", [-0.1, 0, 1, 1.2, np.nan])
def test_panel_inference_checks_alpha(alpha):
    from stataflow import FixedEffectsOLS

    d = _panel()
    for model in (FixedEffectsOLS(d, "y", ["x"], fe="firm"), AbsorbingOLS(d, "y", ["x"], ["firm"])):
        with pytest.raises(ValueError, match="alpha"):
            model.fit(alpha=alpha)


def test_timevar_cannot_change_the_design_of_a_non_hac_fit():
    d = _panel()
    with pytest.raises(ValueError, match="timevar"):
        reghdfe(d, "y", ["x", "i.industry"], absorb="firm", timevar="year")


def test_xtreg_drops_roundoff_in_a_constant_group_variable():
    d = _panel(10, 3)
    d["invariant"] = 0.1 * d.firm
    with pytest.raises(ValueError, match="collinear"):
        xtreg_fe(d, "y", ["invariant"], fe="firm")


@pytest.mark.parametrize("shift,scale", [(2000, 1), (1, 1e-8)])
@pytest.mark.parametrize("weighted", [False, True])
def test_group_slope_basis_is_invariant_to_time_origin(shift, scale, weighted):
    """Compare the fitted subspace to explicit, centered dummy regressions."""
    d = _panel(8, 4)
    d["t"] = shift + scale * d.year
    d["t2"] = d.t**2 if scale == 1 else d.year**2
    panel = np.eye(d.firm.nunique())[d.firm]
    centered = (d.t.to_numpy() - shift) / scale
    reference = np.column_stack((d.x, panel, panel * centered[:, None], panel * d.year.to_numpy()[:, None] ** 2))
    weights = d.w.to_numpy() if weighted else np.ones(len(d))
    root = np.sqrt(weights)
    q, r = np.linalg.qr(reference * root[:, None])
    beta = np.linalg.solve(r, q.T @ (d.y * root))
    errors = d.y - reference @ beta
    df = len(d) - len(beta)
    se = np.linalg.norm(np.linalg.inv(r)[0]) * np.sqrt(weights @ errors**2 / df)
    fit = reghdfe(d, "y", ["x"], absorb="firm##c.(t t2)", aweight="w" if weighted else None)
    assert (fit.fit.df_a, fit.fit.df_resid) == (24, df)
    assert fit.coefficients[0].beta == pytest.approx(beta[0], rel=1e-9)
    assert fit.coefficients[0].std_err == pytest.approx(se, rel=1e-9)
    np.testing.assert_allclose(fit.predict("residuals"), errors, atol=1e-10)


@pytest.mark.parametrize("technique", ["lsdv", "map"])
@pytest.mark.parametrize("weight", [None, "w"])
def test_absorbed_collinearity_is_screened_after_removing_locations(technique, weight):
    """Two distinct regressors can have the same large location before projection."""
    d = _panel()
    d[["x", "x2"]] += 1e12
    d["y"] += 1e10
    d["invariant"] = 0.1 * d.firm
    centered = d.copy()
    centered[["x", "x2"]] -= 1e12
    centered["y"] -= 1e10
    opts = dict(absorb="firm", technique=technique, vce="robust", aweight=weight)
    reference = reghdfe(centered, "y", ["x", "x2"], **opts)
    fit = reghdfe(d, "y", ["x", "x2", "invariant"], **opts)
    assert fit.variance.row_names == ["x", "x2", "_cons"]
    for row, expected in zip(fit.coefficients[:2], reference.coefficients, strict=False):
        assert row.beta == pytest.approx(expected.beta, rel=1e-10)
        assert row.std_err == pytest.approx(expected.std_err, rel=1e-10)
    np.testing.assert_allclose(fit.predict("residuals"), reference.predict("residuals"), atol=1e-10)


def test_saturated_slope_design_rejects_cluster_inference():
    d = _panel(4, 3)
    columns = [f"x{i}" for i in range(4)]
    d[columns] = np.random.default_rng(4581).normal(size=(len(d), 4))
    with pytest.raises(ValueError, match="residual degrees of freedom"):
        reghdfe(d, "y", columns, absorb="firm##c.year", vce="cluster", cluster="firm")


@pytest.mark.parametrize("family", ["ppml", "xtreg"])
def test_within_slopes_avoid_rounding_off_large_offsets(family):
    d = _panel()
    d["x"] += 2e12
    centered = d.assign(x=d.x - 2e12)

    def fit(data):
        if family == "ppml":
            return PPMLHDFE(data, "count", ["x"], absorb=["firm"]).fit()
        return xtreg_fe(data, "y", ["x"], fe="firm")

    reference, shifted = fit(centered), fit(d)
    assert shifted.coefficients[0].name == "x"
    assert shifted.coefficients[0].beta == pytest.approx(reference.coefficients[0].beta, rel=1e-10)
    assert shifted.coefficients[0].std_err == pytest.approx(reference.coefficients[0].std_err, rel=1e-10)


def test_heterogeneous_slope_rank_invariant_to_normal_changes_of_units():
    d = _panel()
    a = reghdfe(d, "y", ["x"], absorb="firm##c.year")
    b = reghdfe(d.assign(year=d.year * 1e-8), "y", ["x"], absorb="firm##c.year")
    assert a.fit.df_a == b.fit.df_a
    np.testing.assert_allclose(a.variance.values, b.variance.values, rtol=1e-9)


@pytest.mark.parametrize("command", [xtreg_fe, reghdfe])
def test_clustered_saturated_panel_has_no_inference(command):
    d = _panel(3, 2)
    xs = ["x0", "x1", "x2"]
    d[xs] = np.random.default_rng(4581).normal(size=(6, 3))
    options = {"fe": "firm"} if command is xtreg_fe else {"absorb": "firm"}
    with pytest.raises(ValueError, match="residual degrees of freedom"):
        command(d, "y", xs, vce="cluster", cluster="firm", **options)


def test_xtreg_rejects_a_cluster_crossing_the_panel():
    with pytest.raises(ValueError, match="nested"):
        xtreg_fe(_panel(), "y", ["x"], fe="firm", vce="cluster", cluster="year")


def test_one_cluster_does_not_produce_spurious_inference():
    """A single effective cluster provides no residual degrees of freedom."""
    d = _panel()
    d["region"] = 1
    for estimate, kwargs in ((xtreg_fe, {"fe": "firm"}), (reghdfe, {"absorb": "firm"})):
        with pytest.raises(ValueError, match="at least 2 clusters"):
            estimate(d, "y", ["x"], vce="cluster", cluster="region", **kwargs)


@pytest.mark.parametrize("weighted", [True, False])
def test_grouped_scores_match_reference_for_unsorted_strings(weighted):
    """Include duplicate labels and a highly unbalanced cluster."""
    rng = np.random.default_rng(194)
    X = rng.normal(size=(213, 5))
    residuals = rng.normal(size=len(X))
    labels = rng.choice(["b", "a", "ab", "other"], len(X), p=[0.01, 0.05, 0.1, 0.84])
    w = rng.uniform(0.2, 4, len(X)) if weighted else None
    scores = residuals * np.sqrt(w) if weighted else residuals
    reference = np.stack([X[labels == g].T @ scores[labels == g] for g in np.unique(labels)])
    meat, groups = compute_cluster_meat(X, residuals, labels, weights=w)
    assert groups == len(reference)
    np.testing.assert_allclose(meat, reference.T @ reference, rtol=1e-12, atol=1e-11)
