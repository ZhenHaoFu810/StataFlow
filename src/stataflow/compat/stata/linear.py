"""Stata linear regression command wrappers."""

from __future__ import annotations

from numbers import Real
from typing import Optional

import numpy as np
import pandas as pd

from stataflow.results.result import ResultSchema
from stataflow.compat.stata._options import parse_cluster_vce, reject_unsupported_options
from stataflow.estimators import OLS, FixedEffectsOLS, AbsorbingOLS
from stataflow.compat.stata.factor_variables import (
    expand_factor_terms,
    get_underlying_vars,
    parse_absorb,
    restore_factor_omitted_rows,
)


_UNIMPLEMENTED_OPTIONS = ("beta", "eform")


def _parse_level_alpha(kwargs: dict) -> float:
    """Extract Stata ``level()`` option and convert to a two-sided alpha."""
    if "level" not in kwargs:
        return 0.05
    level = kwargs.pop("level")
    if not isinstance(level, Real) or not 10 <= float(level) <= 99.99 or round(level, 2) != level:
        raise ValueError("level must be a number from 10 to 99.99 with at most two decimal places")
    return 1.0 - float(level) / 100.0


def regress(
    data,
    y: str,
    x: list[str],
    *,
    vce: str = "ols",
    cluster: Optional[str | list[str]] = None,
    aweight: Optional[str | np.ndarray | pd.Series] = None,
    noconstant: bool = False,
    missing: str = "drop",
    **kwargs,
) -> ResultSchema:
    """
    Stata-compatible wrapper for ``regress``.

    Maps to :class:`stataflow.estimators.OLS`.
    """
    vce, cluster = parse_cluster_vce("regress", vce, cluster)

    alpha = _parse_level_alpha(kwargs)
    reject_unsupported_options("regress", kwargs, _UNIMPLEMENTED_OPTIONS)

    weight_type = None
    weights = None
    if aweight is not None:
        weight_type = "aweight"
        if isinstance(aweight, str):
            weights = data[aweight].values
        else:
            weights = np.asarray(aweight)

    screen_vars = [y]
    for term in x:
        screen_vars.extend(get_underlying_vars(term))
    if cluster is not None:
        if isinstance(cluster, str):
            screen_vars.append(cluster)
        else:
            screen_vars.extend(cluster)
    if aweight is not None and isinstance(aweight, str):
        screen_vars.append(aweight)
    screen_vars = list(dict.fromkeys(screen_vars))
    data_expanded, x_expanded = expand_factor_terms(data, x, screen_vars=screen_vars)

    model = OLS(
        data=data_expanded,
        y=y,
        x=x_expanded,
        add_constant=not noconstant,
        weights=weights,
        weight_type=weight_type,
        missing=missing,
    )
    return restore_factor_omitted_rows(
        model.fit(vce=vce, cluster=cluster, alpha=alpha), data_expanded
    )


def xtreg_fe(
    data,
    y: str,
    x: list[str],
    *,
    fe: str,
    vce: str = "ols",
    cluster: Optional[str | list[str]] = None,
    constant: bool = True,
    missing: str = "drop",
    **kwargs,
) -> ResultSchema:
    """
    Stata-compatible wrapper for ``xtreg, fe``.

    Maps to :class:`stataflow.estimators.FixedEffectsOLS`.
    """
    vce, cluster = parse_cluster_vce("xtreg_fe", vce, cluster)

    alpha = _parse_level_alpha(kwargs)
    reject_unsupported_options("xtreg_fe", kwargs, _UNIMPLEMENTED_OPTIONS)
    if isinstance(cluster, list):
        raise ValueError(
            "Multi-way clustering is only supported for regress. "
            "xtreg_fe currently supports a single cluster variable (str)."
        )

    screen_vars = [y, fe]
    for term in x:
        screen_vars.extend(get_underlying_vars(term))
    if cluster is not None:
        screen_vars.append(cluster)
    screen_vars = list(dict.fromkeys(screen_vars))
    data_expanded, x_expanded = expand_factor_terms(data, x, screen_vars=screen_vars)

    model = FixedEffectsOLS(
        data=data_expanded,
        y=y,
        x=x_expanded,
        fe=fe,
        add_constant=constant,
        missing=missing,
    )
    return restore_factor_omitted_rows(
        model.fit(vce=vce, cluster=cluster, alpha=alpha), data_expanded
    )


def areg(
    data,
    y: str,
    x: list[str],
    *,
    absorb: str,
    vce: str = "ols",
    cluster: Optional[str | list[str]] = None,
    aweight: Optional[str | np.ndarray | pd.Series] = None,
    noconstant: bool = False,
    missing: str = "drop",
    **kwargs,
) -> ResultSchema:
    """
    Stata-compatible wrapper for ``areg``.

    Maps to :class:`stataflow.estimators.AbsorbingOLS` with a single
    absorption variable.

    Parameters
    ----------
    absorb : str
        Categorical variable to absorb as a fixed effect.
    vce : str, default "ols"
        Variance estimator: "ols", "robust", or "cluster".
    cluster : str or list[str], optional
        Cluster variable(s) (required when vce="cluster").
    aweight : str or array-like, optional
        Analytical weight variable name or array-like of weights.
    noconstant : bool, default False
        If True, omit the constant term.
    missing : str, default "drop"
        Missing value handling. Only "drop" is supported.
    """
    vce, cluster = parse_cluster_vce("areg", vce, cluster)

    alpha = _parse_level_alpha(kwargs)
    reject_unsupported_options("areg", kwargs, _UNIMPLEMENTED_OPTIONS)
    if isinstance(cluster, list):
        raise ValueError(
            "Multi-way clustering is only supported for regress. "
            "areg currently supports a single cluster variable (str)."
        )

    screen_vars = [y, absorb]
    for term in x:
        screen_vars.extend(get_underlying_vars(term))
    if cluster is not None:
        if isinstance(cluster, str):
            screen_vars.append(cluster)
        else:
            screen_vars.extend(cluster)
    if aweight is not None and isinstance(aweight, str):
        screen_vars.append(aweight)
    screen_vars = list(dict.fromkeys(screen_vars))
    data_expanded, x_expanded = expand_factor_terms(data, x, screen_vars=screen_vars)
    absorb_parsed = parse_absorb(absorb)
    if len(absorb_parsed) > 1:
        raise ValueError("areg supports only a single absorb variable")

    weight_type = None
    weights = None
    if aweight is not None:
        weight_type = "aweight"
        if isinstance(aweight, str):
            weights = data[aweight].values
        else:
            weights = np.asarray(aweight)

    model = AbsorbingOLS(
        data=data_expanded,
        y=y,
        x=x_expanded,
        absorb=absorb_parsed[0],
        add_constant=not noconstant,
        missing=missing,
        weights=weights,
        weight_type=weight_type,
    )
    return restore_factor_omitted_rows(
        model.fit(vce=vce, cluster=cluster, alpha=alpha), data_expanded
    )
