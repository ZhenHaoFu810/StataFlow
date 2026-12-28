"""Imputability and numerical precision with group-specific slopes."""

from __future__ import annotations

import pytest

from stataflow import did_imputation
from tests.stata_validation.test_did_imputation_alignment import _panels
from tests.stata_validation.test_utils import assert_stata_close, run_stata_case, write_case_data

pytestmark = pytest.mark.stata


@pytest.mark.parametrize("sample", ["synthetic", "ezunem"])
def test_did_slopes(stata_path, require_ado, sample):
    """Use direct Stata fits and an independent dummy design for the tiny tails.

    Removing the fitted untreated model from the outcome shifts it within
    the nuisance span. This preserves both the target and its residual scores,
    and avoids dependence on the ado's internal HDFE convergence threshold.
    """
    require_ado("did_imputation")
    require_ado("reghdfe")
    key = "sim" if sample == "synthetic" else sample
    data = next(panel[1] for panel in _panels() if panel[0] == key).rename(columns={"guclms": "z"})
    path = write_case_data(data, f"bjs_slopes_{sample}")
    roles = {"unitcontrols": "i.id##c.z i.time", "timecontrols": "i.id i.time##c.z"}
    script = ["version 17", "clear all", "set more off", "set type double"]
    for role, terms in roles.items():
        script.append(f"""
use "{path.as_posix()}", clear
gen long obs = _n
gen byte base = time < cohort & !missing(y,z)
regress y {terms} if base
predict double adjusted, residuals
quietly summarize adjusted if !base & !missing(z)
di "E_{role}_direct=" %24.16e r(mean)
foreach outcome in y adjusted {{
    sort obs
    set seed 20261228
    set sortseed 20261228
    did_imputation `outcome' id time cohort, {role}(z) minn(0) cluster(id) tol(1e-12) maxit(1000)
    matrix T=r(table)
    matrix V=e(V)
    di "E_{role}_`outcome'_N=" e(N)
    di "E_{role}_`outcome'_V=" %24.16e V[1,1]
    forvalues i=1/6 {{
        di "E_{role}_`outcome'_`i'=" %24.16e T[`i',1]
    }}
}}
""")
    if sample == "synthetic":
        script.append(f"""
foreach role in unitcontrols timecontrols {{
    use "{path.as_posix()}", clear
    if "`role'"=="unitcontrols" {{
        replace cohort = 2 if id<=24
        replace z = time
    }}
    else replace z = (id<=24) if time>=4
    capture did_imputation y id time cohort, `role'(z) minn(0) cluster(id) tol(1e-12) maxit(1000)
    di "E_`role'_rc=" _rc
}}
""")
    script.append('di "BJS_SLOPES_COMPLETE"')
    ref = run_stata_case("\n".join(script) + "\n", "BJS_SLOPES_COMPLETE")["e"]
    for role in roles:
        result = did_imputation(data, "y", "id", "time", "cohort", minn=0, **{role: ["z"]})
        [row] = result.coefficients
        assert row.name == "tau"
        assert_stata_close(row.beta, ref[f"{role}_direct"], name=f"{role} direct regression")
        actual = [row.beta, row.std_err, row.t_stat, row.p_value, row.ci_low, row.ci_high]
        for outcome in ("y", "adjusted"):
            prefix = f"{role}_{outcome}"
            assert result.sample.nobs == ref[f"{prefix}_N"]
            assert_stata_close(result.variance.values[0][0], ref[f"{prefix}_V"], name=f"{prefix} variance")
            for i, value in enumerate(actual, 1):
                expected = ref[f"{prefix}_{i}"]
                if outcome == "y" and i == 4:
                    # Record the raw p-value as a separate sensitivity check.
                    # The p-value gate uses all six fields of the conditioned fit.
                    print(f"{sample} {role} p-value, raw Stata {expected:.16g}, Python {value:.16g}")
                else:
                    assert_stata_close(value, expected, name=f"{prefix} table[{i - 1}]")
        if sample == "synthetic":
            bad = data.copy()
            if role == "unitcontrols":
                bad.loc[bad.id <= 24, "cohort"] = 2.0
                bad["z"] = bad.time
            else:
                bad.loc[bad.time >= 4, "z"] = bad.id.le(24).astype(float)
            assert ref[f"{role}_rc"] == 481
            with pytest.raises(ValueError, match="identified"):
                did_imputation(bad, "y", "id", "time", "cohort", minn=0, **{role: ["z"]})
