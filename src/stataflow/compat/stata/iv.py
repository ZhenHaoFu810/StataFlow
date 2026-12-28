"""Stata IV command wrappers."""

from __future__ import annotations

import pandas as pd

from stataflow.compat.stata._options import parse_cluster_vce, reject_unsupported_options
from stataflow.compat.stata.factor_variables import (
    expand_factor_terms,
    get_underlying_vars,
    parse_absorb,
    restore_factor_omitted_rows,
)
from stataflow.estimators import IV2SLS, IVAbsorbingOLS
from stataflow.results.result import ResultSchema

_UNIMPLEMENTED_OPTIONS = (
    "level",
    "beta",
    "eform",
    "orthog",
    "endogtest",
    "redundant",
    "partial",
    "fwl",
    "wmatrix",
    "ffirst",
)


def _iv_vce_alias(vce: str) -> str:
    """Map the supported HC1 alias for either IV estimator."""
    vce_lower = (vce or "").lower()
    if vce_lower in ("hc2", "hc3"):
        raise NotImplementedError(f"vce({vce}) is not yet supported. Use 'robust' or 'cluster'.")
    return "robust" if vce_lower == "hc1" else vce


def _iv_design(
    data: pd.DataFrame,
    endog: list[str],
    exog: list[str],
    instruments: list[str],
    screen_vars: list[str],
    groups: list[str] | None = None,
) -> tuple[pd.DataFrame, list[str], list[str], list[str]]:
    """Use the common sample and preserve Stata's endogenous-first result order."""
    endog_data, endogenous = expand_factor_terms(data, endog, screen_vars=screen_vars, absorb=groups)
    if (
        endogenous
        and "stataflow_factor_result_layout" not in endog_data.attrs
        and any("." in name or "#" in name for name in exog)
    ):
        endog_data.attrs["stataflow_factor_result_layout"] = [{"name": name, "active": name} for name in endogenous]
    full, included = expand_factor_terms(endog_data, exog, screen_vars=screen_vars, absorb=groups)
    layout = full.attrs.get("stataflow_factor_result_layout", [])
    frame, excluded = expand_factor_terms(full, instruments, screen_vars=screen_vars, absorb=groups)
    frame.attrs["stataflow_factor_result_layout"] = layout
    return frame, endogenous, included, excluded


def ivregress_2sls(
    data,
    y: str,
    x_exog: list[str],
    x_endog: list[str],
    instruments: list[str],
    *,
    vce: str = "ols",
    cluster: str | None = None,
    noconstant: bool = False,
    first: bool = False,
    missing: str = "drop",
    **kwargs,
) -> ResultSchema:
    """
    Stata-compatible wrapper for ``ivregress 2sls``.

    Maps to :class:`stataflow.estimators.IV2SLS`.
    """
    vce, cluster = parse_cluster_vce("ivregress_2sls", vce, cluster)
    vce = _iv_vce_alias(vce)

    reject_unsupported_options("ivregress_2sls", kwargs, _UNIMPLEMENTED_OPTIONS)

    screen_vars = [y]
    for term in x_exog + x_endog + instruments:
        screen_vars.extend(get_underlying_vars(term))
    if cluster is not None:
        screen_vars.append(cluster)
    screen_vars = list(dict.fromkeys(screen_vars))
    data_inst, x_endog_exp, x_exog_exp, instruments_exp = _iv_design(data, x_endog, x_exog, instruments, screen_vars)

    model = IV2SLS(
        data=data_inst,
        y=y,
        x_exog=x_exog_exp,
        x_endog=x_endog_exp,
        instruments=instruments_exp,
        add_constant=not noconstant,
        missing=missing,
    )
    return restore_factor_omitted_rows(model.fit(vce=vce, cluster=cluster, first=first), data_inst)


def ivreghdfe(
    data,
    y: str,
    x_exog: list[str],
    x_endog: list[str],
    instruments: list[str],
    *,
    absorb: str | list[str],
    vce: str = "ols",
    cluster: str | list[str] | None = None,
    missing: str = "drop",
    keepsingletons: bool = False,
    noconstant: bool = False,
    first: bool = False,
    estimator: str = "2sls",
    fuller: float = 0.0,
    kclass: float | None = None,
    **kwargs,
) -> ResultSchema:
    """
    Stata-compatible wrapper for ``ivreghdfe``.

    Maps to :class:`stataflow.estimators.IVAbsorbingOLS`.

    Parameters
    ----------
    vce : str
        Variance estimator: "ols", "robust", or "cluster".
    cluster : str | list[str], optional
        Cluster variable(s) (required when vce="cluster").
        Supports 1-way or 2-way clustering.
    keepsingletons : bool
        If True, do not drop singleton observations (Stata ``keepsingletons``).
    noconstant : bool
        If True, omit the constant term (Stata ``noconstant``).
    first : bool
        If True, compute and return first-stage diagnostics.
    estimator : str
        Estimator type: "2sls", "gmm2s", or "liml".
    fuller : float
        Fuller adjustment parameter for LIML (default 0).
    kclass : float, optional
        User-specified k-class parameter for LIML.
    """
    reject_unsupported_options("ivreghdfe", kwargs, _UNIMPLEMENTED_OPTIONS)

    vce, cluster = parse_cluster_vce("ivreghdfe", vce, cluster)
    vce = _iv_vce_alias(vce)

    # Support Stata-style space-separated cluster variables
    if isinstance(cluster, str) and " " in cluster:
        cluster = [c.strip() for c in cluster.split()]

    absorb_vars = parse_absorb(absorb)
    screen_vars = [y]
    for term in x_exog + x_endog + instruments:
        screen_vars.extend(get_underlying_vars(term))
    if cluster is not None:
        if isinstance(cluster, str):
            screen_vars.append(cluster)
        else:
            screen_vars.extend(cluster)
    for spec in absorb_vars:
        screen_vars.append(spec.var)
        for s in spec.slopes:
            screen_vars.append(s)
    screen_vars = list(dict.fromkeys(screen_vars))
    groups = None if keepsingletons else [spec.var for spec in absorb_vars]
    data_inst, x_endog_exp, x_exog_exp, instruments_exp = _iv_design(
        data,
        x_endog,
        x_exog,
        instruments,
        screen_vars,
        groups,
    )

    model = IVAbsorbingOLS(
        data=data_inst,
        y=y,
        x_exog=x_exog_exp,
        x_endog=x_endog_exp,
        instruments=instruments_exp,
        absorb=absorb_vars,
        add_constant=not noconstant,
        missing=missing,
        drop_singletons=not keepsingletons,
    )
    return restore_factor_omitted_rows(
        model.fit(
            vce=vce,
            cluster=cluster,
            first=first,
            estimator=estimator,
            fuller=fuller,
            kclass=kclass,
        ),
        data_inst,
    )
