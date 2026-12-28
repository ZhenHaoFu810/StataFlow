"""Poisson pseudo-maximum likelihood with categorical fixed effects."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pandas as pd
from scipy.stats import chi2, norm

from stataflow.estimators._absorb_spec import AbsorbSpec
from stataflow.estimators._absorption import absorb_columns
from stataflow.estimators._poisson_likelihood import half_deviance, poisson_fit_statistics
from stataflow.estimators._vce_utils import (
    compute_cluster_meat,
    compute_multiway_cluster_vce,
    detect_collinear_columns,
    fix_psd,
)
from stataflow.estimators.absorbing_ols import AbsorbingOLS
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

_NONCONVERGENCE = "PPMLHDFE IRLS did not converge. Check separation, model specification, or increase max_iter."


def _numeric(data: pd.DataFrame, name: str) -> np.ndarray:
    """Read a numeric column, retaining missing positions for sample screening."""
    if name not in data:
        raise ValueError(f"PPML variable '{name}' not found in data")
    series = data[name]
    if not pd.api.types.is_numeric_dtype(series) or pd.api.types.is_complex_dtype(series):
        raise ValueError(f"PPML requires finite real numeric values in '{name}'")
    values = np.asarray(series.to_numpy(dtype=float, na_value=np.nan))
    if np.isinf(values).any():
        raise ValueError(f"PPML requires finite values in '{name}'")
    return values


class PPMLHDFE:
    """Poisson PML with one or more categorical fixed effects.

    Args:
        data: Input data, one row per observation.
        y: Nonnegative outcome column.
        x: Regressor names.
        absorb: Fixed-effect columns.
        add_constant: Report the normalized intercept when true.
        missing: Only listwise deletion ("drop") is supported.
        max_iter: Maximum number of weighted least-squares iterations.
        tol: Positive convergence tolerance.
        offset: Column entering the log mean with a coefficient of one.
        exposure: Positive column whose logarithm acts as the offset. Positivity
            is checked by fit() after screening the requested cluster variables.
        separation: "fe" drops all-zero fixed-effect groups. "none" disables this step.
        weights: Probability-weight column. Zero weights are excluded.
    """

    def __init__(
        self,
        data: pd.DataFrame,
        y: str,
        x: list[str],
        absorb: str | list[str] | list[AbsorbSpec],
        add_constant: bool = True,
        missing: str = "drop",
        max_iter: int = 100,
        tol: float = 1e-8,
        offset: str | None = None,
        exposure: str | None = None,
        separation: str | None = "fe",
        weights: str | None = None,
    ) -> None:
        if isinstance(max_iter, bool) or not isinstance(max_iter, (int, np.integer)) or max_iter <= 0:
            raise ValueError("max_iter must be a positive integer")
        if (
            isinstance(tol, bool)
            or not isinstance(tol, (int, float, np.integer, np.floating))
            or not np.isfinite(tol)
            or tol <= 0
        ):
            raise ValueError("tol must be finite and positive")
        if offset is not None and exposure is not None:
            raise ValueError("Only one of offset or exposure can be specified.")
        if separation is None:
            separation = "fe"
        if not isinstance(separation, str) or separation.lower() not in ("fe", "none"):
            raise ValueError("separation must be 'fe' or 'none'.")
        if not isinstance(add_constant, (bool, np.bool_)):
            raise ValueError("add_constant must be a boolean")
        if not isinstance(x, (list, tuple)) or not all(isinstance(var, str) for var in x):
            raise ValueError("x must contain a list of regressors")
        self.data = data
        self.y = y
        self.x = list(x)
        self.add_constant = add_constant
        self.missing = missing
        self.max_iter = int(max_iter)
        self.tol = float(tol)
        self.offset_var = offset
        self.exposure_var = exposure
        self.separation = separation.lower()
        self.weights_var = weights
        self._is_fitted = False

        # Always request reghdfe semantics, including a single factor passed as a string.
        if isinstance(absorb, str):
            absorb = absorb.split()
        if not absorb:
            raise ValueError("PPMLHDFE requires at least one categorical absorb variable")
        self._weights_vec = _numeric(data, weights) if weights is not None else None
        self._abs_ols: AbsorbingOLS = AbsorbingOLS(
            data=data,
            y=y,
            x=x,
            absorb=absorb,
            add_constant=add_constant,
            missing=missing,
            weights=self._weights_vec,
            weight_type="aweight",
        )
        self.absorb_vars = self._abs_ols.absorb_vars
        if any(spec.slopes or not spec.has_intercept or "#" in spec.var for spec in self._abs_ols.absorb_specs):
            raise NotImplementedError("PPMLHDFE does not support absorbed slopes")
        if len(set(self.absorb_vars)) != len(self.absorb_vars):
            raise ValueError("PPML absorb variables must be distinct")
        for name in [y, *x]:
            _numeric(data, name)
        offset_name = exposure if exposure is not None else offset
        self._offset_input = _numeric(data, offset_name) if offset_name is not None else None

    def _prepare_sample(self, cluster_vars: list[str]) -> tuple[np.ndarray, np.ndarray, list[bool], list[str]]:
        """Apply missing, singleton and FE-separation rules on input row positions."""
        eligible = None if self._offset_input is None else ~np.isnan(self._offset_input)
        singletons = separated = 0
        while True:
            x, y, mask, _, _ = self._abs_ols._prepare_data(cluster_vars=cluster_vars, sample_filter=eligible)
            singletons += self._abs_ols._num_singletons
            if self.exposure_var is not None and self._offset_input is not None:
                if np.any(self._offset_input[mask] <= 0):
                    raise ValueError("exposure() must be greater than zero.")
            if np.any(y < 0):
                raise ValueError("PPML requires nonnegative outcomes")
            if not np.any(y > 0):
                raise ValueError("PPML requires a positive outcome in the estimation sample")
            if self.separation == "none":
                break
            drop = np.zeros(len(y), dtype=bool)
            for group in self._abs_ols._fe_info:
                codes = group["levels_int"]
                drop |= np.bincount(codes, y)[codes] == 0
            if not drop.any():
                break
            # Removing zero groups can create singletons in another dimension.
            eligible = np.array(mask, dtype=bool)
            eligible[np.flatnonzero(eligible)[drop]] = False
            separated += int(drop.sum())
        messages = []
        if singletons:
            messages.append(f"Singleton observations dropped: {singletons}")
        if separated:
            messages.append(f"Separation observations dropped: {separated}")
        return x, y, mask, messages

    def _irls_fit(
        self, x: np.ndarray, y: np.ndarray, groups: list[np.ndarray], offset: np.ndarray, p: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray, int]:
        """Solve each weighted regression after projecting out categorical effects."""
        mu = 0.5 * (y + np.average(y, weights=p))
        eta = np.log(mu)
        previous = np.inf
        for iteration in range(1, self.max_iter + 1):
            w = p * mu
            working = eta - offset + (y - mu) / mu
            within = absorb_columns(np.column_stack((working, x)), groups, w)
            z, regressors = within[:, 0], within[:, 1:]
            root = np.sqrt(w)
            slopes, _, rank, _ = np.linalg.lstsq(regressors * root[:, None], z * root, rcond=None)
            if rank != x.shape[1]:
                raise RuntimeError("PPML weighted regression lost rank. Check separation and regressors.")
            residuals = z - regressors @ slopes
            candidate = working - residuals + offset
            change = float(np.max(np.abs(candidate - eta)))
            for _ in range(25):
                with np.errstate(over="ignore", under="ignore"):
                    fitted = np.exp(candidate)
                    loss = float(p @ half_deviance(y, fitted))
                if np.isfinite(loss) and np.all(fitted > 0) and loss <= previous + 1e-13 * (1 + previous):
                    break
                candidate = 0.5 * (eta + candidate)
            else:
                raise RuntimeError(_NONCONVERGENCE)
            eta, mu = candidate, fitted
            # Under separation deviance can stabilize while a fitted log mean
            # keeps falling by one on every pass. Require the predictor to settle.
            if (
                iteration > 1
                and abs(previous - loss) <= self.tol * (1 + loss)
                and change <= min(np.sqrt(self.tol), 1e-6)
            ):
                return slopes, eta, mu, iteration
            previous = loss
        raise RuntimeError(_NONCONVERGENCE)

    def _inference(
        self,
        x: np.ndarray,
        mean: np.ndarray,
        y: np.ndarray,
        mu: np.ndarray,
        p: np.ndarray,
        groups: list[np.ndarray],
        vce: str,
        messages: list[str],
    ) -> tuple[np.ndarray, int | None]:
        """Compute the reported covariance without forming fixed-effect dummies."""
        n, k = x.shape
        w = p * mu
        within = absorb_columns(x, groups, w) if k else x
        bread = np.linalg.inv((within.T * w) @ within)
        # Normalize the intercept at the fitted weighted mean. Its influence
        # includes the slope influence evaluated at the negative regressor means.
        slope_influence = within @ bread
        influence = np.column_stack((slope_influence, 1 / w.sum() - slope_influence @ mean))
        score = p * (y - mu)
        if vce == "ols":
            return np.asarray((influence.T * w) @ influence), None
        if vce == "robust":
            scores = influence * score[:, None]
            return np.asarray((scores.T @ scores) * (n / (n - 1))), None

        clusters = self._abs_ols._cluster_arrs
        if len(clusters) == 1:
            meat, count = compute_cluster_meat(influence, score, clusters[0])
            if count < 2:
                raise ValueError("cluster-robust VCE requires at least 2 clusters")
            return np.asarray(meat * (count / (count - 1))), count
        if any(pd.Series(c).nunique() < 2 for c in clusters):
            raise ValueError("cluster-robust VCE requires at least 2 clusters in each dimension")
        cov, count = compute_multiway_cluster_vce(
            X=influence,
            residuals=score,
            M_inv=np.eye(k + 1),
            cluster_arrs=clusters,
            k_eff=k,
            n=n,
            small_sample_adjust=False,
        )
        # ppmlhdfe calls reghdfe5, whose CGM correction truncates eigenvalues
        # of the full standardized matrix including the recovered constant.
        cov = (cov + cov.T) * 0.5
        if np.linalg.eigvalsh(cov)[0] < 0:
            messages.append("Two-way cluster covariance adjusted to be positive semidefinite.")
            cov = fix_psd(cov)
        return cov, count

    def fit(
        self,
        vce: str = "robust",
        cluster: str | list[str] | None = None,
        alpha: float = 0.05,
        eform: bool = False,
    ) -> ResultSchema:
        """Estimate PPML and return coefficient, inference and sample information.

        Args:
            vce: Robust, clustered, or native Fisher information ("ols").
            cluster: One or two distinct cluster columns for clustered inference.
            alpha: Two-sided significance level for confidence intervals.
            eform: Report exponentiated coefficients with delta-method standard errors.
        """
        if vce not in ("ols", "robust", "cluster"):
            raise ValueError(f"vce='{vce}' not supported. Use 'ols', 'robust', or 'cluster'.")
        if vce != "cluster" and cluster is not None:
            raise ValueError("cluster only used when vce='cluster'.")
        if not isinstance(alpha, (float, np.floating)) or not 0 < alpha < 1:
            raise ValueError("alpha must be between 0 and 1")
        if not isinstance(eform, (bool, np.bool_)):
            raise ValueError("eform must be a boolean")
        if isinstance(cluster, str):
            cluster_vars = [cluster]
        elif isinstance(cluster, list):
            cluster_vars = cluster
        elif cluster is None:
            cluster_vars = []
        else:
            raise ValueError("cluster must be a name or a list of names")
        if vce == "cluster" and (
            len(cluster_vars) not in (1, 2)
            or not all(isinstance(name, str) and name in self.data for name in cluster_vars)
            or len(set(cluster_vars)) != len(cluster_vars)
        ):
            raise ValueError("One or two distinct cluster variables are required for vce='cluster'.")

        x, y, mask, messages = self._prepare_sample(cluster_vars)
        n = len(y)
        groups = [g["levels_int"] for g in self._abs_ols._fe_info]
        prior = self._abs_ols._weights
        p = prior if prior is not None else np.ones(n)
        raw_p = self._weights_vec[mask] if self._weights_vec is not None else p
        offset = self._offset_input[mask] if self._offset_input is not None else np.zeros(n)
        if self.exposure_var is not None:
            offset = np.log(offset)
        names = [s for s in self._abs_ols._coef_names if s != "_cons"]
        dropped = list(self._abs_ols._collinear_dropped)
        within = absorb_columns(x, groups, p) if x.shape[1] else x
        if x.shape[1]:
            active = np.any(within != 0, axis=0)
            dropped.extend(name for name, keep in zip(names, active, strict=True) if not keep)
            names = [name for name, keep in zip(names, active, strict=True) if keep]
            _, redundant, retained = detect_collinear_columns(within[:, active], names)
            dropped.extend(redundant)
            names = [names[i] for i in retained]
            x = x[:, active][:, retained]
            within = within[:, active][:, retained]
        if dropped:
            messages.append(f"Collinear variables dropped: {', '.join(dropped)}")
        k = len(names)
        if k == 0 and not self.add_constant:
            raise ValueError("No estimable coefficients remain after fixed-effect absorption")
        df_a = self._abs_ols._df_a
        if n <= k + df_a:
            raise ValueError("No residual degrees of freedom after fixed-effect absorption")

        # Remove a fixed-effect component before rescaling so large offsets do
        # not erase small differences. Report the intercept in the original
        # coordinates using the final weighted mean of the raw regressors.
        scales = np.maximum(x.std(axis=0, ddof=1), 1e-3)
        # Keep the log mean close to zero even for large nearly constant counts.
        y_scale = max(float(np.std(y, ddof=1)), float(np.average(y, weights=p)), 1e-3)
        standardized = within / scales
        slopes, eta, mu, iterations = self._irls_fit(standardized, y / y_scale, groups, offset, p)
        eta = eta + np.log(y_scale)
        mu = mu * y_scale
        w = mu * p
        mean = np.average(x, axis=0, weights=w) / scales
        intercept = float(np.average(eta - offset, weights=w) - mean @ slopes)
        cov, cluster_count = self._inference(standardized, mean, y, mu, p, groups, vce, messages)
        model_stat = model_pvalue = None
        if k:
            slope_cov = cov[:k, :k]
            if np.linalg.matrix_rank(slope_cov) == k:
                model_stat = float(slopes @ np.linalg.solve(slope_cov, slopes))
                model_pvalue = float(chi2.sf(model_stat, k))
            else:
                messages.append("Wald test unavailable because the slope covariance is singular.")

        # Keep postestimation on the fitted log scale even for an eform table.
        raw_beta = np.append(slopes / scales, intercept)
        full_scales = np.append(scales, 1.0)
        raw_cov = cov / np.outer(full_scales, full_scales)
        reported_names = names + (["_cons"] if self.add_constant else [])
        size = len(reported_names)
        beta = raw_beta[:size]
        reported_cov = raw_cov[:size, :size]
        se = np.sqrt(np.maximum(np.diag(reported_cov), 0))
        z = np.divide(beta, se, out=np.full_like(se, np.nan), where=se > 0)
        p_values = 2 * norm.sf(np.abs(z))
        half = norm.isf(alpha / 2) * se
        low, high = beta - half, beta + half
        if eform:
            beta = np.exp(beta)
            reported_cov = reported_cov * np.outer(beta, beta)
            se = beta * se
            low, high = np.exp(low), np.exp(high)

        loglik, deviance, _, pseudo_r2 = poisson_fit_statistics(y, mu, raw_p)
        options = [f"absorb({' '.join(self.absorb_vars)})"]
        if cluster_vars:
            options.append(f"vce(cluster {' '.join(cluster_vars)})")
        if self.offset_var is not None:
            options.append(f"offset({self.offset_var})")
        if self.exposure_var is not None:
            options.append(f"exposure({self.exposure_var})")
        options.append(f"separation({self.separation})")
        if eform:
            options.append("eform")
        weight = f" [pw={self.weights_var}]" if self.weights_var is not None else ""
        command = f"ppmlhdfe {self.y} {' '.join(self.x)}{weight}, {' '.join(options)}"
        result = ResultSchema(
            model=ModelInfo(
                family_metadata={"confidence_level": 100 * (1 - alpha), "eform": bool(eform)},
                command="ppmlhdfe",
                estimator_family="ppmlhdfe",
                dependent_variable=self.y,
                regressors=list(self.x),
                estimator_name="Poisson pseudo-maximum likelihood",
                vcetype=vce,
                absorb_vars=self.absorb_vars,
                cluster_var=cluster,
                has_constant=self.add_constant,
                weight_type="pweight" if self.weights_var is not None else None,
            ),
            sample=SampleInfo(nobs=n, n_input_rows=len(self.data), sample_mask=mask),
            fit=FitInfo(
                df_model=float(k),
                df_resid=float("nan") if cluster_vars else n - k - df_a,
                df_a=df_a,
                rank=k,
                ll=loglik,
                deviance=deviance,
                pseudo_r2=pseudo_r2,
                model_test="Wald chi2",
                model_stat=model_stat,
                model_df_num=float(k),
                model_pvalue=model_pvalue,
                iterations=iterations,
                converged=True,
            ),
            coefficients=[
                CoefficientRow(
                    name=name,
                    beta=float(beta[i]),
                    std_err=float(se[i]),
                    t_stat=float(z[i]),
                    p_value=float(p_values[i]),
                    ci_low=float(low[i]),
                    ci_high=float(high[i]),
                )
                for i, name in enumerate(reported_names)
            ],
            variance=VarianceInfo(row_names=reported_names, values=reported_cov.tolist()),
            diagnostics=DiagnosticsInfo(cluster_count=cluster_count, warnings=messages),
            provenance=ProvenanceInfo(source="python", stata_version_target="17", stata_command=command),
        )
        result.validate()
        self._is_fitted = True
        self._result = result
        self._eta = eta
        self._mu = mu
        self._y = y
        self._sample_mask = mask
        self._prior = p
        self._offset = offset
        self._design = np.column_stack((x, np.ones(n)))
        self._varying_effects = any(g["num_levels"] > 1 for g in self._abs_ols._fe_info)
        self._names = names + ["_cons"]
        self._beta_reported = raw_beta
        self._cov_reported = raw_cov
        result._attach_model(self)
        return result

    def predict(self, type: str = "xb", newdata: pd.DataFrame | None = None) -> np.ndarray:
        """Return in-sample predictions in estimation-row order."""
        if not self._is_fitted:
            raise ValueError("Model has not been fitted. Call fit() first.")
        if newdata is not None:
            raise NotImplementedError("Out-of-sample prediction for PPMLHDFE is not implemented.")
        if type == "xb":
            size = len(self._beta_reported) - int(not self.add_constant)
            return np.asarray(self._design[:, :size] @ self._beta_reported[:size] + self._offset)
        if type == "mu":
            return np.asarray(self._mu).copy()
        if type == "residuals":
            return np.asarray(self._y - self._mu)
        if type == "pearson":
            return np.asarray((self._y - self._mu) / np.sqrt(self._mu))
        if type == "working":
            return np.asarray((self._y - self._mu) / self._mu)
        if type == "deviance":
            # ppmlhdfe reports each observation's contribution to deviance.
            return np.asarray(2 * half_deviance(self._y, self._mu))
        raise ValueError(
            f"type='{type}' not supported for PPMLHDFE. "
            "Use 'xb', 'mu', 'residuals', 'pearson', 'deviance', or 'working'."
        )

    def margins(self, type: str = "dydx") -> SimpleNamespace:
        """Return marginal effects holding the estimated fixed effects and offsets fixed."""
        if not self._is_fitted:
            raise ValueError("Model has not been fitted. Call fit() first.")
        if type not in ("dydx", "atmeans"):
            raise ValueError("PPML margins supports 'dydx' and 'atmeans'")
        if type == "atmeans" and self._offset_input is None and self._varying_effects:
            raise NotImplementedError(
                "PPML atmeans without an offset or exposure depends on the first row's "
                "fixed effect in the reference command. Use dydx for average marginal effects."
            )
        from stataflow.postestimation import _build_margins_result, _glm_margins

        # The Poisson link is multiplicative. Hold each fixed effect and offset
        # constant across counterfactuals and include it in the averaging weight.
        multiplier = np.exp(self._eta - self._design @ self._beta_reported)
        atmeans = type == "atmeans"
        effects, jacobian, names = _glm_margins(
            self._beta_reported,
            self._design,
            "poisson",
            self._names,
            self.data.attrs.get("stataflow_factor_groups", {}),
            set(self.data.attrs.get("stataflow_discrete_columns", [])),
            atmeans=atmeans,
            weights=self._prior if atmeans else self._prior * multiplier,
        )
        if atmeans:
            # Mean covariates use prior weights only. The fixed effects and
            # exposure remain observation-specific in the final average.
            scale = np.average(multiplier, weights=self._prior)
            effects *= scale
            jacobian *= scale
        return _build_margins_result(
            effects,
            jacobian,
            self._cov_reported,
            names,
            len(self._mu),
            data=self.data,
            sample=self._sample_mask,
        )
