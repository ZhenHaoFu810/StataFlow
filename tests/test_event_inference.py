"""Regression tests for Sun-Abraham sample selection and small-sample inference."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from scipy.stats import t

from stataflow import eventstudyinteract
from stataflow.results.result import ResultSchema


def _event_panel():
    unit = np.repeat(np.arange(12), 8)
    year = np.tile(np.arange(1, 9), 12)
    group = np.where(unit < 6, 5, 0)
    return pd.DataFrame(
        {
            "u": unit,
            "t": year,
            "g": group,
            "never": (group == 0).astype(int),
            "y": (year >= 5) * (unit % 6 + 2 * (unit < 6)),
        }
    )


def _event_fit(data, **kwargs):
    return eventstudyinteract(
        data,
        "y",
        time="t",
        first_treat="g",
        cohort="g",
        control_cohort="never",
        absorb=["u", "t"],
        horizons=[-1, 0],
        omit=-1,
        **kwargs,
    )


def test_documented_cluster_shorthand_and_inference_match_stata():
    """Stata 17 with 12 clusters uses 11 df for the event coefficient."""
    data = _event_panel()
    for opts in ({"cluster": "u"}, {"vce": "cluster", "cluster": "u"}):
        result = _event_fit(data, **opts)
        assert result.model.vcetype == "cluster"
        assert result.diagnostics.cluster_count == 12
        assert result.fit.df_resid == 11
        row = result.coefficients[0]
        assert row.beta == pytest.approx(2.0)
        assert row.std_err == pytest.approx(1.0761659048142993, rel=1e-7)
        assert row.p_value == pytest.approx(0.09004885666443078, rel=1e-7)
        assert row.ci_low == pytest.approx(2.0 - t.ppf(0.975, 11) * row.std_err)
        assert "P>|t|" in ResultSchema.from_json(result.to_json()).summary()


@pytest.mark.parametrize("shift", [-8, -5, 0, 4])
def test_genuine_nonpositive_dates_follow_the_control_indicator(shift):
    data = _event_panel()
    reference = _event_fit(data, cluster="u")
    data["t"] += shift
    data["g"] = (data.g + shift).where(data.never == 0)
    fit = _event_fit(data, cluster="u")
    np.testing.assert_allclose(fit.variance.values, reference.variance.values, atol=1e-12)
    assert fit.coefficients[0].beta == pytest.approx(2.0)


def test_event_design_cannot_change_a_share_by_duplicating_a_column():
    d = _event_panel()
    d["d0"] = (d.t >= d.g).astype(int)
    for alternative in (d.d0, 0):
        with pytest.raises(ValueError, match="event.*(independent|support)"):
            eventstudyinteract(
                d.assign(alias=alternative),
                "y",
                cohort="g",
                control_cohort="never",
                event_dummies=["d0", "alias"],
                absorb=["u", "t"],
            )


def test_explicit_and_generated_event_options_cannot_be_mixed():
    with pytest.raises(ValueError, match="event_dummies"):
        _event_fit(_event_panel().assign(d=0), event_dummies=["d"])


def test_implicit_reference_is_marked_as_omitted():
    d = _event_panel()
    result = eventstudyinteract(
        d, "y", time="t", first_treat="g", cohort="g", control_cohort="never", absorb=["u", "t"], horizons=[-1, 0]
    )
    assert sum(row.is_omitted for row in result.coefficients) == 1
    assert any("omitted" in warning for warning in result.diagnostics.warnings)


def test_conflicting_event_cluster_request_fails():
    with pytest.raises(ValueError, match="cluster"):
        _event_fit(_event_panel(), cluster="u", vce="ols")


def test_control_cohort_may_be_missing_and_observations_keep_positions():
    data = _event_panel()
    data.index = data.index % 7
    reference = _event_fit(data, cluster="u")
    data.loc[data.never == 1, "g"] = np.nan
    result = _event_fit(data, cluster="u")
    assert result.sample.nobs == reference.sample.nobs == 96
    assert result.sample.sample_mask == [True] * 96
    np.testing.assert_allclose(result.variance.values, reference.variance.values)
    assert result.coefficients[0].beta == pytest.approx(2.0)


def test_eventstudyinteract_ols_uses_fitted_rank_for_inference():
    result = _event_fit(_event_panel())
    assert result.fit.df_resid == 96 - (12 + 8 - 1) - 1
    row = result.coefficients[0]
    assert row.p_value == pytest.approx(2 * t.sf(abs(row.t_stat), result.fit.df_resid))


def test_eventstudyinteract_filters_singletons_and_zero_weight():
    data = _event_panel()
    data["w"] = 1.0
    data.loc[1:7, "w"] = 0
    data.loc[data.never == 1, "g"] = np.nan
    result = _event_fit(data, cluster="u", aweight="w")
    assert result.sample.sample_mask == [False] * 8 + [True] * 88
    assert result.diagnostics.cluster_count == 11
    assert result.fit.df_resid == 10
    assert result.coefficients[0].beta == pytest.approx(_event_fit(data.iloc[8:]).coefficients[0].beta)


def test_eventstudyinteract_identifies_missing_and_invalid_inputs():
    data = _event_panel()
    data["group"] = 1
    with pytest.raises(ValueError, match="at least 2 clusters"):
        _event_fit(data, cluster="group")
    data["never"] = 1
    with pytest.raises(ValueError, match="treated"):
        _event_fit(data)
    data.loc[0, "never"] = 3
    with pytest.raises(ValueError, match="control_cohort"):
        _event_fit(data)
