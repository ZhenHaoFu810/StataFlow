"""Independent numerical checks for Poisson likelihood, deviance and LR tests."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from stataflow import poisson, ppmlhdfe
from stataflow.estimators._poisson_likelihood import half_deviance, saturated_loglik

# Reference values evaluated with 100 decimal digits and rounded from 80-digit
# results. For x in {-1, 1}, mu_i is exactly the sample mean of group x_i.
# L(m) = sum(y_i*log(m_i) - m_i - loggamma(y_i+1)), computed with mpmath.
# D = 2*[L(y)-L(mu)], LR = 2*[L(mu)-L(mean(y))], p = erfc(sqrt(LR/2)).
# These checks use the mathematical model independently of Stata's rounding.
_CASES = [
    (1_000, 5, -878.1679464463215, 7.2137032807669605, 6.018007971646113, 0.014160621439317627),
    (10**7, 447, -1795.5976323110776, 7.211155675080905e-4, 4.00485656791185, 0.045369357257091),
    (10**9, 4472, -2256.1142939413176, 7.211150551543989e-6, 4.000624415678434, 0.045483410782092254),
    (10**11, 43603, -2716.6313089704427, 7.211150053619106e-8, 3.802527808296464, 0.05117526919060899),
    (10**12, 141421, -2946.889818237395, 7.2111500173866845e-9, 4.000007283921678, 0.04550006726382028),
    (10**13, 402492, -3177.1483275335545, 7.211150004948012e-10, 3.2400040096295557, 0.07186046235892223),
]


@pytest.mark.parametrize("base,shift,ll,deviance,lr,pvalue", _CASES)
@pytest.mark.parametrize("absorbed", [False, True])
def test_count_likelihood_and_deviance_against_exact_group_means(base, shift, ll, deviance, lr, pvalue, absorbed):
    """Nearly equal fitted counts must not lose the sign of a model comparison."""
    x = np.tile([-1, 1], 100)
    y = base + shift * x + np.random.default_rng(987).integers(-10, 11, len(x))
    data = pd.DataFrame({"y": y.astype(float), "x": x, "firm": 1})
    if absorbed:
        result = ppmlhdfe(data, "y", ["x"], absorb="firm")
    else:
        result = poisson(data, "y", ["x"])
        assert result.fit.model_test == "LR chi2"
        assert result.fit.model_stat == pytest.approx(lr, rel=1e-8, abs=0)
        assert result.fit.model_pvalue == pytest.approx(pvalue, rel=1e-8, abs=0)
    assert result.fit.ll == pytest.approx(ll, rel=1e-12, abs=0)
    assert result.fit.deviance == pytest.approx(deviance, rel=1e-6, abs=0)
    assert result.fit.pseudo_r2 == pytest.approx(lr / (lr - 2 * ll), rel=1e-8, abs=0)
    mu = result.predict("mu")
    measured = 2 * half_deviance(data.y.to_numpy(), mu).sum()
    assert measured == pytest.approx(result.fit.deviance, rel=1e-12, abs=0)
    mu[0] = -1
    assert result.predict("mu")[0] > 0
    if absorbed:
        contributions = result.predict("deviance")
        assert (contributions >= 0).all()
        assert contributions.sum() == pytest.approx(deviance, rel=1e-6, abs=0)


def test_constant_large_counts_have_zero_deviance():
    data = pd.DataFrame(dict(x=np.tile([-1, 1], 100), y=1e12))
    result = poisson(data, "y", ["x"])
    assert result.fit.deviance == result.fit.model_stat == result.fit.pseudo_r2 == 0
    np.testing.assert_array_equal(result.predict("mu"), data.y)


def test_saturated_likelihood_and_tiny_deviance_with_fractional_counts():
    """Use the same high-precision formulas with the exact binary64 input values."""
    y = np.array([0, 1e-6, 0.25, 1, 15.99, 16, 16.5, 1_000, 1e9, 1e12])
    mu = np.array([1e-15, 2e-6, 0.27, 1 + 1e-9, 15.8, 17, 14, 900, 1e9 + 1, 1e12 + 0.125])
    saturated = [
        0,
        -1.4238295715529373e-5,
        -0.4983017538581595,
        -1,
        -2.310131208520528,
        -2.310440550244173,
        -2.3256686109895233,
        -4.372899506026297,
        -11.280571451761212,
        -14.73444909116903,
    ]
    losses = [
        1e-15,
        3.0685281944005467e-7,
        0.0007597397159679201,
        5.00000082407041e-19,
        0.0011378531389384758,
        0.03000605093704252,
        0.21100034630605913,
        5.360515657826301,
        4.999999996666667e-10,
        7.812499999999348e-15,
    ]
    np.testing.assert_allclose(saturated_loglik(y), saturated, rtol=1e-10, atol=0)
    np.testing.assert_allclose(half_deviance(y, mu), losses, rtol=1e-12, atol=0)
