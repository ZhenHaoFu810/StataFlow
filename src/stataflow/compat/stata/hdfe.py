"""Stata HDFE command wrappers."""

from __future__ import annotations

from stataflow.compat.stata._options import parse_cluster_vce, reject_unsupported_options
from stataflow.compat.stata.factor_variables import (
    expand_factor_terms,
    get_underlying_vars,
    parse_absorb,
    restore_factor_omitted_rows,
)
from stataflow.estimators import PPMLHDFE, AbsorbingOLS
from stataflow.results.result import ResultSchema


def reghdfe(
    data,
    y: str,
    x: list[str],
    *,
    absorb: str | list[str],
    vce: str = "ols",
    cluster: str | list[str] | None = None,
    aweight: str | None = None,
    missing: str = "drop",
    keepsingletons: bool = False,
    noconstant: bool = False,
    savefe: bool = False,
    timevar: str | None = None,
    technique: str | None = None,
    **kwargs,
) -> ResultSchema:
    """
    Stata-compatible wrapper for ``reghdfe``.

    Maps to :class:`stataflow.estimators.AbsorbingOLS`.

    Parameters
    ----------
    vce : str
        Variance estimator: "ols", "robust", "cluster", or "dkraay".
    cluster : str | list[str], optional
        Cluster variable(s) (required when vce="cluster").
        Supports 1-way or 2-way clustering.
    timevar : str, optional
        Time variable name (required when vce="dkraay").
    keepsingletons : bool
        If True, do not drop singleton observations (Stata ``keepsingletons``).
    noconstant : bool
        If True, omit the constant term (Stata ``noconstant``).
    technique : str, optional
        Solver technique: "auto", "map", or "lsdv".  Defaults to "auto".
    """
    vce, cluster = parse_cluster_vce("reghdfe", vce, cluster)

    reject_unsupported_options("reghdfe", kwargs)
    if timevar is not None and not vce.startswith("dkraay"):
        raise ValueError("timevar is only valid for vce='dkraay'")

    absorb_vars = parse_absorb(absorb)
    screen_vars = [y]
    for term in x:
        screen_vars.extend(get_underlying_vars(term))
    if cluster is not None:
        if isinstance(cluster, str):
            screen_vars.append(cluster)
        else:
            screen_vars.extend(cluster)
    if aweight is not None:
        screen_vars.append(aweight)
    if timevar is not None:
        screen_vars.append(timevar)
    for spec in absorb_vars:
        screen_vars.append(spec.var)
        for s in spec.slopes:
            screen_vars.append(s)
    weights = data[aweight].values if aweight is not None else None
    data_expanded, x_expanded = expand_factor_terms(
        data,
        x,
        screen_vars=screen_vars,
        sample_weights=weights,
        absorb=None if keepsingletons else [spec.var for spec in absorb_vars],
    )

    model = AbsorbingOLS(
        data=data_expanded,
        y=y,
        x=x_expanded,
        absorb=absorb_vars,
        add_constant=not noconstant,
        missing=missing,
        drop_singletons=not keepsingletons,
        technique=technique if technique is not None else "auto",
        weights=weights,
        weight_type="aweight" if aweight is not None else None,
    )
    return restore_factor_omitted_rows(
        model.fit(vce=vce, cluster=cluster, savefe=savefe, timevar=timevar),
        data_expanded,
    )


def ppmlhdfe(
    data,
    y: str,
    x: list[str],
    *,
    absorb: str | list[str],
    vce: str = "robust",
    cluster: str | list[str] | None = None,
    missing: str = "drop",
    offset: str | None = None,
    exposure: str | None = None,
    noconstant: bool = False,
    maxiter: int = 100,
    tolerance: float = 1e-8,
    eform: bool = False,
    separation: str | None = "fe",
    aweight: str | None = None,
    pweight: str | None = None,
    **kwargs,
) -> ResultSchema:
    """
    Stata-compatible wrapper for ``ppmlhdfe``.

    Maps to :class:`stataflow.estimators.PPMLHDFE`.
    """
    reject_unsupported_options("ppmlhdfe", kwargs)
    if not isinstance(x, (list, tuple)) or not all(isinstance(term, str) for term in x):
        raise ValueError("x must contain a list of regressors")
    if aweight is not None:
        raise ValueError("aweights not allowed by Stata's ppmlhdfe command")
    if not isinstance(noconstant, bool):
        raise ValueError("noconstant must be a boolean")
    if pweight is not None and pweight not in data:
        raise ValueError(f"pweight variable '{pweight}' not found in data")
    # ppmlhdfe.ado maps unadjusted (including vce(ols)) to robust.
    if vce == "ols":
        vce = "robust"
    screen_vars = [y]
    for term in x:
        screen_vars.extend(get_underlying_vars(term))
    if cluster is not None:
        if isinstance(cluster, str):
            screen_vars.append(cluster)
        else:
            screen_vars.extend(cluster)
    absorb_vars = parse_absorb(absorb)
    for spec in absorb_vars:
        screen_vars.extend([spec.var, *spec.slopes])
    screen_vars.extend(name for name in (pweight, offset, exposure) if name is not None)
    data_expanded, x_expanded = expand_factor_terms(
        data,
        x,
        screen_vars=screen_vars,
        sample_weights=data[pweight].to_numpy(dtype=float, na_value=float("nan")) if pweight is not None else None,
        absorb=[spec.var for spec in absorb_vars],
        positive_outcome=y if separation is None or str(separation).lower() == "fe" else None,
    )

    model = PPMLHDFE(
        data=data_expanded,
        y=y,
        x=x_expanded,
        absorb=absorb_vars,
        add_constant=not noconstant,
        missing=missing,
        offset=offset,
        exposure=exposure,
        max_iter=maxiter,
        tol=tolerance,
        separation=separation,
        weights=pweight,
    )
    return restore_factor_omitted_rows(model.fit(vce=vce, cluster=cluster, eform=eform), data_expanded)
