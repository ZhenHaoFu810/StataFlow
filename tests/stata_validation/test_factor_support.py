"""Check factor support on the actual estimation rows and in counterfactuals."""

from __future__ import annotations

import re

import numpy as np
import pytest

from stataflow import ivreghdfe, ivregress_2sls, ppmlhdfe, reghdfe, regress
from tests.stata_validation.test_panel_inference import _data
from tests.stata_validation.test_utils import assert_stata_close, run_stata_case, write_case_data

pytestmark = pytest.mark.stata


@pytest.mark.parametrize("sample", ["synthetic", "grunfeld"])
def test_singleton_reference_levels(stata_path, require_ado, sample):
    """Only a singleton has level zero. Check actual reference labels and inference."""
    for ado in ("reghdfe", "ivreghdfe", "ppmlhdfe"):
        require_ado(ado)
    data = _data(sample)
    data["g"] += 1
    data.loc[0, ["firm", "g"]] = [500, 0]
    data["outcome"] = data.y if sample == "grunfeld" else np.round(np.abs(data.y)) + 1
    path = write_case_data(data, f"levels_{sample}")
    methods = {
        "hd": ("reghdfe y i.g##c.x, absorb(firm)", lambda: reghdfe(data, "y", ["i.g##c.x"], absorb="firm")),
        "iv": ("ivregress 2sls y i.g (x=z)", lambda: ivregress_2sls(data, "y", ["i.g"], ["x"], ["z"])),
        "ivhd": (
            "ivreghdfe y i.g (x=z), absorb(firm)",
            lambda: ivreghdfe(data, "y", ["i.g"], ["x"], ["z"], absorb="firm"),
        ),
        "ppml": (
            "ppmlhdfe outcome x i.g, absorb(firm) tolerance(1e-12)",
            lambda: ppmlhdfe(data, "outcome", ["x", "i.g"], absorb="firm", tolerance=1e-12),
        ),
    }
    lines = ["version 17", "clear all", "set more off", "set linesize 240", f'use "{path.as_posix()}", clear']
    for key, (specification, _) in methods.items():
        lines.extend(
            [
                specification,
                "matrix B=e(b)",
                "matrix V=e(V)",
                "local terms : colnames B",
                f'di "LABEL_{key}=`terms\'"',
                f'di "E_{key}_N=" e(N)',
                "forvalues j=1/`=colsof(B)' {",
                f"""    di "E_{key}_b_`j'=" %24.16e B[1,`j']""",
                f"""    di "E_{key}_se_`j'=" %24.16e sqrt(V[`j',`j'])""",
                "}",
            ]
        )
    lines.append('di "LEVELS_DONE"')
    st = run_stata_case("\n".join(lines) + "\n", "LEVELS_DONE")
    ref = st["e"]
    for key, (_, fit) in methods.items():
        result = fit()
        names = re.findall(rf"^LABEL_{key}=(.*)$", st["log"], re.MULTILINE)
        assert len(names) == 1 and result.variance.row_names == names[0].split(), key
        assert result.sample.nobs == ref[f"{key}_N"]
        for j, row in enumerate(result.coefficients, 1):
            expected = [ref[f"{key}_b_{j}"], ref[f"{key}_se_{j}"]]
            assert_stata_close([row.beta, row.std_err], expected, name=f"{key} {row.name}")


@pytest.mark.parametrize("sample", ["synthetic", "grunfeld"])
def test_unavailable_contrasts(stata_path, sample):
    """Only comparisons supported in every required cell are estimable."""
    data = _data(sample)
    data["j"] = data.firm % 2
    path = write_case_data(data, f"empty_cells_{sample}")
    do = f"""
version 17
clear all
set more off
use "{path.as_posix()}", clear
foreach level in 0 1 {{
    regress y i.g##i.j if !(g==`level' & j==0)
    margins, dydx(*)
    matrix T = r(table)
    foreach j in 2 3 5 {{
        di "E_absent_`level'_`j'=" missing(T[1,`j'])
        if !missing(T[1,`j']) {{
            di "E_b_`level'_`j'=" %24.16e T[1,`j']
            di "E_se_`level'_`j'=" %24.16e T[2,`j']
        }}
    }}
}}
di "EMPTY_CELLS_DONE"
"""
    ref = run_stata_case(do, "EMPTY_CELLS_DONE")["e"]
    for level in [0, 1]:
        fit = regress(data.loc[~((data.g == level) & (data.j == 0))], "y", ["i.g##i.j"])
        effects = fit.margins()
        for index, name in {2: "1.g", 3: "2.g", 5: "1.j"}.items():
            if ref[f"absent_{level}_{index}"]:
                assert name in effects.nonestimable and np.isnan(effects.params[name])
            else:
                assert_stata_close(
                    [effects.params[name], effects.bse[name]],
                    [ref[f"b_{level}_{index}"], ref[f"se_{level}_{index}"]],
                    name=name,
                )
