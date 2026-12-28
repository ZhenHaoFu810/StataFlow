"""Public linear postestimation must return effects of original variables."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from scipy.stats import norm
from scipy.stats import t as t_dist

from stataflow import areg, logit, reghdfe, regress, xtreg_fe


@pytest.mark.parametrize("command", ["regress", "areg", "xtreg", "reghdfe"])
@pytest.mark.parametrize("mode", ["dydx", "atmeans"])
def test_public_linear_margins(command, mode):
    rng = np.random.default_rng(558)
    x = rng.normal(size=300)
    g = rng.integers(0, 3, len(x))
    y = 2 + 0.7 * x + g + 0.2 * x * g + rng.normal(size=len(x))
    d = pd.DataFrame({"x": x, "g": g, "y": y, "id": np.arange(len(x)) // 10})
    d.loc[9, "g"] = np.nan
    cmd, args = {
        "regress": (regress, {}),
        "areg": (areg, {"absorb": "id"}),
        "xtreg": (xtreg_fe, {"fe": "id"}),
        "reghdfe": (reghdfe, {"absorb": "id"}),
    }[command]
    fit = cmd(d, "y", ["i.g##c.x"], **args)
    effects = fit.margins(type=mode)
    assert set(effects.params) == {"1.g", "2.g", "x"}
    assert effects.nobs == 299
    names = fit.variance.row_names
    beta = np.array([c.beta for c in fit.coefficients])
    cov = np.array(fit.variance.values)
    sample = d.dropna()
    for term, derivatives in {
        "x": {"x": 1, "1.g#c.x": (sample.g == 1).mean(), "2.g#c.x": (sample.g == 2).mean()},
        "1.g": {"1.g": 1, "1.g#c.x": sample.x.mean()},
        "2.g": {"2.g": 1, "2.g#c.x": sample.x.mean()},
    }.items():
        gradient = np.array([derivatives.get(name, 0.0) for name in names])
        estimate = gradient @ beta
        se = np.sqrt(gradient @ cov @ gradient)
        assert effects.params[term] == pytest.approx(estimate, rel=1e-11)
        assert effects.bse[term] == pytest.approx(se, rel=1e-11)
        dist = norm if command in {"xtreg", "reghdfe"} else t_dist(fit.fit.df_resid)
        assert effects.pvalues[term] == pytest.approx(2 * dist.sf(abs(estimate / se)), rel=1e-8, abs=0)
    with pytest.raises(ValueError, match="dydx"):
        fit.margins(type="unsupported")


def test_public_margins_exclude_intercept_and_use_untransformed_glm():
    rng = np.random.default_rng(468)
    d = pd.DataFrame({"x": rng.normal(size=400), "y": rng.integers(0, 2, size=400)})
    raw = logit(d, "y", ["x"]).margins()
    ratios = logit(d, "y", ["x"], or_=True).margins()
    assert set(raw.params) == {"x"}
    assert ratios.params == raw.params and ratios.bse == raw.bse
