"""Exercise the published demos and their numerical outputs on a fresh run."""

from __future__ import annotations

import json
import math
from pathlib import Path
from runpy import run_path

import pytest

from stataflow import CSDID
from stataflow.results import ResultSchema

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"

# Each script must actually identify the term it demonstrates. A command may
# complete normally after absorbing, omitting or screening out that term.
CASES = {
    "regress": {"result": "x1", "result_cluster": "x1"},
    "panel_fe": {"result_xt": "x1", "result_areg": "x1"},
    "reghdfe": {"result": "treat"},
    "ivregress_2sls": {"result": "x_endog"},
    "ivreghdfe": {"result": "x_endog"},
    "glm": {"result_logit": "x1", "result_probit": "x1", "result_poisson": "x1"},
    "ppmlhdfe": {"result": "x1"},
    "did": {"result_bjs": "tau", "result_iw": "D0", "model": "Post_avg"},
    "rdrobust": {"result": "Robust"},
}


def test_all_example_files_have_checks():
    assert {p.stem for p in EXAMPLES.glob("demo_*.py")} == {f"demo_{name}" for name in CASES}


@pytest.mark.parametrize("example", CASES)
def test_published_example(example):
    """Verify informative coefficient rows and round trips of every displayed fit."""
    state = run_path(str(EXAMPLES / f"demo_{example}.py"))
    for key, term in CASES[example].items():
        fit = state[key]
        result = fit.result if isinstance(fit, CSDID) else fit
        assert result.sample.nobs > 0
        row = {c.name: c for c in result.coefficients}[term]
        assert not row.is_omitted and math.isfinite(row.beta)
        assert math.isfinite(row.std_err) and row.std_err > 0
        assert 0 <= row.p_value <= 1
        payload = result.to_json()
        restored = ResultSchema.from_json(payload)
        assert json.loads(restored.to_json()) == json.loads(payload)
