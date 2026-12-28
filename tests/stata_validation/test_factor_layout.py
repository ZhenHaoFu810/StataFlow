"""Test interaction parametrizations against Stata's actual e(b) layout."""

from __future__ import annotations

import re

import numpy as np
import pytest

from stataflow import regress
from tests.stata_validation.test_panel_inference import _data
from tests.stata_validation.test_utils import assert_stata_close, run_stata_case, write_case_data

pytestmark = pytest.mark.stata


@pytest.mark.parametrize("sample", ["synthetic", "grunfeld"])
def test_factor_layout(stata_path, sample):
    """Verify every name, coefficient, covariance and sample size for # and ##."""
    data = _data(sample)
    data["j"] = data.firm % 2
    data.loc[[1, 3, 24], "g"] = np.nan
    path = write_case_data(data, f"layout_{sample}")
    terms = [
        ["i.g#c.x"],
        ["i.g#c.x", "x"],
        ["i.g", "c.x#i.g"],
        ["i.g#i.j"],
        ["i.g", "i.g#i.j"],
        ["i.j", "i.g#i.j"],
        ["i.g##i.j"],
        ["ib1.g#i.j"],
        ["i.g##c.x"],
        ["i.g#i.j#c.x"],
        ["i.g#c.x#c.z"],
        ["i.g##i.j##c.x"],
        ["ib1.g", "x", "i.g#c.x"],
        ["i.g", "x", "ib1.g#c.x"],
        ["o1.g#c.x"],
        ["o1.g##c.x"],
        ["o1.g#i.j"],
        ["o1.g##i.j"],
    ]
    code = ["version 17", "clear all", "set more off", "set linesize 240", f'use "{path.as_posix()}", clear']
    for n, spec in enumerate(terms):
        code.extend(
            [
                f"regress y {' '.join(spec)}",
                "matrix B = e(b)",
                "matrix V = e(V)",
                "local terms : colnames B",
                f'di "E_N_{n}=" e(N)',
                "forvalues j = 1/`=colsof(B)' {",
                "    local term : word `j' of `terms'",
                f"    di \"NAME_{n}_`j'=`term'\"",
                f"""    di "E_b_{n}_`j'=" %24.16e B[1,`j']""",
                "    forvalues k = 1/`=colsof(B)' {",
                f"""        di "E_v_{n}_`j'_`k'=" %24.16e V[`j',`k']""",
                "    }",
                "}",
            ]
        )
    code.append('di "FACTOR_LAYOUT_DONE"')
    stata = run_stata_case("\n".join(code) + "\n", "FACTOR_LAYOUT_DONE")
    ref = stata["e"]
    for n, spec in enumerate(terms):
        result = regress(data, "y", spec)
        names = re.findall(rf"^NAME_{n}_\d+=(\S+)", stata["log"], flags=re.MULTILINE)
        assert result.sample.nobs == ref[f"N_{n}"]
        assert names and result.variance.row_names == names, spec
        indexes = range(1, len(names) + 1)
        cov = np.array([[ref[f"v_{n}_{j}_{k}"] for k in indexes] for j in indexes])
        se = np.sqrt(np.diag(cov))
        for j, row in enumerate(result.coefficients, 1):
            assert_stata_close(row.beta, ref[f"b_{n}_{j}"], name=f"{n} beta[{row.name}]")
            assert_stata_close(row.std_err, se[j - 1], name=f"{n} se[{row.name}]")
        # Disjoint cells have analytically zero cross-covariance. Check both
        # calculations against zero to floating-point precision in correlation
        # units. Reference rows with exactly zero variance stay exactly zero.
        scale = np.outer(se, se)
        actual = np.array(result.variance.values)
        roundoff = 16 * np.finfo(float).eps * scale
        zeros = np.abs(cov) <= roundoff
        assert np.all(np.abs(actual[zeros]) <= roundoff[zeros]), spec
        assert_stata_close(actual[~zeros], cov[~zeros], name=f"{n} nonzero V")
