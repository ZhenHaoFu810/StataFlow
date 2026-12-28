"""Regression tests for GLM model tests, domain checks and Poisson convergence."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from scipy.stats import chi2

from stataflow import Logit, Poisson, Probit, logit, poisson, probit


def _sample() -> pd.DataFrame:
    rng = np.random.default_rng(481)
    x = rng.normal(size=160)
    return pd.DataFrame(
        {
            "x": x,
            "y": rng.binomial(1, 0.8, len(x)),
            "cnt": rng.poisson(4, len(x)),
            "firm": np.repeat(np.arange(20), 8),
            "big": rng.poisson(200 * np.exp(0.12 * x)),
        }
    )


@pytest.mark.parametrize(
    "wrapper,outcome,statistic,pvalue",
    [
        (logit, "y", 0.0680050852044933, 0.7942638294383262),
        (probit, "y", 0.06803671371488101, 0.7942170670082936),
        (poisson, "cnt", 12.176752087503207, 0.0004838882619821961),
    ],
)
def test_no_intercept_wald_matches_stata17(wrapper, outcome, statistic, pvalue):
    """Stata 17 uses a slope Wald test and leaves e(r2_p) missing."""
    result = wrapper(_sample(), outcome, ["x"], noconstant=True)
    fit = result.fit
    assert fit.model_test == "Wald chi2"
    assert fit.model_stat == fit.f_stat == pytest.approx(statistic, rel=1e-6, abs=0)
    assert fit.model_pvalue == fit.f_pvalue == pytest.approx(pvalue, rel=1e-6, abs=0)
    assert fit.model_df_num == fit.df_model == 1
    assert fit.pseudo_r2 is None
    assert fit.model_stat == pytest.approx(result.coefficients[0].t_stat ** 2)


@pytest.mark.parametrize("wrapper,outcome", [(logit, "y"), (probit, "y"), (poisson, "cnt")])
@pytest.mark.parametrize("vce", ["ols", "robust", "cluster"])
@pytest.mark.parametrize("noconstant", [False, True])
def test_glm_joint_model_test(wrapper, outcome, vce, noconstant):
    data = _sample()
    data["z"] = np.sin(np.arange(len(data)))
    result = wrapper(
        data, outcome, ["x", "z"], vce=vce, cluster="firm" if vce == "cluster" else None, noconstant=noconstant
    )
    fit = result.fit
    assert fit.df_model == fit.model_df_num == 2
    if noconstant:
        assert fit.pseudo_r2 is None
    else:
        ll0 = wrapper(data, outcome, []).fit.ll
        assert fit.pseudo_r2 == pytest.approx(1 - fit.ll / ll0, rel=1e-10)
    if vce == "ols" and not noconstant:
        assert fit.model_test == "LR chi2"
        statistic = 2 * (fit.ll - ll0)
    else:
        assert fit.model_test == "Wald chi2"
        beta = np.array([row.beta for row in result.coefficients[:2]])
        statistic = beta @ np.linalg.solve(np.asarray(result.variance.values)[:2, :2], beta)
    assert fit.model_stat == fit.f_stat == pytest.approx(statistic, rel=1e-9)
    assert fit.model_pvalue == fit.f_pvalue == pytest.approx(chi2.sf(statistic, 2), rel=1e-9, abs=0)


@pytest.mark.parametrize("wrapper,outcome", [(logit, "y"), (probit, "y"), (poisson, "cnt")])
def test_intercept_only_wald_is_undefined(wrapper, outcome):
    fit = wrapper(_sample(), outcome, [], vce="robust").fit
    assert fit.model_df_num == 0
    assert fit.model_stat is fit.f_stat is fit.model_pvalue is fit.f_pvalue is None


@pytest.mark.parametrize("wrapper,outcome", [(logit, "y"), (probit, "y"), (poisson, "cnt")])
@pytest.mark.parametrize("noconstant", [False, True])
def test_singular_cluster_covariance_has_no_joint_test(wrapper, outcome, noconstant):
    data = _sample()
    data["firm"] = np.arange(len(data)) % 2
    data["z"] = np.sin(np.arange(len(data)) + 1)
    fit = wrapper(data, outcome, ["x", "z"], vce="cluster", cluster="firm", noconstant=noconstant).fit
    assert fit.rank == 1
    assert fit.model_df_num == fit.df_model == int(noconstant)
    assert fit.model_stat is fit.f_stat is fit.model_pvalue is fit.f_pvalue is None


def test_unestimable_poisson_design_and_iteration_budget():
    data = _sample()
    with pytest.raises(ValueError, match="regressor"):
        poisson(data.assign(x=0), "cnt", ["x"], noconstant=True)
    with pytest.raises(ValueError, match="max_iter"):
        Poisson(data, "cnt", ["x"], max_iter=0).fit()


@pytest.mark.parametrize("wrapper", [logit, probit])
@pytest.mark.parametrize("value", [0, 1])
def test_binary_requires_both_classes_after_screening(wrapper, value):
    data = _sample()
    data["y"] = value
    data.loc[0, ["x", "y"]] = [np.nan, 1 - value]
    with pytest.raises(ValueError, match="does not vary"):
        wrapper(data, "y", ["x"], noconstant=True)


@pytest.mark.parametrize("variable", ["x", "cnt"])
def test_nonfinite_design_or_outcome_rejected_before_irls(variable):
    data = _sample().astype({variable: float})
    data.loc[2, variable] = np.inf
    with pytest.raises(ValueError, match="finite"):
        poisson(data, "cnt", ["x"])


def test_poisson_outcome_domain():
    data = _sample()
    with pytest.raises(ValueError, match="positive"):
        poisson(data.assign(cnt=0), "cnt", ["x"])
    with pytest.raises(ValueError, match="non-negative"):
        poisson(data.assign(cnt=-1), "cnt", ["x"])
    # Stata allows noninteger nonnegative responses.
    assert poisson(data.assign(cnt=data.cnt + 0.25), "cnt", ["x"]).fit.converged


def test_poisson_large_counts_and_nonzero_tail_probability():
    data = _sample()
    model = Poisson(data, "big", ["x"])
    with np.errstate(over="raise", invalid="raise"):
        result = model.fit()
    assert result.fit.converged
    assert result.fit.iterations < 20
    assert result.coefficients[0].beta == pytest.approx(0.1231407, rel=1e-6)
    assert model.predict(type="mu").sum() == pytest.approx(data.big.sum(), rel=1e-10)
    assert 0 < result.fit.model_pvalue < 1e-75
    assert 0 < result.coefficients[0].p_value < 1e-75


def test_poisson_large_count_without_intercept_backtracks():
    data = _sample()
    data["scale"] = 1.0 + data.x * 0.02
    data["large"] = 100 * data.big
    model = Poisson(data, "large", ["scale"], add_constant=False)
    with np.errstate(over="raise", invalid="raise"):
        result = model.fit()
    assert result.fit.converged
    assert abs((data.large - model.predict(type="mu")) @ data.scale) < 1e-6
    with pytest.raises(RuntimeError, match="did not converge"):
        Poisson(data, "large", ["scale"], add_constant=False, max_iter=1).fit()


@pytest.mark.parametrize(
    "wrapper,outcome,option",
    [
        (logit, "y", "or_"),
        (poisson, "cnt", "irr"),
        (poisson, "cnt", "eform"),
    ],
)
def test_glm_eform_changes_display_only(wrapper, outcome, option):
    data = _sample()
    raw = wrapper(data, outcome, ["x"])
    transformed = wrapper(data, outcome, ["x"], **{option: True})
    assert transformed.fit == raw.fit
    assert transformed.variance == raw.variance
    assert transformed.model.family_metadata["eform"] is True
    assert raw.model.family_metadata["eform"] is False
    np.testing.assert_array_equal(transformed.predict(), raw.predict())
    for row, display in zip(raw.coefficients, transformed.coefficients, strict=True):
        assert display.beta == pytest.approx(np.exp(row.beta))
        assert display.std_err == pytest.approx(np.exp(row.beta) * row.std_err)
        assert display.ci_low == pytest.approx(np.exp(row.ci_low))
        assert display.ci_high == pytest.approx(np.exp(row.ci_high))
        assert display.t_stat == row.t_stat
        assert display.p_value == row.p_value


@pytest.mark.parametrize("wrapper", [logit, probit])
def test_binary_wrappers_reject_unsupported_eform_keyword(wrapper):
    with pytest.raises(ValueError, match="Unsupported arguments"):
        wrapper(_sample(), "y", ["x"], eform=True)


@pytest.mark.parametrize(
    "wrapper,outcome,option,heading",
    [
        (logit, "y", "or_", "Odds ratio"),
        (poisson, "cnt", "irr", "IRR"),
        (poisson, "cnt", "eform", "IRR"),
    ],
)
def test_eform_factor_reference_row_and_summary(wrapper, outcome, option, heading):
    data = _sample()
    data["g"] = np.arange(len(data)) % 3
    raw = wrapper(data, outcome, ["x", "i.g"])
    fitted = wrapper(data, outcome, ["x", "i.g"], **{option: True})
    index = fitted.variance.row_names.index("0b.g")
    row = fitted.coefficients[index]
    assert row.is_base and row.is_omitted and row.beta == 1
    assert all(pd.isna(value) for value in (row.std_err, row.t_stat, row.p_value, row.ci_low, row.ci_high))
    cov = np.asarray(fitted.variance.values)
    assert not np.any(cov[index]) and not np.any(cov[:, index])
    assert "Coef." in raw.summary()
    assert heading in fitted.summary()
    assert "0b.g (base)" in fitted.summary()
    np.testing.assert_array_equal(fitted.predict(), raw.predict())


@pytest.mark.parametrize("vce", ["ols", "robust", "cluster"])
def test_probit_inference_invariant_to_predictor_units(vce):
    data = _sample()
    scale = 1e7
    opts = {"vce": vce, "cluster": "firm" if vce == "cluster" else None}
    reference = probit(data, "y", ["x"], **opts)
    fitted = probit(data.assign(x=scale * data.x), "y", ["x"], **opts)
    rescale = np.diag([scale, 1.0])
    np.testing.assert_allclose(rescale @ fitted.variance.values @ rescale, reference.variance.values, rtol=1e-8, atol=0)
    np.testing.assert_allclose(fitted.predict(), reference.predict(), rtol=1e-8, atol=0)
    assert fitted.fit.model_stat == pytest.approx(reference.fit.model_stat, rel=1e-8, abs=0)


@pytest.mark.parametrize("estimator,outcome", [(Logit, "y"), (Probit, "y"), (Poisson, "cnt")])
@pytest.mark.parametrize("vce", ["ols", "cluster"])
def test_core_weights_match_replicated_sample(estimator, outcome, vce):
    """Core weights normalize to N. Repeating the rows scales information but preserves cluster scores."""
    data = _sample()
    counts = np.where(np.arange(len(data)) % 2, 3, 1)
    sample = data.loc[data.index.repeat(counts)]
    original = estimator(data, outcome, ["x"], weights=counts)
    replicated = estimator(sample, outcome, ["x"])
    opts = {"vce": vce, "cluster": "firm" if vce == "cluster" else None}
    result = original.fit(**opts)
    ref = replicated.fit(**opts)
    assert result.model.weight_type == "aweight"
    assert result.fit.ll == pytest.approx(ref.fit.ll / counts.mean(), rel=1e-10)
    assert result.fit.pseudo_r2 == pytest.approx(ref.fit.pseudo_r2, rel=1e-9, abs=0)
    scale = counts.mean() if vce == "ols" else 1.0
    np.testing.assert_allclose(result.variance.values, np.array(ref.variance.values) * scale, rtol=1e-8, atol=0)
    for mode in ("dydx", "atmeans"):
        weighted = original.margins(type=mode)
        repeated = replicated.margins(type=mode)
        assert weighted.params["x"] == pytest.approx(repeated.params["x"], rel=1e-9, abs=0)
        assert weighted.bse["x"] == pytest.approx(repeated.bse["x"] * np.sqrt(scale), rel=1e-9, abs=0)


@pytest.mark.parametrize("estimator,outcome", [(Logit, "y"), (Probit, "y"), (Poisson, "cnt")])
def test_collinearity_preserves_intercept(estimator, outcome):
    data = _sample().assign(constant=1.0)
    result = estimator(data, outcome, ["constant", "x"]).fit(vce="robust")
    assert [row.name for row in result.coefficients] == ["x", "_cons"]
    assert result.fit.df_model == 1
    assert result.fit.model_stat == pytest.approx(result.coefficients[0].t_stat ** 2)
    assert result.diagnostics.warnings == ["Collinear variables dropped: constant"]


@pytest.mark.parametrize("estimator,outcome,value", [(Logit, "y", 1), (Probit, "y", 1), (Poisson, "cnt", 0)])
@pytest.mark.parametrize("scale", [1.0, 1e-8])
def test_separated_group_does_not_produce_finite_estimate(estimator, outcome, value, scale):
    data = _sample()
    group = np.arange(len(data)) >= len(data) // 2
    data["x"] = group * scale
    data.loc[group, outcome] = value
    with pytest.raises(RuntimeError, match="separation"):
        estimator(data, outcome, ["x"]).fit()


@pytest.mark.parametrize("estimator", [Logit, Probit, Poisson])
def test_sparse_overlapping_groups_have_finite_mle(estimator):
    """One or two successes per group give finite, identifiable fitted means."""
    group_size = 2048
    data = pd.DataFrame({"x": np.repeat([0.0, 1e-8], group_size), "y": 0})
    data.loc[[1, group_size + 1, group_size + 2], "y"] = 1
    model = estimator(data, "y", ["x"])
    assert model.fit().fit.converged
    expected = np.repeat([1 / group_size, 2 / group_size], group_size)
    np.testing.assert_allclose(model.predict(type="mu"), expected, rtol=1e-8, atol=0)


@pytest.mark.parametrize("estimator", [Logit, Probit])
def test_single_separated_observation_among_overlapping_rows(estimator):
    data = pd.DataFrame({"x": 0.0, "y": np.arange(4096) % 2})
    data.loc[1001, "x"] = 1.0
    with pytest.raises(RuntimeError, match="separation"):
        estimator(data, "y", ["x"]).fit()
