"""A result must keep the fitted predictions corresponding to its own sample."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from stataflow import OLS, PPMLHDFE, AbsorbingOLS, FixedEffectsOLS, IVAbsorbingOLS, Logit


@pytest.mark.parametrize("family", ["ols", "within", "absorbed", "iv", "logit", "ppml"])
def test_refit_does_not_retarget_existing_predictions(family):
    rng = np.random.default_rng(7331)
    g = np.repeat(np.arange(20), 20)
    n = len(g)
    z = rng.normal(size=n)
    x = z + rng.normal(size=n)
    d = pd.DataFrame(
        {
            "y": 1 + x + rng.normal(size=n),
            "x": x,
            "z": z,
            "g": g,
            "c": g.astype(float),
            "b": rng.binomial(1, 0.4, n),
            "p": rng.poisson(np.exp(0.4 + 0.3 * x)),
        }
    )
    d.loc[1, "c"] = np.nan
    model = {
        "ols": lambda: OLS(d, "y", ["x"]),
        "within": lambda: FixedEffectsOLS(d, "y", ["x"], "g", add_constant=True),
        "absorbed": lambda: AbsorbingOLS(d, "y", ["x"], ["g"]),
        "iv": lambda: IVAbsorbingOLS(d, "y", [], ["x"], ["z"], ["g"]),
        "logit": lambda: Logit(d, "b", ["x"]),
        "ppml": lambda: PPMLHDFE(d, "p", ["x"], ["g"]),
    }[family]()
    first = model.fit(vce="cluster", cluster="c")
    before = first.predict().copy()
    margins = first.margins().params if family != "iv" else None
    second = model.fit()
    assert first.sample.nobs == n - 1 and second.sample.nobs == n
    np.testing.assert_array_equal(first.predict(), before)
    if margins:
        assert first.margins().nobs == n - 1
        assert first.margins().params == margins
    assert len(model.predict()) == n
