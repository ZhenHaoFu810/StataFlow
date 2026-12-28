"""Stata-compatible wrapper for rdplot (RD visualization companion)."""

from __future__ import annotations

import warnings

import pandas as pd

from stataflow.compat.stata._options import reject_unsupported_options
from stataflow.estimators.rdplot import RDPlot


def rdplot(
    data: pd.DataFrame,
    y: str,
    x: str,
    c: float = 0.0,
    p: int = 4,
    nbins: tuple[int, int] | int | None = None,
    binselect: str = "esmv",
    kernel: str = "uniform",
    h: float | tuple[float, float] | None = None,
    covs: list[str] | str | None = None,
    **kwargs,
) -> dict:
    """
    Compute binned data and two fitted curves for an RD plot.

    At least 20 complete observations are required, with enough distinct
    running values on each side to identify the polynomial. The returned
    data can be used with a plotting library of your choice.

    Parameters
    ----------
    data : pd.DataFrame
    y : str
        Outcome variable.
    x : str
        Running variable.
    c : float, default 0.0
        Finite cutoff strictly inside the observed range. Ties go right.
    p : int, default 4
        Nonnegative integer order for the local polynomial.
    nbins : tuple[int, int] or int or None
        Positive integer counts (left, right) or one count for both sides.
        Omit for automatic selection. A constant outcome needs one bin.
    binselect : str, default "esmv"
        Bin selection method. Supported: "esmv", "qsmv".
    kernel : str, default "uniform"
        Kernel for the curves, one of uniform, triangular or Epanechnikov.
    h : float or tuple[float, float] or None
        Positive bandwidth for the curves. Defaults to the complete-case
        range on each side. Bin summaries use the full screened sample.
    covs : list[str] or str or None
        Covariate name(s). Curves hold covariates at their sample means.

    Returns
    -------
    dict
        Dictionary with keys:
        - "bins": occupied bins with zero-based IDs on each side, counts,
          bounds, means and standard errors (missing for singletons)
        - "fit": pd.DataFrame with 500 fitted points on each side
        - "info": dict with metadata (N_l, N_r, J_star_l, J_star_r, etc.)
    """
    reject_unsupported_options("rdplot", kwargs)

    if covs is not None:
        warnings.warn(
            "covs() option is meant to be used when plotting RDROBUST estimates. "
            "If the option is used for global polynomial fitting, it may deliver "
            "results that are not visually compatible with the local binned means "
            "depicted due to the underlying assumptions used.",
            UserWarning,
            stacklevel=2,
        )

    model = RDPlot(
        data=data,
        y=y,
        x=x,
        c=c,
        p=p,
        nbins=nbins,
        binselect=binselect,
        kernel=kernel,
        h=h,
        covs=covs,
    )
    return model.fit()
