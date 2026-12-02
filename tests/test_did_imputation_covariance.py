"""Regression tests for BJS cluster scores, compared with Stata 17."""

from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from scipy.stats import f

from stataflow.compat.stata import did_imputation


def _weighted_panel():
    rng = np.random.default_rng(1885)
    unit = np.repeat(np.arange(1, 49), 5)
    time = np.tile(np.arange(1, 6), 48)
    cohort = np.where(unit <= 24, 4.0, np.nan)
    effect = np.select([time - cohort == 0, time - cohort == 1], [2.0, 3.0])
    return pd.DataFrame({
        "id": unit,
        "time": time,
        "cohort": cohort,
        "y": 0.13 * unit + 0.17 * time + effect + rng.normal(0, 0.4, len(time)),
        "weight": np.where(unit == 1, 50.0, 1.0),
        "group": np.ceil(unit / 3),
        "z": np.sin(unit * time),
    })


# Stata 17 MP, did_imputation dated 22nov2023, set type double:
# did_imputation y id time cohort, allhorizons wtr(weight) minn(0)
#     cluster(...) tol(1e-12) maxit(1000) [pretrends(1) controls(z)]
@pytest.mark.parametrize(
    ("options", "expected"),
    [
        ({"cluster": "id"}, [
            [0.00610216653754803, 0.000978945836550852],
            [0.000978945836550852, 0.00846183289997036],
        ]),
        ({"cluster": "group"}, [
            [0.00660400086934089, 0.0000913041017416986],
            [0.0000913041017416986, 0.0132284883925447],
        ]),
        ({"pretrends": 1, "controls": ["z"]}, [
            [0.00611264469818394, 0.00144246666703729, -0.000451497415966682],
            [0.00144246666703729, 0.00971901277822278, 0.00140618154376159],
            [-0.000451497415966682, 0.00140618154376159, 0.0192229409165301],
        ]),
        ({"unitcontrols": ["z"]}, [
            [0.0322922817168951, 0.0238854821427184],
            [0.0238854821427184, 0.0309677583807516],
        ]),
    ],
    ids=["unit-cluster", "combined-units", "pretrend-and-global-control", "unit-slopes"],
)
def test_weighted_cluster_covariance(options, expected):
    result = did_imputation(
        _weighted_panel(), "y", "id", "time", "cohort",
        allhorizons=True, wtr=["weight"], minn=0, **options,
    )
    assert result.sample.nobs == 240
    assert result.variance.row_names == [row.name for row in result.coefficients]
    np.testing.assert_allclose(result.variance.values, expected, rtol=1e-6, atol=0)
    np.testing.assert_allclose(
        [row.std_err for row in result.coefficients], np.sqrt(np.diag(expected)), rtol=1e-6
    )



def test_unit_slopes_preserve_requested_confidence_level():
    """Fitted unit intercepts cannot change the confidence level for any horizon."""
    from scipy.stats import norm

    from stataflow import DIDImputation

    result = DIDImputation(_weighted_panel(), "y", "id", "time", "cohort").fit(
        allhorizons=True, unitcontrols=["z"], wtr=["weight"], minn=0, alpha=0.10,
    )
    for term in result.coefficients:
        np.testing.assert_allclose(
            [term.ci_low, term.ci_high], norm.interval(0.90, loc=term.beta, scale=term.std_err)
        )


def test_weighted_total_scales_entire_covariance():
    panel = _weighted_panel()
    options = dict(allhorizons=True, wtr=["weight"], minn=0)
    mean = did_imputation(panel, "y", "id", "time", "cohort", **options)
    total = did_imputation(panel, "y", "id", "time", "cohort", sum=True, **options)
    # There are 23 unit weights and one weight of 50 at each horizon.
    np.testing.assert_allclose(total.variance.values, 73**2 * np.asarray(mean.variance.values))


def test_pretrend_joint_test_uses_auxiliary_cluster_degrees_of_freedom():
    result = did_imputation(
        _weighted_panel(), "y", "id", "time", "cohort",
        allhorizons=True, wtr=["weight"], minn=0, pretrends=1,
    )
    # The ado's joint test uses 48 control-sample clusters, including for H=1.
    pretrend = result.coefficients[-1]
    statistic = (pretrend.beta / pretrend.std_err) ** 2
    assert result.did.pretrend_stat == pytest.approx(statistic)
    assert result.did.pretrend_pvalue == pytest.approx(f.sf(statistic, 1, 47))


def test_pretrend_singleton_is_kept_for_imputation_only():
    panel = _weighted_panel()
    panel = panel.loc[panel.id.ne(48) | panel.time.eq(1)]
    result = did_imputation(
        panel, "y", "id", "time", "cohort", allhorizons=True, wtr=["weight"],
        minn=0, pretrends=1, controls=["z"],
    )
    # Stata retains the singleton for Y0, then uses 47 clusters for the leads.
    assert result.sample.nobs == 236
    np.testing.assert_allclose(
        np.asarray(result.variance.values)[-1],
        [-0.000738273057841421, 0.00145264031436188, 0.0196771290964489],
        rtol=1e-6, atol=0,
    )
    assert result.did.pretrend_pvalue == pytest.approx(0.492830571045722)


def test_jtrain_weighted_cluster_covariance():
    """Reproduce Stata 17's employment-weighted effects of JTRAIN grants."""
    source = Path(__file__).resolve().parents[1] / "research/data/public/did/jtrain_prepared.dta"
    data = pd.read_stata(source, convert_categoricals=False)
    baseline_employment = data.loc[data.year.eq(1987)].set_index("fcode").employ
    data["w87"] = data.fcode.map(baseline_employment)
    data = data.loc[data.w87.gt(0)].copy()
    data["first_treat"] = data.first_treat.replace(0, np.nan)

    # did_imputation lhrsemp fcode year first_treat, wtr(w87) allhorizons
    #     autosample cluster(fcode) minn(0)
    result = did_imputation(
        data, "lhrsemp", "fcode", "year", "first_treat", wtr=["w87"],
        allhorizons=True, autosample=True, cluster="fcode", minn=0,
    )
    # Plant-years excluded by Stata's exported e(sample), keyed by plant and year.
    excluded_all_years = [
        410592, 410627, 410629, 410636, 410649, 410653, 410679, 410685,
        418007, 418183, 418185, 419276, 419312, 419392, 419432,
    ]
    excluded = (
        data.fcode.isin(excluded_all_years)
        | (data.year.eq(1988) & data.fcode.isin([418066, 418083, 418084, 418213]))
        | (data.year.eq(1989) & data.fcode.eq(410603))
    )
    assert len(data) == 432
    assert result.sample.nobs == 382
    np.testing.assert_array_equal(result.sample.sample_mask, ~excluded)
    names = ["w87_h0", "w87_h1"]
    assert result.variance.row_names == [row.name for row in result.coefficients] == names
    np.testing.assert_allclose(
        [row.beta for row in result.coefficients],
        [1.8649719105596887, 0.08423232164932415], rtol=1e-6, atol=0,
    )
    np.testing.assert_allclose(
        [row.std_err for row in result.coefficients],
        [0.18243627271315827, 0.2892934346760207], rtol=1e-6, atol=0,
    )
    np.testing.assert_allclose(
        result.variance.values,
        [[0.033282993601469857, 0.031297144047013503],
         [0.031297144047013503, 0.083690691346649068]],
        rtol=1e-6, atol=0,
    )
