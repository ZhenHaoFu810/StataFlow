"""Regression tests for BJS cluster scores, compared with Stata 17."""

from __future__ import annotations

from decimal import Decimal, localcontext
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
    return pd.DataFrame(
        {
            "id": unit,
            "time": time,
            "cohort": cohort,
            "y": 0.13 * unit + 0.17 * time + effect + rng.normal(0, 0.4, len(time)),
            "weight": np.where(unit == 1, 50.0, 1.0),
            "group": np.ceil(unit / 3),
            "z": np.sin(unit * time),
        }
    )


def _disconnected_panel():
    unit = np.repeat(np.arange(60), 4)
    period = np.tile(np.arange(1, 5), 60)
    noise = np.random.default_rng(602).normal(0, 0.01, len(unit))
    return pd.DataFrame(
        {
            "id": unit,
            "time": period,
            "cohort": np.where(unit < 30, 3.0, np.nan),
            "y": unit + 3 * period + 2 * ((unit < 30) & (period >= 3)) + noise,
        }
    )


@pytest.mark.parametrize("autosample", [False, True])
def test_treatment_cannot_bridge_untreated_fe_components(autosample):
    data = _disconnected_panel()
    data = data.loc[(data.id < 30) | data.time.ge(3)]
    with pytest.raises(ValueError, match="disconnected"):
        did_imputation(data, "y", "id", "time", "cohort", autosample=autosample, allhorizons=True, minn=0)


def test_one_untreated_bridge_identifies_the_treatment_effect():
    data = _disconnected_panel()
    data = data.loc[(data.id <= 30) | data.time.ge(3)]
    result = did_imputation(data, "y", "id", "time", "cohort", allhorizons=True, minn=0)
    assert result.coefficients[0].beta == pytest.approx(1.9964246067408773, rel=1e-6, abs=0)
    assert result.coefficients[0].std_err == pytest.approx(0.0026935141857949031, rel=1e-6, abs=0)


@pytest.mark.parametrize("both_treated", [False, True])
def test_disconnected_components_allow_within_component_contrasts(both_treated):
    """Each component is a two-period DID. Equal treated counts imply equal weights."""
    data = _disconnected_panel()
    data = data.loc[(data.id < 30) == data.time.lt(3)].copy()
    data["cohort"] = np.where(data.id.between(15, 29), 2.0, np.nan)
    if both_treated:
        data.loc[data.id.ge(45), "cohort"] = 4
    outcome = data.set_index(["id", "time"]).y

    with localcontext() as context:
        context.prec = 60
        effects = []
        for first, period in [(0, 2), (30, 4)] if both_treated else [(0, 2)]:
            changes = [
                Decimal.from_float(float(outcome[i, period])) - Decimal.from_float(float(outcome[i, period - 1]))
                for i in range(first, first + 30)
            ]
            effects.append((sum(changes[15:]) - sum(changes[:15])) / 15)
        expected = float(sum(effects) / len(effects))
    result = did_imputation(data, "y", "id", "time", "cohort", allhorizons=True, minn=0)
    assert result.coefficients[0].beta == pytest.approx(expected, rel=1e-10, abs=0)


# Stata 17 MP, did_imputation dated 22nov2023, set type double:
# did_imputation y id time cohort, allhorizons wtr(weight) minn(0)
#     cluster(...) tol(1e-12) maxit(1000) [pretrends(1) controls(z)]
@pytest.mark.parametrize(
    ("options", "expected"),
    [
        (
            {"cluster": "id"},
            [
                [0.00610216653754803, 0.000978945836550852],
                [0.000978945836550852, 0.00846183289997036],
            ],
        ),
        (
            {"cluster": "group"},
            [
                [0.00660400086934089, 0.0000913041017416986],
                [0.0000913041017416986, 0.0132284883925447],
            ],
        ),
        (
            {"pretrends": 1, "controls": ["z"]},
            [
                [0.00611264469818394, 0.00144246666703729, -0.000451497415966682, 0.000986325578403543],
                [0.00144246666703729, 0.00971901277822278, 0.00140618154376159, 0.00170203869764289],
                [-0.000451497415966682, 0.00140618154376159, 0.0192229409165301, -0.00029881732019525],
                [0.000986325578403543, 0.00170203869764289, -0.00029881732019525, 0.00167255749330754],
            ],
        ),
        (
            {"unitcontrols": ["z"]},
            [
                [0.0322922817168951, 0.0238854821427184],
                [0.0238854821427184, 0.0309677583807516],
            ],
        ),
    ],
    ids=["unit-cluster", "combined-units", "pretrend-and-global-control", "unit-slopes"],
)
def test_weighted_cluster_covariance(options, expected):
    result = did_imputation(
        _weighted_panel(),
        "y",
        "id",
        "time",
        "cohort",
        allhorizons=True,
        wtr=["weight"],
        minn=0,
        **options,
    )
    assert result.sample.nobs == 240
    assert result.variance.row_names == [row.name for row in result.coefficients]
    np.testing.assert_allclose(result.variance.values, expected, rtol=1e-6, atol=0)
    np.testing.assert_allclose([row.std_err for row in result.coefficients], np.sqrt(np.diag(expected)), rtol=1e-6)


def test_unit_slopes_preserve_requested_confidence_level():
    """Fitted unit intercepts cannot change the confidence level for any horizon."""
    from scipy.stats import norm

    from stataflow import DIDImputation

    result = DIDImputation(_weighted_panel(), "y", "id", "time", "cohort").fit(
        allhorizons=True,
        unitcontrols=["z"],
        wtr=["weight"],
        minn=0,
        alpha=0.10,
    )
    for term in result.coefficients:
        np.testing.assert_allclose([term.ci_low, term.ci_high], norm.interval(0.90, loc=term.beta, scale=term.std_err))


def test_weighted_total_scales_entire_covariance():
    panel = _weighted_panel()
    options = dict(allhorizons=True, wtr=["weight"], minn=0)
    mean = did_imputation(panel, "y", "id", "time", "cohort", **options)
    total = did_imputation(panel, "y", "id", "time", "cohort", sum=True, **options)
    # There are 23 unit weights and one weight of 50 at each horizon.
    np.testing.assert_allclose(total.variance.values, 73**2 * np.asarray(mean.variance.values))


def test_pretrend_joint_test_uses_auxiliary_cluster_degrees_of_freedom():
    result = did_imputation(
        _weighted_panel(),
        "y",
        "id",
        "time",
        "cohort",
        allhorizons=True,
        wtr=["weight"],
        minn=0,
        pretrends=1,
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
        panel,
        "y",
        "id",
        "time",
        "cohort",
        allhorizons=True,
        wtr=["weight"],
        minn=0,
        pretrends=1,
        controls=["z"],
    )
    # Stata retains the singleton for Y0, then uses 47 clusters for the leads.
    assert result.sample.nobs == 236
    np.testing.assert_allclose(
        np.asarray(result.variance.values)[result.variance.row_names.index("pre1")],
        [-0.000738273057841421, 0.00145264031436188, 0.0196771290964489, -0.000313105227874217],
        rtol=1e-6,
        atol=0,
    )
    assert result.did.pretrend_pvalue == pytest.approx(0.492830571045722)


def test_control_outputs_and_imputed_effects_follow_the_treated_sample():
    from stataflow import DIDImputation

    panel = _weighted_panel()
    model = DIDImputation(panel, "y", "id", "time", "cohort")
    result = model.fit(
        wtr=["weight"], allhorizons=True, controls=["z"], pretrends=1, minn=0, saveestimates="effect", saveweights=True
    )
    assert result.variance.row_names == ["tau0", "tau1", "pre1", "z"]
    assert result.coefficients[-1].beta == pytest.approx(0.055257301705712206, rel=1e-6, abs=0)
    assert result.diagnostics.cluster_count == panel.id.nunique()
    assert result.fit.df_model == 2
    assert result.fit.rank == np.linalg.matrix_rank(result.variance.values)
    assert result.fit.df_resid is None
    assert list(model.saveweights_.columns) == ["tau0", "tau1"]
    assert model.saveestimates_.notna().equals(panel.time.ge(panel.cohort))


def test_projected_weights_and_covariance_do_not_depend_on_unit_labels():
    from stataflow import DIDImputation

    panel = _weighted_panel()
    panel["z2"] = np.cos(0.12 * panel.id * panel.time)
    model = DIDImputation(panel, "y", "id", "time", "cohort")
    options = dict(controls=["z", "z2"], pretrends=1, allhorizons=True, saveweights=True, minn=0)
    fit = model.fit(**options)
    shuffled = panel.sample(frac=1, random_state=52)
    shuffled["id"] = "plant_u_" + shuffled.id.astype(str)
    rerun = DIDImputation(shuffled, "y", "id", "time", "cohort")
    alt = rerun.fit(**options)
    assert fit.variance.row_names == alt.variance.row_names == ["tau0", "tau1", "pre1", "z", "z2"]
    np.testing.assert_allclose(fit.variance.values, alt.variance.values, rtol=1e-9, atol=0)
    np.testing.assert_allclose(model.saveweights_, rerun.saveweights_.sort_index(), rtol=1e-10, atol=1e-13)


def test_cannot_impute_controls_that_vary_only_after_treatment():
    panel = _weighted_panel()
    panel["unidentified"] = panel.id + panel.time.ge(panel.cohort) * panel.z
    with pytest.raises(ValueError, match="collinear|identified"):
        did_imputation(panel, "y", "id", "time", "cohort", controls=["unidentified"], minn=0)


@pytest.mark.parametrize("option, value", [("alpha", 1), ("alpha", -0.1), ("pretrends", -2), ("pretrends", 1.5)])
def test_invalid_inference_options_are_rejected(option, value):
    from stataflow import DIDImputation

    model = DIDImputation(_weighted_panel(), "y", "id", "time", "cohort")
    with pytest.raises(ValueError, match=option):
        model.fit(**{option: value})


def test_omitted_controls_preserve_covariance_layout():
    data = _weighted_panel()
    data["duplicate"] = 2 * data.z
    with pytest.warns(UserWarning, match="duplicate"):
        result = did_imputation(data, "y", "id", "time", "cohort", controls=["z", "duplicate"], minn=0)
    assert result.variance.row_names == ["tau", "z", "duplicate"]
    assert result.coefficients[-1].is_omitted
    assert result.coefficients[-1].beta == 0
    assert not np.any(result.variance.values[-1])


def test_time_slopes_and_leads_match_independent_full_design():
    """Check every joint score against an explicit full-rank dummy regression."""
    from stataflow import DIDImputation

    data = _weighted_panel()
    data["z2"] = np.cos(0.12 * data.id * data.time)
    model = DIDImputation(data, "y", "id", "time", "cohort")
    result = model.fit(
        timecontrols=["z"],
        controls=["z2"],
        pretrends=1,
        allhorizons=True,
        minn=0,
        saveweights=True,
    )
    assert result.variance.row_names == ["tau0", "tau1", "pre1", "z2"]
    units = pd.get_dummies(data.id, dtype=float).to_numpy()
    periods = pd.get_dummies(data.time, dtype=float).to_numpy()
    design = np.column_stack([units, periods[:, 1:], periods * data.z.to_numpy()[:, None], data.z2])
    event = (data.time - data.cohort).to_numpy()
    untreated = ~(event >= 0)
    y = data.y.to_numpy()
    target = np.column_stack([event == 0, event == 1]) / 24.0

    def regression(x):
        sample = x[untreated]
        assert np.linalg.matrix_rank(sample) == sample.shape[1]
        # QR keeps the validation independent of the within transformation.
        q, r = np.linalg.qr(sample)
        inverse = np.linalg.solve(r, q.T)
        beta = inverse @ y[untreated]
        residual = y - x @ beta
        groups = units.shape[1]
        n, k = sample.shape
        correction = (n - 1) / (n - k + groups) * groups / (groups - 1)
        score = np.zeros(len(data))
        score[untreated] = np.sqrt(correction) * residual[untreated] * inverse[-1]
        return beta[-1], score, inverse, residual

    slope, slope_score, inverse, residual = regression(design)
    lead, lead_score, _, _ = regression(np.column_stack([design, event == -1]))
    tau = target.T @ residual
    weights = target.copy()
    weights[untreated] = -inverse.T @ design.T @ target
    # Each post-treatment cell is one cohort and one period with equal unit weights.
    residual[~untreated] -= tau[event[~untreated].astype(int)]
    scores = units.T @ np.column_stack([weights * residual[:, None], lead_score, slope_score])
    np.testing.assert_allclose([c.beta for c in result.coefficients], [*tau, lead, slope], rtol=1e-9, atol=0)
    np.testing.assert_allclose(result.variance.values, scores.T @ scores, rtol=1e-9, atol=0)
    np.testing.assert_allclose(model.saveweights_, weights, rtol=1e-10, atol=1e-13)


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
        data,
        "lhrsemp",
        "fcode",
        "year",
        "first_treat",
        wtr=["w87"],
        allhorizons=True,
        autosample=True,
        cluster="fcode",
        minn=0,
    )
    # Plant-years excluded by Stata's exported e(sample), keyed by plant and year.
    excluded_all_years = [
        410592,
        410627,
        410629,
        410636,
        410649,
        410653,
        410679,
        410685,
        418007,
        418183,
        418185,
        419276,
        419312,
        419392,
        419432,
    ]
    excluded = (
        data.fcode.isin(excluded_all_years)
        | (data.year.eq(1988) & data.fcode.isin([418066, 418083, 418084, 418213]))
        | (data.year.eq(1989) & data.fcode.eq(410603))
    )
    assert len(data) == 432
    assert result.sample.nobs == 382
    np.testing.assert_array_equal(result.sample.sample_mask, ~excluded)
    names = ["tau0", "tau1"]
    assert result.variance.row_names == [row.name for row in result.coefficients] == names
    np.testing.assert_allclose(
        [row.beta for row in result.coefficients],
        [1.8649719105596887, 0.08423232164932415],
        rtol=1e-6,
        atol=0,
    )
    np.testing.assert_allclose(
        [row.std_err for row in result.coefficients],
        [0.18243627271315827, 0.2892934346760207],
        rtol=1e-6,
        atol=0,
    )
    np.testing.assert_allclose(
        result.variance.values,
        [[0.033282993601469857, 0.031297144047013503], [0.031297144047013503, 0.083690691346649068]],
        rtol=1e-6,
        atol=0,
    )
