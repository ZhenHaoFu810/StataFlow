"""Slope-only, slope plus intercept and degenerate slope cells in reghdfe."""

from __future__ import annotations

import pytest

from stataflow import reghdfe
from tests.stata_validation.test_panel_inference import _data
from tests.stata_validation.test_utils import assert_stata_close, run_stata_case, write_case_data

pytestmark = pytest.mark.stata


@pytest.mark.parametrize("sample", ["synthetic", "grunfeld"])
def test_heterogeneous_slopes(stata_path, require_ado, sample):
    """A single # absorbs slopes only, even when no other FE supplies an intercept."""
    require_ado("reghdfe")
    data = _data(sample)
    data["t"] = data.year - data.year.min() - 3
    data["t2"] = data.t**2
    data["calendar"] = 2000 + data.t
    data["calendar2"] = data.calendar**2
    data["twice"] = 2 * data.t
    data["small"] = data.t * 1e-8
    data["u"] = data.t.mask(data.firm == 1, 0)
    path = write_case_data(data, f"panel_slopes_{sample}")
    specs = ["firm#c.t", "firm##c.t", "firm##c.u", "firm##c.(t t2)", "firm#c.t year", "year firm#c.t", "firm##c.small"]
    specs.extend(["firm##c.(calendar calendar2)", "firm##c.(t twice)"])
    code = ["version 17", "clear all", "set more off", f'use "{path.as_posix()}", clear']
    for j, spec in enumerate(specs):
        code.extend(
            [
                f"reghdfe y x z, absorb({spec}) residuals(err) tolerance(1e-13)",
                "matrix B = e(b)",
                "matrix V = e(V)",
                f'di "E_{j}_k=" colsof(B)',
                "foreach stat in N df_m df_a df_r rank rss mss rmse r2 r2_a F {",
                f"""    di "E_{j}_`stat'=" %24.16e e(`stat')""",
                "}",
                "forvalues i = 1/`=colsof(B)' {",
                f"""    di "E_{j}_b_`i'=" %24.16e B[1,`i']""",
                "    forvalues k = 1/`=colsof(B)' {",
                f"""        di "E_{j}_v_`i'_`k'=" %24.16e V[`i',`k']""",
                "    }",
                "}",
                "sort obs",
                "forvalues i = 1/`=_N' {",
                f"""    di "E_{j}_e_`i'=" %24.16e err[`i']""",
                "}",
                "drop err",
            ]
        )
    code.append('di "SLOPE_ALIGNMENT_DONE"')
    ref = run_stata_case("\n".join(code) + "\n", "SLOPE_ALIGNMENT_DONE")["e"]
    for j, spec in enumerate(specs):
        result = reghdfe(data, "y", ["x", "z"], absorb=spec)
        fit = result.fit
        values = dict(
            N=result.sample.nobs,
            k=len(result.coefficients),
            df_m=fit.df_model,
            df_a=fit.df_a,
            df_r=fit.df_resid,
            rank=fit.rank,
            rss=fit.rss,
            mss=fit.mss,
            rmse=fit.rmse,
            r2=fit.r2,
            r2_a=fit.r2_adj,
            F=fit.f_stat,
        )
        for key, value in values.items():
            assert_stata_close(value, ref[f"{j}_{key}"], name=f"{spec} {key}")
        for i, row in enumerate(result.coefficients, 1):
            assert_stata_close(row.beta, ref[f"{j}_b_{i}"], name=f"{spec} beta[{row.name}]")
            expected = [ref[f"{j}_v_{i}_{k + 1}"] for k in range(len(result.coefficients))]
            assert_stata_close(result.variance.values[i - 1], expected, name=f"{spec} V[{i - 1}]")
        errors = [ref[f"{j}_e_{i + 1}"] for i in range(len(data))]
        assert_stata_close(result.predict("residuals"), errors, name=f"{spec} residuals")
