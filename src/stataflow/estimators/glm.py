"""
GLM estimators - Logit, Probit, and Poisson aligned with Stata's official commands.

Fits maximum likelihood models using Newton steps and observed information.
"""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pandas as pd
from scipy.optimize import linprog
from scipy.special import expit, log_expit, log_ndtr, ndtr, xlogy
from scipy.stats import chi2 as chi2_dist
from scipy.stats import norm as norm_dist

from stataflow.estimators._poisson_likelihood import half_deviance, poisson_fit_statistics, saturated_loglik
from stataflow.estimators._sample import estimation_frame, normalize_aweights, numeric_weights
from stataflow.estimators._vce_utils import compute_cluster_meat, detect_collinear_columns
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


class GLMBase:
    """
    Base class for GLM estimators (Logit, Probit, Poisson).

    Parameters
    ----------
    data : pd.DataFrame
        Input data.
    y : str
        Dependent variable name.
    x : list[str]
        Independent variable names.
    add_constant : bool, default True
        Whether to add constant term.
    missing : str, default "drop"
        Missing value handling. Only "drop" is supported.
    max_iter : int, default 160
        Maximum IRLS iterations.
    tol : float, default 1e-6
        Tolerance for relative log-likelihood change and change in linear predictors.
    weights : np.ndarray, optional
        Positive prior weights, normalized to sum to the screened sample size.
        These are a core estimator feature. Stata wrappers reject aweights.
    """

    _stata_command: str
    _estimator_family: str

    def __init__(
        self,
        data: pd.DataFrame,
        y: str,
        x: list[str],
        add_constant: bool = True,
        missing: str = "drop",
        max_iter: int = 160,
        tol: float = 1e-6,
        weights: np.ndarray | None = None,
        discrete_vars: list[str] | None = None,
    ):
        self.data = data
        self.y = y
        self.x = list(x)
        self.add_constant = add_constant
        self.missing = missing
        self.max_iter = max_iter
        self.tol = tol
        self._weights_input = weights
        self._weights: np.ndarray | None = None
        inferred_discrete = data.attrs.get("stataflow_discrete_columns", [])
        self._discrete_vars = set(discrete_vars if discrete_vars is not None else inferred_discrete)
        self._factor_groups = data.attrs.get("stataflow_factor_groups", {})

        self._design_matrix: np.ndarray | None = None
        self._dep_var: np.ndarray | None = None
        self._sample_mask: list[bool] | None = None
        self._coef_names: list[str] = []
        self._collinear_dropped: list[str] = []
        self._n_input_rows: int = 0

        # Fitted state
        self._is_fitted: bool = False
        self._beta: np.ndarray | None = None
        self._cov_beta: np.ndarray | None = None
        self._mu: np.ndarray | None = None
        self._eta: np.ndarray | None = None
        self._result: ResultSchema | None = None

    def _link_inv(self, eta: np.ndarray) -> np.ndarray:
        """Inverse link function: mu = g^{-1}(eta)."""
        raise NotImplementedError

    def _link_deriv(self, eta: np.ndarray, mu: np.ndarray) -> np.ndarray:
        """Derivative of link wrt mu: g'(mu)."""
        raise NotImplementedError

    def _variance(self, mu: np.ndarray) -> np.ndarray:
        """Variance function V(mu)."""
        raise NotImplementedError

    def _weighted_sum(self, values: np.ndarray) -> float:
        """Sum observation contributions using the same weights as the score."""
        return float(values.sum() if self._weights is None else self._weights @ values)

    def _loglik(self, y: np.ndarray, eta: np.ndarray, mu: np.ndarray) -> float:
        """Return the weighted model log likelihood."""
        raise NotImplementedError

    def _null_loglik(self, y: np.ndarray) -> float:
        """Log likelihood of the intercept-only binary model."""
        p = np.average(y, weights=self._weights)
        return float(len(y) * (xlogy(p, p) + xlogy(1 - p, 1 - p)))

    def _score_information(self, y: np.ndarray, eta: np.ndarray, mu: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Per-observation score and observed information for a canonical link."""
        return y - mu, self._variance(mu)

    def _weighted_derivatives(self, y: np.ndarray, eta: np.ndarray, mu: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        score, information = self._score_information(y, eta, mu)
        if self._weights is not None:
            return self._weights * score, self._weights * information
        return score, information

    def _prepare_data(
        self, cluster_var: str | None = None
    ) -> tuple[np.ndarray, np.ndarray, list[bool], np.ndarray | None]:
        """Prepare design matrix and dependent variable."""
        all_vars = [self.y] + self.x
        if cluster_var is not None and cluster_var not in all_vars:
            all_vars.append(cluster_var)

        df = estimation_frame(self.data, all_vars)
        n_input_rows = len(df)

        if self.missing != "drop":
            raise ValueError(f"missing='{self.missing}' not supported")
        mask = df.notna().all(axis=1).to_numpy(dtype=bool, copy=True)
        self._weights = None
        if self._weights_input is not None:
            weights = numeric_weights(self._weights_input, n_input_rows)
            if np.any(weights[mask] < 0):
                raise ValueError("weights must be nonnegative")
            mask &= weights > 0
            if mask.any():
                self._weights = normalize_aweights(weights[mask])
        if not mask.all():
            df = df.iloc[mask]
        sample_mask = mask.tolist()
        y = df[self.y].values.astype(np.float64)

        cluster_arr = None
        if cluster_var is not None:
            cluster_arr = df[cluster_var].values

        X_cols = []
        self._coef_names = []
        for var in self.x:
            X_cols.append(df[var].values.astype(np.float64))
            self._coef_names.append(var)

        if self.add_constant:
            X_cols.append(np.ones(len(df)))
            self._coef_names.append("_cons")

        X = np.column_stack(X_cols) if X_cols else np.zeros((len(df), 0))

        if X.shape[0] == 0:
            raise ValueError("No observations remain after sample screening (all rows have missing values).")
        if X.shape[1] == 0:
            raise ValueError("Design matrix has 0 columns after sample screening. No regressors available.")
        if not np.isfinite(y).all() or not np.isfinite(X).all():
            raise ValueError("GLM outcome and regressors must be finite after sample screening.")

        X, dropped = self._detect_collinearity(X, self._coef_names)
        if X.shape[1] == 0 or not np.any(X):
            raise ValueError("No estimable regressors remain after collinearity screening.")
        self._collinear_dropped = dropped

        self._design_matrix = X
        self._dep_var = y
        self._sample_mask = sample_mask
        self._n_input_rows = n_input_rows

        return X, y, sample_mask, cluster_arr

    def _detect_collinearity(self, X: np.ndarray, names: list[str]) -> tuple[np.ndarray, list[str]]:
        X_indep, dropped, kept = detect_collinear_columns(X, names)
        if self.add_constant and "_cons" in dropped:
            # Keep the intercept when a constant column or a full set of
            # indicators also spans it. Preserve public slope ordering.
            order = [len(names) - 1, *range(len(names) - 1)]
            _, dropped, indices = detect_collinear_columns(X[:, order], [names[i] for i in order])
            kept = sorted(order[i] for i in indices)
            X_indep = X[:, kept]
        self._coef_names = [names[i] for i in kept]
        return X_indep, dropped

    def _irls_fit(self, X: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray, bool]:
        """
        Run IRLS to estimate coefficients.

        Returns
        -------
        beta : np.ndarray
            Estimated coefficients.
        mu : np.ndarray
            Fitted means.
        eta : np.ndarray
            Linear predictors.
        converged : bool
            Whether the algorithm converged.
        """
        beta = np.zeros(X.shape[1])
        if self._stata_command == "poisson" and "_cons" in self._coef_names:
            mean = np.average(y, weights=self._weights)
            beta[self._coef_names.index("_cons")] = np.log(mean)
            mu = np.full_like(y, mean)
        else:
            mu = self._link_inv(X @ beta)
        eta = X @ beta
        ll_old = self._loglik(y, eta, mu)

        for iteration in range(1, self.max_iter + 1):
            score, info = self._weighted_derivatives(y, eta, mu)
            try:
                step = np.linalg.solve(X.T @ (info[:, None] * X), X.T @ score)
            except np.linalg.LinAlgError as exc:
                raise RuntimeError("IRLS did not converge: singular observed information") from exc

            # Compare proposed log likelihoods before accepting a Newton step.
            # For Poisson the exact gain avoids subtracting large log-factorials.
            delta = np.asarray(X @ step, dtype=float)
            for _ in range(64):
                with np.errstate(over="ignore", invalid="ignore"):
                    if self._stata_command == "poisson":
                        diff = self._weighted_sum(y * delta - mu * np.expm1(delta))
                    else:
                        trial = eta + delta
                        diff = self._loglik(y, trial, self._link_inv(trial)) - ll_old
                if np.isfinite(diff) and diff >= -np.finfo(float).eps * (1.0 + abs(ll_old)):
                    break
                step *= 0.5
                delta *= 0.5
            else:
                raise RuntimeError("IRLS did not converge: no finite improving step")

            beta += step
            eta = X @ beta
            # A tiny Newton step can vanish when added to a large log mean.
            # Updating the Poisson mean multiplicatively retains those bits.
            mu = mu * np.exp(delta) if self._stata_command == "poisson" else self._link_inv(eta)
            rel_change = abs(diff) / (abs(ll_old) + 1.0)
            ll_old += diff
            # Check changes in predictors, so rescaling x cannot change convergence.
            if rel_change < self.tol and np.max(np.abs(delta)) < self.tol:
                self._last_iterations = iteration
                return beta, mu, eta, True

        self._last_iterations = self.max_iter
        return beta, mu, eta, False

    @staticmethod
    def _separation_feasible(margins: np.ndarray, ties: np.ndarray) -> bool:
        """Check for a nonzero monotone direction in the log likelihood."""
        # Nonnegative margins and a positive mean include quasi-separation.
        # Scaling the direction to mean one excludes the all-zero solution.
        feasibility = linprog(
            np.zeros(margins.shape[1]),
            A_ub=-margins,
            b_ub=np.zeros(len(margins)),
            A_eq=np.vstack([margins.mean(axis=0), ties]),
            b_eq=np.r_[1.0, np.zeros(len(ties))],
            bounds=(None, None),
            method="highs",
        )
        if feasibility.success:
            return True
        if feasibility.status != 2:
            raise RuntimeError(f"Could not rule out separation: {feasibility.message}")
        return False

    def _raise_if_separated(self, X: np.ndarray, y: np.ndarray) -> None:
        """Reject designs with a likelihood-increasing direction and no finite MLE."""
        if self._stata_command == "poisson":
            # A separating direction must vanish at every positive response.
            if np.all(y > 0) or np.linalg.matrix_rank(X[y > 0]) == X.shape[1]:
                return
            scale = np.max(np.abs(X), axis=0)
            if self._separation_feasible(-X[y == 0] / scale, X[y > 0] / scale):
                raise RuntimeError("Poisson separation: zero counts are predicted perfectly for part of the sample")
            return

        # A nonzero separating direction must have a strict margin on every
        # full-rank subset. An infeasible subset therefore rules it out for
        # all rows. A feasible or rank-deficient subset requires the full LP.
        n, k = X.shape
        size = max(256, 8 * k)
        if n > 2 * size:
            indices = np.linspace(0, n - 1, num=size, dtype=np.intp)
            subset = X[indices]
            if np.linalg.matrix_rank(subset) == k:
                signed = (2 * y[indices] - 1)[:, None] * subset
                if not self._separation_feasible(signed / np.max(abs(subset), axis=0), X[:0]):
                    return
        margins = (2 * y - 1)[:, None] * X
        if self._separation_feasible(margins / np.max(abs(X), axis=0), X[:0]):
            raise RuntimeError(
                "outcome predicts data perfectly for some or all rows (complete or quasi-complete separation)"
            )

    def _compute_vce(
        self,
        X: np.ndarray,
        y: np.ndarray,
        mu: np.ndarray,
        eta: np.ndarray,
        vce: str,
        cluster_arr: np.ndarray | None,
    ) -> tuple[np.ndarray, int | None]:
        """Use observed information for conventional and sandwich covariance."""
        score, info = self._weighted_derivatives(y, eta, mu)
        bread = np.linalg.inv(X.T @ (info[:, None] * X))
        if vce == "ols":
            return bread, None
        if vce == "cluster":
            if cluster_arr is None:
                raise ValueError("cluster variable required when vce='cluster'.")
            meat, groups = compute_cluster_meat(X, score, cluster_arr)
            if groups <= 1:
                raise ValueError(f"cluster-robust VCE requires at least 2 clusters, found {groups}")
            adjustment = groups / (groups - 1)
        else:
            groups = None
            scores = X * score[:, None]
            meat = scores.T @ scores
            adjustment = len(y) / (len(y) - 1) if len(y) > 1 else 1.0
        return adjustment * bread @ meat @ bread.T, groups

    def fit(
        self,
        vce: str = "ols",
        cluster: str | None = None,
        alpha: float = 0.05,
        eform: bool = False,
    ) -> ResultSchema:
        """Fit GLM model.

        Parameters
        ----------
        eform : bool
            If True, report exponentiated coefficients (incidence-rate ratios
            for Poisson, odds ratios for Logit). Standard errors are transformed
            via the delta method and confidence limits are exponentiated.
            Tests, covariance and predictions use the original coefficients.
        """
        if self._stata_command == "probit" and eform:
            raise ValueError("eform is not defined for probit. Use the coefficients or marginal effects.")
        if isinstance(self.max_iter, bool) or not isinstance(self.max_iter, (int, np.integer)) or self.max_iter < 1:
            raise ValueError("max_iter must be a positive integer")
        if not np.isfinite(self.tol) or self.tol <= 0:
            raise ValueError("tol must be positive and finite")
        if not 0 < alpha < 1:
            raise ValueError("alpha must be between 0 and 1")
        if vce not in ("ols", "robust", "cluster"):
            raise ValueError(f"vce='{vce}' not supported. Use 'ols', 'robust', or 'cluster'.")
        if vce == "cluster" and cluster is None:
            raise ValueError("cluster variable required when vce='cluster'.")
        if vce != "cluster" and cluster is not None:
            raise ValueError("cluster only used when vce='cluster'.")

        X, y, sample_mask, cluster_arr = self._prepare_data(cluster_var=cluster)
        n = len(y)
        k = X.shape[1]

        # Validate outcome domain before fitting
        if self._stata_command in ("logit", "probit"):
            if not np.all(np.isin(y, [0, 1])):
                raise ValueError(f"{self.__class__.__name__} requires dependent variable to be binary (0 or 1)")
            if np.all(y == y[0]):
                raise ValueError("Binary outcome does not vary in the estimation sample (Stata r(2000))")
        elif self._stata_command == "poisson":
            if np.any(y < 0):
                raise ValueError("Poisson requires dependent variable to be non-negative")
            if not np.any(y > 0):
                raise ValueError(
                    "Poisson requires at least one positive outcome in the estimation sample (Stata r(498))"
                )

        self._raise_if_separated(X, y)
        beta, mu, eta, converged = self._irls_fit(X, y)

        if not converged:
            raise RuntimeError("IRLS did not converge")

        deviance: float | None
        if self._stata_command == "poisson":
            ll_model, deviance, lr, pseudo_r2 = poisson_fit_statistics(
                y, mu, self._weights, null_model=self.add_constant
            )
        else:
            ll_model = self._loglik(y, eta, mu)
            ll_null = self._null_loglik(y) if self.add_constant else None
            pseudo_r2 = 1.0 - ll_model / ll_null if ll_null else None
            lr = 2 * (ll_model - ll_null) if ll_null is not None else None
            deviance = -2.0 * ll_model if self._stata_command == "logit" else None

        df_resid = float(n - k)
        cov_beta, cluster_count = self._compute_vce(X, y, mu, eta, vce, cluster_arr)

        diag_cov = np.diag(cov_beta)
        diag_cov = np.maximum(diag_cov, 0)
        se = np.sqrt(diag_cov)

        z_stats = np.divide(beta, se, out=np.full_like(beta, np.nan), where=se > 0)
        p_values = 2 * norm_dist.sf(np.abs(z_stats))
        z_crit = norm_dist.ppf(1 - alpha / 2)
        ci_low = beta - z_crit * se
        ci_high = beta + z_crit * se

        # eform: exponentiate coefficients and transform SE via delta method
        # Inference is computed before transforming the confidence limits.
        if eform:
            beta_display = np.exp(beta)
            se_display = beta_display * se
            ci_low_display = np.exp(ci_low)
            ci_high_display = np.exp(ci_high)
        else:
            beta_display = beta
            se_display = se
            ci_low_display = ci_low
            ci_high_display = ci_high

        # Stata uses e(rank) for the model degrees of freedom and does not
        # report a joint Wald statistic for a rank-deficient sandwich VCE.
        rank = k
        if vce != "ols":
            scale = np.where(se > 0, se, 1.0)
            rank = int(np.linalg.matrix_rank(cov_beta / np.outer(scale, scale)))
            if cluster_count is not None:
                rank = min(rank, cluster_count - 1)
        df_model = float(max(0, rank - int(self.add_constant)))
        chi2 = None
        if vce == "ols" and lr is not None:
            model_test = "LR chi2"
            chi2 = max(0.0, lr)
        else:
            model_test = "Wald chi2"
            if rank == k and df_model > 0:
                slopes = [i for i, name in enumerate(self._coef_names) if name != "_cons"]
                cov_slopes = cov_beta[np.ix_(slopes, slopes)]
                chi2 = float(beta[slopes] @ np.linalg.solve(cov_slopes, beta[slopes]))
        chi2_pvalue = float(chi2_dist.sf(chi2, df=df_model)) if chi2 is not None and df_model > 0 else None

        # Build result
        result = ResultSchema()
        result.model = ModelInfo(
            family_metadata={"confidence_level": 100 * (1 - alpha), "eform": bool(eform)},
            weight_type="aweight" if self._weights is not None else None,
            command=self._stata_command,
            estimator_family=self._estimator_family,
            dependent_variable=self.y,
            regressors=list(self.x),
            estimator_name="Maximum likelihood",
            vcetype=vce,
            has_constant=self.add_constant,
            cluster_var=cluster if vce == "cluster" else None,
        )
        result.sample = SampleInfo(
            nobs=n,
            n_input_rows=self._n_input_rows,
            sample_mask=sample_mask,
        )
        result.fit = FitInfo(
            df_model=df_model,
            df_resid=df_resid,
            rank=rank,
            ll=ll_model,
            pseudo_r2=pseudo_r2,
            f_stat=chi2,
            f_pvalue=chi2_pvalue,
            deviance=deviance,
            model_test=model_test,
            model_stat=chi2,
            model_df_num=df_model,
            model_pvalue=chi2_pvalue,
            iterations=self._last_iterations,
            converged=converged,
        )
        result.coefficients = [
            CoefficientRow(
                name=name,
                beta=float(beta_display[i]),
                std_err=float(se_display[i]),
                t_stat=float(z_stats[i]),
                p_value=float(p_values[i]),
                ci_low=float(ci_low_display[i]),
                ci_high=float(ci_high_display[i]),
            )
            for i, name in enumerate(self._coef_names)
        ]
        result.variance = VarianceInfo(
            row_names=list(self._coef_names),
            values=cov_beta.tolist(),
        )
        warnings = []
        if self._collinear_dropped:
            warnings.append(f"Collinear variables dropped: {', '.join(self._collinear_dropped)}")
        if rank < k:
            warnings.append("Rank-deficient covariance matrix: joint Wald test unavailable")
        result.diagnostics = DiagnosticsInfo(
            cluster_count=cluster_count,
            warnings=warnings,
        )
        result.provenance = ProvenanceInfo(
            source="python",
            stata_version_target="17",
            stata_command=f"{self._stata_command} {self.y} {' '.join(self.x)}",
        )

        # Store fitted state for postestimation
        self._is_fitted = True
        self._beta = beta
        self._cov_beta = cov_beta
        self._mu = mu
        self._eta = eta
        self._result = result
        result._attach_model(self)

        result.validate()
        return result

    def predict(self, type: str = "xb", newdata: pd.DataFrame | None = None) -> np.ndarray:
        """Generate predictions after fitting."""
        if self._beta is None or self._eta is None:
            raise ValueError("Model has not been fitted. Call fit() first.")
        if type not in ("xb", "pr", "mu"):
            raise ValueError(f"type='{type}' not supported for {self.__class__.__name__}. Use 'xb', 'pr', or 'mu'.")

        if newdata is not None:
            df = newdata[self.x].copy()
            if self.add_constant:
                df["_cons"] = 1.0
            X = df.to_numpy(dtype=np.float64, na_value=np.nan)
            beta = np.zeros(X.shape[1])
            for i, name in enumerate((self.x + ["_cons"]) if self.add_constant else self.x):
                if name in self._coef_names:
                    beta[i] = self._beta[self._coef_names.index(name)]
            eta = X @ beta
        else:
            eta = self._eta

        if type == "xb":
            return np.asarray(eta).copy()
        if newdata is None and self._mu is not None:
            return self._mu.copy()
        return self._link_inv(eta)

    def margins(self, type: str = "dydx") -> SimpleNamespace:
        """Compute marginal effects."""
        if self._beta is None or self._cov_beta is None or self._design_matrix is None or self._result is None:
            raise ValueError("Model has not been fitted. Call fit() first.")
        if type not in ("dydx", "atmeans"):
            raise ValueError("margins type must be 'dydx' or 'atmeans'")
        from stataflow.postestimation import _build_margins_result, _glm_margins

        effects, jacobian, names = _glm_margins(
            self._beta,
            self._design_matrix,
            self._stata_command,
            self._coef_names,
            self._factor_groups,
            self._discrete_vars,
            atmeans=type == "atmeans",
            weights=self._weights,
        )
        return _build_margins_result(
            effects,
            jacobian,
            self._cov_beta,
            names,
            self._result.sample.nobs,
            data=self.data,
            sample=self._sample_mask,
        )


class Logit(GLMBase):
    """Logistic regression aligned with Stata's logit."""

    _stata_command = "logit"
    _estimator_family = "logit"

    def _link_inv(self, eta: np.ndarray) -> np.ndarray:
        return np.asarray(expit(eta))

    def _link_deriv(self, eta: np.ndarray, mu: np.ndarray) -> np.ndarray:
        # g'(mu) = 1 / (mu * (1 - mu))
        # For logit, this equals 1 / (Lambda(eta) * (1 - Lambda(eta)))
        return np.asarray(1.0 / self._variance(mu))

    def _variance(self, mu: np.ndarray) -> np.ndarray:
        return np.asarray(np.maximum(mu * (1.0 - mu), 1e-15))

    def _loglik(self, y: np.ndarray, eta: np.ndarray, mu: np.ndarray) -> float:
        return self._weighted_sum(log_expit((2 * y - 1) * eta))


class Probit(GLMBase):
    """Probit regression aligned with Stata's probit."""

    _stata_command = "probit"
    _estimator_family = "probit"

    def _link_inv(self, eta: np.ndarray) -> np.ndarray:
        return np.asarray(ndtr(eta))

    def _loglik(self, y: np.ndarray, eta: np.ndarray, mu: np.ndarray) -> float:
        return self._weighted_sum(log_ndtr((2 * y - 1) * eta))

    def _score_information(self, y: np.ndarray, eta: np.ndarray, mu: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Differentiate log Phi(s * eta) without subtracting tail probabilities."""
        sign = 2 * y - 1
        t = sign * eta
        mills = np.exp(-0.5 * t**2 - 0.5 * np.log(2 * np.pi) - log_ndtr(t))
        return sign * mills, mills * (mills + t)


class Poisson(GLMBase):
    """Poisson regression aligned with Stata's poisson."""

    _stata_command = "poisson"
    _estimator_family = "poisson"

    def _link_inv(self, eta: np.ndarray) -> np.ndarray:
        return np.asarray(np.exp(eta))

    def _link_deriv(self, eta: np.ndarray, mu: np.ndarray) -> np.ndarray:
        return np.asarray(1.0 / mu)

    def _variance(self, mu: np.ndarray) -> np.ndarray:
        return mu

    def _loglik(self, y: np.ndarray, eta: np.ndarray, mu: np.ndarray) -> float:
        return self._weighted_sum(saturated_loglik(y) - half_deviance(y, mu))

    def _null_loglik(self, y: np.ndarray) -> float:
        mean = np.average(y, weights=self._weights)
        return self._weighted_sum(saturated_loglik(y) - half_deviance(y, mean))
