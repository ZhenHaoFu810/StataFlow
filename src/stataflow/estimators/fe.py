"""
FixedEffectsOLS estimator - aligned with Stata's xtreg, fe command.

Implements fixed effects (within) regression for panel data.
"""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pandas as pd
from scipy.stats import f as f_dist
from scipy.stats import t as t_dist

from stataflow.estimators._absorption import absorb_columns, solve_design
from stataflow.estimators._sample import estimation_frame
from stataflow.estimators._vce_utils import compute_cluster_meat, detect_collinear_columns, panel_wald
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


class FixedEffectsOLS:
    """
    Fixed Effects (Within) estimator aligned with Stata's xtreg, fe.

    Parameters
    ----------
    data : pd.DataFrame
        Panel data.
    y : str
        Dependent variable name.
    x : list[str]
        Independent variable names (time-varying).
    fe : str
        Fixed effect variable name (entity identifier).
    add_constant : bool, default False
        Whether to report a constant (grand mean of entity effects).
        Default False to avoid confusion with within transformation.
    weights : array-like, optional
        Not supported in v1.
    weight_type : str, optional
        Not supported in v1.
    missing : str, default "drop"
        Missing value handling. Only "drop" is supported in v1.
    """

    def __init__(
        self,
        data: pd.DataFrame,
        y: str,
        x: list[str],
        fe: str,
        add_constant: bool = False,
        weights=None,
        weight_type: str | None = None,
        missing: str = "drop",
    ):
        self.data = data
        self.y = y
        self.x = list(x)
        self.fe = fe
        self.add_constant = add_constant
        self.weights = weights
        self.weight_type = weight_type
        self.missing = missing

        if weight_type is not None:
            raise ValueError(f"weight_type='{weight_type}' not supported for FE in v1")
        if weights is not None:
            raise ValueError("weights not supported for FE in v1")

        # Internal state
        self._coef_names: list[str] = []
        self._active_x: list[str] = []
        self._n_entities: int = 0
        self._n_input_rows: int = 0

        # Fitted state
        self._is_fitted: bool = False
        self._beta: np.ndarray | None = None
        self._cov_beta: np.ndarray | None = None
        self._result: ResultSchema | None = None
        self._df_clean: pd.DataFrame | None = None
        self._constant: float = 0.0
        self._y_w: np.ndarray | None = None
        self._X_w: np.ndarray | None = None

    def _prepare_data(
        self, cluster_var: str | None = None
    ) -> tuple[pd.DataFrame, np.ndarray, np.ndarray, list[bool], np.ndarray | None]:
        """
        Prepare data and apply within transformation.

        Returns
        -------
        df_clean : pd.DataFrame
            Cleaned data after missing drop.
        y_w : np.ndarray
            Within-transformed dependent variable.
        X_w : np.ndarray
            Within-transformed design matrix (no constant).
        sample_mask : list[bool]
            Boolean mask of retained observations.
        cluster_arr : np.ndarray or None
            Cluster variable values (if provided).
        """
        # Select columns
        all_vars = [self.y, self.fe] + self.x
        if cluster_var is not None and cluster_var not in all_vars:
            all_vars.append(cluster_var)

        df = estimation_frame(self.data, all_vars)
        self._n_input_rows = len(df)

        # Drop missing values
        if self.missing == "drop":
            mask = df.notna().all(axis=1)
            df = df[mask]
        else:
            raise ValueError(f"missing='{self.missing}' not supported in v1")

        sample_mask = mask.tolist()
        self._n_entities = df[self.fe].nunique()

        # Extract cluster variable if provided
        cluster_arr = None
        if cluster_var is not None:
            cluster_arr = df[cluster_var].values

        # Demean outcomes and regressors within entities. FE and cluster
        # identifiers may be strings and are used only for grouping.
        self._coef_names = list(self.x)
        if df.empty:
            raise ValueError("No observations remain after sample screening (all rows have missing values).")
        variables = df[[self.y, *self.x]].to_numpy(dtype=float)
        if not np.isfinite(variables).all():
            raise ValueError("Outcome and regressors must be finite after sample screening")
        codes, _ = pd.factorize(df[self.fe], sort=False)
        within = absorb_columns(variables, [codes])
        y_w, X_w = within[:, 0], within[:, 1:]
        if X_w.shape[1] == 0:
            raise ValueError("Design matrix has 0 columns after sample screening. No regressors available.")

        return df, y_w, X_w, sample_mask, cluster_arr

    def fit(
        self,
        vce: str = "ols",
        cluster: str | None = None,
        alpha: float = 0.05,
    ) -> ResultSchema:
        """
        Fit fixed effects model.

        Parameters
        ----------
        vce : str
            Variance-covariance estimator type.
            - "ols": conventional homoskedastic (default)
            - "cluster": cluster-robust (requires cluster parameter)
        cluster : str, optional
            Cluster variable name (required when vce="cluster").
        alpha : float
            Significance level for confidence intervals.

        Returns
        -------
        ResultSchema
            Fitted result object.
        """
        if not 0 < alpha < 1:
            raise ValueError("alpha must be between 0 and 1")
        if vce not in ("ols", "robust", "cluster"):
            raise ValueError(f"vce='{vce}' not supported for FE. Use 'ols', 'robust', or 'cluster'.")
        if vce == "cluster" and cluster is None:
            raise ValueError("cluster variable required when vce='cluster'. Pass cluster='...'.")
        if vce == "robust" and cluster is not None and cluster != self.fe:
            raise ValueError("xtreg_fe: vce='robust' clusters on the panel. Use vce='cluster' to specify cluster.")
        if vce not in ("cluster", "robust") and cluster is not None:
            raise ValueError("cluster only used when vce='cluster' or vce='robust'.")

        # Prepare data and apply within transformation
        df_clean, y_w, X_w, sample_mask, cluster_arr = self._prepare_data(cluster_var=cluster)
        self._df_clean = df_clean
        self._y_w = y_w
        self._X_w = X_w

        n = len(y_w)  # N after drop
        G = self._n_entities  # Number of groups
        k = X_w.shape[1]  # Number of slope parameters

        # Stata xtreg, fe robust is panel-robust: same meat/multiplier as
        # cluster(panel_id). Keep reported vcetype="robust" (not cluster).
        panel_robust = vce == "robust"
        vce_eff = "cluster" if (vce == "cluster" or panel_robust) else vce
        if panel_robust:
            cluster_arr = df_clean[self.fe].to_numpy()

        if cluster is not None and cluster != self.fe:
            spread = df_clean.groupby(self.fe, observed=True)[cluster].nunique()
            if (spread > 1).any():
                raise ValueError("xtreg_fe: panels must be nested within clusters (Stata r(498))")

        varying = np.any(X_w != 0, axis=0)
        active = [name for name, keep in zip(self.x, varying, strict=True) if keep]
        dropped_cols = [name for name, keep in zip(self.x, varying, strict=True) if not keep]
        X_w, redundant, kept_indices = detect_collinear_columns(X_w[:, varying], active)
        dropped_cols += redundant
        self._coef_names = [active[i] for i in kept_indices]
        if X_w.shape[1] == 0 or not np.any(X_w):
            raise ValueError("All regressors are collinear after within transformation")
        k = X_w.shape[1]
        self._active_x = list(self._coef_names)
        self._X_w = X_w

        beta, residuals_w, influence = solve_design(X_w, y_w)

        # Sum of squared residuals (from within regression)
        rss = float(np.sum(residuals_w**2))

        # Total sum of squares (within): sum of (y_w)^2
        tss_w = float(np.sum(y_w**2))
        mss_w = tss_w - rss

        # Within R-squared
        r2 = 1.0 - rss / tss_w if tss_w > 0 else 0.0

        # Degrees of freedom (Stata xtreg, fe convention)
        # For non-cluster FE: df_model = k + (G - 1), df_resid = N - G - k
        # For FE + cluster / panel-robust: e(df_m) as rank-1 style; df_resid = G_clust-1
        if vce_eff == "cluster":
            df_model_fe = float(max(k - 1, 0))
        else:
            df_model_fe = float(k + (G - 1))
        df_resid_fe = float(n - G - k)
        if df_resid_fe <= 0 and vce_eff == "cluster":
            raise ValueError("No residual degrees of freedom for clustered fixed-effect inference")

        # RMSE
        if vce_eff == "cluster":
            # For FE + cluster, RMSE uses (N - k - 1) denominator (Stata convention)
            rmse = np.sqrt(rss / (n - k - 1)) if (n - k - 1) > 0 else 0.0
        else:
            rmse = np.sqrt(rss / df_resid_fe) if df_resid_fe > 0 else 0.0

        # Adjusted within R-squared. Clustered / panel-robust xtreg uses N-k-1.
        r2_adj_denominator = (n - k - 1) if vce_eff == "cluster" else df_resid_fe
        r2_adj = 1.0 - (1.0 - r2) * (n - 1) / r2_adj_denominator if r2_adj_denominator > 0 else 0.0

        # Variance-covariance matrix
        cluster_count = None
        sigma_e2 = rss / df_resid_fe if df_resid_fe > 0 else 0.0

        if vce_eff == "ols":
            cov_beta = sigma_e2 * (influence.T @ influence)
        else:
            assert cluster_arr is not None
            meat, cluster_count = compute_cluster_meat(influence, residuals_w, cluster_arr)
            if cluster_count < 2:
                raise ValueError("cluster-robust VCE requires at least 2 clusters")
            n_adj = (n - 1) / (n - k - 1)
            g_adj = cluster_count / (cluster_count - 1)
            cov_beta = n_adj * g_adj * meat
            df_resid_fe = float(cluster_count - 1)

        # Standard errors
        diag_cov = np.diag(cov_beta)
        diag_cov = np.maximum(diag_cov, 0)
        se = np.sqrt(diag_cov)

        # t-statistics and p-values
        t_stats = np.divide(beta, se, out=np.full_like(beta, np.nan), where=se > 0)
        p_values = 2 * t_dist.sf(np.abs(t_stats), df=df_resid_fe)

        # Confidence intervals
        t_crit = t_dist.ppf(1 - alpha / 2, df=df_resid_fe)
        ci_low = beta - t_crit * se
        ci_high = beta + t_crit * se

        warnings = []
        if dropped_cols:
            warnings.append(f"Collinear variables dropped: {', '.join(dropped_cols)}")
        if vce_eff == "ols":
            rank = k + int(self.add_constant)
            test_df = k
            f_stat = (mss_w / k) / (rss / df_resid_fe) if rss > 0 and df_resid_fe > 0 else None
        else:
            f_stat, rank, test_df = panel_wald(beta, cov_beta, native_test=True)
            df_model_fe = float(max(rank - 1, 0))
            if f_stat is None:
                warnings.append("The joint F test is unavailable because the restrictions have deficient rank.")
        f_pvalue = None if f_stat is None else f_dist.sf(f_stat, dfn=k, dfd=df_resid_fe)

        # Build coefficient rows
        # Optionally add _cons (grand mean of entity effects)
        coef_rows = []
        for i, name in enumerate(self._coef_names):
            coef_rows.append(
                CoefficientRow(
                    name=name,
                    beta=float(beta[i]),
                    std_err=float(se[i]),
                    t_stat=float(t_stats[i]),
                    p_value=float(p_values[i]),
                    ci_low=float(ci_low[i]),
                    ci_high=float(ci_high[i]),
                )
            )

        # Add constant (grand mean) if requested
        cov_beta_cons = None
        if self.add_constant:
            # Stata reports ybar - xbar*b, which is the observation-weighted
            # mean of the recovered entity effects on unbalanced panels.
            grand_mean = float(df_clean[self.y].mean() - df_clean[self._coef_names].mean().to_numpy() @ beta)
            self._constant = grand_mean

            # The reported constant is mean(y) - mean(x)'b. Its influence
            # needs only within-regression scores and the sample means.
            xbar = df_clean[self._coef_names].mean().to_numpy(dtype=float)
            cov_beta_cons = -cov_beta @ xbar
            var_grand_mean = float(-xbar @ cov_beta_cons)
            if vce_eff == "ols":
                var_grand_mean += sigma_e2 / n
            se_grand_mean = np.sqrt(max(var_grand_mean, 0.0))

            t_stat_grand = grand_mean / se_grand_mean if se_grand_mean > 0 else np.nan
            p_value_grand = 2 * t_dist.sf(np.abs(t_stat_grand), df=df_resid_fe)
            ci_low_grand = grand_mean - t_crit * se_grand_mean
            ci_high_grand = grand_mean + t_crit * se_grand_mean

            coef_rows.append(
                CoefficientRow(
                    name="_cons",
                    beta=grand_mean,
                    std_err=se_grand_mean,
                    t_stat=t_stat_grand,
                    p_value=p_value_grand,
                    ci_low=ci_low_grand,
                    ci_high=ci_high_grand,
                )
            )

        # Expand VCE to include _cons if present
        if self.add_constant and cov_beta_cons is not None:
            k_ext = k + 1
            new_cov = np.zeros((k_ext, k_ext))
            new_cov[:k, :k] = cov_beta
            new_cov[:k, k] = cov_beta_cons
            new_cov[k, :k] = cov_beta_cons
            new_cov[k, k] = var_grand_mean
            cov_beta = new_cov
            self._coef_names = self._coef_names + ["_cons"]

        # Build result object
        result = ResultSchema()
        result.model = ModelInfo(
            family_metadata={"confidence_level": 100 * (1 - alpha)},
            command="xtreg",
            estimator_family="fe",
            dependent_variable=self.y,
            regressors=list(self.x),
            estimator_name="Within estimator",
            # Report user-facing VCE label: robust stays "robust" even though
            # the sandwich is panel-clustered (Stata xtreg, fe robust contract).
            vcetype=vce,
            weight_type=self.weight_type,
            fe_vars=[self.fe],
            has_constant=self.add_constant,
            cluster_var=cluster if vce == "cluster" else None,
        )
        result.sample = SampleInfo(
            nobs=n,
            n_input_rows=self._n_input_rows,
            sample_mask=sample_mask,
            group_count=self._n_entities,
        )
        result.fit = FitInfo(
            df_model=df_model_fe,
            df_resid=df_resid_fe,
            rank=rank,
            df_a=float(G - 1),
            rss=rss,
            tss=float(np.sum((df_clean[self.y].to_numpy(dtype=float) - df_clean[self.y].mean()) ** 2)),
            mss=mss_w,
            rmse=rmse,
            r2=r2,
            r2_adj=r2_adj,
            f_stat=f_stat,
            f_pvalue=f_pvalue,
            model_test="F",
            model_stat=f_stat,
            # Stata's reported F tests the k slopes, distinct from e(df_m).
            model_df_num=float(test_df),
            model_df_den=df_resid_fe,
            model_pvalue=f_pvalue,
        )
        result.coefficients = coef_rows
        result.variance = VarianceInfo(
            row_names=list(self._coef_names),
            values=cov_beta.tolist(),
        )
        result.diagnostics = DiagnosticsInfo(
            residual_df_correction="within",
            cluster_count=cluster_count,
            warnings=warnings,
        )
        result.provenance = ProvenanceInfo(
            source="python",
            stata_version_target="17",
            stata_command=f"xtreg {self.y} {' '.join(self.x)}, fe",
        )

        # Store fitted state for postestimation
        self._is_fitted = True
        self._beta = beta
        self._cov_beta = cov_beta
        self._result = result
        result._attach_model(self)

        result.validate()
        return result

    def predict(self, type: str = "xb", newdata: pd.DataFrame | None = None) -> np.ndarray:
        """Return linear, panel-specific or residual predictions.

        ``e`` is the within-panel error, ``u`` is the estimated panel effect,
        and ``xbu`` includes that effect. The historical ``residuals`` option
        is an alias for the composite error ``ue`` (y minus xb).
        """
        if not self._is_fitted:
            raise ValueError("Model has not been fitted. Call fit() first.")
        assert self._beta is not None and self._df_clean is not None
        if type == "residuals":
            type = "ue"
        if type not in ("xb", "xbu", "u", "e", "ue"):
            raise ValueError(f"type='{type}' not supported for FE. Use xb, xbu, u, e, ue or residuals.")
        if newdata is not None:
            if type not in ("xb", "ue"):
                raise NotImplementedError("FE predictions u, e and xbu require the estimation sample")
            required = [*self._active_x, self.y] if type == "ue" else self._active_x
            frame = newdata[required]
        else:
            frame = self._df_clean
        xb: np.ndarray = frame[self._active_x].to_numpy(dtype=float, na_value=np.nan) @ self._beta + self._constant
        if type == "xb":
            return xb
        y: np.ndarray = frame[self.y].to_numpy(dtype=float, na_value=np.nan)
        if type == "ue":
            return np.asarray(y - xb)
        assert self._X_w is not None and self._y_w is not None
        error: np.ndarray = self._y_w - self._X_w @ self._beta
        if type == "e":
            return error
        return np.asarray(y - error if type == "xbu" else y - xb - error)

    def margins(self, type: str = "dydx") -> SimpleNamespace:
        """Compute marginal effects."""
        if not self._is_fitted:
            raise ValueError("Model has not been fitted. Call fit() first.")
        from stataflow.postestimation import _linear_margins

        assert self._beta is not None and self._cov_beta is not None
        assert self._df_clean is not None and self._result is not None
        beta = np.append(self._beta, self._constant) if self.add_constant else self._beta
        # Stata's default margins after xtreg, fe uses z inference.
        return _linear_margins(self._df_clean, self._coef_names, beta, self._cov_beta, None, mode=type)
