"""
Regression Discontinuity (RD) robust local polynomial estimator.

Implements sharp and fuzzy RD estimation,
aligning with Calonico, Cattaneo, and Titiunik (2014a) and
subsequent rdrobust package literature.

This is a clean re-implementation of the core algorithm
(local polynomial WLS + bias correction + robust inference)
using only NumPy/SciPy, adapted to the stataflow ResultSchema.

Supported:
- Sharp RD (deriv=0)
- p (polynomial order for point est.), q (for bias correction)
- Explicit bandwidth h, optional bias bandwidth b
- Automatic bandwidth selectors: mserd, msesum, msetwo, msecomb1, msecomb2,
  cerrd, cersum, certwo, cercomb1, cercomb2
- Covariate adjustment via covs
- Kernels: triangular, epanechnikov, uniform
- VCE: nn (nearest-neighbor), hc0, cluster, nncluster

Explicitly unsupported (hard-rejected by wrapper):
- deriv > 0 (kink designs)
"""

from __future__ import annotations

import math
from numbers import Integral

import numpy as np
import pandas as pd
from scipy import linalg, stats

from stataflow.estimators._vce_utils import compute_cluster_meat
from stataflow.results.result import (
    CoefficientRow,
    DiagnosticsInfo,
    FitInfo,
    ModelInfo,
    ProvenanceInfo,
    RDInfo,
    ResultSchema,
    SampleInfo,
    VarianceInfo,
)


def _kernel_weight(x: np.ndarray, c: float, h: float, kernel: str) -> np.ndarray:
    """Compute kernel weights for local polynomial regression."""
    u = (x - c) / h
    inside = np.abs(u) <= 1.0
    w = np.zeros_like(u, dtype=float)
    k = kernel.lower()
    if k in ("triangular", "tri"):
        w[inside] = 1.0 - np.abs(u[inside])
    elif k in ("epanechnikov", "epa"):
        w[inside] = 0.75 * (1.0 - u[inside] ** 2)
    elif k in ("uniform", "uni"):
        w[inside] = 0.5
    else:
        raise ValueError(f"Unsupported kernel: {kernel}")
    return w


def _wls_poly(y: np.ndarray, x: np.ndarray, c: float, w: np.ndarray, order: int) -> tuple[np.ndarray, np.ndarray]:
    """Return the local coefficients and the linear map from outcomes to coefficients.

    Fit in units of the local radius with QR. The same map gives the bias
    correction and sandwich scores without inverting the normal equations.
    """
    active = w > 0
    offset = x[active] - c
    if np.unique(offset).size <= order:
        raise ValueError(f"Local polynomial order {order} requires at least {order + 1} distinct running values")
    radius = np.max(np.abs(offset)) if order else 1.0
    root = np.sqrt(w[active])
    design = np.vander(offset / radius, order + 1, increasing=True)
    orthogonal, upper = np.linalg.qr(design * root[:, None], mode="reduced")
    if np.linalg.matrix_rank(upper) < order + 1:
        raise ValueError("Local polynomial design matrix is singular within the bandwidth")
    scales = radius ** np.arange(order + 1)
    operator = np.zeros((order + 1, len(x)))
    operator[:, active] = (linalg.solve_triangular(upper, orthogonal.T) * root) / scales[:, None]
    return operator @ y, operator


def _nn_residuals(x: np.ndarray, y: np.ndarray, matches: int = 3) -> np.ndarray:
    """Nearest-neighbor residuals on a sorted sample, including all tied neighbors.

    All outcomes, treatment values and controls on the same side use the
    same neighbors. Work on runs of equal x and expand by whole runs until
    each window contains at least the requested number of other observations.
    """
    n = len(x)
    if n < 2:
        raise ValueError("Nearest-neighbor inference needs at least two observations per side")
    first = np.flatnonzero(np.r_[True, x[1:] != x[:-1]])
    counts = np.diff(np.r_[first, n])
    locations = x[first]
    left = np.arange(len(first))
    right = left.copy()
    size = counts.copy()
    totals = np.add.reduceat(y, first, axis=0, dtype=float)
    window = totals.copy()
    padded = np.r_[-np.inf, locations, np.inf]
    target = min(matches + 1, n)
    active = np.flatnonzero(size < target)
    while active.size:
        distance_left = locations[active] - padded[left[active]]
        distance_right = padded[right[active] + 2] - locations[active]
        # Equidistant runs enter together, even if either alone suffices.
        for indices, edge, step in (
            (active[distance_left <= distance_right], left, -1),
            (active[distance_right <= distance_left], right, 1),
        ):
            edge[indices] += step
            added = edge[indices]
            size[indices] += counts[added]
            window[indices] += totals[added]
        active = active[size[active] < target]

    neighbors = np.repeat(size - 1, counts)
    if y.ndim == 2:
        neighbors = neighbors[:, None]
    other_mean = (np.repeat(window, counts, axis=0) - y) / neighbors
    return np.asarray(np.sqrt(neighbors / (neighbors + 1)) * (y - other_mean))


def _rdrobust_vce_multi(
    s: np.ndarray, RX: np.ndarray, res: np.ndarray, cluster_ids: np.ndarray | None = None
) -> np.ndarray:
    """
    Multi-dimensional sandwich VCE for rdrobust with covariates.

    Aligns with Mata rdrobust_vce() for d > 0:
    M = sum_{i,j} (RX' diag(s_i*s_j*res_i*res_j) RX)

    Parameters
    ----------
    s : np.ndarray, shape (d+1,)
        Linear combination weights (e.g. [1, -gamma_1, -gamma_2, ...]).
    RX : np.ndarray, shape (n, k)
        Coefficient weight matrix transposed to observation order.
    res : np.ndarray, shape (n, d+1)
        Residual matrix [res_y, res_Z1, ...].
    cluster_ids : np.ndarray, shape (n,) or None
        Cluster identifiers. If provided, scores are summed within cluster
        before the outer product (cluster-robust meat).
    """
    if res.ndim == 1:
        res = res[:, None]
    errors = res @ s
    if cluster_ids is None:
        scores = RX * errors[:, None]
        return np.asarray(scores.T @ scores)
    meat, groups = compute_cluster_meat(RX, errors, cluster_ids)
    n, k = RX.shape
    if groups <= 1 or n <= k:
        raise ValueError("RD cluster inference needs at least 2 clusters and positive residual df per side")
    scale = ((n - 1) / (n - k)) * (groups / (groups - 1))
    return np.asarray(scale * meat)


def _rd_kernel(x, cutoff, bandwidth, kernel, weights):
    """Use K(u)/h, including the side-specific scale when pooling controls."""
    local = _kernel_weight(x, cutoff, bandwidth, kernel) / bandwidth
    if weights is not None:
        local *= weights
    return local


def _solve_controls(
    data: np.ndarray,
    residuals: np.ndarray,
    weights: np.ndarray,
    responses: int,
    drop: bool,
    jump: np.ndarray | None = None,
) -> np.ndarray:
    """Regress partialled-out responses on controls and check jump identification."""
    root = np.sqrt(weights)[:, None]
    scale = np.linalg.norm(root * data[:, responses:], axis=0)
    scale[scale == 0] = 1.0
    design = root * residuals[:, responses:] / scale
    u, singular, vt = np.linalg.svd(design, full_matrices=False)
    # Compare against the original column scale. Exact local polynomials
    # leave only floating-point residuals after projecting on the side fits.
    tolerance = np.finfo(float).eps * max(design.shape) * max(1.0, float(singular[0]))
    keep = singular > tolerance
    basis = vt[keep]
    if len(basis) < design.shape[1]:
        if not drop:
            raise ValueError("RD covariates are collinear within the bandwidth and covs_drop=False")
        if jump is not None:
            # A null direction in the residualized controls may be discarded
            # only if it leaves the jump invariant, e.g. duplicate controls.
            contrast = jump / scale
            remainder = contrast - basis.T @ (basis @ contrast)
            if np.linalg.norm(remainder) > tolerance * (1.0 + np.linalg.norm(contrast)):
                raise ValueError("RD jump is not identified: a control is collinear with the cutoff contrast")
    projected = u[:, keep].T @ (root * residuals[:, :responses])
    return np.asarray((basis.T @ (projected / singular[keep, None])) / scale[:, None])


def _rdrobust_bw(
    Y,
    X,
    c,
    o,
    nu,
    o_B,
    h_V,
    h_B,
    scale,
    vce,
    nnmatch,
    kernel,
    covs=None,
    covs_drop_coll=True,
    cluster_ids=None,
    weights=None,
):
    """Compute one side's variance, leading bias, regularization and rate."""

    def local_fit(h, order):
        w = _rd_kernel(X, c, h, kernel, weights)
        keep = w > 0
        x = X[keep]
        if len(x) <= order:
            raise ValueError("Insufficient observations for automatic RD bandwidth selection")
        d = Y[keep, None] if covs is None else np.column_stack((Y[keep], covs[keep]))
        clusters = cluster_ids[keep] if cluster_ids is not None else None
        design = np.vander(x - c, order + 1, increasing=True)
        beta, operator = _wls_poly(d, x, c, w[keep], order)
        return x, d, clusters, design, beta, operator, w[keep]

    def variance(fit, sensitivity, position):
        x, d, clusters, design, beta, operator, _ = fit
        errors = _nn_residuals(x, d, nnmatch) if vce == "nn" else d - design @ beta
        sandwich = _rdrobust_vce_multi(sensitivity, operator.T, errors, clusters)
        return sandwich[position, position]

    pilot = local_fit(h_V, o)
    x, d, _, design, beta, operator, local_weights = pilot
    sensitivity: np.ndarray = np.ones(1)
    if covs is not None:
        gamma = _solve_controls(d, d - design @ beta, local_weights, 1, covs_drop_coll)
        sensitivity = np.append(1.0, -gamma[:, 0])
    pilot_variance = variance(pilot, sensitivity, nu)

    # Coefficient on power o+1 in the higher-order local regression. For
    # q > p+1 this is not the last column of the bias polynomial.
    bias_constant = h_V**nu * (operator[nu] @ (((x - c) / h_V) ** (o + 1)))
    bias_fit = local_fit(h_B, o_B)
    leading = bias_fit[4][o + 1]
    regularizer = 0.0
    if scale > 0:
        regularizer = 3 * bias_constant**2 * variance(bias_fit, sensitivity, o + 1)

    factor = 2 * (o + 1 - nu)
    bias = np.sqrt(factor) * bias_constant * (sensitivity @ leading)
    var = (2 * nu + 1) * h_V ** (2 * nu + 1) * pilot_variance
    return var, bias, scale * factor * regularizer, 1.0 / (2 * o + 3)


def _compute_pilot_bw(X_l, X_r, c, kernel, masspoints, bwcheck):
    """Compute the common pilot and each side's support and bwcheck lower bound."""
    x = np.concatenate([X_l, X_r])
    # Stata summarize, detail averages adjacent values at integer N*p and
    # otherwise uses order statistic ceil(N*p).
    q25, q75 = np.quantile(x, [0.25, 0.75], method="averaged_inverted_cdf")
    spread = min(np.std(x, ddof=1), (q75 - q25) / 1.349)
    kernel_constant = {"epa": 2.34, "uni": 1.843, "tri": 2.576}[kernel[:3].lower()]
    ranges = np.array([c - X_l[0], X_r[-1] - c])
    lower: np.ndarray = np.zeros(2)
    mass = False
    n = len(x)
    if masspoints != "off" or bwcheck:
        left, right = np.unique(X_l)[::-1], np.unique(X_r)
        mass = 1 - min(len(left) / len(X_l), len(right) / len(X_r)) >= 0.2
        if masspoints == "adjust":
            n = len(left) + len(right)
            if mass and bwcheck == 0:
                bwcheck = 10
        if bwcheck:
            lower = np.array([abs(side[min(bwcheck, len(side)) - 1] - c) + 1e-8 for side in (left, right)])
    pilot = max(min(kernel_constant * spread * n ** (-0.2), ranges.max()), lower.max())
    if not np.isfinite(pilot) or pilot <= 0:
        raise ValueError("Insufficient variation in the running variable for automatic bandwidth selection")
    return pilot, ranges, lower, mass


def _rdbwselect(
    sides,
    cutoff,
    p,
    q,
    kernel,
    vce,
    nnmatch,
    covs_drop,
    scaleregul,
    masspoints,
    bwcheck,
    selector,
):
    """Apply just the plug-in branches required by the requested selector."""
    pilot, ranges, lower, mass = _compute_pilot_bw(
        sides[0][1],
        sides[1][1],
        cutoff,
        kernel,
        masspoints,
        bwcheck,
    )

    def components(order, nu, bias_order, windows, scale):
        return [
            _rdrobust_bw(
                y,
                x,
                cutoff,
                order,
                nu,
                bias_order,
                pilot,
                window,
                scale,
                vce,
                nnmatch,
                kernel,
                covs,
                covs_drop,
                clusters,
                weights,
            )
            for (y, x, covs, clusters, weights), window in zip(sides, windows, strict=True)
        ]

    def combine(pair, criterion):
        (vl, bl, rl, rate), (vr, br, rr, _) = pair
        if criterion == "two":
            num = np.array([vl, vr])
            den = np.array([bl**2 + scaleregul * rl, br**2 + scaleregul * rr])
            limit = ranges
        else:
            bias = br - bl if criterion == "rd" else br + bl
            num = np.full(2, vl + vr)
            den = np.full(2, bias**2 + scaleregul * (rl + rr))
            limit = ranges.max()
        # An exactly zero bias denominator selects the support boundary.
        ratio = np.divide(num, den, out=np.full(2, np.inf), where=den != 0)
        if np.any(ratio <= 0) or np.isnan(ratio).any():
            raise ValueError("Insufficient variation for automatic RD bandwidth selection")
        return np.minimum(ratio**rate, limit)

    # The pilot bias fit includes both support endpoints for all kernels.
    initial = components(q + 1, q + 1, q + 2, ranges + 1e-8, 0)

    def three_steps(criterion):
        d = np.maximum(combine(initial, criterion), lower if criterion == "two" else lower.max())
        b = combine(components(q, p + 1, q + 1, d, scaleregul), criterion)
        h = combine(components(p, 0, q, b, scaleregul), criterion)
        return np.concatenate([h, b])

    criterion = selector[3:]
    if criterion == "comb1":
        selected = np.minimum(three_steps("rd"), three_steps("sum"))
    elif criterion == "comb2":
        selected = np.median([three_steps(name) for name in ("rd", "sum", "two")], axis=0)
    else:
        selected = three_steps(criterion)
    if selector.startswith("cer"):
        n = sum(len(x) if groups is None else len(np.unique(groups)) for _, x, _, groups, _ in sides)
        selected[:2] *= n ** (-p / ((3 + p) * (3 + 2 * p)))
    return selected, mass


def _bandwidth_pair(value):
    """Validate explicit scalar or left/right bandwidths without discarding entries."""
    pair = np.asarray(value, dtype=float)
    if pair.ndim == 0:
        pair = np.repeat(pair, 2)
    if pair.shape != (2,) or not np.all(np.isfinite(pair) & (pair > 0)):
        raise ValueError("Each bandwidth must be a finite positive number or a left/right pair")
    return float(pair[0]), float(pair[1])


class RDRobust:
    """
    Sharp and fuzzy regression discontinuity local polynomial estimator.

    Parameters
    ----------
    data : pd.DataFrame
    y : str
        Outcome variable.
    x : str
        Running (forcing) variable.
    c : float, default 0.0
        Cutoff.
    h : float or tuple[float, float] or None
        Main bandwidth(s). If scalar, used on both sides.
        If omitted, use automatic bandwidth selection (default mserd).
    b : float or tuple[float, float] or None
        Bias bandwidth(s). Defaults to h if None.
    p : int, default 1
        Polynomial order for point estimation.
    q : int, default 2
        Polynomial order for bias correction.
    deriv : int, default 0
        Derivative order (only 0 supported in this subset).
    kernel : str, default "triangular"
    vce : str, default "nn"
        Variance estimator: "nn", "hc0", "cluster" or "nncluster".
    nnmatch : int, default 3
        Minimum neighbors for nn VCE.
    level : int, default 95
        Confidence level.
    bwselect : str or None
        Bandwidth selector. Supported: "mserd", "msesum", "msetwo",
        "msecomb1", "msecomb2", "cerrd", "cersum", "certwo",
        "cercomb1", "cercomb2". If h is provided, bwselect is ignored.
    covs : list[str] or str or None
        Covariate variable name(s) for covariate-adjusted RD.
    covs_drop : bool, default True
        Drop collinear covariates.
    scaleregul : float, default 1
        Regularization term scaling for bandwidth selectors.
    """

    # Supported bandwidth selectors
    _VALID_BWSELECT = {
        "mserd",
        "msesum",
        "msetwo",
        "msecomb1",
        "msecomb2",
        "cerrd",
        "cersum",
        "certwo",
        "cercomb1",
        "cercomb2",
    }

    def __init__(
        self,
        data,
        y: str,
        x: str,
        c: float = 0.0,
        h: float | tuple[float, float] | None = None,
        b: float | tuple[float, float] | None = None,
        p: int = 1,
        q: int = 2,
        deriv: int = 0,
        kernel: str = "triangular",
        vce: str = "nn",
        nnmatch: int = 3,
        level: int = 95,
        bwselect: str | None = None,
        covs: list[str] | str | None = None,
        covs_drop: bool = True,
        scaleregul: float = 1.0,
        masspoints: str = "adjust",
        bwcheck: int = 0,
        weights: str | None = None,
        fuzzy: str | None = None,
        sharpbw: bool = False,
        cluster: str | None = None,
    ):
        for name, value in (("p", p), ("q", q), ("deriv", deriv), ("nnmatch", nnmatch), ("bwcheck", bwcheck)):
            if isinstance(value, bool) or not isinstance(value, Integral):
                raise ValueError(f"{name} must be an integer")
        if nnmatch < 1:
            raise ValueError("nnmatch must be positive")
        if bwcheck < 0:
            raise ValueError("bwcheck cannot be negative")
        if masspoints not in {"adjust", "check", "off"}:
            raise ValueError("masspoints must be 'adjust', 'check' or 'off'")
        if not 0 < level < 100:
            raise ValueError("level must be a percentage between 0 and 100")
        if not np.isfinite(c):
            raise ValueError("The RD cutoff must be finite")
        if not np.isfinite(scaleregul) or scaleregul < 0:
            raise ValueError("scaleregul must be nonnegative and finite")
        if not isinstance(covs_drop, (bool, np.bool_)):
            raise ValueError("covs_drop must be a boolean")
        if not isinstance(sharpbw, (bool, np.bool_)) or (sharpbw and fuzzy is None):
            raise ValueError("sharpbw must be a boolean and requires a fuzzy treatment")
        if kernel.lower() not in ("tri", "triangular", "epa", "epanechnikov", "uni", "uniform"):
            raise ValueError(f"Unsupported kernel: {kernel}")
        if b is not None and h is None:
            raise ValueError("An explicit bias bandwidth b requires an explicit main bandwidth h")
        self.data = data.copy()
        self.y_var = y
        self.x_var = x
        self.c = float(c)
        self.p = int(p)
        self.q = int(q)
        self.deriv = int(deriv)
        self.kernel = kernel
        self.vce = vce.lower()
        self.nnmatch = int(nnmatch)
        self.level = float(level)
        self.bwselect = bwselect.lower() if bwselect is not None else "mserd"
        self.covs = covs
        self.covs_drop = bool(covs_drop)
        self.scaleregul = float(scaleregul)
        self.masspoints = masspoints
        self.bwcheck = int(bwcheck)
        self.weights = weights
        self.fuzzy = fuzzy
        self.sharpbw = bool(sharpbw)
        self.cluster = cluster

        if self.deriv != 0:
            raise NotImplementedError("Only deriv=0 (sharp RD) is supported in this subset.")
        if self.p < 0 or self.q <= self.p:
            raise ValueError("Require 0 <= p < q.")
        if self.vce not in ("nn", "hc0", "cluster", "nncluster"):
            raise NotImplementedError("Only vce='nn', 'hc0', 'cluster', and 'nncluster' are supported in this subset.")
        if self.bwselect not in self._VALID_BWSELECT:
            raise NotImplementedError(
                f"bwselect='{self.bwselect}' is not supported. "
                f"Supported: {sorted(self._VALID_BWSELECT)} or provide h explicitly."
            )
        if self.cluster is not None and self.vce not in ("cluster", "nncluster"):
            raise ValueError("cluster variable requires vce='cluster' or vce='nncluster'.")
        if self.vce in ("cluster", "nncluster") and self.cluster is None:
            raise ValueError("vce='cluster' or vce='nncluster' requires a cluster variable.")

        # Bandwidth parsing (may be None if bwselect is used)
        self._manual_bandwidth = h is not None
        if self._manual_bandwidth:
            self.h_l, self.h_r = _bandwidth_pair(h)
            self.b_l, self.b_r = _bandwidth_pair(b) if b is not None else (self.h_l, self.h_r)
        else:
            self.h_l = self.h_r = self.b_l = self.b_r = None

    def fit(self) -> ResultSchema:
        # Covariate extraction and missing-value handling
        cov_names = []
        if self.covs is not None:
            if isinstance(self.covs, str):
                cov_names = [self.covs]
            else:
                cov_names = list(self.covs)
            cols = [self.y_var, self.x_var] + cov_names
        else:
            cols = [self.y_var, self.x_var]

        if self.fuzzy is not None:
            cols.append(self.fuzzy)
        if self.weights is not None:
            cols.append(self.weights)
        if self.cluster is not None:
            cols.append(self.cluster)

        frame = self.data[list(dict.fromkeys(cols))]
        valid = frame.notna().all(axis=1)
        if self.weights is not None:
            valid &= frame[self.weights] > 0
        sample_mask = valid.to_numpy(dtype=bool).tolist()
        n_input = len(frame)
        df = frame.loc[valid]
        nobs = len(df)
        if not nobs:
            raise ValueError("No observations remain after screening RD inputs and weights")
        y = df[self.y_var].to_numpy(dtype=float)
        x = df[self.x_var].to_numpy(dtype=float)
        covs_all = df[cov_names].to_numpy(dtype=float) if cov_names else None
        T_all = df[self.fuzzy].to_numpy(dtype=float) if self.fuzzy is not None else None
        C_all = pd.factorize(df[self.cluster])[0] if self.cluster is not None else None
        fw = None
        if self.weights is not None:
            fw = df[self.weights].to_numpy(dtype=float)
        if any(a is not None and not np.isfinite(a).all() for a in (y, x, covs_all, T_all, fw)):
            raise ValueError("RD inputs and weights must be finite")

        if self.c <= np.min(x) or self.c >= np.max(x):
            raise ValueError("Cutoff c must lie strictly within the range of the running variable.")

        # Sort by running variable
        order = np.argsort(x, kind="stable")
        x = x[order]
        y = y[order]
        if covs_all is not None:
            covs_all = covs_all[order, :]
        if fw is not None:
            fw = fw[order]
        if T_all is not None:
            T_all = T_all[order]
        if C_all is not None:
            C_all = C_all[order]

        left_mask = x < self.c
        right_mask = ~left_mask

        X_l = x[left_mask]
        X_r = x[right_mask]
        Y_l = y[left_mask]
        Y_r = y[right_mask]

        N_l = len(X_l)
        N_r = len(Y_r)

        if N_l < self.p + 1 or N_r < self.p + 1:
            raise ValueError(
                "Not enough observations on at least one side of the cutoff for the chosen polynomial order."
            )

        if covs_all is not None:
            covs_l = covs_all[left_mask, :]
            covs_r = covs_all[right_mask, :]
        else:
            covs_l = covs_r = None

        T_l = T_all[left_mask] if T_all is not None else None
        T_r = T_all[right_mask] if T_all is not None else None

        C_l = C_all[left_mask] if C_all is not None else None
        C_r = C_all[right_mask] if C_all is not None else None

        # Perfect compliance detection
        perf_comp = False
        if T_l is not None and T_r is not None:
            perf_comp = np.ptp(T_l) == 0 or np.ptp(T_r) == 0

        fw_l = fw[left_mask] if fw is not None else None
        fw_r = fw[right_mask] if fw is not None else None

        # Automatic bandwidth selection
        warnings: list[str] = []
        small_sample = nobs < 20
        if small_sample:
            # The ado forces a common within-side range even for manual h.
            span = float(max(np.ptp(X_l), np.ptp(X_r)))
            if span <= 0:
                raise ValueError("Insufficient within-side variation to choose a bandwidth")
            self.h_l = self.h_r = self.b_l = self.b_r = span
            warnings.append("Fewer than 20 observations: rdrobust uses the maximum within-side range for h and b.")
        elif not self._manual_bandwidth:
            # Fuzzy RD: use sharp bandwidth selection unless user provided h
            use_sharpbw = (self.fuzzy is not None) and (self.sharpbw or perf_comp)
            if self.fuzzy is not None and not use_sharpbw:
                raise NotImplementedError(
                    "Fuzzy RD automatic bandwidth selection without sharpbw is not yet supported. "
                    "Please provide h explicitly or set sharpbw=True."
                )
            # Full-sample cluster counts for CER scaling in bandwidth selection
            sides = (
                (Y_l, X_l, covs_l, C_l, fw_l),
                (Y_r, X_r, covs_r, C_r, fw_r),
            )
            selected, masspoints_found = _rdbwselect(
                sides,
                self.c,
                self.p,
                self.q,
                self.kernel,
                "nn" if self.vce in ("nn", "nncluster") else "hc0",
                self.nnmatch,
                self.covs_drop,
                self.scaleregul,
                self.masspoints,
                self.bwcheck,
                self.bwselect,
            )
            self.h_l, self.h_r, self.b_l, self.b_r = map(float, selected)
            if masspoints_found and self.masspoints != "off":
                warnings.append(f"Mass points detected in the running variable (masspoints={self.masspoints})")

        w_h_l = _rd_kernel(X_l, self.c, self.h_l, self.kernel, fw_l)
        w_h_r = _rd_kernel(X_r, self.c, self.h_r, self.kernel, fw_r)
        w_b_l = _rd_kernel(X_l, self.c, self.b_l, self.kernel, fw_l)
        w_b_r = _rd_kernel(X_r, self.c, self.b_r, self.kernel, fw_r)

        N_h_l = int(np.sum(w_h_l > 0))
        N_h_r = int(np.sum(w_h_r > 0))
        N_b_l = int(np.sum(w_b_l > 0))
        N_b_r = int(np.sum(w_b_r > 0))
        if min(N_h_l, N_h_r) < self.p + 1 or min(N_b_l, N_b_r) < self.q + 1:
            raise ValueError("Insufficient observations within the RD bandwidths for the specified polynomial orders")
        if C_l is not None and C_r is not None:
            # The union of h and b may include groups with zero weight in one
            # of the two fits. Check each positive-weight window separately.
            for groups, w_h, w_b in ((C_l, w_h_l, w_b_l), (C_r, w_h_r, w_b_r)):
                if any(np.unique(groups[w > 0]).size < 2 for w in (w_h, w_b)):
                    raise ValueError(
                        "RD needs at least 2 active clusters per side in both the main and bias bandwidths"
                    )
        if T_l is not None and T_r is not None:
            treatment = np.concatenate([T_l[w_h_l > 0], T_r[w_h_r > 0]])
            if np.ptp(treatment) == 0:
                raise ValueError("Fuzzy RD first stage is unidentified: treatment is constant within the bandwidth")
        if N_h_l < 10 or N_h_r < 10 or N_b_l < 10 or N_b_r < 10:
            warnings.append("Estimates might be unreliable due to low number of effective observations.")

        ind_l = w_b_l > 0
        ind_r = w_b_r > 0
        if self.h_l > self.b_l:
            ind_l = w_h_l > 0
        if self.h_r > self.b_r:
            ind_r = w_h_r > 0

        eX_l = X_l[ind_l]
        eX_r = X_r[ind_r]
        eY_l = Y_l[ind_l]
        eY_r = Y_r[ind_r]
        W_h_l = w_h_l[ind_l]
        W_h_r = w_h_r[ind_r]
        W_b_l = w_b_l[ind_l]
        W_b_r = w_b_r[ind_r]

        if covs_all is not None:
            eZ_l = covs_l[ind_l, :]
            eZ_r = covs_r[ind_r, :]
        else:
            eZ_l = eZ_r = None

        eN_l = len(eX_l)
        eN_r = len(eX_r)

        # Effective cluster arrays and counts (post-bandwidth restriction)
        eC_l = C_l[ind_l] if C_l is not None else None
        eC_r = C_r[ind_r] if C_r is not None else None

        # Design matrices
        R_q_l = np.zeros((eN_l, self.q + 1), dtype=float)
        R_q_r = np.zeros((eN_r, self.q + 1), dtype=float)
        for j in range(self.q + 1):
            R_q_l[:, j] = (eX_l - self.c) ** j
            R_q_r[:, j] = (eX_r - self.c) ** j
        R_p_l = R_q_l[:, : self.p + 1]
        R_p_r = R_q_r[:, : self.p + 1]

        # Multi-column WLS: construct D with [Y, T, Z] ordering
        has_fuzzy = T_l is not None
        if T_l is not None and T_r is not None:
            D_l = np.column_stack((eY_l, T_l[ind_l]))
            D_r = np.column_stack((eY_r, T_r[ind_r]))
            if eZ_l is not None:
                D_l = np.column_stack((D_l, eZ_l))
                D_r = np.column_stack((D_r, eZ_r))
        else:
            if eZ_l is not None:
                D_l = np.column_stack((eY_l, eZ_l))
                D_r = np.column_stack((eY_r, eZ_r))
            else:
                D_l = eY_l[:, None]
                D_r = eY_r[:, None]

        beta_p_l, op_p_l = _wls_poly(D_l, eX_l, self.c, W_h_l, self.p)
        beta_p_r, op_p_r = _wls_poly(D_r, eX_r, self.c, W_h_r, self.p)
        beta_q_l, op_q_l = _wls_poly(D_l, eX_l, self.c, W_b_l, self.q)
        beta_q_r, op_q_r = _wls_poly(D_r, eX_r, self.c, W_b_r, self.q)

        # Pooled controls adjust both estimates. Each D has columns [Y, optional T, controls].
        responses = 2 if has_fuzzy else 1
        sensitivity = np.eye(responses, D_l.shape[1])
        if eZ_l is not None:
            gamma = _solve_controls(
                np.vstack([D_l, D_r]),
                np.vstack([D_l - R_p_l @ beta_p_l, D_r - R_p_r @ beta_p_r]),
                np.concatenate([W_h_l, W_h_r]),
                responses,
                self.covs_drop,
                jump=beta_p_r[0, responses:] - beta_p_l[0, responses:],
            )
            sensitivity[:, responses:] = -gamma.T

        # Applying the main-fit map to the leading omitted power gives the
        # bias contribution per unit of its coefficient from the q fit.
        power = self.p + 1
        moment_l = op_p_l @ ((eX_l - self.c) ** power)
        moment_r = op_p_r @ ((eX_r - self.c) ** power)
        op_bc_l = op_p_l - np.outer(moment_l, op_q_l[power])
        op_bc_r = op_p_r - np.outer(moment_r, op_q_r[power])
        beta_bc_l = beta_p_l - np.outer(moment_l, beta_q_l[power])
        beta_bc_r = beta_p_r - np.outer(moment_r, beta_q_r[power])

        # In fuzzy designs e(tau_cl_l/r) and e(tau_bc_l/r) report the
        # reduced-form limits, while e(bias_l/r) use the ratio gradient.
        deriv = self.deriv
        left = sensitivity @ beta_p_l[deriv]
        right = sensitivity @ beta_p_r[deriv]
        left_bc = sensitivity @ beta_bc_l[deriv]
        right_bc = sensitivity @ beta_bc_r[deriv]
        jump = right - left
        corrected = right_bc - left_bc
        tau_T_cl = tau_T_bc = np.nan
        if has_fuzzy:
            tau_T_cl, tau_T_bc = jump[1], corrected[1]
            # Scale the roundoff bound by the actual contrast, including
            # extrapolation leverage and any adjusted treatment controls.
            scale = np.abs(op_p_l[deriv]) @ (np.abs(D_l) @ np.abs(sensitivity[1]))
            scale += np.abs(op_p_r[deriv]) @ (np.abs(D_r) @ np.abs(sensitivity[1]))
            if not np.isfinite(tau_T_cl) or abs(tau_T_cl) <= 32 * np.finfo(float).eps * scale:
                raise ValueError("Fuzzy RD first stage is numerically zero at the cutoff")
            tau_cl = jump[0] / tau_T_cl
            gradient = np.array([1.0, -tau_cl]) / tau_T_cl
            tau_bc = tau_cl - gradient @ (jump - corrected)
        else:
            tau_cl, tau_bc = jump[0], corrected[0]
            gradient = np.ones(1)
        bias_l = gradient @ (left - left_bc)
        bias_r = gradient @ (right - right_bc)
        vce_s = gradient @ sensitivity

        if self.vce in ("nn", "nncluster"):
            res_h_l = res_b_l = _nn_residuals(eX_l, D_l, self.nnmatch)
            res_h_r = res_b_r = _nn_residuals(eX_r, D_r, self.nnmatch)
        else:
            res_h_l = D_l - R_p_l @ beta_p_l
            res_h_r = D_r - R_p_r @ beta_p_r
            res_b_l = D_l - R_q_l @ beta_q_l
            res_b_r = D_r - R_q_r @ beta_q_r

        def variance(sensitivity: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
            conventional = _rdrobust_vce_multi(sensitivity, op_p_l.T, res_h_l, eC_l)
            conventional += _rdrobust_vce_multi(sensitivity, op_p_r.T, res_h_r, eC_r)
            robust = _rdrobust_vce_multi(sensitivity, op_bc_l.T, res_b_l, eC_l)
            robust += _rdrobust_vce_multi(sensitivity, op_bc_r.T, res_b_r, eC_r)
            return conventional, robust

        V_cl, V_rb = variance(vce_s)
        first_stage_se = None
        first_stage_robust_se = None
        if has_fuzzy:
            first_cl, first_rb = variance(sensitivity[1])
            first_stage_se = math.sqrt(first_cl[deriv, deriv])
            first_stage_robust_se = math.sqrt(first_rb[deriv, deriv])

        V_tau_cl = V_cl[deriv, deriv]
        V_tau_rb = V_rb[deriv, deriv]
        se_tau_cl = math.sqrt(V_tau_cl)
        se_tau_rb = math.sqrt(V_tau_rb)

        # Inference
        quant = -stats.norm.ppf(abs((1 - self.level / 100) / 2))

        methods = ["Conventional", "Bias-Corrected", "Robust"]
        coefs = [tau_cl, tau_bc, tau_bc]
        ses = [se_tau_cl, se_tau_cl, se_tau_rb]

        coefficients = []
        for name, beta, se in zip(methods, coefs, ses, strict=True):
            t_stat = beta / se if se > 0 else np.nan
            pv = 2.0 * stats.norm.cdf(-abs(t_stat)) if se > 0 else np.nan
            ci_low = beta - quant * se
            ci_high = beta + quant * se
            coefficients.append(
                CoefficientRow(
                    name=name,
                    beta=beta,
                    std_err=se,
                    t_stat=t_stat,
                    p_value=pv,
                    ci_low=ci_low,
                    ci_high=ci_high,
                )
            )

        result = ResultSchema(
            model=ModelInfo(
                family_metadata={"confidence_level": self.level, "weights": self.weights},
                cluster_var=self.cluster,
                command="rdrobust",
                estimator_family="rd",
                dependent_variable=self.y_var,
                regressors=[self.x_var],
                estimator_name="Robust local polynomial RD",
                vcetype=self.vce,
                has_constant=True,
            ),
            sample=SampleInfo(
                nobs=nobs,
                n_input_rows=n_input,
                sample_mask=sample_mask,
            ),
            fit=FitInfo(
                df_model=float(2 * (self.p + 1)),
                df_resid=float(nobs - 2 * (self.p + 1)),
            ),
            coefficients=coefficients,
            variance=VarianceInfo(
                row_names=[c.name for c in coefficients],
                values=[
                    [V_tau_cl, 0.0, 0.0],
                    [0.0, V_tau_cl, 0.0],
                    [0.0, 0.0, V_tau_rb],
                ],
            ),
            diagnostics=DiagnosticsInfo(
                warnings=warnings,
            ),
            rd=RDInfo(
                cutoff=self.c,
                running_variable=self.x_var,
                outcome_variable=self.y_var,
                kernel=self.kernel,
                bwselect="Manual" if self._manual_bandwidth or small_sample else self.bwselect,
                p=self.p,
                q=self.q,
                n_left=N_l,
                n_right=N_r,
                n_eff_left=N_h_l,
                n_eff_right=N_h_r,
                h_left=self.h_l,
                h_right=self.h_r,
                b_left=self.b_l,
                b_right=self.b_r,
                treatment_variable=self.fuzzy,
                first_stage=float(tau_T_cl) if has_fuzzy else None,
                first_stage_bc=float(tau_T_bc) if has_fuzzy else None,
                first_stage_se=first_stage_se,
                first_stage_robust_se=first_stage_robust_se,
            ),
            provenance=ProvenanceInfo(
                source="python",
                stata_version_target="17",
                stata_command="rdrobust",
            ),
        )

        result._rd_extras = {
            "N_l": N_l,
            "N_r": N_r,
            "N_h_l": N_h_l,
            "N_h_r": N_h_r,
            "N_b_l": N_b_l,
            "N_b_r": N_b_r,
            "c": self.c,
            "p": self.p,
            "q": self.q,
            "h_l": self.h_l,
            "h_r": self.h_r,
            "b_l": self.b_l,
            "b_r": self.b_r,
            "tau_cl": tau_cl,
            "tau_bc": tau_bc,
            "tau_T_cl": tau_T_cl,
            "tau_T_bc": tau_T_bc,
            "se_tau_T_cl": first_stage_se,
            "se_tau_T_rb": first_stage_robust_se,
            "se_tau_cl": se_tau_cl,
            "se_tau_rb": se_tau_rb,
            "tau_cl_l": left[0],
            "tau_cl_r": right[0],
            "tau_bc_l": left_bc[0],
            "tau_bc_r": right_bc[0],
            "bias_l": bias_l,
            "bias_r": bias_r,
            "kernel": self.kernel,
            "vce": self.vce,
            "level": self.level,
        }

        if has_fuzzy:
            result._rd_extras.update(
                {
                    "tau_T_cl_l": left[1],
                    "tau_T_cl_r": right[1],
                    "tau_T_bc_l": left_bc[1],
                    "tau_T_bc_r": right_bc[1],
                }
            )
        result.validate()
        return result
