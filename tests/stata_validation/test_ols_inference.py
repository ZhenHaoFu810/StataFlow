"""Field-level Stata 17 checks for regress sample selection, inference and fit."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from stataflow import regress
from tests.stata_validation.test_utils import PROJECT_ROOT, run_stata_case, tolerance_close, write_case_data
from tests.test_ols_inference import _ols_sample

pytestmark = pytest.mark.stata


def _data(sample):
    if sample == "synthetic":
        data = _ols_sample()
    else:
        data = pd.read_csv(PROJECT_ROOT / "research/data/public/panel/grunfeld.csv")
        data = data.rename(columns={"firm": "g", "year": "t", "inv": "y", "value": "x", "capital": "z"})
        data["w"] = 1.0 + (data.g + data.t) % 7 / 3
    data.loc[0, "y"] = np.nan
    data.loc[1, "x"] = np.nan
    data.loc[2, "g"] = np.nan
    data.loc[3, "w"] = np.nan
    data.loc[4, "w"] = 0
    data["obs"] = np.arange(1, len(data) + 1, dtype=np.float64)
    return data


def _run(data, case, commands):
    path = write_case_data(data, f"public_ols_{case}")
    marker = f"STATAFLOW_OLS_{case.upper()}_OK"
    lines = [
        "version 17",
        "clear all",
        "set more off",
        "set linesize 240",
        f'use "{path.as_posix()}", clear',
        *commands,
        f'display "{marker}"',
    ]
    result = run_stata_case("\n".join(lines) + "\n", marker)
    for line in result["log"].splitlines():
        if line.startswith("E_"):
            assert line.partition("=")[2].strip() != ".", f"Unexpected missing Stata reference: {line}"
    return result["e"]


def _dump(prefix, key, expression):
    return f'display "E_{prefix}_{key}=" %24.16e {expression}'


def _fields(prefix, command, nterms, *, predictions=False):
    commands = [command, "matrix T = r(table)", "matrix V = e(V)"]
    for key in ("N", "df_m", "df_r", "rank", "rss", "mss", "rmse", "r2", "r2_a"):
        commands.append(_dump(prefix, key, f"e({key})"))
    commands += [
        _dump(prefix, "missing_F", "missing(e(F))"),
        _dump(prefix, "F", "cond(missing(e(F)), 0, e(F))"),
        _dump(prefix, "Fp", "cond(missing(e(F)), 0, Ftail(e(df_m), e(df_r), e(F)))"),
    ]
    for i in range(1, nterms + 1):
        for j, key in enumerate(("beta", "std_err", "t_stat", "p_value", "ci_low", "ci_high"), 1):
            commands.append(_dump(prefix, f"{key}_{i}", f"T[{j},{i}]"))
        for j in range(1, nterms + 1):
            commands.append(_dump(prefix, f"V_{i}_{j}", f"V[{i},{j}]"))
    if predictions:
        commands += [
            "sort obs",
            "gen byte included = e(sample)",
            "predict double xb if included, xb",
            "predict double err if included, residuals",
            "forvalues i=1/`=_N' {",
            _dump(prefix, "sample_`i'", "included[`i']"),
            "if included[`i'] {",
            _dump(prefix, "xb_`i'", "xb[`i']"),
            _dump(prefix, "err_`i'", "err[`i']"),
            "}",
            "}",
            "drop included xb err",
        ]
    return commands


def _check(ref, prefix, result, names, *, predictions=False):
    fit = result.fit
    fields = dict(
        N=result.sample.nobs,
        df_m=fit.df_model,
        df_r=fit.df_resid,
        rank=fit.rank,
        rss=fit.rss,
        mss=fit.mss,
        rmse=fit.rmse,
        r2=fit.r2,
        r2_a=fit.r2_adj,
        missing_F=int(fit.f_stat is None),
    )
    if fit.f_stat is not None:
        fields.update(F=fit.f_stat, Fp=fit.f_pvalue)
    else:
        assert fit.f_pvalue is fit.model_stat is fit.model_pvalue is None
    assert result.variance.row_names == names
    assert [row.name for row in result.coefficients] == names
    for i, row in enumerate(result.coefficients, 1):
        for key in ("beta", "std_err", "t_stat", "p_value", "ci_low", "ci_high"):
            fields[f"{key}_{i}"] = getattr(row, key)
        for j, entry in enumerate(result.variance.values[i - 1], 1):
            fields[f"V_{i}_{j}"] = entry
    if predictions:
        mask = result.sample.sample_mask
        assert mask == [bool(ref[f"{prefix}_sample_{i}"]) for i in range(1, len(mask) + 1)]
        for field, prediction in (("xb", "xb"), ("err", "residuals")):
            for i, value in zip(np.flatnonzero(mask) + 1, result.predict(type=prediction), strict=True):
                fields[f"{field}_{i}"] = value
    for key, value in fields.items():
        name = f"{prefix}_{key}"
        ok, message = tolerance_close(value, ref[name], atol=0, name=name)
        assert ok, message
        # The shared helper floors the denominator for values near zero.
        # A small nonzero tail must still pass on its own relative scale.
        if ref[name] != 0:
            assert abs(value / ref[name] - 1) < 1e-6, message


@pytest.mark.parametrize("sample", ["synthetic", "grunfeld"])
def test_regress_inference(stata_path, sample):
    """Check conventional, HC1 and cluster covariance, including weighted and uncentered regressions."""
    data = _data(sample)
    x = ["x", "z", "u"] if sample == "synthetic" else ["x", "z"]
    cases = (
        ("ols", "", None, False, False),
        ("aw", "", None, True, False),
        ("robust", "vce(robust)", None, False, False),
        ("robust_aw", "vce(robust)", None, True, False),
        ("cluster", "vce(cluster g)", "g", False, False),
        ("cluster_aw", "vce(cluster g)", "g", True, False),
        ("multi", "vce(cluster g t)", ["g", "t"], False, False),
        ("nocons", "", None, False, True),
        ("nocons_robust", "vce(robust)", None, True, True),
        ("nocons_cluster", "vce(cluster g)", "g", True, True),
    )
    commands = []
    for prefix, vce, _, aw, nc in cases:
        # In Stata 17 the two-way replay reads the session level even
        # when the regress command has an explicit level() option.
        if prefix == "multi":
            commands.append("set level 90")
        command = f"regress y {' '.join(x)} {'[aw=w]' if aw else ''}, {vce} {'noconstant' if nc else ''} level(90)"
        commands += _fields(prefix, command, len(x) + int(not nc), predictions=prefix == "cluster_aw")
        if prefix == "multi":
            commands.append("set level 95")
    ref = _run(data, sample, commands)
    for prefix, option, cluster, aw, nc in cases:
        vce = "cluster" if cluster else ("robust" if option else "ols")
        result = regress(data, "y", x, vce=vce, cluster=cluster, aweight="w" if aw else None, noconstant=nc, level=90)
        _check(ref, prefix, result, x if nc else [*x, "_cons"], predictions=prefix == "cluster_aw")


def test_regress_covariance_rank(stata_path):
    """Stata suppresses regress's joint F when the full one-way covariance loses rank."""
    data = _ols_sample()
    x = ["x", "z", "u"]
    cases = [(f"g{g}", nc) for g in (2, 3, 4) for nc in (False, True)]
    commands = []
    for cluster, nc in cases:
        command = f"regress y x z u, vce(cluster {cluster}) {'noconstant' if nc else ''}"
        commands += _fields(f"{cluster}_{int(nc)}", command, len(x) + int(not nc))
    ref = _run(data, "rank", commands)
    for cluster, nc in cases:
        result = regress(data, "y", x, vce="cluster", cluster=cluster, noconstant=nc)
        _check(ref, f"{cluster}_{int(nc)}", result, x if nc else [*x, "_cons"])


def test_regress_large_origin_and_perfect_fit(stata_path):
    """Check an intercept with shifted predictors and the missing F of an exact fit."""
    data = _ols_sample()
    data["shifted"] = 1e7 + data.x
    data["scaled"] = 1e8 * data.x
    data["exact"] = 1 + 2 * data.x
    commands = _fields("shift", "regress y shifted z u", 4)
    commands += _fields("scale", "regress y scaled z u, robust", 4)
    commands += [
        "regress exact x",
        "matrix T = r(table)",
        _dump("exact", "missing_F", "missing(e(F))"),
        _dump("exact", "missing_se", "missing(T[2,1])"),
        _dump("exact", "rank", "e(rank)"),
        _dump("exact", "rss", "e(rss)"),
    ]
    ref = _run(data, "origin", commands)
    result = regress(data, "y", ["shifted", "z", "u"])
    _check(ref, "shift", result, ["shifted", "z", "u", "_cons"])
    result = regress(data, "y", ["scaled", "z", "u"], vce="robust")
    _check(ref, "scale", result, ["scaled", "z", "u", "_cons"])
    exact = regress(data, "exact", ["x"])
    assert int(exact.fit.f_stat is None) == ref["exact_missing_F"] == 1
    assert int(np.isnan(exact.coefficients[0].std_err)) == ref["exact_missing_se"] == 1
    assert exact.fit.rank == ref["exact_rank"] == 0
    assert exact.fit.rss == ref["exact_rss"] == 0
