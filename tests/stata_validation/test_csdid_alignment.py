"""Compare paired panel estimators and their aggregations with Stata 17."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from stataflow import csdid
from tests.stata_validation.test_utils import PROJECT_ROOT, run_stata_case, tolerance_close, write_case_data
from tests.test_csdid import _integer_effects

pytestmark = pytest.mark.stata


def _panel(case: str) -> pd.DataFrame:
    if case == "ezunem":
        data = pd.read_stata(PROJECT_ROOT / "research/data/public/did/ezunem_prepared.dta")
        data = data.sort_values(["city", "year"])
        data["x"] = data.groupby("city")["luclms"].transform("first")
        cols = ["luclms", "city", "year", "first_treat", "x"]
        return data[cols].sort_values(["city", "year"], ascending=[False, True])

    rng = np.random.default_rng(934)
    city = np.repeat(np.arange(1, 121), 6)
    year = np.tile(np.arange(2001, 2007), 120)
    cohort = np.repeat(np.repeat([0, 2004, 2005], 40), 6)
    x = rng.normal(size=len(city)) + 0.3 * (cohort == 2004)
    z = rng.normal(size=len(city))
    y = 0.8 * x + np.square(z) + rng.normal(size=len(city)) + 0.6 * ((cohort > 0) & (year >= cohort))
    data = pd.DataFrame(dict(y=y, city=city, year=year, first_treat=cohort, x=x, z=z, region=(city - 1) // 3))
    data.loc[(city % 7 == 0) & (year == 2003), "x"] = np.nan
    data.loc[(city % 9 == 0) & (year == 2005), "y"] = np.nan
    if case == "all_treated":
        # The final cohort supplies controls but has no controls of its own.
        # There is also a gap between the last two observed years.
        data = data[(data.first_treat > 0) & (data.year != 2005)]
    return data.sample(frac=1, random_state=295)


_DUMP = """
di "E_N=" e(N)
if "`e(clustvar)'" != "" {
    di "E_N_clust=" e(N_clust)
}
gen byte in_sample = e(sample)
sort case_order
forvalues i = 1/`=_N' {
    di "E_sample_`i'=" in_sample[`i']
}
matrix G = e(gtt)
matrix B = e(b_attgt)
matrix V = e(V_attgt)
forvalues i = 1/`=rowsof(G)' {
    local g = G[`i', 1]
    local t = G[`i', 3]
    if `all_treated' & (`g' == 2005 | `t' >= 2005) {
        assert G[`i', 4] == 555
        continue
    }
    assert G[`i', 4] == 0
    di "E_pair_`g'_`t'_n=" G[`i',7] / 2
    di "E_pair_`g'_`t'_b=" %24.16e B[1,`i']
    di "E_pair_`g'_`t'_se=" %24.16e sqrt(V[`i',`i'])
}
foreach agg in simple event group calendar {
    quietly estat `agg'
    matrix M = r(table)
    matrix V = r(V)
    local terms : colnames M
    local i = 0
    foreach term of local terms {
        local ++i
        forvalues k = 1/6 {
            di "E_`agg'_`term'_`k'=" %24.16e M[`k',`i']
        }
        local j = 0
        foreach other of local terms {
            local ++j
            di "E_`agg'_`term'_cov_`other'=" %24.16e V[`i',`j']
        }
    }
}
quietly estat pretrend
matrix P = (r(chi2),r(df),r(pchi2))
di "E_chi2=" %24.16e P[1,1]
di "E_df=" P[1,2]
di "E_pchi2=" %24.16e P[1,3]
di "STATAFLOW_CSDID_ALIGNED_OK"
"""


def _python_fields(model) -> dict[str, float]:
    fields = {"N": model.nobs}
    if model._cluster_var != model.id_name:
        fields["N_clust"] = model.n_clust
    for i, used in enumerate(model.result.sample.sample_mask, 1):
        fields[f"sample_{i}"] = int(used)
    for (g, t), (estimate, size) in model._group_time_att.items():
        prefix = f"pair_{g:g}_{t:g}"
        fields[f"{prefix}_n"] = size
        fields[f"{prefix}_b"] = estimate
        fields[f"{prefix}_se"] = model._group_time_se[g, t]
    for agg in ("simple", "event", "group", "calendar"):
        result = model.estat(agg)
        terms = [c.name for c in result.coefficients]
        assert terms == result.variance.row_names and terms
        if agg == "simple":
            terms = ["ATT"]
        elif agg in ("group", "calendar"):
            terms = [name.upper() for name in terms]
        for i, (term, row) in enumerate(zip(terms, result.coefficients, strict=True)):
            values = (row.beta, row.std_err, row.t_stat, row.p_value, row.ci_low, row.ci_high)
            for k, value in enumerate(values, 1):
                fields[f"{agg}_{term}_{k}"] = value
            for j, other in enumerate(terms):
                fields[f"{agg}_{term}_cov_{other}"] = result.variance.values[i][j]
    test = model.estat("pretrend")
    pretrend = test.did
    assert test.fit.model_test == "Wald chi2"
    assert test.fit.model_stat == pretrend.pretrend_stat
    assert test.fit.model_pvalue == pretrend.pretrend_pvalue
    assert test.fit.model_df_num == pretrend.pretrend_df
    fields["chi2"] = pretrend.pretrend_stat
    fields["df"] = pretrend.pretrend_df
    fields["pchi2"] = pretrend.pretrend_pvalue
    return fields


@pytest.mark.parametrize("method", ["reg", "dripw", "drimp"])
@pytest.mark.parametrize("case", ["synthetic", "ezunem", "all_treated"])
def test_csdid_aligned(stata_path, require_ado, case, method):
    """Validate cell counts, ATT, SE, sample mask, all reported terms, V and Wald test."""
    require_ado("csdid")
    require_ado("drdid")
    data = _panel(case)
    y = "luclms" if case == "ezunem" else "y"
    xvars = ["x"] if case == "ezunem" else ["x", "z"]
    options = {"synthetic": "notyet cluster(region)", "all_treated": "cluster(region)", "ezunem": ""}[case]
    dta = write_case_data(data, f"csdid_{case}_{method}")
    do = f"""
version 17
clear all
set more off
use "{dta.as_posix()}", clear
gen long case_order = _n
local all_treated = {int(case == "all_treated")}
csdid {y} {" ".join(xvars)}, ivar(city) time(year) gvar(first_treat) method({method}) {options}
{_DUMP}
"""
    actual = run_stata_case(do, "STATAFLOW_CSDID_ALIGNED_OK")["e"]
    model = csdid(
        data,
        y,
        "city",
        "year",
        "first_treat",
        method=method,
        xvars=xvars,
        notyet=case == "synthetic",
        cluster=None if case == "ezunem" else "region",
    )
    if case == "all_treated":
        assert model.result.did.control_group == "not yet treated"
        assert set(model._group_time_att) == {(2004, 2002), (2004, 2003), (2004, 2004)}
    _check_fields(model, actual)


def _check_fields(model, actual):
    # Python exposes individual cohorts and dates without Stata's summary rows.
    actual = {k: v for k, v in actual.items() if "GAverage" not in k and "CAverage" not in k}
    fitted = _python_fields(model)
    assert fitted.keys() == actual.keys(), fitted.keys() ^ actual.keys()
    failures = []
    for name, value in fitted.items():
        ok, message = tolerance_close(value, actual[name], name=name, atol=0.0)
        if not ok:
            failures.append(message)
    assert not failures, "\n".join(failures)


def test_csdid_exact_zero_selection(stata_path, require_ado):
    """Keep genuine zero cells in e(b_attgt) and follow csdid_estat for aggregation."""
    require_ado("csdid")
    require_ado("drdid")
    data = _integer_effects()
    data.loc[(data.cohort == 2004) & (data.year == 2001), "y"] += 2
    dta = write_case_data(data, "csdid_exact_zero")
    do = f"""
version 17
clear all
set more off
use "{dta.as_posix()}", clear
gen long case_order = _n
local all_treated = 0
csdid y, ivar(city) time(year) gvar(cohort) method(reg)
{_DUMP}
"""
    actual = run_stata_case(do, "STATAFLOW_CSDID_ALIGNED_OK")["e"]
    model = csdid(data, "y", "city", "year", "cohort")
    _check_fields(model, actual)


def test_csdid_control_rank(stata_path, require_ado):
    """Check the control regression and propensity design at Stata 17 rank transitions."""
    require_ado("drdid")
    rng = np.random.default_rng(290)
    n = 88
    x, v = rng.normal(size=(2, n))
    treated = np.arange(n) >= n // 2
    control = ~treated
    x = (x - x[control].mean()) / x[control].std()
    basis = np.column_stack((np.ones(n), x))
    v -= basis @ np.linalg.lstsq(basis[control], v[control], rcond=None)[0]
    v /= v[control].std()
    change = np.sin(x) + v + rng.normal(size=n)
    data = pd.DataFrame(
        dict(
            id=np.repeat(np.arange(n), 2),
            year=np.tile([1, 2], n),
            cohort=np.repeat(2 * treated, 2),
            x=np.repeat(x, 2),
            v=np.repeat(v, 2),
            y=np.repeat(change, 2) * np.tile([0, 1], n),
        )
    )
    dta = write_case_data(data, "csdid_rank")
    cases = [
        (1, 3e-5, 2, 2),
        (1, 3.163e-5, 3, 2),
        (1e6, 4.76e-5, 2, 3),
        (1e-6, 4.77e-5, 3, 3),
        (1e6, 1e-4, 3, 3),
        (1e-6, 1e-4, 3, 3),
    ]
    do = f'clear all\nversion 17\nset more off\nuse "{dta.as_posix()}", clear\ngen byte d=cohort>0\n'
    for i, (scale, eps, _, _) in enumerate(cases):
        do += f"""
gen double u = x * {scale}
gen double z = (x + {eps} * v) / {scale}
quietly regress y u z if year==2 & !d
di "E_control_{i}=" e(rank)
quietly regress d u z if year==1
di "E_pooled_{i}=" e(rank)
quietly drdid y u z, ivar(id) time(year) treatment(d) reg
matrix B = e(b)
matrix V = e(V)
di "E_att_{i}=" %24.16e B[1,1]
di "E_se_{i}=" %24.16e sqrt(V[1,1])
drop u z
"""
    do += 'di "STATAFLOW_CSDID_RANK_OK"\n'
    reference = run_stata_case(do, "STATAFLOW_CSDID_RANK_OK")["e"]
    for i, (scale, eps, control_rank, pooled_rank) in enumerate(cases):
        assert reference[f"control_{i}"] == control_rank
        assert reference[f"pooled_{i}"] == pooled_rank
        panel = data.assign(u=data.x * scale, z=(data.x + eps * data.v) / scale)
        args = (panel, "y", "id", "year", "cohort")
        if control_rank < 3:
            with pytest.raises(ValueError, match="rank-deficient"):
                csdid(*args, xvars=["u", "z"])
        else:
            result = csdid(*args, xvars=["u", "z"]).estat("simple").coefficients[0]
            for field, estimate in (("att", result.beta), ("se", result.std_err)):
                key = f"{field}_{i}"
                passed, msg = tolerance_close(estimate, reference[key], name=key, atol=0)
                assert passed, msg
        if pooled_rank < 3:
            for method in ("dripw", "drimp"):
                with pytest.raises(ValueError, match="rank-deficient"):
                    csdid(*args, xvars=["u", "z"], method=method)
