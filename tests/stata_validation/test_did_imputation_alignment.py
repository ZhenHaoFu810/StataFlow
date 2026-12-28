"""Live BJS controls, pretrends, full covariance and row-level sample checks."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from stataflow import DIDImputation
from tests.stata_validation.test_utils import PROJECT_ROOT, assert_stata_close, run_stata_case, write_case_data
from tests.test_did_imputation_covariance import _disconnected_panel, _weighted_panel

pytestmark = pytest.mark.stata


def _panels():
    """Create controlled and public designs in the same column layout."""
    data = _weighted_panel()
    data["z2"] = np.cos(0.12 * data.id * data.time)
    yield "sim", data, ["z"], 1, "id", True
    yield "group", data, ["z", "z2"], 1, "group", True
    yield "singleton", data.loc[(data.id != 48) | (data.time == 1)], ["z"], 1, "id", True
    staggered = _disconnected_panel()
    yield "bridge", staggered.loc[(staggered.id <= 30) | staggered.time.ge(3)], [], 0, "id", False
    within = staggered.loc[(staggered.id < 30) == staggered.time.lt(3)].copy()
    within["cohort"] = np.select([within.id.between(15, 29), within.id.ge(45)], [2, 4], default=np.nan)
    yield "within", within, [], 0, "id", False

    root = PROJECT_ROOT / "research/data/public/did"
    jtrain = pd.read_stata(root / "jtrain_prepared.dta", convert_categoricals=False)
    jtrain["weight"] = jtrain.fcode.map(jtrain.loc[jtrain.year.eq(1987)].set_index("fcode").employ)
    jtrain = jtrain.loc[jtrain.weight.gt(0)].rename(
        columns={"lhrsemp": "y", "fcode": "id", "year": "time", "first_treat": "cohort"}
    )
    jtrain["cohort"] = jtrain.cohort.replace(0, np.nan)
    # Subtract the 1987 firm baseline, already absorbed by the unit effects.
    # This conditioning allows the ado's iterative weights to converge.
    jtrain["lemploy"] = jtrain.lemploy - np.log(jtrain.weight.astype(float))
    jtrain = jtrain[["id", "time", "cohort", "weight", "y", "lemploy"]]
    yield "jtrain", jtrain, ["lemploy"], 0, "id", True
    yield "jtrainbase", jtrain, [], 0, "id", True

    cities = pd.read_stata(root / "ezunem_prepared_didimp.dta", convert_categoricals=False)
    cities = cities.rename(columns={"luclms": "y", "city": "id", "year": "time", "first_treat": "cohort"})
    # The public historical fixture encodes never-treated cities as -1.
    cities["cohort"] = cities.cohort.replace(-1, np.nan)
    cities = cities[["id", "time", "cohort", "y", "guclms"]]
    yield "ezunem", cities, ["guclms"], 1, "id", False
    yield "ezbasic", cities, [], 0, "id", False


def _panel_reference(panels):
    commands = ["version 17", "clear all", "set more off", "set type double", "set linesize 240"]
    bridge = write_case_data(_disconnected_panel(), "public_bjs15_disconnected")
    commands.extend(
        [
            f'use "{bridge.as_posix()}", clear',
            "keep if id < 30 | time >= 3",
            "capture did_imputation y id time cohort, allhorizons autosample cluster(id) minn(0)",
            'di "E_unidentified=" _rc',
        ]
    )
    for name, data, controls, pre, cluster, weighted in panels:
        path = write_case_data(data, f"public_bjs15_{name}")
        options = f"controls({' '.join(controls)})" if controls else ""
        if weighted:
            options += " wtr(weight)"
        commands.extend(
            [
                f'use "{path.as_posix()}", clear',
                f"did_imputation y id time cohort, {options} pretrends({pre}) cluster({cluster}) "
                "allhorizons autosample minn(0) tol(1e-12) maxit(1000) saveestimates(effects) saveweights",
                "matrix B=e(b)",
                "matrix V=e(V)",
                "local names : colnames B",
                f'di "E_{name}_columns=" colsof(B)',
                f'di "E_{name}_N=" e(N)',
                f'di "E_{name}_Nc=" e(Nc)',
                f'di "E_{name}_no_df_r=" missing(e(df_r))',
                "foreach a of local names {",
                '    local i=colnumb(B,"`a\'")',
                f"    di \"E_{name}_pos_`a'=\" `i'",
                f"    di \"E_{name}_b_`a'=\" %24.16e B[1,`i']",
                "    foreach b of local names {",
                '        local j=colnumb(B,"`b\'")',
                f"        di \"E_{name}_V_`a'_`b'=\" %24.16e V[`i',`j']",
                "    }",
                "}",
                "generate byte used=e(sample)",
                f"forvalues r=1/{len(data)} {{",
                f"    di \"E_{name}_used_`r'=\" used[`r']",
                f"    di \"E_{name}_saved_`r'=\" !missing(effects[`r'])",
                "}",
            ]
        )
        if pre:
            commands.extend([f'di "E_{name}_{field}=" %24.16e e({field})' for field in ("pre_F", "pre_p")])
    marker = "STATAFLOW_BJS15_COMPLETE"
    commands.extend([f'display "{marker}"', ""])
    return run_stata_case("\n".join(commands), marker)["e"]


def test_did_imputation_complete_output(stata_path, require_ado):
    """Validate treatment, lead and control terms without omitting cross-covariances."""
    require_ado("did_imputation")
    require_ado("reghdfe")
    panels = list(_panels())
    ref = _panel_reference(panels)
    assert ref["unidentified"] == 481
    disconnected = _disconnected_panel()
    with pytest.raises(ValueError, match="disconnected"):
        DIDImputation(
            disconnected.loc[(disconnected.id < 30) | disconnected.time.ge(3)],
            "y",
            "id",
            "time",
            "cohort",
        ).fit(allhorizons=True, autosample=True, minn=0)
    for name, data, controls, pre, cluster, weighted in panels:
        model = DIDImputation(data, "y", "id", "time", "cohort")
        result = model.fit(
            controls=controls or None,
            pretrends=pre,
            cluster=cluster,
            allhorizons=True,
            autosample=True,
            minn=0,
            wtr=["weight"] if weighted else None,
            saveestimates="effects",
            saveweights=True,
        )
        assert result.sample.nobs == ref[f"{name}_N"]
        assert result.fit.df_resid is None and ref[f"{name}_no_df_r"] == 1
        untreated = data.cohort.isna() | data.time.lt(data.cohort)
        assert np.count_nonzero(untreated & np.asarray(result.sample.sample_mask)) == ref[f"{name}_Nc"]
        assert result.sample.sample_mask == [bool(ref[f"{name}_used_{i + 1}"]) for i in range(len(data))]
        assert model.saveestimates_.notna().tolist() == [bool(ref[f"{name}_saved_{i + 1}"]) for i in range(len(data))]
        assert result.variance.row_names == [row.name for row in result.coefficients]
        terms = result.variance.row_names
        assert len(terms) == ref[f"{name}_columns"]
        assert [ref[f"{name}_pos_{term}"] for term in terms] == list(range(1, len(terms) + 1))
        covariance = [[ref[f"{name}_V_{left}_{right}"] for right in terms] for left in terms]
        for field, actual, expected in (
            ("b", [row.beta for row in result.coefficients], [ref[f"{name}_b_{term}"] for term in terms]),
            ("se", [row.std_err for row in result.coefficients], np.sqrt(np.diag(covariance))),
            ("V", result.variance.values, covariance),
        ):
            assert_stata_close(actual, expected, name=f"{name} {field}")
        if pre:
            assert_stata_close(
                [result.did.pretrend_stat, result.did.pretrend_pvalue],
                [ref[f"{name}_pre_F"], ref[f"{name}_pre_p"]],
                name=f"{name} pretrends",
            )
