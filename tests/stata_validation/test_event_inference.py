"""Compare IW event-study estimates, full covariance and inference with Stata 17."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from stataflow import eventstudyinteract
from tests.stata_validation.test_community_commands import _make_staggered_panel
from tests.stata_validation.test_utils import PROJECT_ROOT, assert_stata_close, run_stata_case, write_case_data

pytestmark = pytest.mark.stata


def _sample(kind):
    if kind == "ezunem":
        path = PROJECT_ROOT / "research/data/public/did/ezunem_prepared.dta"
        data = pd.read_stata(path).rename(columns={"luclms": "y", "city": "id"})
        data = data[["y", "id", "year", "first_treat"]].copy()
        data["first_treat"] = data.first_treat.replace(0, np.nan)
    else:
        data = _make_staggered_panel()
    data["never"] = data.first_treat.isna().astype(int)
    for i in range(3):
        data[f"d{i}"] = ((data.year - data.first_treat) == i).astype(int)
    data["w"] = 1.0 + ((data.id + 3 * data.year) % 7) / 5
    return data


@pytest.mark.parametrize("sample", ["synthetic", "ezunem"])
@pytest.mark.parametrize("mode", ["ols", "cluster", "weighted", "controls"])
def test_event_inference(stata_path, require_ado, sample, mode):
    """Preserve untreated controls with missing cohort dates and report t intervals."""
    require_ado("eventstudyinteract")
    data = _sample(sample)
    data["cc"] = np.sin(data.id * 0.31 * data.year)
    path = write_case_data(data, f"event_{sample}_{mode}")
    options = "vce(cluster id)" if mode != "ols" else ""
    weight = "[aw=w]" if mode in ("weighted", "controls") else ""
    if mode == "controls":
        options += " covariates(cc)"
    do = f"""
version 17
clear all
set more off
set linesize 220
use "{path.as_posix()}", clear
eventstudyinteract y d0 d1 d2 {weight}, cohort(first_treat) control_cohort(never) absorb(id year) {options}
matrix T = r(table)
matrix V = e(V_iw)
di "E_n=" e(N)
di "E_df=" e(df_r)
foreach field in df_a df_m rank rmse rss r2 r2_a F {{
    di "E_`field'=" %24.16e e(`field')
}}
forvalues j=1/3 {{
    forvalues k=1/6 {{
        di "E_t_`j'_`k'=" %24.16e T[`k',`j']
    }}
    forvalues k=1/3 {{
        di "E_v_`j'_`k'=" %24.16e V[`j',`k']
    }}
}}
di "IW_REFERENCE_DONE"
"""
    ref = run_stata_case(do, "IW_REFERENCE_DONE")["e"]
    result = eventstudyinteract(
        data,
        "y",
        event_dummies=["d0", "d1", "d2"],
        cohort="first_treat",
        control_cohort="never",
        absorb=["id", "year"],
        cluster="id" if options else None,
        aweight="w" if weight else None,
        covariates=["cc"] if mode == "controls" else None,
    )
    assert result.sample.nobs == ref["n"]
    assert result.fit.df_resid == ref["df"]
    f = result.fit
    for key, value in dict(
        df_a=f.df_a, df_m=f.df_model, rank=f.rank, F=f.f_stat, rmse=f.rmse, rss=f.rss, r2=f.r2, r2_a=f.r2_adj
    ).items():
        assert_stata_close(value, ref[key], name=key)
    for j, row in enumerate(result.coefficients, 1):
        values = [row.beta, row.std_err, row.t_stat, row.p_value, row.ci_low, row.ci_high]
        expected = [ref[f"t_{j}_{k}"] for k in range(1, 7)]
        assert_stata_close(values, expected, name=f"d{j - 1}")
        expected_cov = [ref[f"v_{j}_{k}"] for k in range(1, 4)]
        assert_stata_close(result.variance.values[j - 1], expected_cov, name=f"V[{j - 1}]")
