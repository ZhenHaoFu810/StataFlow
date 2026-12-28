"""Field-level Stata 17 checks on synthetic and Senate RD plot data."""

from __future__ import annotations

from contextlib import nullcontext

import numpy as np
import pandas as pd
import pytest

from stataflow.compat.stata import rdplot
from tests.stata_validation.test_utils import PROJECT_ROOT, assert_stata_close, run_stata_case, write_case_data

pytestmark = pytest.mark.stata


def _data(sample):
    if sample == "senate":
        data = pd.read_stata(PROJECT_ROOT / "tests/data/rdrobust_senate.dta")
        return (
            data[["margin", "vote", "termshouse"]]
            .rename(columns={"margin": "x", "vote": "y", "termshouse": "z"})
            .astype(float)
        )
    rng = np.random.default_rng(818)
    x = rng.uniform(-12, 10, 240)
    z = rng.normal(size=len(x)) + 0.1 * x
    y = 6 + 0.2 * x + (x >= 0) + 0.3 * z + rng.normal(size=len(x))
    data = pd.DataFrame({"x": x, "y": y, "z": z})
    data.loc[data.x.idxmin(), "y"] = np.nan
    data.loc[data.x.idxmax(), "z"] = np.nan
    return data


def _reference(path, case, options):
    """Read occupied bins and the two plotted polynomials at double precision."""
    covs = "z" if "covs" in options else ""
    controls = ""
    if covs:
        controls = f"""
matrix Gamma = e(coef_covs)
quietly summarize z, meanonly
di "E_{case}_adjust=" %24.16e Gamma[1,1]*r(mean)
"""
    arguments = " ".join(
        f"{name}({' '.join(map(str, value)) if isinstance(value, tuple) else value})" for name, value in options.items()
    )
    return f"""
use "{path.as_posix()}", clear
quietly drop if missing(y,x{",z" if covs else ""})
rdplot y x, {arguments} hide genvars
foreach field in N_l N_r J_star_l J_star_r {{
    di "E_{case}_`field'=" %24.16e e(`field')
}}
foreach side in l r {{
    matrix B = e(coef_`side')
    forvalues j = 1/`=rowsof(B)' {{
        di "E_{case}_`side'_`j'=" %24.16e B[`j',1]
    }}
}}
{controls}
bysort rdplot_id (x): keep if _n == 1
di "E_{case}_count=" _N
forvalues i = 1/`=_N' {{
    foreach field in id N min_bin max_bin mean_x mean_y se_y {{
        if !missing(rdplot_`field'[`i']) di "E_{case}_`field'_`i'=" %24.16e rdplot_`field'[`i']
    }}
}}
"""


@pytest.mark.parametrize("sample", ["synthetic", "senate"])
def test_rdplot(stata_path, require_ado, sample):
    """Compare bin membership, means, standard errors and both 500-point curves."""
    require_ado("rdplot")
    data = _data(sample)
    path = write_case_data(data, f"rdplot_{sample}")
    cases = [
        {"binselect": "esmv", "p": 4, "kernel": "uniform"},
        {"binselect": "qsmv", "p": 2, "kernel": "uniform"},
        {"binselect": "esmv", "p": 1, "kernel": "triangular", "h": (7, 8), "nbins": (7, 9)},
        {"binselect": "esmv", "p": 2, "kernel": "epanechnikov", "h": (9, 10), "nbins": (10, 11)},
        {"binselect": "qsmv", "p": 2, "kernel": "uniform", "h": (7, 8), "nbins": (7, 9), "covs": "z"},
    ]
    designs = [(path, data, options) for options in cases]
    if sample == "synthetic":
        rng = np.random.default_rng(718)
        x = np.repeat(np.arange(-12, 12), 10).astype(float)
        tied = pd.DataFrame({"x": x, "y": 5 + 0.2 * x + (x >= 0) + rng.normal(size=len(x))})
        tie_path = write_case_data(tied, "rdplot_ties")
        for selector in ("esmv", "qsmv"):
            designs.append((tie_path, tied, {"binselect": selector, "p": 2}))
    program = "version 17\nclear all\nset more off\nset linesize 240\nset type double\n"
    for i, (path, _, options) in enumerate(designs):
        program += _reference(path, i, options)
    marker = "RDPLOT_STATA_CHECKED"
    ref = run_stata_case(program + f'di "{marker}"\n', marker)["e"]
    for i, (_, data, options) in enumerate(designs):
        with pytest.warns(UserWarning, match="covs") if "covs" in options else nullcontext():
            result = rdplot(data, "y", "x", **options)
        info, bins, curve = result["info"], result["bins"], result["fit"]
        for field in ("N_l", "N_r", "J_star_l", "J_star_r"):
            assert_stata_close(info[field], ref[f"{i}_{field}"], name=f"{i}.{field}")
        assert_stata_close(len(bins), ref[f"{i}_count"], name=f"{i}.nonempty")
        identifiers = np.where(bins.mean_x < 0, bins.bin_id - info["J_star_l"], bins.bin_id + 1)
        fields = {
            "id": identifiers,
            "N": bins.N,
            "mean_x": bins.mean_x,
            "mean_y": bins.mean_y,
            "min_bin": bins.x_min,
            "max_bin": bins.x_max,
        }
        for field, values in fields.items():
            expected = [ref[f"{i}_{field}_{j}"] for j in range(1, len(bins) + 1)]
            assert_stata_close(values, expected, name=f"{i}.{field}")
        present = np.array([f"{i}_se_y_{j}" in ref for j in range(1, len(bins) + 1)])
        np.testing.assert_array_equal(bins.se_y.notna(), present)
        se = [ref[f"{i}_se_y_{j + 1}"] for j in np.flatnonzero(present)]
        assert_stata_close(bins.se_y[present], se, name=f"{i}.se_y")
        selected = data.dropna(subset=["x", "y", *(["z"] if "covs" in options else [])])
        left, right = options.get("h", (-selected.x.min(), selected.x.max()))
        for side, limits in (("left", (-left, 0)), ("right", (0, right))):
            point = np.linspace(*limits, 500)
            beta = [ref[f"{i}_{side[0]}_{j}"] for j in range(1, options["p"] + 2)]
            adjustment = ref[f"{i}_adjust"] if "covs" in options else 0
            expected = np.polynomial.polynomial.polyval(point, beta) + adjustment
            line = curve[curve.side == side]
            np.testing.assert_array_equal(line.x, point)
            assert_stata_close(line.y, expected, name=f"{i}.{side}.y")
