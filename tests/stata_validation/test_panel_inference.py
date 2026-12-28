"""Stata 17 sample, inference and prediction comparisons for panel estimators."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from stataflow import areg, ivreghdfe, ivregress_2sls, reghdfe, regress, xtreg_fe
from tests.stata_validation.test_utils import PROJECT_ROOT, assert_stata_close, run_stata_case, write_case_data

pytestmark = pytest.mark.stata


def _data(sample: str) -> pd.DataFrame:
    if sample == "grunfeld":
        panel = pd.read_csv(PROJECT_ROOT / "research/data/public/panel/grunfeld.csv")
        data = panel.rename(columns={"value": "x", "inv": "y", "capital": "z"})
    else:
        rng = np.random.default_rng(278)
        firm = np.repeat(np.arange(20), 12)
        year = np.tile(np.arange(12), 20)
        z = rng.normal(size=len(firm))
        x = 0.7 * z + rng.normal(size=len(firm))
        y = 1.5 * x + np.sin(firm) + np.cos(year) + rng.normal(size=len(firm))
        data = pd.DataFrame({"firm": firm, "year": year, "y": y, "x": x, "z": z})
    data["g"] = data.year % 3
    data["w"] = 1 + ((data.firm + data.year) % 7) / 4
    data["obs"] = np.arange(1, len(data) + 1)
    return data


_FACTOR_COMMANDS = {
    "regress": ("regress y x i.g", lambda d: regress(d, "y", ["x", "i.g"])),
    "xtreg": ("xtset firm\nxtreg y x i.g, fe", lambda d: xtreg_fe(d, "y", ["x", "i.g"], fe="firm")),
    "areg": ("areg y x i.g, absorb(firm)", lambda d: areg(d, "y", ["x", "i.g"], absorb="firm")),
    "reghdfe": ("reghdfe y x i.g, absorb(firm)", lambda d: reghdfe(d, "y", ["x", "i.g"], absorb="firm")),
    "ivregress": ("ivregress 2sls y i.g (x=z)", lambda d: ivregress_2sls(d, "y", ["i.g"], ["x"], ["z"])),
    "ivreghdfe": (
        "ivreghdfe y i.g (x=z), absorb(firm)",
        lambda d: ivreghdfe(d, "y", ["i.g"], ["x"], ["z"], absorb="firm"),
    ),
}


@pytest.mark.parametrize("sample", ["synthetic", "grunfeld"])
@pytest.mark.parametrize("command", _FACTOR_COMMANDS)
def test_factor_sample(stata_path, require_ado, sample, command):
    """Check every row against e(sample), including missing factors and instruments."""
    if command in {"reghdfe", "ivreghdfe"}:
        require_ado(command)
    data = _data(sample)
    data.loc[[1, 3, 24, 50, 88], "g"] = np.nan
    data.loc[7, "x"] = np.nan
    data.loc[28, "z"] = np.nan
    data.loc[55, "y"] = np.nan
    path = write_case_data(data, f"factor_{sample}_{command}")
    specification, estimate = _FACTOR_COMMANDS[command]
    do = f"""
version 17
clear all
set more off
use "{path.as_posix()}", clear
{specification}
gen byte eligible = e(sample)
di "E_N=" e(N)
local j = 0
foreach term in x 1.g 2.g {{
    local ++j
    di "E_b_`j'=" %24.16e _b[`term']
    di "E_se_`j'=" %24.16e _se[`term']
}}
sort obs
forvalues i = 1/`=_N' {{
    di "E_obs_`i'=" eligible[`i']
}}
di "FACTOR_REFERENCE_DONE"
"""
    ref = run_stata_case(do, "FACTOR_REFERENCE_DONE")["e"]
    result = estimate(data)
    assert result.sample.nobs == ref["N"]
    assert result.sample.sample_mask == [bool(ref[f"obs_{i}"]) for i in data.obs]
    rows = {r.name: r for r in result.coefficients}
    for j, name in enumerate(["x", "1.g", "2.g"], 1):
        assert_stata_close([rows[name].beta, rows[name].std_err], [ref[f"b_{j}"], ref[f"se_{j}"]], name=name)


@pytest.mark.parametrize("sample", ["synthetic", "grunfeld"])
@pytest.mark.parametrize("mode", ["within", "weighted", "cluster", "weighted_cluster", "disconnected", "dkraay"])
def test_panel_inference(stata_path, require_ado, sample, mode):
    """Verify full covariance, model tests and residuals against an unbalanced panel."""
    data = _data(sample).drop([5, 7, 12, 38, 45, 97]).reset_index(drop=True)
    if mode == "disconnected":
        data["year"] += 30 * (data.firm % 2)
    path = write_case_data(data, f"fe_{sample}_{mode}")
    predictions = ["err"]
    if mode == "within":
        specification = "xtset firm\nxtreg y x z, fe vce(robust)\npredict double err, e"
        for term in ["xb", "xbu", "u", "ue"]:
            specification += f"\npredict double {term}, {term}"
            predictions.append(term)
    else:
        require_ado("reghdfe")
        weight = "[aw=w]" if mode.startswith("weighted") else ""
        vce = "vce(cluster firm)" if mode.endswith("cluster") else "vce(robust)"
        if mode == "dkraay":
            vce = "vce(dkraay 3)"
        specification = (
            f"xtset firm year\nreghdfe y x z {weight}, absorb(firm year) residuals(err) {vce} tolerance(1e-13)"
        )
    do = f"""
version 17
clear all
set more off
use "{path.as_posix()}", clear
{specification}
matrix V = e(V)
matrix b = e(b)
foreach field in N df_m df_r F rss rmse {"" if mode == "within" else "df_a"} {{
    di "E_`field'=" %24.16e e(`field')
}}
forvalues j = 1/3 {{
    di "E_b_`j'=" %24.16e b[1,`j']
    forvalues k = 1/3 {{
        di "E_v_`j'_`k'=" %24.16e V[`j',`k']
    }}
}}
sort obs
foreach var in {" ".join(predictions)} {{
    forvalues i = 1/`=_N' {{
        di "E_`var'_`i'=" %24.16e `var'[`i']
    }}
}}
di "PANEL_REFERENCE_DONE"
"""
    ref = run_stata_case(do, "PANEL_REFERENCE_DONE")["e"]
    if mode == "within":
        fits = [xtreg_fe(data, "y", ["x", "z"], fe="firm", vce="robust")]
    else:
        opts = {"vce": "cluster", "cluster": "firm"} if mode.endswith("cluster") else {"vce": "robust"}
        if mode.startswith("weighted"):
            opts["aweight"] = "w"
        if mode == "dkraay":
            opts = {"vce": "dkraay 3", "timevar": "year"}
        fits = [
            reghdfe(data, "y", ["x", "z"], absorb=["firm", "year"], technique=t, **opts)
            for t in (("map",) if mode == "dkraay" else ("map", "lsdv"))
        ]
    for result in fits:
        f = result.fit
        if mode != "within":
            assert f.df_a == ref["df_a"]
        for field, value in zip(
            ["N", "df_m", "df_r", "F", "rss", "rmse"],
            [result.sample.nobs, f.df_model, f.df_resid, f.model_stat, f.rss, f.rmse],
            strict=True,
        ):
            assert_stata_close(value, ref[field], name=field)
        assert result.variance.row_names == ["x", "z", "_cons"]
        for j, row in enumerate(result.coefficients, 1):
            assert_stata_close(row.beta, ref[f"b_{j}"], name=f"beta[{row.name}]")
            cov = [ref[f"v_{j}_{k}"] for k in range(1, 4)]
            assert_stata_close(result.variance.values[j - 1], cov, name=f"V[{j - 1}]")
        errors = np.array([ref[f"err_{i + 1}"] for i in range(len(data))])
        if mode == "within":
            assert_stata_close(result.predict("e"), errors, name="e")
            for term in predictions[1:]:
                expected = [ref[f"{term}_{i + 1}"] for i in range(len(data))]
                assert_stata_close(result.predict(term), expected, name=term)
        else:
            assert_stata_close(result.predict("residuals"), errors, name="residuals")
            assert_stata_close(result.predict("xbd"), data.y - errors, name="xbd")


@pytest.mark.parametrize("sample", ["synthetic", "grunfeld"])
def test_linear_margins(stata_path, require_ado, sample):
    """Validate effects, standard errors, tests and limits after a three-level interaction."""
    data = _data(sample)
    data.loc[[0, 10, 21], "g"] = np.nan
    path = write_case_data(data, f"linear_margins_{sample}")
    fits = {
        "ols": ("regress y i.g##c.x [aw=w], vce(robust)", regress, {"aweight": "w", "vce": "robust"}),
        "within": ("xtreg y i.g##c.x, fe vce(robust)", xtreg_fe, {"fe": "firm", "vce": "robust"}),
        "abs": ("areg y i.g##c.x [aw=w], absorb(firm)", areg, {"absorb": "firm", "aweight": "w"}),
    }
    code = [
        "version 17",
        "clear all",
        "set more off",
        f'use "{path.as_posix()}", clear',
        "xtset firm",
        "gen byte g1 = (g == 1)",
        "gen byte g2 = (g == 2)",
    ]
    for name, (specification, _, _) in fits.items():
        code.append(specification)
        # The exact linear contrast avoids a second numerical differentiation
        # of the atmeans effect. Tiny changes in a z statistic above 22 change
        # its tail probability by several parts per million.
        weight = "[aw=w]" if "aweight" in fits[name][2] else ""
        for j in (1, 2):
            code.extend(
                [
                    f"quietly summarize g{j} if e(sample) {weight}, meanonly",
                    f"scalar share{j} = r(mean)",
                ]
            )
        code.extend(
            [
                "matrix B=e(b)",
                "matrix C=e(V)",
                "matrix D=J(1,colsof(B),0)",
                'matrix D[1,colnumb(B,"x")]=1',
                'matrix D[1,colnumb(B,"1.g#c.x")]=share1',
                'matrix D[1,colnumb(B,"2.g#c.x")]=share2',
                "matrix A = B*D'",
                "matrix S = D*C*D'",
                "scalar test = abs(A[1,1])/sqrt(S[1,1])",
            ]
        )
        probability = "2*normal(-test)" if name == "within" else "2*ttail(e(df_r),test)"
        code.append(f'di "E_{name}_analytic_tail=" %24.16e {probability}')
        for mode in ("dydx", "atmeans"):
            code.extend(
                [
                    f"margins, dydx(*) {'atmeans' if mode == 'atmeans' else ''}",
                    "matrix T = r(table)",
                    "forvalues j = 2/4 {",
                    "    forvalues k = 1/6 {",
                    f"""        di "E_{name}_{mode}_`j'_`k'=" %24.16e T[`k',`j']""",
                    "    }",
                    "}",
                ]
            )
    code.append('di "LINEAR_MARGINS_DONE"')
    ref = run_stata_case("\n".join(code) + "\n", "LINEAR_MARGINS_DONE")["e"]
    for name, (_, command, kwargs) in fits.items():
        fit = command(data, "y", ["i.g##c.x"], **kwargs)
        for mode in ("dydx", "atmeans"):
            m = fit.margins(type=mode)
            assert set(m.params) == {"1.g", "2.g", "x"}
            for j, term in enumerate(["1.g", "2.g", "x"], 2):
                values = [m.params[term], m.bse[term], m.tvalues[term], m.pvalues[term], *m.conf_int[term]]
                expected = [ref[f"{name}_{mode}_{j}_{k}"] for k in range(1, 7)]
                if mode == "atmeans" and term == "x":
                    expected[3] = ref[f"{name}_analytic_tail"]
                assert_stata_close(values, expected, name=f"{name} {mode} {term}")
