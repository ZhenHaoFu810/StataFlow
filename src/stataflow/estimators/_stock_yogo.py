"""Stock and Yogo (2005), Testing for Weak Instruments in Linear IV Regression.

Maximal-size critical values for the Cragg-Donald F statistic under i.i.d.
errors. The supported entries were checked against the ivreg2 4.1.11
s_cdsy tables used by ivreghdfe 1.1.4 in Stata 17. See the live lookup test
in tests/stata_validation/test_iv_inference.py.
"""

from __future__ import annotations

import math

# Keys are (estimator, endogenous variables). Rows start at exact
# identification and continue through ten excluded instruments.
_SIZE = ("10%", "15%", "20%", "25%")
_CRITICAL_VALUES = {
    ("2sls", 1): (
        (16.38, 8.96, 6.66, 5.53),
        (19.93, 11.59, 8.75, 7.25),
        (22.30, 12.83, 9.54, 7.80),
        (24.58, 13.96, 10.26, 8.31),
        (26.87, 15.09, 10.98, 8.84),
        (29.18, 16.23, 11.72, 9.38),
        (31.50, 17.38, 12.48, 9.93),
        (33.84, 18.54, 13.24, 10.50),
        (36.19, 19.71, 14.01, 11.07),
        (38.54, 20.88, 14.78, 11.65),
    ),
    ("2sls", 2): (
        (7.03, 4.58, 3.95, 3.63),
        (13.43, 8.18, 6.40, 5.45),
        (16.87, 9.93, 7.54, 6.28),
        (19.45, 11.22, 8.38, 6.89),
        (21.68, 12.33, 9.10, 7.42),
        (23.72, 13.34, 9.77, 7.91),
        (25.64, 14.31, 10.41, 8.39),
        (27.51, 15.24, 11.03, 8.85),
        (29.32, 16.16, 11.65, 9.31),
    ),
    ("liml", 1): (
        (16.38, 8.96, 6.66, 5.53),
        (8.68, 5.33, 4.42, 3.92),
        (6.46, 4.36, 3.69, 3.32),
        (5.44, 3.87, 3.30, 2.98),
        (4.84, 3.56, 3.05, 2.77),
        (4.45, 3.34, 2.87, 2.61),
        (4.18, 3.18, 2.73, 2.49),
        (3.97, 3.04, 2.63, 2.39),
        (3.81, 2.93, 2.54, 2.32),
        (3.68, 2.84, 2.46, 2.25),
    ),
    ("liml", 2): (
        (7.03, 4.58, 3.95, 3.63),
        (5.44, 3.81, 3.32, 3.09),
        (4.72, 3.39, 2.99, 2.79),
        (4.32, 3.13, 2.78, 2.60),
        (4.06, 2.95, 2.63, 2.46),
        (3.90, 2.83, 2.52, 2.35),
        (3.78, 2.73, 2.43, 2.27),
        (3.70, 2.66, 2.36, 2.20),
        (3.64, 2.60, 2.30, 2.14),
    ),
}


def stock_yogo_critical_values(
    model: str,
    nendog: int,
    k2: int,
    fuller: float = 0.0,
) -> dict[str, float]:
    """Return maximal-size cutoffs, leaving inapplicable values unavailable.

    Args:
        model: Either "2sls" or "liml".
        nendog: Number of endogenous regressors.
        k2: Number of excluded instruments.
        fuller: Positive values select a Fuller-adjusted model, for which
            the standard LIML size cutoffs do not apply.
    """
    model = model.lower()
    if model not in ("2sls", "liml"):
        raise ValueError(f"model='{model}' not supported. Use '2sls' or 'liml'.")
    rows = _CRITICAL_VALUES.get((model, nendog), ())
    index = k2 - nendog
    if (model == "liml" and fuller > 0) or not 0 <= index < len(rows):
        return dict.fromkeys(_SIZE, math.nan)
    return dict(zip(_SIZE, rows[index], strict=True))
