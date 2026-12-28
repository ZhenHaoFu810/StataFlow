"""Inference shared by Stata 17 ivregress 2sls and absorbed IV estimators."""

from __future__ import annotations

import numpy as np
from scipy.linalg import null_space
from scipy.linalg.lapack import dpstrf
from scipy.stats import chi2, f

from stataflow.estimators._stock_yogo import stock_yogo_critical_values
from stataflow.estimators._vce_utils import cluster_intersection, compute_cluster_meat
from stataflow.results.result import IVInfo


def iv_projection(
    X: np.ndarray, Z: np.ndarray
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Project unit-length columns and reject numerical noise masquerading as a first stage."""
    x_scale = np.linalg.norm(X, axis=0)
    z_scale = np.linalg.norm(Z, axis=0)
    if np.any(x_scale == 0) or np.any(z_scale == 0):
        raise ValueError("Underidentified: zero regressor or instrument column.")
    X = X / x_scale
    Z = Z / z_scale
    pi, _, rank, _ = np.linalg.lstsq(Z, X, rcond=None)
    if rank < Z.shape[1]:
        raise ValueError("Underidentified: instrument matrix is rank deficient.")
    projected = Z @ pi
    # The comparison scale is the original unit-length design, even when
    # every projected regressor is orthogonal to the instrument space.
    if np.linalg.matrix_rank(projected, tol=np.finfo(float).eps * max(X.shape)) < X.shape[1]:
        raise ValueError("Underidentified: the first-stage projection lacks independent variation.")
    return X, Z, projected, pi, x_scale, z_scale


def positive_pivots(covariance: np.ndarray) -> np.ndarray:
    """Select positive independent restrictions, as in Mata invsym."""
    diagonal = np.diag(covariance)
    if np.all(diagonal > 0):
        scales = np.sqrt(diagonal)
        correlation = covariance / np.outer(scales, scales)
        roots = np.linalg.eigvalsh(correlation)
        if roots[0] > np.finfo(float).eps * len(roots) * roots[-1]:
            return np.arange(len(roots))
    # Two-way inclusion-exclusion can yield an indefinite score covariance.
    # For singular or indefinite blocks Stata retains positive diagonal pivots.
    _, order, rank, _ = dpstrf(covariance, lower=1)
    return np.asarray(order[:rank] - 1)


def wald_statistic(coefficients: np.ndarray, covariance: np.ndarray) -> tuple[float | None, int]:
    """Test a block of coefficients, retaining independent restrictions if singular."""
    keep = positive_pivots(covariance)
    rank = len(keep)
    if rank == 0:
        return None, 0
    if rank < len(coefficients):
        # With few clusters, Stata drops redundant restrictions. A generalized
        # inverse applied to the full coefficient vector tests a different null.
        coefficients = coefficients[keep]
        covariance = covariance[np.ix_(keep, keep)]
    scale = np.sqrt(np.diag(covariance))
    standardized = coefficients / scale
    correlation = covariance / np.outer(scale, scale)
    return float(standardized @ np.linalg.solve(correlation, standardized)), rank


def moment_meat(Z: np.ndarray, errors: np.ndarray, clusters: list[np.ndarray]) -> np.ndarray:
    """Return the unscaled sum of outer products of IV scores."""
    if not clusters:
        scores = Z * errors[:, None]
        return np.asarray(scores.T @ scores)
    meat, _ = compute_cluster_meat(Z, errors, clusters[0])
    if len(clusters) == 2:
        pairs = cluster_intersection(clusters[0], clusters[1])
        meat += compute_cluster_meat(Z, errors, clusters[1])[0]
        meat -= compute_cluster_meat(Z, errors, pairs)[0]
    return meat


def weak_instrument_diagnostics(
    X: np.ndarray,
    Z: np.ndarray,
    p: int,
    q: int,
    *,
    vce: str,
    clusters: list[np.ndarray],
    cluster_count: int | None,
    effective_k: int,
    estimator: str,
    fuller: float,
    warnings: list[str],
) -> dict[str, float]:
    """Compute full-rank LM and Wald tests after partialling out controls.

    The ranktest SVD reduces the full-rank null to the least correlated
    endogenous direction and its q - p + 1 instrument directions. Project
    before forming the sandwich to avoid an (n, p * q) array of scores.
    """
    if not p or q < p:
        return {}
    n = len(X)
    controls = Z[:, q:]
    variables = np.column_stack((X[:, :p], Z[:, :q]))
    if controls.shape[1]:
        variables -= controls @ np.linalg.lstsq(controls, variables, rcond=None)[0]
    x, z = variables[:, :p], variables[:, p:]
    if p == 1:
        direction = x[:, 0]
        instruments = z
        residuals = direction - z @ np.linalg.lstsq(z, direction, rcond=None)[0]
    else:
        qx = np.linalg.qr(x, mode="reduced")[0]
        qz = np.linalg.qr(z, mode="reduced")[0]
        left, _, right = np.linalg.svd(qz.T @ qx)
        direction = qx @ right[-1]
        instruments = qz @ left[:, p - 1 :]
        residuals = direction - qz @ (qz.T @ direction)

    df_r = n - effective_k
    if vce == "ols":
        explained = direction - residuals
        ss = float(explained @ explained)
        rss = float(residuals @ residuals)
        lm = n * ss / (ss + rss) if ss + rss > 0 else np.nan
        weak_f = df_r * ss / (q * rss) if rss > 0 else np.nan
    else:
        score = instruments.T @ direction
        lm_stat, lm_rank = wald_statistic(score, moment_meat(instruments, direction, clusters))
        wald, wald_rank = wald_statistic(score, moment_meat(instruments, residuals, clusters))
        if min(lm_rank, wald_rank) < len(score):
            warnings.append(
                "The identification tests use reduced restrictions because the score covariance "
                "does not have full positive rank."
            )
        lm = lm_stat if lm_stat is not None else np.nan
        scale = df_r / n
        if cluster_count is not None:
            scale = df_r / (n - 1) * (cluster_count - 1) / cluster_count
        weak_f = wald * scale / q if wald is not None else np.nan

    sy = stock_yogo_critical_values(model="liml" if estimator == "liml" else "2sls", nendog=p, k2=q, fuller=fuller)
    df = q - p + 1
    return {
        "idstat": lm,
        "iddf": df,
        "idp": float(chi2.sf(lm, df)),
        "widstat": weak_f,
        "sy_10pct": sy["10%"],
        "sy_15pct": sy["15%"],
        "sy_20pct": sy["20%"],
        "sy_25pct": sy["25%"],
    }


def first_stage_diagnostics(
    X: np.ndarray,
    Z: np.ndarray,
    projected: np.ndarray,
    pi: np.ndarray,
    endog_names: list[str],
    *,
    constant: bool,
    vce: str,
    clusters: list[np.ndarray],
    effective_k: int | None = None,
    cluster_count: int | None = None,
    instrument_scales: np.ndarray | None = None,
) -> dict[str, dict]:
    """Return estat firststage diagnostics on the retained estimation sample.

    X starts with the endogenous variables and Z with the excluded instruments.
    Their remaining columns are the same included exogenous variables.
    """
    n, k = Z.shape
    p = len(endog_names)
    q = k - (X.shape[1] - p)
    if p == 0 or q <= 0:
        return {}
    endog = X[:, :p]
    controls = Z[:, q:]
    restricted = endog
    if controls.shape[1]:
        restricted = endog - controls @ np.linalg.lstsq(controls, endog, rcond=None)[0]
    bread = np.linalg.inv(Z.T @ Z)
    shea = None
    if p > 1:
        # By partialling out the other regressors in both designs, Shea's
        # R-squared is the ratio of fitted to actual residual sums of squares.
        shea = np.diag(np.linalg.inv(X.T @ X)) / np.diag(np.linalg.inv(projected.T @ projected))

    stages = {}
    for i, name in enumerate(endog_names):
        x = endog[:, i]
        residual = x - projected[:, i]
        rss = float(residual @ residual)
        tss = float(np.sum((x - x.mean()) ** 2)) if constant else 0.0
        restricted_rss = float(restricted[:, i] @ restricted[:, i])
        partial = 1 - rss / restricted_rss if restricted_rss > 0 else None
        df_r = n - (k if effective_k is None else effective_k)
        df = q
        statistic = pvalue = None
        if df_r > 0 and rss > 0:
            # The first-stage F uses regress's finite-sample correction, even
            # though the structural equation reports asymptotic z statistics.
            if clusters:
                count = cluster_count if cluster_count is not None else len(np.unique(clusters[0]))
                cov = moment_meat(Z @ bread, residual, clusters) * ((n - 1) / df_r) * (count / (count - 1))
                df_r = count - 1
            elif vce == "robust":
                cov = moment_meat(Z @ bread, residual, clusters) * (n / df_r)
            else:
                cov = bread * (rss / df_r)
            slopes, block = pi[:q, i], cov[:q, :q]
            if instrument_scales is not None:
                # Restore original instrument units for the pivot order of
                # the built-in test when some restrictions are redundant.
                scales = instrument_scales[:q]
                slopes = slopes / scales
                block = block / np.outer(scales, scales)
            wald, rank = wald_statistic(slopes, block)
            if effective_k is not None and rank < q:
                # ivreghdfe uses cholsolve for e(first), which leaves the
                # statistic missing when the restriction block is not PD.
                wald = None
            else:
                df = rank
            if wald is not None:
                statistic = wald / df
                pvalue = float(f.sf(statistic, df, df_r))
        stages[name] = {
            "r2": 1 - rss / tss if tss > 0 else None,
            "partial_r2": partial,
            "shea_r2": float(shea[i]) if shea is not None else partial,
            "f_stat": statistic,
            "f_pvalue": pvalue,
            "df": df,
            "df_r": df_r,
        }
    return stages


def overidentification_test(
    iv: IVInfo,
    warnings: list[str],
    vce: str,
    Z: np.ndarray,
    ztx: np.ndarray,
    residuals: np.ndarray,
) -> None:
    """Populate the available Stata 17 estat overid tests after 2SLS."""
    n, k_z = Z.shape
    df = k_z - ztx.shape[1]
    if df <= 0:
        return
    if vce == "cluster":
        warnings.append("Stata 17 estat overid is unavailable after cluster-robust 2SLS (r(498)).")
        return
    rss = float(residuals @ residuals)
    if rss <= 0:
        return
    if vce == "ols":
        # Sargan's n * R-squared from the auxiliary residual regression.
        zu = Z.T @ residuals
        stat = float(n * (zu @ np.linalg.solve(Z.T @ Z, zu)) / rss)
        iv.overidentification_label = "Sargan"
        if stat < n and k_z < n:
            iv.basmann_stat = stat * (n - k_z) / (n - stat)
            iv.basmann_pvalue = float(chi2.sf(iv.basmann_stat, df))
    else:
        # Wooldridge's score test. Z times a basis for null(X'Z) spans the
        # excluded instruments after partialling out the fitted regressors.
        # Regress ones on the residual-weighted basis without a constant.
        scores = (Z @ null_space(ztx.T)) * residuals[:, None]
        coef, _, rank, _ = np.linalg.lstsq(scores, np.ones(n), rcond=None)
        if rank != df or scores.shape[1] != df:
            warnings.append("Robust score test unavailable because the residual-weighted instruments lack rank.")
            return
        fitted = scores @ coef
        stat = float(fitted @ fitted)
        iv.overidentification_label = "Robust score"
    iv.overidentification_stat = stat
    iv.overidentification_df = df
    iv.overidentification_pvalue = float(chi2.sf(stat, df))
