"""BJS joint treatment targets, treatment splits and pooled inference."""

from __future__ import annotations

import numpy as np
import pytest

from stataflow import DIDImputation
from tests.stata_validation.test_did_imputation_alignment import _panels
from tests.stata_validation.test_utils import assert_stata_close, run_stata_case, write_case_data

pytestmark = pytest.mark.stata


def _targets(sample):
    key = "sim" if sample == "synthetic" else "jtrainbase"
    data = next(r[1] for r in _panels() if r[0] == key).copy()
    data["sector"] = (data.id % 2).astype(int)
    data["second"] = 1.0 + data.id % 5 + 2 * (data.time == data.time.max())
    if sample == "synthetic":
        # The two periods carry different total weight. Several observations
        # are used only in one of the two target contrasts.
        data["weight"] = 1.0 + data.id % 7
        data.loc[(data.id < 6) & data.time.eq(5), "weight"] = 0
        data["y"] -= 1.5 * data.time.ge(data.cohort)
    return data


@pytest.mark.parametrize("sample", ["synthetic", "jtrain"])
def test_did_targets(stata_path, require_ado, sample):
    """Match exact term order, N, row flags, b, SE, z, p, intervals and all of V."""
    require_ado("did_imputation")
    require_ado("reghdfe")
    data = _targets(sample)
    path = write_case_data(data, f"did_pooled_{sample}")
    specs = [
        ("wtr(weight)", {"wtr": "weight"}),
        ("wtr(weight) sum", {"wtr": "weight", "sum": True}),
        ("wtr(weight second)", {"wtr": ["weight", "second"]}),
        ("hetby(sector)", {"hetby": "sector"}),
        ("wtr(weight second) hetby(sector)", {"wtr": ["weight", "second"], "hetby": "sector"}),
        ("wtr(weight) hetby(sector) allhorizons", {"wtr": "weight", "hetby": "sector", "allhorizons": True}),
    ]
    code = ["version 17", "clear all", "set more off", "set type double", "set linesize 240"]
    for j, (options, _) in enumerate(specs):
        code.append(f"""
use "{path.as_posix()}", clear
* Each specification must be reproducible in isolation or in any order.
set seed 20261228
set sortseed 20261228
generate long obs = _n
did_imputation y id time cohort, {options} cluster(id) minn(0) tol(1e-12) maxit(1000) saveweights
matrix T = r(table)
matrix B = e(b)
matrix V = e(V)
display "E_{j}_N=" e(N)
display "E_{j}_k=" colsof(B)
local terms: colnames B
generate byte used=e(sample)
sort obs
foreach term of local terms {{
    local pos = colnumb(B,"`term'")
    display "E_{j}_pos_`term'=" `pos'
    forvalues i=1/6 {{
        display "E_{j}_t_`pos'_`i'=" %24.16e T[`i',`pos']
    }}
    forvalues i=1/`=colsof(B)' {{
        display "E_{j}_v_`pos'_`i'=" %24.16e V[`pos',`i']
    }}
    forvalues obs_i=1/`=_N' {{
        if used[`obs_i'] display "E_{j}_w_`pos'_`obs_i'=" %24.16e __w_`term'[`obs_i']
    }}
    quietly summarize __w_`term' if e(sample), meanonly
    display "E_{j}_range_lo_`pos'=" %24.16e r(min)
    display "E_{j}_range_hi_`pos'=" %24.16e r(max)
}}
sort obs
forvalues i=1/`=_N' {{
    display "E_{j}_used_`i'=" used[`i']
}}
""")
    code.append('display "BJS_TARGETS_COMPLETE"')
    ref = run_stata_case("\n".join(code) + "\n", "BJS_TARGETS_COMPLETE")["e"]
    for j, (options, spec) in enumerate(specs):
        model = DIDImputation(data, "y", "id", "time", "cohort")
        result = model.fit(cluster="id", minn=0, saveweights=True, **spec)
        assert result.sample.nobs == ref[f"{j}_N"]
        assert result.sample.sample_mask == [bool(ref[f"{j}_used_{i + 1}"]) for i in range(len(data))]
        terms = [row.name for row in result.coefficients]
        assert terms == result.variance.row_names == list(model.saveweights_)
        assert len(terms) == ref[f"{j}_k"]
        for i, row in enumerate(result.coefficients, 1):
            assert ref[f"{j}_pos_{row.name}"] == i
            label = f"{options} {row.name}"
            actual = [row.beta, row.std_err, row.t_stat, row.p_value, row.ci_low, row.ci_high]
            expected = [ref[f"{j}_t_{i}_{k}"] for k in range(1, 7)]
            assert_stata_close(actual, expected, name=f"{label} table")
            expected_cov = [ref[f"{j}_v_{i}_{k}"] for k in range(1, len(terms) + 1)]
            assert_stata_close(result.variance.values[i - 1], expected_cov, name=f"{label} V")
            weights = model.saveweights_[row.name].to_numpy()
            # The reference iteration leaves tiny rounding residuals on
            # structurally zero rows. Compare the complete weight vector
            # in relative L2 norm in addition to checking each extremum.
            used = np.flatnonzero(result.sample.sample_mask)
            saved = np.array([ref[f"{j}_w_{i}_{k + 1}"] for k in used])
            assert np.linalg.norm(weights[used] - saved) < 1e-9 * np.linalg.norm(saved), label
            limits = [ref[f"{j}_range_{key}_{i}"] for key in ("lo", "hi")]
            assert_stata_close([np.nanmin(weights), np.nanmax(weights)], limits, name=f"{label} weights")
