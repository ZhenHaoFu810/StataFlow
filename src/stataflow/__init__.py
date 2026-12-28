"""StataFlow: a Python econometrics toolkit aligned with Stata 17.

The package provides a Stata-compatible command layer and native Python
estimators, with field-level dual-run verification where Stata 17 is available.
"""

__version__ = "1.5.0"

# Core estimators (Python-native API)
# Stata compatibility commands
from .compat.stata import (
    areg,
    csdid,
    did_imputation,
    eventstudyinteract,
    ivreghdfe,
    ivregress_2sls,
    logit,
    poisson,
    ppmlhdfe,
    probit,
    rdrobust,
    reghdfe,
    regress,
    xtreg_fe,
)
from .estimators import (
    CSDID,
    IV2SLS,
    OLS,
    PPMLHDFE,
    AbsorbingOLS,
    DIDImputation,
    EventStudyInteract,
    FixedEffectsOLS,
    IVAbsorbingOLS,
    Logit,
    Poisson,
    Probit,
    RDRobust,
)

__all__ = [
    # Core estimators
    "OLS",
    "FixedEffectsOLS",
    "AbsorbingOLS",
    "IV2SLS",
    "IVAbsorbingOLS",
    "Logit",
    "Probit",
    "Poisson",
    "PPMLHDFE",
    "DIDImputation",
    "EventStudyInteract",
    "CSDID",
    "RDRobust",
    # Stata compatibility commands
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
]
