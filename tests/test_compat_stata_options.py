"""User-facing option handling through the Stata-compatible commands."""

import numpy as np
import pytest

from stataflow.compat import stata
from tests.test_compat_stata_iv import _make_iv_data

_LINEAR = [
    (stata.regress, {"x": ["x1"]}),
    (stata.xtreg_fe, {"x": ["x1"], "fe": "g1"}),
    (stata.areg, {"x": ["x1"], "absorb": "g1"}),
]
_IV = {"x_exog": ["x1"], "x_endog": ["x2"], "instruments": ["z1"]}
_INLINE_CLUSTER = [
    *_LINEAR,
    (stata.reghdfe, {"x": ["x1"], "absorb": "g1"}),
    (stata.ivregress_2sls, _IV),
    (stata.ivreghdfe, dict(_IV, absorb="g1")),
]


@pytest.mark.parametrize(("command", "arguments"), _INLINE_CLUSTER)
def test_conflicting_cluster_requests_cannot_silently_select_a_covariance(command, arguments):
    data = _make_iv_data()
    data["region"] = data.g1 % 3
    with pytest.raises(ValueError, match=r"(?i)conflict.*g1.*region"):
        command(data, "y", **arguments, vce="cluster g1", cluster="region")


@pytest.mark.parametrize(("command", "arguments"), _INLINE_CLUSTER)
def test_agreeing_cluster_requests_preserve_the_explicit_covariance(command, arguments):
    data = _make_iv_data()
    explicit = command(data, "y", **arguments, vce="cluster", cluster="g1")
    repeated = command(data, "y", **arguments, vce="cluster g1", cluster="g1")
    np.testing.assert_allclose(repeated.variance.values, explicit.variance.values)


@pytest.mark.parametrize(("command", "arguments"), _LINEAR)
@pytest.mark.parametrize("level", [9.99, 100, 75.123, np.nan, "95"])
def test_invalid_confidence_level_fails_at_the_command(command, arguments, level):
    with pytest.raises(ValueError, match=r"level.*10.*99\.99"):
        command(_make_iv_data(), "y", **arguments, level=level)


@pytest.mark.parametrize("level", [10, 95.55, 99.99])
def test_allowed_confidence_level_has_finite_ordered_endpoints(level):
    row = stata.regress(_make_iv_data(), "y", ["x1"], level=level).coefficients[0]
    assert np.isfinite([row.ci_low, row.ci_high]).all()
    assert row.ci_low < row.beta < row.ci_high


def test_iv_option_error_identifies_the_command_called():
    with pytest.raises(NotImplementedError, match=r"orthog.*ivregress_2sls"):
        stata.ivregress_2sls(_make_iv_data(), "y", **_IV, orthog=True)


@pytest.mark.parametrize(
    ("command", "arguments"),
    [
        *_INLINE_CLUSTER,
        (stata.logit, {"x": ["x1"]}),
        (stata.probit, {"x": ["x1"]}),
        (stata.poisson, {"x": ["x1"]}),
        (stata.ppmlhdfe, {"x": ["x1"], "absorb": "g1"}),
        (stata.did_imputation, {"id": "g1", "time": "year", "first_treat": "start"}),
        (stata.csdid, {"id": "g1", "time": "year", "first_treat": "start"}),
        (stata.eventstudyinteract, {"cohort": "start", "control_cohort": "never", "absorb": ["g1"]}),
        (stata.rdrobust, {"x": "x1"}),
        (stata.rdplot, {"x": "x1"}),
    ],
)
def test_unknown_options_name_the_command_and_all_misspellings(command, arguments):
    with pytest.raises(ValueError, match=rf"Unsupported arguments for {command.__name__}\b.*absorbb.*vcce"):
        command(_make_iv_data(), "y", **arguments, vcce="robust", absorbb="firm")
