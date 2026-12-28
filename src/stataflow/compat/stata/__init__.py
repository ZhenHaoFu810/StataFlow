"""Stata command compatibility layer for stataflow."""

from .did import csdid, did_imputation, eventstudyinteract
from .glm import logit, poisson, probit
from .hdfe import ppmlhdfe, reghdfe
from .iv import ivreghdfe, ivregress_2sls
from .linear import areg, regress, xtreg_fe
from .rdplot import rdplot
from .rdrobust import rdrobust

__all__ = [
    "regress",
    "xtreg_fe",
    "areg",
    "reghdfe",
    "ivregress_2sls",
    "ivreghdfe",
    "logit",
    "probit",
    "poisson",
    "ppmlhdfe",
    "did_imputation",
    "eventstudyinteract",
    "csdid",
    "rdrobust",
    "rdplot",
]
