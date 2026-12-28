"""OLS with Stata 17 regress inference and analytic-weight conventions."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pandas as pd
from scipy.stats import f as f_dist
from scipy.stats import t as t_dist

from stataflow.estimators._sample import estimation_frame, normalize_aweights, numeric_weights
from stataflow.estimators._vce_utils import (
    cluster_intersection,
    compute_cluster_meat,
    detect_collinear_columns,
    fix_psd,
)
from stataflow.results.result import (
    CoefficientRow,
    DiagnosticsInfo,
    FitInfo,
    ModelInfo,
    ProvenanceInfo,
    ResultSchema,
    SampleInfo,
    VarianceInfo,
)


def _cluster_covariance(
    basis: np.ndarray,
    errors: np.ndarray,
    clusters: list[np.ndarray],
) -> tuple[np.ndarray, int]:
    """Accumulate QR score sums with regress's per-dimension finite-sample factors."""
    n, k = basis.shape
    pieces = []
    counts = []
    if len(clusters) == 2:
        clusters = [*clusters, cluster_intersection(*clusters)]
    for group in clusters:
        meat, count = compute_cluster_meat(basis, errors, group)
        if count < 2:
            raise ValueError(f"cluster-robust VCE requires at least 2 clusters per dimension, found {count}")
        counts.append(count)
        pieces.append(meat * (count / (count - 1)))
    covariance = pieces[0]
    if len(pieces) == 3:
        covariance += pieces[1] - pieces[2]
    if n > k:
        covariance *= (n - 1) / (n - k)
    return covariance, min(counts)


def _joint_f(
    beta: np.ndarray,
    covariance: np.ndarray,
    *,
    nslopes: int,
    df_resid: int,
    rank: int,
    robust: bool,
    rss: float,
    mss: float,
    error_df: int,
) -> tuple[float | None, float | None]:
    """Compute the model F test with the degrees of freedom saved by regress."""
    if nslopes == 0:
        return 0.0, None
    if rss == 0 or error_df <= 0:
        return None, None
    if robust:
        # regress omits e(F) if the full coefficient covariance loses rank,
        # even when a separate test of some slopes is still estimable.
        if rank < len(beta):
            return None, None
        block = covariance[:nslopes, :nslopes]
        se = np.sqrt(np.diag(block))
        t = beta[:nslopes] / se
        correlation = block / np.outer(se, se)
        statistic = float(t @ np.linalg.solve(correlation, t)) / nslopes
    else:
        # Two-way clustering retains the conventional OLS model F, while
        # coefficient inference uses the smaller cluster count minus one.
        statistic = (mss / nslopes) / (rss / error_df)
    return statistic, float(f_dist.sf(statistic, nslopes, df_resid))


class OLS:
    """Fit ordinary or analytically weighted least squares.

    Args:
        data: Input observations.
        y: Dependent variable name.
        x: Regressor names, excluding the intercept.
        add_constant: Include a constant after the slope coefficients.
        weights: Positional analytic weights with one entry per input row.
        weight_type: Set to "aweight" when supplying weights.
        missing: Only listwise deletion ("drop") is supported.
    """

    def __init__(
        self,
        data: pd.DataFrame,
        y: str,
        x: list[str],
        add_constant: bool = True,
        weights=None,
        weight_type: str | None = None,
        missing: str = "drop",
    ) -> None:
        self.data = data
        self.y = y
        self.x = list(x)
        self.add_constant = add_constant
        self.weights = weights
        self.weight_type = weight_type
        self.missing = missing
        self._is_fitted = False
        self._design_matrix: np.ndarray
        self._dep_var: np.ndarray
        self._sample_mask: np.ndarray
        self._coef_names: list[str]
        self._collinear_dropped: list[str]
        self._weights: np.ndarray | None = None
        self._beta: np.ndarray
        self._cov_beta: np.ndarray
        self._result: ResultSchema
        self._residuals: np.ndarray

    def _prepare_data(self, clusters: list[str]) -> tuple[np.ndarray, np.ndarray, list[np.ndarray]]:
        """Select the joint estimation sample, then normalize its positive weights."""
        if self.missing != "drop":
            raise ValueError(f"missing='{self.missing}' not supported")
        if self.weight_type not in (None, "aweight"):
            raise ValueError(f"weight_type='{self.weight_type}' not supported. Use 'aweight'.")
        if self.weights is not None and self.weight_type is None:
            raise ValueError("Set weight_type='aweight' when supplying weights.")
        if self.weight_type is not None and self.weights is None:
            raise ValueError("weights must be provided when weight_type is set")

        frame = estimation_frame(self.data, [self.y, *self.x, *clusters])
        mask = frame.notna().all(axis=1).to_numpy(dtype=bool)
        self._weights = None
        if self.weights is not None:
            weights = numeric_weights(self.weights, len(frame))
            if (weights[mask] < 0).any():
                raise ValueError("aweight requires nonnegative weights")
            mask &= weights > 0
            if mask.any():
                self._weights = normalize_aweights(weights[mask])
        if not mask.any():
            raise ValueError("No observations remain after sample screening.")
        self._sample_mask = mask
        frame = frame.iloc[mask]
        self._dep_var = frame[self.y].to_numpy(dtype=float)
        raw = frame[self.x].to_numpy(dtype=float)
        if not np.isfinite(raw).all() or not np.isfinite(self._dep_var).all():
            raise ValueError("Regressors and dependent variable must be finite on the estimation sample.")
        return raw, self._dep_var, [frame[name].to_numpy() for name in clusters]

    def _solve(
        self, raw: np.ndarray, y: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, float, float]:
        """Solve centered, scaled weighted least squares by thin QR.

        The map from orthogonal coefficients to the original units is also
        used to transform every covariance estimator back into those units.
        """
        w = self._weights
        if self.add_constant:
            # Subtract a reference value before taking the mean so a large
            # offset does not destroy the variation used to test collinearity.
            centered = raw - raw[0]
            offset = np.average(centered, axis=0, weights=w) if centered.shape[1] else np.empty(0)
            centered -= offset
            location = raw[0] + offset
            outcome = y - y[0]
            y_offset = float(np.average(outcome, weights=w))
            outcome -= y_offset
            y_location = y[0] + y_offset
        else:
            centered = raw
            location = np.zeros(raw.shape[1])
            outcome = y.copy()
            y_location = 0.0

        # Exact constants are excluded before numerical rank selection.
        # Keep the intercept outside the pivoting rule so it cannot be lost.
        active = np.flatnonzero(np.any(centered != 0, axis=0)).tolist()
        candidate = centered[:, active]
        root = np.sqrt(w) if w is not None else None
        if root is not None:
            candidate = candidate * root[:, None]
        _, _, selected = detect_collinear_columns(candidate, [self.x[i] for i in active])
        keep = [active[i] for i in selected]
        self._collinear_dropped = [name for i, name in enumerate(self.x) if i not in keep]
        self._coef_names = [self.x[i] for i in keep]
        raw_design = raw[:, keep]
        design = centered[:, keep]
        if self.add_constant:
            self._coef_names.append("_cons")
            ones = np.ones(len(y))
            raw_design = np.column_stack((raw_design, ones))
            design = np.column_stack((design, ones))
        if design.shape[1] == 0:
            raise ValueError("Design matrix has 0 columns after sample screening. No regressors available.")
        self._design_matrix = raw_design

        weighted = design if root is None else design * root[:, None]
        target = outcome if root is None else outcome * root
        scales = np.linalg.norm(weighted, axis=0)
        basis, upper = np.linalg.qr(weighted / scales, mode="reduced")
        transform = np.linalg.solve(upper, np.eye(len(scales))) / scales[:, None]
        beta = transform @ (basis.T @ target)
        errors = outcome - design @ beta
        if self.add_constant:
            beta[-1] += y_location - location[keep] @ beta[:-1]
            transform[-1] -= location[keep] @ transform[:-1]

        weighted_errors = errors if root is None else errors * root
        tss = float(target @ target)
        rss = float(weighted_errors @ weighted_errors)
        # An exactly fitted linear combination can leave a few rounding bits
        # after QR. Avoid reporting a spurious enormous F from those bits.
        if len(y) == len(beta) or rss <= (16 * np.finfo(float).eps) ** 2 * tss:
            errors.fill(0.0)
            weighted_errors.fill(0.0)
            rss = 0.0
        self._residuals = errors
        return beta, basis, transform, weighted_errors, rss, tss

    def fit(
        self,
        vce: str = "ols",
        cluster: str | list[str] | None = None,
        alpha: float = 0.05,
    ) -> ResultSchema:
        """Fit the model and return coefficient, fit and inference fields.

        Args:
            vce: "ols", "robust" (HC1) or "cluster".
            cluster: A single cluster variable or a list of two variable names.
            alpha: Two-sided significance level for coefficient confidence intervals.
        """
        self._is_fitted = False
        if vce not in ("ols", "robust", "cluster"):
            raise ValueError(f"vce='{vce}' not supported. Use 'ols', 'robust', or 'cluster'.")
        if vce == "cluster" and not cluster:
            raise ValueError("cluster variable required when vce='cluster'. Pass cluster='...'.")
        if vce != "cluster" and cluster is not None:
            raise ValueError("cluster only used when vce='cluster'.")
        if isinstance(cluster, list):
            if len(cluster) != 2:
                raise ValueError("Multi-way clustering currently supports exactly 2 cluster variables.")
            if self.weights is not None:
                raise NotImplementedError(
                    "Analytic weights with two-way clustering are unsupported. "
                    "Stata 17 screens these weights but ignores their relative magnitudes."
                )
        if not 0 < alpha < 1:
            raise ValueError("alpha must be strictly between 0 and 1")

        cluster_names = [cluster] if isinstance(cluster, str) else (cluster or [])
        raw, y, groups = self._prepare_data(cluster_names)
        beta, basis, transform, errors, rss, tss = self._solve(raw, y)
        n, k = basis.shape
        slopes = k - int(self.add_constant)
        error_df = n - k
        mss = max(0.0, tss - rss) if slopes else 0.0
        r2 = mss / tss if tss > 0 else None
        r2_adj = 1 - (1 - r2) * (n - int(self.add_constant)) / error_df if r2 is not None and error_df > 0 else None
        rmse = float(np.sqrt(rss / error_df)) if error_df > 0 else 0.0

        # QR already contains sqrt(weight). Multiplying by the weighted
        # residuals supplies the other sqrt(weight) in each sandwich score.
        cluster_count = None
        if vce == "ols":
            covariance = rmse**2 * (transform @ transform.T)
            rank = int(np.linalg.matrix_rank(covariance))
        elif vce == "robust":
            scores = basis * errors[:, None]
            meat = (scores.T @ scores) * (n / error_df if error_df else 1.0)
            covariance = transform @ meat @ transform.T
            # Determine rank before transforming back to original units. A
            # coefficient expressed in tiny units is still independently estimable.
            rank = int(np.linalg.matrix_rank(meat))
        else:
            meat, cluster_count = _cluster_covariance(basis, errors, groups)
            covariance = transform @ meat @ transform.T
            if len(groups) == 2:
                # Two-way replay retains e(rank) from its conventional fit,
                # even if eigenvalue truncation lowers the rank of the VCE.
                covariance = fix_psd(covariance)
                rank = k if rss > 0 else 0
            else:
                rank = min(cluster_count - 1, int(np.linalg.matrix_rank(meat)))
        covariance = (covariance + covariance.T) / 2

        # Stata keeps N-k in the scale and adjusted R-squared, even when
        # inference uses G-1. The rank of the VCE can be smaller than k.
        df_resid = error_df if cluster_count is None else cluster_count - 1
        robust_wald = vce == "robust" or len(groups) == 1
        df_model = max(0, rank - int(self.add_constant)) if robust_wald else slopes
        f_stat, f_pvalue = _joint_f(
            beta,
            covariance,
            nslopes=slopes,
            df_resid=df_resid,
            rank=rank,
            robust=robust_wald,
            rss=rss,
            mss=mss,
            error_df=error_df,
        )

        se = np.sqrt(np.maximum(np.diag(covariance), 0.0))
        se[se == 0] = np.nan
        t_stats = beta / se
        p_values = 2 * t_dist.sf(np.abs(t_stats), df=df_resid)
        half_width = t_dist.isf(alpha / 2, df=df_resid) * se
        ci_low, ci_high = beta - half_width, beta + half_width
        warnings = []
        if self._collinear_dropped:
            warnings.append(f"Collinear variables dropped: {', '.join(self._collinear_dropped)}")
        if rss == 0:
            warnings.append("Zero residual variance. Coefficient inference and the joint F test are unavailable.")
        elif robust_wald and rank < k:
            warnings.append(
                f"The covariance matrix has rank {rank} for {k} coefficients. Stata suppresses the joint F test."
            )

        result = ResultSchema(
            model=ModelInfo(
                family_metadata={"confidence_level": 100 * (1 - alpha)},
                command="regress",
                estimator_family="ols",
                dependent_variable=self.y,
                regressors=list(self.x),
                estimator_name="Ordinary least squares",
                vcetype=vce,
                weight_type=self.weight_type,
                has_constant=self.add_constant,
                cluster_var=cluster,
            ),
            sample=SampleInfo(nobs=n, n_input_rows=len(self._sample_mask), sample_mask=self._sample_mask.tolist()),
            fit=FitInfo(
                df_model=df_model,
                df_resid=df_resid,
                rank=rank,
                rss=rss,
                tss=tss,
                mss=mss,
                rmse=rmse,
                r2=r2,
                r2_adj=r2_adj,
                f_stat=f_stat,
                f_pvalue=f_pvalue,
                model_test="F",
                model_stat=f_stat,
                model_df_num=df_model,
                model_df_den=df_resid,
                model_pvalue=f_pvalue,
            ),
            coefficients=[
                CoefficientRow(
                    name=name,
                    beta=float(beta[i]),
                    std_err=float(se[i]),
                    t_stat=float(t_stats[i]),
                    p_value=float(p_values[i]),
                    ci_low=float(ci_low[i]),
                    ci_high=float(ci_high[i]),
                )
                for i, name in enumerate(self._coef_names)
            ],
            variance=VarianceInfo(row_names=list(self._coef_names), values=covariance.tolist()),
            diagnostics=DiagnosticsInfo(cluster_count=cluster_count, warnings=warnings),
            provenance=ProvenanceInfo(
                source="python", stata_version_target="17", stata_command=f"regress {self.y} {' '.join(self.x)}"
            ),
        )
        result.validate()
        self._beta = beta
        self._cov_beta = covariance
        self._result = result
        self._is_fitted = True
        result._attach_model(self)
        return result

    def predict(self, type: str = "xb", newdata: pd.DataFrame | None = None) -> np.ndarray:
        """Predict the linear index or residuals on fitted rows or new design columns."""
        if not self._is_fitted:
            raise ValueError("Model has not been fitted. Call fit() first.")
        if type not in ("xb", "residuals"):
            raise ValueError(f"type='{type}' not supported for OLS. Use 'xb' or 'residuals'.")
        if newdata is None:
            if type == "residuals":
                return self._residuals.copy()
            return np.asarray(self._dep_var - self._residuals)
        names = self._coef_names[:-1] if self.add_constant else self._coef_names
        design = newdata[names].to_numpy(dtype=float, na_value=np.nan)
        if self.add_constant:
            design = np.column_stack((design, np.ones(len(newdata))))
        prediction = np.asarray(design @ self._beta)
        if type == "residuals":
            return np.asarray(newdata[self.y].to_numpy(dtype=float, na_value=np.nan) - prediction)
        return prediction

    def margins(self, type: str = "dydx") -> SimpleNamespace:
        """Compute average marginal effects or effects at the covariate means."""
        if not self._is_fitted:
            raise ValueError("Model has not been fitted. Call fit() first.")
        from stataflow.postestimation import _linear_margins

        return _linear_margins(
            self.data.iloc[self._sample_mask],
            self._coef_names,
            self._beta,
            self._cov_beta,
            self._result.fit.df_resid,
            weights=self._weights,
            mode=type,
        )
