"""BJS target construction, scale invariance and sharing of input rows."""

from __future__ import annotations

import numpy as np
import pytest

from stataflow import DIDImputation, did_imputation
from tests.test_did_imputation_covariance import _weighted_panel


def _panel():
    d = _weighted_panel()
    d["sector"] = d.id % 2
    d["target"] = 1.0 + d.id % 5 + (d.time == 5) * 2.0
    d["other"] = 1 + d.id % 3
    return d


def _fit(d, **kwargs):
    return did_imputation(d, "y", "id", "time", "cohort", minn=0, **kwargs)


def test_default_weighted_target_pools_treatment_rows_across_dates():
    """The pooled weights depend on the mass of each date, not just its label."""
    d = _panel()
    d.loc[(d.id < 5) & (d.time == 5), "target"] = 0
    pooled = _fit(d, wtr="target")
    split = _fit(d, wtr="target", allhorizons=True)
    assert pooled.variance.row_names == ["tau"] and pooled.did.aggregation == "simple"
    assert split.variance.row_names == ["tau0", "tau1"] and split.did.aggregation == "event"
    mass = d.loc[d.time.ge(d.cohort)].groupby("time").target.sum().to_numpy()
    share = mass / mass.sum()
    expected = share @ [c.beta for c in split.coefficients]
    assert pooled.coefficients[0].beta == pytest.approx(expected, rel=1e-12)
    assert pooled.variance.values[0][0] == pytest.approx(share @ split.variance.values @ share, rel=1e-11)
    assert pooled.sample.sample_mask == split.sample.sample_mask


def test_multiple_targets_segments_saved_weights_and_covariance():
    d = _panel()
    d.index = np.arange(len(d)) // 2
    # Initialize only the treated rows to recover the point estimate from
    # outcome-weight products under the minimum-norm convention.
    d.loc[~d.time.ge(d.cohort), ["target", "other"]] = 0
    d.loc[d.cohort.isna(), "sector"] = 4
    model = DIDImputation(d, "y", "id", "time", "cohort")
    joint = model.fit(wtr=["target", "other"], hetby="sector", minn=0, saveweights=True)
    names = ["tau_target_0", "tau_target_1", "tau_other_0", "tau_other_1"]
    assert joint.variance.row_names == names == list(model.saveweights_)
    assert model.saveweights_.index.equals(d.index)
    for i, key in enumerate(["target", "other"]):
        single = _fit(d, wtr=key, hetby="sector")
        assert single.variance.row_names == ["tau_0", "tau_1"]
        idx = slice(i * 2, i * 2 + 2)
        np.testing.assert_allclose(np.asarray(joint.variance.values)[idx, idx], single.variance.values, rtol=1e-11)
    np.testing.assert_allclose(model.saveweights_.to_numpy().T @ d.y, [c.beta for c in joint.coefficients], atol=1e-12)


@pytest.mark.parametrize("as_text", [False, True])
def test_horizon_then_group_order_and_missing_heterogeneity(as_text):
    d = _panel()
    d["sector"] = d.sector.map({0: "A", 1: "B"}) if as_text else d.sector.astype(float)
    d.loc[d.time.eq(5) & d.id.eq(3), "sector"] = np.nan
    result = _fit(d, wtr="target", hetby="sector", allhorizons=True)
    levels = ["A", "B"] if as_text else ["0", "1"]
    assert result.variance.row_names == [f"tau{h}_{level}" for h in (0, 1) for level in levels]
    assert result.sample.nobs == len(d) - 1


@pytest.mark.parametrize(
    "alias", ["_D", "_K", "_effect", "_Y0", "_pre_1", "_can_impute", "_wtr_default", "_stataflow_row_id"]
)
def test_input_names_cannot_be_overwritten_by_did_working_columns(alias):
    d = _panel()
    ref = _fit(d, pretrends=1, allhorizons=True)
    other = did_imputation(
        d.rename(columns={"y": alias}), alias, "id", "time", "cohort", minn=0, pretrends=1, allhorizons=True
    )
    np.testing.assert_allclose([r.beta for r in ref.coefficients], [r.beta for r in other.coefficients], atol=1e-13)
    np.testing.assert_allclose(ref.variance.values, other.variance.values, atol=1e-13)
    assert ref.sample.sample_mask == other.sample.sample_mask


def test_nullable_cohort_and_missing_outcome_keep_original_positions():
    d = _panel()
    d["cohort"] = d.cohort.astype("Int64")
    d.loc[1, "y"] = np.nan
    d.index = np.arange(len(d)) // 2
    result = _fit(d, wtr="target")
    assert result.sample.sample_mask == d.y.notna().tolist()


@pytest.mark.parametrize("value", [-1, 0.25, np.inf])
def test_invalid_heterogeneity_codes(value):
    d = _panel()
    d["sector"] = d.sector.astype(float)
    d.loc[d.id.eq(1), "sector"] = value
    with pytest.raises(ValueError, match="hetby"):
        _fit(d, hetby="sector")


def test_more_than_thirty_treated_subgroups_is_unsupported():
    d = _panel()
    d["segment"] = d.id + 100 * d.time
    with pytest.raises(ValueError, match="30"):
        _fit(d, hetby="segment")


def test_fractional_event_time_is_not_truncated_in_term_names():
    d = _panel()
    with pytest.raises(ValueError, match="integer"):
        _fit(d.assign(cohort=d.cohort - 0.5), allhorizons=True)


@pytest.mark.parametrize("bad", ["target", "cohort", "time", "y"])
def test_infinite_input_on_estimation_rows_is_not_a_valid_contrast(bad):
    d = _panel()
    d[bad] = d[bad].astype(float)
    d.loc[4, bad] = np.inf
    with pytest.raises(ValueError, match="finite"):
        _fit(d, wtr="target")


def test_duplicate_target_names_fail_explicitly():
    with pytest.raises(ValueError, match="duplicate|unique"):
        _fit(_panel(), wtr=["target", "target"])


@pytest.mark.parametrize("as_sum", [False, True])
def test_pooled_weight_initialization_matches_explicit_balance_projection(as_sum):
    """Untreated entries in the ado's initial wtr also enter the score weights."""
    d = _panel()
    d["target"] += 1.5 * d.time * d.sector
    treated = d.time.ge(d.cohort).to_numpy()
    design = np.column_stack([np.eye(d.id.nunique())[d.id - 1], np.eye(d.time.nunique())[d.time - 1]])
    model = DIDImputation(d, "y", "id", "time", "cohort")
    result = model.fit(wtr="target", sum=as_sum, minn=0, saveweights=True)
    initial = d.target.to_numpy().copy()
    if not as_sum:
        initial /= initial[treated].sum()
    expected = initial.copy()
    expected[~treated] -= np.linalg.lstsq(design[~treated].T, design.T @ initial, rcond=None)[0]
    np.testing.assert_allclose(model.saveweights_["tau"], expected, atol=1e-12, rtol=1e-12)
    np.testing.assert_allclose(expected @ design, 0, atol=1e-10)
    direct = _fit(d.assign(target=d.target.where(treated, 0)), wtr="target", sum=as_sum)
    assert result.coefficients[0].beta == pytest.approx(direct.coefficients[0].beta, rel=1e-12)
    assert result.coefficients[0].std_err != pytest.approx(direct.coefficients[0].std_err)
    assert any("untreated" in warning for warning in result.diagnostics.warnings)


def test_scaling_positive_weights_cannot_overflow_a_mean():
    data = _panel()
    reference = _fit(data, wtr="target")
    data["target"] *= 1e307
    actual = _fit(data, wtr="target")
    np.testing.assert_allclose(actual.variance.values, reference.variance.values, rtol=1e-11)
    assert actual.coefficients[0].beta == pytest.approx(reference.coefficients[0].beta, rel=1e-12)
