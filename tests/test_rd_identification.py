"""Identification and tie handling for local polynomial RD inference."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from stataflow import rdrobust
from stataflow.estimators.rdrobust import _nn_residuals
from stataflow.results.result import ResultSchema


def _sample():
    x = np.linspace(-1, 1, 100)
    return pd.DataFrame({"x": x, "y": 2 * (x > 0) + np.sin(7 * x), "take": (abs(x) < 0.9).astype(float)})


def _high_order_sample():
    rng = np.random.default_rng(226)
    x = rng.uniform(-30, 30, 900)
    y = 3.5 + np.sin(x / 8) + (x >= 0) + rng.normal(size=len(x))
    return pd.DataFrame({"x": x, "y": y, "take": 1 + 0.3 * x})


@pytest.mark.parametrize("order", [4, 5, 6])
def test_high_order_polynomials_preserve_weak_and_reject_zero_first_stages(order):
    data = _high_order_sample()
    options = dict(h=15, b=20, p=order, q=order + 1, fuzzy="take")
    with pytest.raises(ValueError, match="first stage"):
        rdrobust(data, "y", "x", **options)
    data["take"] += 1e-7 * data.x.ge(0)
    fit = rdrobust(data, "y", "x", **options)
    assert fit.rd.first_stage == pytest.approx(1e-7, rel=1e-6, abs=0)


@pytest.mark.parametrize("h,b", [(15, 20), (20, 15)])
@pytest.mark.parametrize("vce", ["cluster", "nncluster"])
def test_both_positive_weight_windows_need_independent_clusters(h, b, vce):
    data = _high_order_sample()
    data["group"] = (data.x.abs() >= 15).astype(int)
    with pytest.raises(ValueError, match="clusters"):
        rdrobust(data, "y", "x", h=h, b=b, cluster="group", vce=vce)


def test_bias_fit_requires_distinct_running_values():
    x = np.repeat([-1.0, -0.5, 0.5, 1.0], 17)
    data = pd.DataFrame({"x": x, "y": np.sin(np.arange(len(x))) + (x >= 0)})
    with pytest.raises(ValueError, match="distinct|singular"):
        rdrobust(data, "y", "x", h=2)


@pytest.mark.parametrize("drop", [True, False])
def test_control_equal_to_cutoff_indicator_cannot_identify_adjusted_jump(drop):
    data = _high_order_sample()
    data["treated"] = data.x.ge(0).astype(float)
    with pytest.raises(ValueError, match="collinear|identified"):
        rdrobust(data, "y", "x", h=15, b=20, covs="treated", covs_drop=drop)


def test_jump_hidden_in_linear_combination_of_controls_is_unidentified():
    data = _high_order_sample()
    data["z"] = np.sin(data.x / 4)
    data["shifted"] = 1e8 * (data.z + data.x.ge(0))
    with pytest.raises(ValueError, match="identified"):
        rdrobust(data, "y", "x", h=15, b=20, covs=["z", "shifted"])


def test_continuous_redundant_control_leaves_estimates_unchanged():
    data = _high_order_sample()
    data["twice"] = 2 * data.x
    manual = rdrobust(data, "y", "x", h=15, b=20)
    duplicate = rdrobust(data, "y", "x", h=15, b=20, covs="twice")
    for left, right in zip(manual.coefficients, duplicate.coefficients, strict=True):
        np.testing.assert_allclose([left.beta, left.std_err], [right.beta, right.std_err], rtol=1e-10, atol=0)


@pytest.mark.parametrize("bandwidth", [0.5, 0.9, (0.7, 0.8)])
def test_fuzzy_no_local_treatment_variation(bandwidth):
    """A wider bias bandwidth does not identify a zero jump in the main window."""
    with pytest.raises(ValueError, match="first.stage"):
        rdrobust(_sample(), "y", "x", h=bandwidth, b=1.1, fuzzy="take")


def test_fuzzy_continuous_treatment_with_zero_jump():
    df = _sample()
    df["take"] = 1.0 + 0.5 * df.x
    with pytest.raises(ValueError, match="first.stage"):
        rdrobust(df, "y", "x", h=0.8, fuzzy="take")


def test_fuzzy_first_stage_reported_under_changes_of_units():
    """A small first stage in new units does not imply lack of identification."""
    data = _sample()
    data["take"] = (data.x >= 0).astype(float)
    fit = rdrobust(data, "y", "x", h=0.8, fuzzy="take")
    scaled = rdrobust(data.assign(take=data["take"] * 1e-10), "y", "x", h=0.8, fuzzy="take")
    assert scaled.coefficients[0].beta * 1e-10 == pytest.approx(fit.coefficients[0].beta)
    recovered = ResultSchema.from_json(fit.to_json())
    assert recovered.rd.treatment_variable == "take"
    assert recovered.rd.first_stage == pytest.approx(1)
    assert "First-stage jump" in recovered.summary()


def test_fuzzy_weak_nonzero_jump_is_retained():
    data = _sample()
    data["take"] = 1 + data.x + 1e-7 * (data.x >= 0)
    fit = rdrobust(data, "y", "x", h=0.8, fuzzy="take")
    assert fit.rd.first_stage == pytest.approx(1e-7, rel=1e-6)
    assert np.isfinite(fit.coefficients[0].beta)


@pytest.mark.parametrize("matches", [1, 2, 3, 6, 40])
def test_joint_neighbor_residuals_retain_entire_ties(matches):
    """An independent distance sort includes all ties at the last accepted distance."""
    x = np.array([-10, -9, -9, -8, -8, -8, 0, 3, 3, 5, 7, 7, 7, 7, 8], dtype=float)
    values = np.random.default_rng(705).normal(size=(len(x), 3))
    expected = []
    for pos, center in enumerate(x):
        distance = np.abs(x - center)
        distance[pos] = np.inf
        radius = np.sort(distance)[min(matches, len(x) - 1) - 1]
        neighbors = values[distance <= radius]
        count = len(neighbors)
        expected.append(np.sqrt(count / (count + 1)) * (values[pos] - neighbors.mean(axis=0)))
    np.testing.assert_allclose(_nn_residuals(x, values, matches), expected, rtol=1e-12, atol=1e-13)
    np.testing.assert_allclose(_nn_residuals(x, values[:, 0], matches), np.array(expected)[:, 0], atol=1e-13)


@pytest.mark.parametrize(
    "options, message",
    [
        ({"h": np.nan}, "bandwidth"),
        ({"h": 0.8, "b": np.inf}, "bandwidth"),
        ({"h": 0.8, "level": 100}, "level"),
        ({"h": 0.8, "nnmatch": 0}, "nnmatch"),
        ({"h": 0.8, "masspoints": "invalid"}, "masspoints"),
        ({"h": (0.8,)}, "bandwidth"),
        ({"h": (0.8, 0.8, 0.8)}, "bandwidth"),
        ({"h": 0.8, "b": (0.8,)}, "bandwidth"),
        ({"b": 0.8}, "requires.*h"),
        ({"sharpbw": True}, "sharpbw"),
        ({"scaleregul": np.inf}, "scaleregul"),
        ({"scaleregul": -0.5}, "scaleregul"),
        ({"c": np.nan}, "cutoff"),
        ({"covs_drop": "off"}, "covs_drop"),
        ({"h": 0.8, "p": 1.5}, "integer"),
        ({"h": 0.8, "vce": "cluster", "cluster": "only"}, "cluster"),
    ],
)
def test_invalid_rd_specification_raises_helpfully(options, message):
    data = _sample().assign(only=1)
    with pytest.raises(ValueError, match=message):
        rdrobust(data, "y", "x", **options)


def test_covariate_dropping_is_explicit():
    data = _sample()
    data["z"] = np.random.default_rng(418).normal(size=len(data))
    data["duplicate"] = data.z
    original = rdrobust(data, "y", "x", h=0.8, covs="z")
    repeated = rdrobust(data, "y", "x", h=0.8, covs=["z", "duplicate"])
    assert repeated.coefficients[0].beta == pytest.approx(original.coefficients[0].beta, rel=1e-10)
    with pytest.raises(ValueError, match="collinear"):
        rdrobust(data, "y", "x", h=0.8, covs=["z", "duplicate"], covs_drop=False)


def test_manual_bandwidth_and_data_sources_are_identified():
    data = _sample()
    data["w"] = 1.0
    data["firm"] = np.arange(len(data)) % 7
    fit = rdrobust(data, "y", "x", h=0.8, weights="w", cluster="firm", vce="cluster")
    assert fit.rd.bwselect == "Manual"
    assert fit.model.cluster_var == "firm"
    assert fit.model.family_metadata["weights"] == "w"
