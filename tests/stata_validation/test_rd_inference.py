"""Compare local polynomial estimates and fuzzy first stages with Stata 17."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from stataflow import rdrobust
from tests.stata_validation.test_utils import PROJECT_ROOT, assert_stata_close, run_stata_case, write_case_data

pytestmark = pytest.mark.stata


def _rd_data(sample):
    if sample == "senate":
        return pd.read_stata(PROJECT_ROOT / "tests/data/rdrobust_senate.dta").rename(
            columns={"margin": "x", "vote": "y", "state": "g", "termshouse": "z"}
        )[["x", "y", "g", "z"]]
    rng = np.random.default_rng(226)
    n = 900
    x = rng.uniform(-30, 30, n)
    z = rng.normal(size=n)
    g = rng.integers(1, 48, n)
    take = rng.binomial(1, 0.23 + 0.51 * (x >= 0))
    y = 3.5 + take + np.sin(x / 8) + z * 0.3 + rng.normal(size=n)
    return pd.DataFrame({"x": x, "y": y, "g": g, "z": z, "take": take})


@pytest.mark.parametrize("sample", ["synthetic", "senate"])
@pytest.mark.parametrize("vce", ["nn", "hc0", "cluster", "nncluster"])
def test_rd_inference(stata_path, require_ado, sample, vce):
    """Check both bias corrections, uncertainty, intervals and effective sample sizes."""
    require_ado("rdrobust")
    data = _rd_data(sample)
    path = write_case_data(data, f"rd_{sample}_{vce}")
    cluster = "g" if "cluster" in vce else None
    fuzzy = "take" if sample == "synthetic" else None
    options = f"vce({vce} g)" if cluster else f"vce({vce})"
    fields = "N N_l N_r N_h_l N_h_r tau_cl tau_bc se_tau_cl se_tau_rb ci_l_cl ci_r_cl ci_l_rb ci_r_rb pv_cl pv_rb"
    if fuzzy:
        options += " fuzzy(take)"
        fields += " tau_T_cl tau_T_bc se_tau_T_cl se_tau_T_rb tau_T_cl_l tau_T_cl_r tau_T_bc_l tau_T_bc_r"
    side_fields = "N_b_l N_b_r h_l h_r b_l b_r tau_cl_l tau_cl_r tau_bc_l tau_bc_r bias_l bias_r"
    fields += " " + side_fields
    do = f"""
version 17
clear all
set more off
set linesize 240
use "{path.as_posix()}", clear
rdrobust y x, h(15) b(20) covs(z) level(90) {options}
foreach field in {fields} {{
    di "E_`field'=" %24.16e e(`field')
}}
di "RD_REFERENCE_DONE"
"""
    ref = run_stata_case(do, "RD_REFERENCE_DONE")["e"]
    fit = rdrobust(data, "y", "x", h=15, b=20, covs="z", level=90, fuzzy=fuzzy, vce=vce, cluster=cluster)
    rd = fit.rd
    cl, bc, rb = fit.coefficients
    assert rb.beta == bc.beta and bc.std_err == cl.std_err
    values = [
        fit.sample.nobs,
        rd.n_left,
        rd.n_right,
        rd.n_eff_left,
        rd.n_eff_right,
        cl.beta,
        bc.beta,
        cl.std_err,
        rb.std_err,
        cl.ci_low,
        cl.ci_high,
        rb.ci_low,
        rb.ci_high,
        cl.p_value,
        rb.p_value,
    ]
    if fuzzy:
        values.extend([rd.first_stage, rd.first_stage_bc, rd.first_stage_se, rd.first_stage_robust_se])
        values.extend(fit._rd_extras[name] for name in ("tau_T_cl_l", "tau_T_cl_r", "tau_T_bc_l", "tau_T_bc_r"))
    values.extend(fit._rd_extras[name] for name in side_fields.split())
    for field, value in zip(fields.split(), values, strict=True):
        assert_stata_close(value, ref[field], name=field)
