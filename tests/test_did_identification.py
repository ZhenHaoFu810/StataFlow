"""Independent checks on the support and units of BJS imputation designs."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from stataflow import DIDImputation
from tests.test_did_targets import _panel


def _model(d):
    return DIDImputation(d, "y", "id", "time", "cohort")


@pytest.mark.parametrize("role", ["unitcontrols", "timecontrols"])
@pytest.mark.parametrize("shift", [0, 5])
def test_treatment_cannot_introduce_new_group_slopes(role, shift):
    d = _panel()
    if role == "unitcontrols":
        # Only one pre-treatment observation per treated unit.
        d.loc[d.id <= 24, "cohort"] = 2.0
        d["z"] = d.time.astype(float)
    else:
        # At each post date the slope is absent on every untreated row.
        d.loc[d.time >= 4, "z"] = d.id.le(24).astype(float)
    d["z"] += shift
    options = {role: ["z"]}
    with pytest.raises(ValueError, match="identified|collinear"):
        _model(d).fit(minn=0, wtr="target", hetby="sector", saveweights=True, **options)


@pytest.mark.parametrize("role", ["controls", "unitcontrols", "timecontrols"])
@pytest.mark.parametrize("scale", [1e14, 1e-12, -10.0])
def test_imputation_unit_changes_preserve_weights_and_covariance(role, scale):
    data = _panel()
    options = dict(minn=0, wtr="target", hetby="sector", saveweights=True, **{role: ["z"]})
    m = _model(data)
    reference = m.fit(**options)
    shifted = _model(data.assign(z=data.z * scale))
    result = shifted.fit(**options)
    units = np.ones(len(result.coefficients))
    if role == "controls":
        units[-1] = scale
    np.testing.assert_allclose(
        units * [c.beta for c in result.coefficients], [c.beta for c in reference.coefficients], rtol=1e-9
    )
    np.testing.assert_allclose(
        np.outer(units, units) * result.variance.values, reference.variance.values, rtol=1e-9, atol=1e-13
    )
    np.testing.assert_allclose(m.saveweights_, shifted.saveweights_, atol=1e-11)


@pytest.mark.parametrize("role", ["controls", "unitcontrols", "timecontrols"])
@pytest.mark.parametrize("alias", ["_t_1", "_intercepts"])
def test_inference_does_not_depend_on_internal_labels(role, alias):
    data = _panel()
    options = dict(minn=0, wtr="target", hetby="sector")
    ref = _model(data).fit(**options, **{role: ["z"]})
    fit = _model(data.rename(columns={"z": alias})).fit(**options, **{role: [alias]})
    np.testing.assert_allclose([c.beta for c in fit.coefficients], [c.beta for c in ref.coefficients], atol=1e-13)
    np.testing.assert_allclose(fit.variance.values, ref.variance.values, atol=1e-13)


def test_zero_weight_treated_observation_cannot_increase_required_rank():
    data = _panel()
    data["z"] = data.time.astype(float)
    data.loc[4, "target"] = 0
    data.loc[4, "z"] += 1
    options = dict(minn=0, wtr="target", controls=["z"])
    with pytest.warns(UserWarning, match="z"):
        fit = _model(data).fit(**options)
    with pytest.warns(UserWarning, match="z"):
        reference = _model(data.drop(index=4)).fit(**options)
    assert not fit.sample.sample_mask[4]
    assert fit.coefficients[-1].is_omitted
    np.testing.assert_allclose(fit.variance.values, reference.variance.values, rtol=1e-10)
    assert fit.coefficients[0].beta == pytest.approx(reference.coefficients[0].beta, rel=1e-10)


def test_saved_weights_follow_current_sample_and_fit():
    data = _panel()
    data.loc[4, "target"] = np.nan
    data.loc[9, "sector"] = np.nan
    model = _model(data)
    first = model.fit(wtr="target", hetby="sector", minn=0, saveweights=True, saveestimates="eff")
    assert model.saveweights_.notna().all(axis=1).tolist() == first.sample.sample_mask
    model.fit(wtr="other", minn=0)
    assert getattr(model, "saveweights_", None) is None
    assert getattr(model, "saveestimates_", None) is None


def test_full_dummy_oracle_with_simultaneous_group_slopes_and_controls():
    data = _panel()
    data["w"] = np.random.default_rng(3981).normal(size=len(data))
    data["u"] = np.random.default_rng(1490).normal(size=len(data))
    model = _model(data)
    fit = model.fit(allhorizons=True, unitcontrols=["z"], timecontrols=["w"], controls=["u"], minn=0, saveweights=True)
    units = pd.get_dummies(data.id, dtype=float).to_numpy()
    periods = pd.get_dummies(data.time, dtype=float).to_numpy()
    design = np.column_stack(
        [units, units * data.z.to_numpy()[:, None], periods[:, 1:], periods * data.w.to_numpy()[:, None], data.u]
    )
    treated = data.time.ge(data.cohort).to_numpy()
    q, r = np.linalg.qr(design[~treated], mode="reduced")
    inv = np.linalg.solve(r, q.T)
    expected = np.column_stack([(data.time - data.cohort).eq(h) for h in (0, 1)]).astype(float) / 24
    expected[~treated] = -inv.T @ (design.T @ expected)
    np.testing.assert_allclose(model.saveweights_, expected, rtol=1e-9, atol=1e-11)
    np.testing.assert_allclose(expected.T @ design, 0, atol=1e-11)
    np.testing.assert_allclose(expected.T @ data.y, [c.beta for c in fit.coefficients[:2]], rtol=1e-10)
