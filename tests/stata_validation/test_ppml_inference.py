"""Compare PPML inference, sample membership and predictions with Stata 17."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from stataflow import ppmlhdfe
from tests.stata_validation.test_utils import PROJECT_ROOT, run_stata_case, tolerance_close, write_case_data
from tests.test_ppml_inference import _panel, _screened_panel

pytestmark = pytest.mark.stata

# Refine the inner projections and require three final IRLS passes. The
# reference ado can otherwise leave saved effects at an earlier iterate.
_PRECISE = "tolerance(1e-12) itolerance(1e-12) use_exact_partial(1) use_exact_solver(1) min_ok(3)"


def _data(case: str) -> pd.DataFrame:
    public = PROJECT_ROOT / "research/data/public"
    if case == "ships":
        d = pd.read_csv(public / "ppmlhdfe/ships.csv")
        return pd.DataFrame(dict(y=d.accident, x=d.yr_con, z=d.op_75_79, firm=d.ship, exposure=d.service))
    if case == "county":
        d = pd.read_csv(public / "gravity/countymurders_ca.csv")
        return pd.DataFrame(
            dict(
                y=d.murders,
                x=d.perc1019,
                z=d.perc2029,
                firm=d.countyid,
                year=d.year,
                o=np.log(d.popul),
            )
        )
    if case == "screened":
        return _screened_panel()
    data = _panel()
    if case == "three_fe":
        data["market"] = (data.firm * data.year + data.firm + data.year) % 7
    return data


_DUMP = """
matrix T = r(table)
matrix V = e(V)
local terms: colnames T
foreach key in N rank df_m df_a ll deviance r2_p converged {
    di "E_`key'=" %24.16e e(`key')
}
if e(N_clust) < . {
    di "E_N_clust=" e(N_clust)
}
if e(chi2) < . {
    di "E_chi2=" %24.16e e(chi2)
    di "E_pchi2=" %24.16e chi2tail(e(df_m),e(chi2))
}
local j = 0
foreach term of local terms {
    local ++j
    forvalues k = 1/6 {
        di "E_`term'_`k'=" %24.16e T[`k',`j']
    }
    local i = 0
    foreach other of local terms {
        local ++i
        di "E_V_`term'_`other'=" %24.16e V[`j',`i']
    }
}
sort rowid
gen byte used = e(sample)
foreach opt in xb mu response pearson working deviance {
    predict double p_`opt' if used, `opt'
}
forvalues i = 1/`=_N' {
    di "E_sample_`i'=" used[`i']
    if used[`i'] {
        foreach opt in xb mu response pearson working deviance {
            di "E_`opt'_`i'=" %24.16e p_`opt'[`i']
        }
    }
}
foreach kind in dydx atmeans {
    if "`kind'" == "atmeans" & !`has_offset' continue
    local option = cond("`kind'" == "atmeans", "atmeans", "")
    quietly margins, dydx(x z) `option'
    matrix M = r(table)
    forvalues i = 1/2 {
        di "E_`kind'_`i'_b=" %24.16e M[1,`i']
        di "E_`kind'_`i'_se=" %24.16e M[2,`i']
    }
}
di "STATAFLOW_PPML_INFERENCE_OK"
"""


def _fields(result, has_offset: bool) -> dict[str, float]:
    fit = result.fit
    expected = dict(
        N=result.sample.nobs,
        rank=fit.rank,
        df_m=fit.df_model,
        df_a=fit.df_a,
        ll=fit.ll,
        deviance=fit.deviance,
        r2_p=fit.pseudo_r2,
        converged=int(fit.converged),
    )
    if result.diagnostics.cluster_count is not None:
        expected["N_clust"] = result.diagnostics.cluster_count
    if fit.model_stat is not None:
        expected.update(chi2=fit.model_stat, pchi2=fit.model_pvalue)
    terms = [row.name for row in result.coefficients]
    assert terms == ["x", "z", "_cons"] == result.variance.row_names
    for i, row in enumerate(result.coefficients):
        values = [row.beta, row.std_err, row.t_stat, row.p_value, row.ci_low, row.ci_high]
        for k, value in enumerate(values, 1):
            expected[f"{row.name}_{k}"] = value
        # Stata stores e(V) on the log scale even when the table reports ratios.
        for j, other in enumerate(terms):
            covariance = result.variance.values[i][j]
            if result.model.family_metadata["eform"]:
                covariance /= row.beta * result.coefficients[j].beta
            expected[f"V_{row.name}_{other}"] = covariance
    mask = np.asarray(result.sample.sample_mask)
    for i, value in enumerate(mask, 1):
        expected[f"sample_{i}"] = int(value)
    for option in ("xb", "mu", "response", "pearson", "working", "deviance"):
        values = result.predict("residuals" if option == "response" else option)
        for pos, value in zip(np.flatnonzero(mask) + 1, values, strict=True):
            expected[f"{option}_{pos}"] = value
    for kind in ("dydx", "atmeans") if has_offset else ("dydx",):
        m = result.margins(kind)
        for i, term in enumerate(("x", "z"), 1):
            expected[f"{kind}_{i}_b"] = m.params[term]
            expected[f"{kind}_{i}_se"] = m.bse[term]
    return expected


@pytest.mark.parametrize(
    "case", ["robust", "ols_alias", "cluster", "two_way", "few_clusters", "three_fe", "screened", "ships", "county"]
)
def test_ppml_inference(stata_path, require_ado, case):
    """Validate every reported term and every selected prediction on each estimation row."""
    require_ado("ppmlhdfe")
    data = _data(case)
    absorb = "firm" if case in ("robust", "ols_alias", "ships") else "firm year"
    if case == "three_fe":
        absorb += " market"
    cluster = {
        "two_way": ["firm", "year"],
        "few_clusters": ["industry", "period"],
        "cluster": ["firm"],
        "county": ["firm"],
    }.get(case)
    vce = "cluster" if cluster else "ols" if case == "ols_alias" else "robust"
    vce_opt = f"cluster {' '.join(cluster)}" if cluster else vce
    weighted = case in ("two_way", "screened")
    offset = "o" if case in ("two_way", "county") else None
    exposure = "exposure" if case in ("ships", "screened") else None
    has_offset = offset or exposure
    eform = case == "screened"
    dta = write_case_data(data, f"ppml_{case}")
    do = f"""
version 17
clear all
set more off
use "{dta.as_posix()}", clear
gen long rowid=_n
local has_offset = {int(bool(has_offset))}
ppmlhdfe y x z {"[pw=w]" if weighted else ""}, absorb({absorb}) vce({vce_opt}) ///
    {"offset(o)" if offset else ""} {"exposure(exposure)" if exposure else ""} ///
    {"eform" if eform else ""} d(saved) {_PRECISE}
{_DUMP}
"""
    actual = run_stata_case(do, "STATAFLOW_PPML_INFERENCE_OK")["e"]
    result = ppmlhdfe(
        data,
        "y",
        ["x", "z"],
        absorb=absorb,
        vce=vce,
        cluster=cluster,
        pweight="w" if weighted else None,
        offset=offset,
        exposure=exposure,
        tolerance=1e-12,
        eform=eform,
    )
    expected = _fields(result, bool(has_offset))
    assert actual.keys() == expected.keys(), actual.keys() ^ expected.keys()
    errors = []
    for key, value in expected.items():
        ok, message = tolerance_close(value, actual[key], name=key, atol=0)
        if not ok:
            errors.append(message)
    assert not errors, f"{len(errors)} failures\n" + "\n".join(errors[:12])


def test_ppml_factor_margins(stata_path, require_ado):
    """Validate weighted factor contrasts and derivatives with interactions and exposure."""
    require_ado("ppmlhdfe")
    data = _panel()
    data["g"] = (np.arange(len(data)) % 5).clip(max=2)
    dta = write_case_data(data, "ppml_factor_margins")
    do = f"""
version 17
clear all
set more off
use "{dta.as_posix()}", clear
ppmlhdfe y i.g##c.x z [pw=w], absorb(firm year) exposure(exposure) d(saved) {_PRECISE}
foreach kind in dydx atmeans {{
    local arg = cond("`kind'" == "atmeans", "atmeans", "")
    quietly margins, dydx(g x z) `arg'
    matrix M = r(table)
    assert colsof(M) == 5
    assert M[1,1] == 0
    forvalues j=2/5 {{
        di "E_`kind'_`j'_b=" %24.16e M[1,`j']
        di "E_`kind'_`j'_se=" %24.16e M[2,`j']
    }}
}}
di "STATAFLOW_PPML_FACTOR_MARGINS_OK"
"""
    reference = run_stata_case(do, "STATAFLOW_PPML_FACTOR_MARGINS_OK")["e"]
    fitted = ppmlhdfe(
        data,
        "y",
        ["i.g##c.x", "z"],
        absorb="firm year",
        pweight="w",
        exposure="exposure",
        tolerance=1e-12,
        eform=True,
    )
    for kind in ("dydx", "atmeans"):
        effects = fitted.margins(kind)
        assert list(effects.params) == ["1.g", "2.g", "x", "z"]
        for i, term in enumerate(effects.params, 2):
            for field, value in (("b", effects.params[term]), ("se", effects.bse[term])):
                key = f"{kind}_{i}_{field}"
                ok, message = tolerance_close(value, reference[key], name=key, atol=0)
                assert ok, message
