"""Regression cases for the BJS effective sample size contract."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from stataflow.compat.stata import did_imputation
from stataflow.estimators import DIDImputation


def _panel(treated=24):
    unit = np.repeat(np.arange(2 * treated), 5)
    time = np.tile(np.arange(1, 6), 2 * treated)
    cohort = np.where(unit < treated, 4.0, np.nan)
    effect = np.where(time - cohort == 0, 2.0, np.where(time - cohort == 1, 3.0, 0.0))
    return pd.DataFrame(
        {
            "id": unit,
            "t": time,
            "g": cohort,
            "y": 0.13 * (unit + 1) + 0.17 * time + effect + np.random.default_rng(1885).normal(0, 0.4, len(unit)),
        }
    )


def _fit(data, **options):
    return did_imputation(data, "y", "id", "t", "g", cluster="id", allhorizons=True, **options)


def test_default_suppresses_both_events_with_24_treated_units():
    with pytest.raises(ValueError, match=r"minn.*30"):
        _fit(_panel())


def test_explicit_zero_recovers_small_sample_stata_estimates():
    result = _fit(_panel(), minn=0)
    np.testing.assert_allclose([c.beta for c in result.coefficients], [2.082695301622152, 2.941148020327091], rtol=1e-6)
    assert not any(c.is_omitted for c in result.coefficients)


def test_no_imputable_effect_cannot_return_omitted_rows_as_estimates():
    data = _panel()
    data = data.loc[data["g"].isna() | (data["t"] >= data["g"])]
    with pytest.raises(ValueError, match="no coefficients"):
        _fit(data, autosample=True, minn=0)


def test_equal_effective_size_is_retained():
    result = _fit(_panel(treated=30))
    assert [row.name for row in result.coefficients if not row.is_omitted] == ["tau0", "tau1"]


@pytest.mark.parametrize("scale", [1.0, 10.0])
def test_concentrated_weights_suppress_only_the_affected_horizon(scale):
    data = _panel()
    data["weight"] = np.where((data["id"] == 0) & (data["t"] == 5), 50.0, 1.0) * scale
    result = _fit(data, minn=20, wtr="weight")
    first, second = result.coefficients
    assert first.beta == pytest.approx(2.082695301622152, rel=1e-6)
    assert not first.is_omitted
    assert second.is_omitted and second.beta == second.std_err == 0
    np.testing.assert_array_equal(np.asarray(result.variance.values)[1], [0, 0])
    assert result.sample.nobs == len(data)
    assert all(result.sample.sample_mask)


def test_signed_sum_uses_absolute_weights_for_effective_size():
    data = _panel()
    data["weight"] = np.where((data["id"] % 2 == 0) & (data["t"] == 5), -1.0, 1.0)
    result = _fit(data, minn=24, wtr="weight", sum=True)
    assert not any(row.is_omitted for row in result.coefficients)


def test_negative_average_weights_rejected():
    data = _panel()
    data["weight"] = np.where(data["id"] == 0, -1.0, 1.0)
    with pytest.raises(ValueError, match="negative|Negative"):
        _fit(data, minn=0, wtr="weight")


@pytest.mark.parametrize("unsupported_weight", [0.0, np.nan])
def test_allhorizons_discovers_periods_from_nonzero_treated_weights(unsupported_weight):
    data = _panel()
    data["weight"] = np.where(data["t"] == 5, unsupported_weight, 1.0)
    result = _fit(data, minn=0, wtr="weight")
    assert [row.name for row in result.coefficients] == ["tau0"]
    assert result.sample.sample_mask == list(~((data["t"] == 5) & data["g"].notna()))


def test_allhorizons_rejects_multiple_targets_even_with_only_one_postperiod():
    data = _panel()
    data = data.loc[data["t"] < 5].assign(w1=1.0, w2=2.0)
    with pytest.raises(ValueError, match="Multiple wtr"):
        _fit(data, minn=0, wtr=["w1", "w2"])


def test_saved_weights_include_suppressed_term():
    data = _panel()
    data["weight"] = np.where((data["id"] == 0) & (data["t"] == 5), 50.0, 1.0)
    data.loc[0, "y"] = np.nan
    data.index = np.repeat(np.arange(len(data) // 2), 2)
    model = DIDImputation(data, "y", "id", "t", "g")
    result = model.fit(allhorizons=True, wtr="weight", minn=20, saveweights=True)
    assert list(model.saveweights_) == [term.name for term in result.coefficients]
    assert model.saveweights_.index.equals(data.index)
    assert model.saveweights_.iloc[0].isna().all()
    assert model.saveweights_["tau1"].iloc[1:].eq(0.0).all()


@pytest.mark.parametrize("minn", [-1, 2.5, True])
def test_invalid_threshold_is_rejected(minn):
    with pytest.raises(ValueError, match="nonnegative integer"):
        _fit(_panel(), minn=minn)
