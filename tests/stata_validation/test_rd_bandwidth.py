"""Live checks of all rdrobust bandwidth selectors and their resulting inference."""

from __future__ import annotations

import numpy as np
import pytest

from stataflow import rdrobust
from tests.stata_validation.test_rd_inference import _rd_data
from tests.stata_validation.test_utils import assert_stata_close, run_stata_case, write_case_data

pytestmark = pytest.mark.stata

_SELECTORS = (
    "mserd",
    "msesum",
    "msetwo",
    "msecomb1",
    "msecomb2",
    "cerrd",
    "cersum",
    "certwo",
    "cercomb1",
    "cercomb2",
)
_FIELDS = (
    "N N_l N_r N_h_l N_h_r N_b_l N_b_r c p q level h_l h_r b_l b_r tau_cl tau_bc "
    "tau_cl_l tau_cl_r tau_bc_l tau_bc_r bias_l bias_r "
    "se_tau_cl se_tau_rb ci_l_cl ci_r_cl ci_l_rb ci_r_rb pv_cl pv_rb"
).split()
_FUZZY_FIELDS = ("tau_T_cl tau_T_bc tau_T_cl_l tau_T_cl_r tau_T_bc_l tau_T_bc_r se_tau_T_cl se_tau_T_rb").split()


def _designs(sample):
    for selector in _SELECTORS:
        yield selector, f"bwselect({selector})", {"bwselect": selector}
        yield (
            "weighted_" + selector,
            f"bwselect({selector}) weights(w) kernel(epanechnikov) covs(z) vce(cluster g)",
            dict(bwselect=selector, weights="w", kernel="epanechnikov", covs="z", vce="cluster", cluster="g"),
        )
    yield "highq", "q(3) kernel(uniform) vce(hc0)", dict(q=3, kernel="uniform", vce="hc0")
    yield "quartic", "h(15) b(20) p(4) q(5)", dict(h=15, b=20, p=4, q=5)
    yield "duplicate", "h(15) b(20) covs(z zcopy)", dict(h=15, b=20, covs=["z", "zcopy"])
    yield "regularized", "scaleregul(.5) vce(nncluster g)", dict(scaleregul=0.5, vce="nncluster", cluster="g")
    if sample == "synthetic":
        yield (
            "sharpbw",
            "fuzzy(take sharpbw) covs(z) weights(w)",
            dict(fuzzy="take", sharpbw=True, covs="z", weights="w"),
        )
        yield "mincheck", "bwcheck(350) bwselect(msetwo)", dict(bwcheck=350, bwselect="msetwo")
        yield (
            "asymmetric",
            "h(9 15) b(19 13) fuzzy(take) covs(z) weights(w) vce(nncluster g)",
            dict(
                h=(9, 15),
                b=(19, 13),
                fuzzy="take",
                covs="z",
                weights="w",
                vce="nncluster",
                cluster="g",
            ),
        )
        yield "tails", "c(1) vce(nn 5)", dict(c=1, nnmatch=5)
        for mode in ("adjust", "check", "off"):
            yield "ties_" + mode, f"masspoints({mode})", dict(masspoints=mode)
        yield "small", "h(15)", dict(h=15)


def _running_variable(code):
    if code.startswith("ties_"):
        return "x_ties"
    return "x_tail" if code == "tails" else "x"


def _bandwidth_reference(sample):
    data = _rd_data(sample)
    data["w"] = 0.5 + (np.arange(len(data)) % 5) / 2
    data["zcopy"] = 2 * data.z
    data.loc[data.index[:3], "w"] = [0.0, -1.0, np.nan]
    if sample == "synthetic":
        data["x_ties"] = (data.x * 2).round() / 2
        data["x_tail"] = data.x * np.where(np.arange(len(data)) % 5 == 0, 4, 1)
    path = write_case_data(data, f"public_rd_bw15_{sample}")
    commands = [
        "version 17",
        "clear all",
        "set more off",
        "set linesize 240",
        f'use "{path.as_posix()}", clear',
    ]
    for code, options, kwargs in _designs(sample):
        rows = " in 1/18" if code == "small" else ""
        fields = _FIELDS + (_FUZZY_FIELDS if "fuzzy" in kwargs else [])
        commands.extend(
            [
                f"quietly rdrobust y {_running_variable(code)}{rows}, {options}",
                "foreach field in " + " ".join(fields) + " {",
                f"    di \"E_{code}_`field'=\" %24.16e e(`field')",
                "}",
            ]
        )
    marker = f"STATAFLOW_RD_BW15_{sample.upper()}_OK"
    commands.extend([f'display "{marker}"', ""])
    return data, run_stata_case("\n".join(commands), marker)["e"]


def _values(result):
    cl, _, rb = result.coefficients
    return {
        **result._rd_extras,
        "N": result.sample.nobs,
        "ci_l_cl": cl.ci_low,
        "ci_r_cl": cl.ci_high,
        "ci_l_rb": rb.ci_low,
        "ci_r_rb": rb.ci_high,
        "pv_cl": cl.p_value,
        "pv_rb": rb.p_value,
    }


@pytest.mark.parametrize("sample", ["synthetic", "senate"])
def test_rd_auto_bandwidth(stata_path, require_ado, sample):
    """Check h, b, sample counts, point estimates and inference on both data sources."""
    require_ado("rdrobust")
    data, ref = _bandwidth_reference(sample)
    for code, _, kwargs in _designs(sample):
        frame = data.iloc[:18] if code == "small" else data
        result = rdrobust(frame, "y", _running_variable(code), **kwargs)
        values = _values(result)
        for key in _FIELDS + (_FUZZY_FIELDS if "fuzzy" in kwargs else []):
            assert_stata_close(values[key], ref[f"{code}_{key}"], name=f"{sample} {code} {key}")
