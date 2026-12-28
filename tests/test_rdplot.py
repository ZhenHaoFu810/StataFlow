"""Regression checks for stable and memory-bounded RD plot data."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from stataflow.compat.stata import rdplot


def _frame():
    x = np.arange(-24.0, 24.0)
    rng = np.random.default_rng(88)
    z = 0.5 * x + rng.normal(size=len(x))
    y = 2 + 0.8 * x + (x > 0) + 0.2 * z + rng.normal(size=len(x))
    return pd.DataFrame({"x": x, "y": y, "z": z})


@pytest.mark.parametrize("selector", ["esmv", "qsmv"])
def test_smooth_outcomes_need_only_occupied_bins(monkeypatch, selector):
    """Guard the old allocation before testing a selector with many empty bins."""
    n = 128
    x = np.r_[np.arange(-n, 0), np.arange(1, n + 1)] / n
    data = pd.DataFrame({"x": x, "y": 0.5 + x})
    linspace = np.linspace

    def bounded_grid(start, stop, num=50, **kwargs):
        assert num <= 1000, "the number of edges must not scale with the selected bin count"
        return linspace(start, stop, num, **kwargs)

    monkeypatch.setattr(np, "linspace", bounded_grid)
    for nbins in (None, 1_000_003):
        result = rdplot(data, "y", "x", p=1, binselect=selector, nbins=nbins)
        expected = nbins or int(
            np.ceil((np.var(x[:n], ddof=1) / ((n - 1) / (2 * n**3))) * len(x) / np.log(len(x)) ** 2)
        )
        assert result["info"]["J_star_l"] == result["info"]["J_star_r"] == expected
        bins = result["bins"]
        assert len(bins) == len(data)
        np.testing.assert_array_equal(bins["mean_x"], x)
        np.testing.assert_array_equal(bins["N"], 1)
        assert bins["se_y"].isna().all()
        assert bins["bin_id"].max() == expected - 1


@pytest.mark.parametrize("selector", ["esmv", "qsmv"])
def test_running_units_do_not_change_bin_assignments_or_curves(selector):
    data = _frame()
    data.loc[data.x == 23, "x"] = 24
    reference = rdplot(data, "y", "x", p=2, nbins=(6, 6), binselect=selector)
    for scale in (1e-12, 1e12):
        scaled = rdplot(data.assign(x=data.x * scale), "y", "x", p=2, nbins=(6, 6), binselect=selector)
        for name in ("x_min", "x_max", "mean_x"):
            np.testing.assert_allclose(scaled["bins"][name] / scale, reference["bins"][name])
        for name in ("bin_id", "mean_y", "N", "se_y"):
            np.testing.assert_allclose(scaled["bins"][name], reference["bins"][name])
        np.testing.assert_allclose(scaled["fit"]["y"], reference["fit"]["y"], atol=1e-12)
    if selector == "esmv":
        # Exact internal boundaries are assigned toward the cutoff on each side.
        assert reference["bins"]["N"].tolist() == [4] * 6 + [5, 4, 4, 4, 4, 3]


def test_quantile_cuts_follow_stata_percentile_convention():
    result = rdplot(_frame(), "y", "x", nbins=(18, 7), binselect="qsmv")
    bins = result["bins"]
    assert bins["N"].tolist() == [1, 1, 2] * 6 + [3, 3, 4, 3, 4, 3, 4]
    assert bins["x_max"].iloc[:3].tolist() == [-23.0, -22.0, -20.5]
    assert bins["x_min"].iloc[18] == 0
    assert bins.loc[bins.N == 1, "se_y"].isna().all()


@pytest.mark.parametrize("selector", ["esmv", "qsmv"])
def test_drop_incomplete_rows_before_selecting_ranges(selector):
    data = _frame().astype("Float64")
    data.loc[0, "y"] = pd.NA
    data.loc[47, "z"] = pd.NA
    data.loc[1, "x"] = pd.NA
    original = data.copy()
    with pytest.warns(UserWarning, match="covs"):
        result = rdplot(data, "y", "x", covs="z", binselect=selector)
    assert result["info"]["h_l"] == result["info"]["h_r"] == 22.0
    assert result["info"]["N_l"] == 22 and result["info"]["N_r"] == 23
    pd.testing.assert_frame_equal(data, original)
    assert len(result["fit"]) == 1000


@pytest.mark.parametrize("selector", ["esmv", "qsmv"])
def test_covariates_use_common_slope_and_observed_bin_means(selector):
    """Direct joint WLS is independent of the sidewise partial regression."""
    df = _frame()
    with pytest.warns(UserWarning, match="covs"):
        result = rdplot(df, "y", "x", h=(18, 16), p=2, binselect=selector, covs=["z"], nbins=5)
    x = df.x.to_numpy()
    weights = np.where(x < 0, 1 / 18, 1 / 16) * ((x >= -18) & (x <= 16))
    root = np.sqrt(weights)
    terms = np.vander(x, 3, increasing=True)
    design = np.column_stack((terms * (x < 0)[:, None], terms * (x >= 0)[:, None], df.z - df.z.mean()))
    coef = np.linalg.lstsq(design * root[:, None], df.y * root, rcond=None)[0]
    for side, slopes in (("left", coef[:3]), ("right", coef[3:6])):
        curve = result["fit"].loc[result["fit"]["side"] == side]
        np.testing.assert_allclose(curve.y, np.polynomial.polynomial.polyval(curve.x, slopes), atol=1e-10)
    bins = result["bins"]
    np.testing.assert_allclose(np.average(bins.mean_y, weights=bins.N), df.y.mean())


@pytest.mark.parametrize(
    "name,value",
    [
        ("c", np.nan),
        ("c", -24),
        ("c", 23),
        ("c", True),
        ("p", False),
        ("p", -1),
        ("p", 1.5),
        ("p", "1"),
        ("p", 40),
        ("h", np.nan),
        ("h", 0),
        ("h", -1),
        ("h", (5, 0)),
        ("h", (2, np.inf)),
        ("h", "6"),
        ("h", True),
        ("h", (1,)),
        ("h", (1, 2, 3)),
        ("nbins", 0),
        ("nbins", False),
        ("nbins", -3),
        ("nbins", (0, 5)),
        ("nbins", 1.5),
        ("nbins", (2, 3.5)),
        ("nbins", (2,)),
        ("nbins", "23"),
        ("kernel", None),
        ("kernel", "unknown"),
        ("binselect", 1),
        ("binselect", "other"),
    ],
)
def test_invalid_options_fail_before_fitting(name, value):
    with pytest.raises(ValueError, match=name):
        rdplot(_frame(), "y", "x", **{name: value})


@pytest.mark.parametrize("column", ["x", "y"])
def test_infinite_data_are_rejected(column):
    data = _frame()
    data.loc[3, column] = np.inf
    with pytest.raises(ValueError, match="finite"):
        rdplot(data, "y", "x", nbins=5)


def test_insufficient_support_is_explicit():
    with pytest.raises(ValueError, match="cutoff"):
        rdplot(_frame().query("x >= 0"), "y", "x")
    with pytest.raises(ValueError, match="distinct"):
        rdplot(_frame(), "y", "x", h=2, p=3, nbins=3)
    with pytest.raises(ValueError, match="20"):
        rdplot(_frame().iloc[15:30], "y", "x", nbins=3, p=1)


def test_order_zero_and_constant_outcome_have_valid_bin_summaries():
    result = rdplot(_frame().assign(y=4.0), "y", "x", nbins=(4, 6), p=0)
    assert result["bins"]["N"].tolist() == [24, 24]
    np.testing.assert_allclose(result["fit"]["y"], 4.0)


@pytest.mark.parametrize("selector,counts", [("esmv", (12, 15)), ("qsmv", (11, 16))])
def test_repeated_running_values_use_statas_polynomial_variance(selector, counts):
    rng = np.random.default_rng(718)
    x = np.repeat(np.arange(-12, 12), 10).astype(float)
    data = pd.DataFrame({"x": x, "y": 5 + 0.2 * x + (x >= 0) + rng.normal(size=len(x))})
    result = rdplot(data, "y", "x", binselect=selector, p=2)
    assert (result["info"]["J_star_l"], result["info"]["J_star_r"]) == counts
    assert result["bins"].N.sum() == len(data)
    assert result["bins"].N.min() >= 10


def test_running_values_sort_by_number_even_with_unsorted_category_metadata():
    data = _frame().sample(frac=1, random_state=3)
    numeric = rdplot(data, "y", "x", nbins=7)
    encoded = pd.Categorical(data.x, categories=sorted(data.x.unique(), reverse=True))
    actual = rdplot(data.assign(x=encoded), "y", "x", nbins=7)
    pd.testing.assert_frame_equal(numeric["bins"], actual["bins"])
    pd.testing.assert_frame_equal(numeric["fit"], actual["fit"])


@pytest.mark.parametrize("covariates", [["x"], ["side"], ["z", "sum_xz"]])
def test_control_collinear_with_the_polynomial_is_unidentified(covariates):
    data = _frame()
    data["side"] = (data.x >= 0).astype(float)
    data["sum_xz"] = data.x + data.z
    with pytest.warns(UserWarning, match="covs"), pytest.raises(ValueError, match="covariate.*polynomial"):
        rdplot(data, "y", "x", nbins=5, covs=covariates, p=2)


def test_redundant_controls_and_unit_changes_preserve_binned_errors_and_curves():
    data = _frame()
    data["dupe"] = -3 * data.z
    data["other"] = np.random.default_rng(7).normal(size=len(data))
    with pytest.warns(UserWarning, match="covs"):
        expected = rdplot(data, "y", "x", covs=["z", "other"], p=1, nbins=6)
        actual = rdplot(data.assign(other=1e-20 * data.other), "y", "x", covs=["z", "dupe", "other"], p=1, nbins=6)
    np.testing.assert_allclose(actual["fit"].y, expected["fit"].y)
    np.testing.assert_allclose(actual["bins"].se_y, expected["bins"].se_y)
