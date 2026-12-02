"""Live field comparisons for weighting, sample selection and additional estimators."""

from __future__ import annotations

import numpy as np
import pytest

from stataflow.compat.stata import (
    did_imputation,
    eventstudyinteract,
    ivreghdfe,
    ivregress_2sls,
    poisson,
    ppmlhdfe,
    probit,
    rdrobust,
    regress,
    xtreg_fe,
)
from tests.stata_validation.test_builtin_commands import (
    _make_binary_data,
    _make_count_data,
    _make_cross_section,
    _make_iv_data,
    _make_panel,
)
from tests.stata_validation.test_community_commands import _make_staggered_panel
from tests.stata_validation.test_utils import (
    assert_coef_alignment,
    run_stata_case,
    stata_coef_dump,
    tolerance_close,
    write_case_data,
)

pytestmark = pytest.mark.stata


def _reference(data, case, command, fields):
    path = write_case_data(data, f"public_{case}")
    marker = f"STATAFLOW_{case.upper()}_OK"
    do = f"""
version 17
clear all
set more off
use "{path.as_posix()}", clear
{command}
di as txt "E_N=" e(N)
{fields}
di as txt "{marker}"
"""
    return run_stata_case(do, marker)


def _check(result, reference, names=None):
    assert result.sample.nobs == reference["e"]["N"]
    rows = result.coefficients
    if names is not None:
        rows = [row for row in rows if row.name in names]
        assert {row.name for row in rows} == set(names)
    assert_coef_alignment(rows, reference)


def test_analytic_weights_and_listwise_deletion(stata_path):
    data = _make_cross_section()
    data["w"] = np.exp(data.x1 / 3)
    for index, column in enumerate(["y", "x2", "w"]):
        data.loc[index, column] = np.nan
    fields = stata_coef_dump(["x1", "x2", "_cons"]) + """
gen byte used = e(sample)
forvalues i = 1/`=_N' {
    di as txt "E_used_`i'=" used[`i']
}
"""
    reference = _reference(
        data, "weighted_ols", "regress y x1 x2 [aw=w], robust", fields
    )
    result = regress(data, "y", ["x1", "x2"], aweight="w", vce="robust")
    _check(result, reference)
    stata_mask = [reference["e"][f"used_{i}"] for i in range(1, len(data) + 1)]
    np.testing.assert_array_equal(result.sample.sample_mask, stata_mask)


def test_unbalanced_within_regression(stata_path):
    data = _make_panel().drop(index=[2, 4, 11, 19]).reset_index(drop=True)
    reference = _reference(
        data, "unbalanced_fe", "xtset panel_id time_id\nxtreg y x1, fe", stata_coef_dump(["x1", "_cons"])
    )
    _check(xtreg_fe(data, "y", ["x1"], fe="panel_id"), reference)


def test_probit_robust_likelihood(stata_path):
    data = _make_binary_data()
    fields = stata_coef_dump(["x1", "x2", "_cons"]) + '\ndi as txt "E_LL=" %24.16e e(ll)'
    reference = _reference(data, "probit_robust", "probit y x1 x2, robust", fields)
    result = probit(data, "y", ["x1", "x2"], vce="robust")
    _check(result, reference)
    np.testing.assert_allclose(result.fit.ll, reference["e"]["LL"], rtol=1e-6, atol=0)


def test_poisson_cluster(stata_path):
    data = _make_count_data()
    data["firm"] = np.arange(len(data), dtype=np.int64) // 10
    reference = _reference(
        data, "poisson_cluster", "poisson y x1 x2, vce(cluster firm)", stata_coef_dump(["x1", "x2", "_cons"])
    )
    _check(poisson(data, "y", ["x1", "x2"], vce="cluster", cluster="firm"), reference)


def test_ivregress_cluster(stata_path):
    data = _make_iv_data()
    data["firm"] = np.arange(len(data), dtype=np.int64) // 10
    reference = _reference(
        data,
        "iv_cluster",
        "ivregress 2sls y x1 (x_end = z1 z2), vce(cluster firm)",
        stata_coef_dump(["x1", "x_end", "_cons"]),
    )
    result = ivregress_2sls(data, "y", ["x1"], ["x_end"], ["z1", "z2"], vce="cluster", cluster="firm")
    _check(result, reference)


def test_ivreghdfe_nested_cluster(stata_path, require_ado):
    require_ado("ivreghdfe")
    data = _make_iv_data()
    data["firm"] = np.arange(len(data), dtype=np.int64) // 10
    reference = _reference(
        data,
        "absorbed_iv",
        "ivreghdfe y x1 (x_end = z1 z2), absorb(firm) cluster(firm)",
        stata_coef_dump(["x1", "x_end"]),
    )
    result = ivreghdfe(data, "y", ["x1"], ["x_end"], ["z1", "z2"], absorb=["firm"], vce="cluster", cluster="firm")
    _check(result, reference, ["x1", "x_end"])


def test_ppmlhdfe_exposure(stata_path, require_ado):
    require_ado("ppmlhdfe")
    data = _make_count_data()
    data["firm"] = np.arange(len(data), dtype=np.int64) // 10
    data["exposure"] = np.exp(data.x2 / 4)
    reference = _reference(
        data, "ppml_exposure", "ppmlhdfe y x1, absorb(firm) exposure(exposure) vce(robust) tol(1e-12)",
        stata_coef_dump(["x1"]),
    )
    result = ppmlhdfe(data, "y", ["x1"], absorb=["firm"], exposure="exposure", vce="robust", tolerance=1e-12)
    _check(result, reference, ["x1"])


def test_eventstudyinteract_cluster(stata_path, require_ado):
    require_ado("eventstudyinteract")
    data = _make_staggered_panel()
    data["never"] = data.first_treat.isna().astype(int)
    data["first_treat"] = data.first_treat.fillna(0)
    event_time = data.year - data.first_treat
    for h in (0, 1, 2):
        data[f"D{h}"] = (event_time == h).astype(int)
    terms = ["D0", "D1", "D2"]
    fields = """
matrix b = e(b_iw)
matrix V = e(V_iw)
foreach v in D0 D1 D2 {
    local i = colnumb(b,"`v'")
    di as txt "B_`v'=" %24.16e b[1,`i']
    di as txt "SE_`v'=" %24.16e sqrt(V[`i',`i'])
}
"""
    command = "eventstudyinteract y D0 D1 D2, cohort(first_treat) control_cohort(never) absorb(id year) vce(cluster id)"
    reference = _reference(data, "iw_event", command, fields)
    result = eventstudyinteract(
        data,
        y="y",
        event_dummies=terms,
        cohort="first_treat",
        control_cohort="never",
        absorb=["id", "year"],
        vce="cluster",
        cluster="id",
    )
    _check(result, reference)


def test_rdrobust_repeated_running_values(stata_path, require_ado):
    require_ado("rdrobust")
    data = _make_cross_section(n=1000)
    data["run"] = np.round(data.x1, 1)
    data["y"] += 2 * (data.run >= 0)
    fields = "\n".join(
        f'di as txt "E_{key}=" %24.16e e({key})'
        for key in ("tau_cl", "tau_bc", "se_tau_cl", "se_tau_rb", "N_h_l", "N_h_r")
    )
    reference = _reference(data, "rd_masspoints", "rdrobust y run, h(0.8) b(1.2) vce(nn)", fields)["e"]
    result = rdrobust(data, y="y", x="run", h=0.8, b=1.2)
    for key in ("tau_cl", "tau_bc", "se_tau_cl", "se_tau_rb", "N_h_l", "N_h_r"):
        ok, message = tolerance_close(result._rd_extras[key], reference[key], name=key)
        assert ok, message


def test_weighted_did_cross_period_covariance(stata_path, require_ado):
    require_ado("did_imputation")
    data = _make_staggered_panel()
    data["size"] = 1.0 + data.id % 11
    # The ado iterates to obtain imputation weights. Its default stopping
    # tolerance affects small cross-period covariances. Use double precision
    # and converged weights for the strict 1e-6 field comparison below.
    command = (
        "set type double\n"
        "did_imputation y id year first_treat, allhorizons autosample cluster(id) "
        "wtr(size) minn(0) tol(1e-12) maxit(1000)"
    )
    fields = """
matrix b = e(b)
matrix V = e(V)
local names : colnames b
foreach v of local names {
    local i = colnumb(b,"`v'")
    di as txt "B_`v'=" %24.16e b[1,`i']
    di as txt "SE_`v'=" %24.16e sqrt(V[`i',`i'])
    foreach w of local names {
        local j = colnumb(b,"`w'")
        di as txt "E_V_`v'_`w'=" %24.16e V[`i',`j']
    }
}
"""
    ref = _reference(data, "weighted_did", command, fields)
    result = did_imputation(
        data, "y", "id", "year", "first_treat", cluster="id", allhorizons=True, autosample=True, wtr=["size"], minn=0
    )
    assert result.sample.nobs == ref["e"]["N"]
    names = ["tau" + row.name.removeprefix("size_h") for row in result.coefficients]
    assert set(names) == ref["b"].keys() == ref["se"].keys()
    expected = [[ref["e"][f"V_{a}_{b}"] for b in names] for a in names]
    np.testing.assert_allclose(
        [row.beta for row in result.coefficients], [ref["b"][n] for n in names], rtol=1e-6, atol=0
    )
    np.testing.assert_allclose(
        [row.std_err for row in result.coefficients], [ref["se"][n] for n in names], rtol=1e-6, atol=0
    )
    np.testing.assert_allclose(result.variance.values, expected, rtol=1e-6, atol=0)
