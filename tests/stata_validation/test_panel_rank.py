"""Rank and finite-sample tests for panel Wald statistics under few clusters."""

from __future__ import annotations

import pytest

from stataflow import reghdfe, xtreg_fe
from tests.stata_validation.test_panel_inference import _data
from tests.stata_validation.test_utils import assert_stata_close, run_stata_case, write_case_data

pytestmark = pytest.mark.stata


@pytest.mark.parametrize("sample", ["synthetic", "grunfeld"])
def test_panel_rank(stata_path, require_ado, sample):
    """Missing joint tests, nested factors, two-way clustering and noconstant."""
    require_ado("reghdfe")
    data = _data(sample)
    data["region"] = data.firm % 2
    data["industry"] = data.firm % 5
    data["twin"] = data.x * 1e8
    path = write_case_data(data, f"panel_rank_{sample}")
    commands = {
        "conventional": ("xtreg y x z, fe", xtreg_fe, dict(fe="firm")),
        "few": ("xtreg y x z, fe vce(cluster region)", xtreg_fe, dict(fe="firm", vce="cluster", cluster="region")),
        "five": ("xtreg y x z, fe vce(cluster industry)", xtreg_fe, dict(fe="firm", vce="cluster", cluster="industry")),
        "scaled": ("xtreg y twin z, fe vce(robust)", xtreg_fe, dict(fe="firm", vce="robust")),
        "one": (
            "reghdfe y x z, absorb(firm year) vce(cluster region)",
            reghdfe,
            dict(absorb=["firm", "year"], vce="cluster", cluster="region"),
        ),
        "two": (
            "reghdfe y x z, absorb(firm year) vce(cluster firm region)",
            reghdfe,
            dict(absorb=["firm", "year"], vce="cluster", cluster=["firm", "region"]),
        ),
        "nc": ("reghdfe y x z, absorb(firm year) noconstant", reghdfe, dict(absorb=["firm", "year"], noconstant=True)),
        "ncrobust": (
            "reghdfe y x z, absorb(firm year) noconstant vce(robust)",
            reghdfe,
            dict(absorb=["firm", "year"], noconstant=True, vce="robust"),
        ),
        "hdscaled": (
            "reghdfe y twin z, absorb(firm year) vce(robust)",
            reghdfe,
            dict(absorb=["firm", "year"], vce="robust"),
        ),
    }
    lines = ["version 17", "clear all", "set more off", f'use "{path.as_posix()}", clear', "xtset firm year"]
    for name, (spec, _, _) in commands.items():
        lines.extend(
            [
                spec,
                "matrix V = e(V)",
                f'di "E_{name}_missing=" missing(e(F))',
                f'if !missing(e(F)) di "E_{name}_F=" %24.16e e(F)',
                "foreach field in df_m df_r df_a rank mss tss rmse {",
                f"""    di "E_{name}_`field'=" %24.16e e(`field')""",
                "}",
                "forvalues j=1/`=colsof(V)' {",
                "    forvalues k=1/`=colsof(V)' {",
                f"""        di "E_{name}_v_`j'_`k'=" %24.16e V[`j',`k']""",
                "    }",
                "}",
            ]
        )
    lines.append('di "PANEL_RANK_DONE"')
    ref = run_stata_case("\n".join(lines) + "\n", "PANEL_RANK_DONE")["e"]
    for name, (_, fit, options) in commands.items():
        for solver in ("map", "lsdv") if fit is reghdfe else (None,):
            if solver is not None:
                options["technique"] = solver
            outcome = fit(data, "y", ["twin" if "scaled" in name else "x", "z"], **options)
            f = outcome.fit
            if ref[f"{name}_missing"]:
                assert f.model_stat is None and f.model_pvalue is None, name
            else:
                assert_stata_close(f.model_stat, ref[f"{name}_F"], name=f"{name} F")
            for field, actual in (
                ("df_m", f.df_model),
                ("df_r", f.df_resid),
                ("rank", f.rank),
                ("rmse", f.rmse),
                ("df_a", f.df_a),
                ("mss", f.mss),
                ("tss", f.tss),
            ):
                assert_stata_close(actual, ref[f"{name}_{field}"], name=f"{name} {field}")
            indexes = range(1, len(outcome.coefficients) + 1)
            reference = [[ref[f"{name}_v_{j}_{k}"] for k in indexes] for j in indexes]
            assert_stata_close(outcome.variance.values, reference, name=f"{name} V")
