"""
IV estimators - aligned with Stata's ivregress 2sls and ivreghdfe commands.

Implements two-stage least squares (2SLS) with:
- Sample screening (drop missing)
- Constant term handling
- Collinearity detection
- Conventional, robust, and cluster-robust VCE
- Result schema output
"""

from __future__ import annotations

import warnings as runtime_warnings

import numpy as np
import pandas as pd
import scipy.linalg
from scipy.stats import chi2, norm
from scipy.stats import f as f_dist
from scipy.stats import t as t_dist

from stataflow.estimators._absorb_spec import AbsorbSpec
from stataflow.estimators._absorption import absorb_columns, absorbed_rank
from stataflow.estimators._iv_inference import (
    first_stage_diagnostics,
    iv_projection,
    moment_meat,
    overidentification_test,
    positive_pivots,
    wald_statistic,
    weak_instrument_diagnostics,
)
from stataflow.estimators._sample import estimation_frame, retained_positions
from stataflow.estimators._vce_utils import compute_cluster_meat, detect_collinear_columns
from stataflow.results.result import (
    CoefficientRow,
    DiagnosticsInfo,
    FitInfo,
    IVInfo,
    ModelInfo,
    ProvenanceInfo,
    ResultSchema,
    SampleInfo,
    VarianceInfo,
)


class IV2SLS:
    """
    Two-Stage Least Squares estimator aligned with Stata's ivregress 2sls.

    Parameters
    ----------
    data : pd.DataFrame
        Input data.
    y : str
        Dependent variable name.
    x_exog : list[str]
        Exogenous regressor names (included instruments).
    x_endog : list[str]
        Endogenous regressor names.
    instruments : list[str]
        Excluded instrument names.
    add_constant : bool, default True
        Whether to add constant term.
    missing : str, default "drop"
        Missing value handling. Only "drop" is supported.
    """

    def __init__(
        self,
        data: pd.DataFrame,
        y: str,
        x_exog: list[str],
        x_endog: list[str],
        instruments: list[str],
        add_constant: bool = True,
        missing: str = "drop",
    ):
        self.data = data
        self.y = y
        self.x_exog = list(x_exog)
        self.x_endog = list(x_endog)
        self.instruments = list(instruments)
        self.add_constant = add_constant
        self.missing = missing

        # Internal state
        self._design_matrix: np.ndarray | None = None
        self._dep_var: np.ndarray | None = None
        self._sample_mask: list[bool] | None = None
        self._coef_names: list[str] = []
        self._collinear_dropped: list[str] = []
        self._n_input_rows: int = 0
        self._cluster_arr: np.ndarray | None = None

    def _prepare_data(
        self, cluster_var: str | None = None
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray, list[bool], np.ndarray | None]:
        """
        Prepare design matrices and dependent variable for 2SLS.

        Returns
        -------
        X : np.ndarray
            Regressor matrix (n x k_x).
        Z : np.ndarray
            Instrument matrix (n x k_z).
        y : np.ndarray
            Dependent variable (n,).
        sample_mask : list[bool]
            Boolean mask of retained observations.
        cluster_arr : np.ndarray or None
            Cluster variable values (if provided).
        """
        all_vars = [self.y] + self.x_exog + self.x_endog + self.instruments
        conflicts = set(self.x_endog).intersection(self.x_exog + self.instruments)
        if conflicts:
            raise ValueError(f"An endogenous variable cannot also be an instrument or control: {sorted(conflicts)}")
        if self.y in self.x_endog + self.x_exog + self.instruments:
            raise ValueError("The dependent variable cannot be a regressor or instrument.")
        excluded = [name for name in dict.fromkeys(self.instruments) if name not in self.x_exog]
        if cluster_var is not None and cluster_var not in all_vars:
            all_vars.append(cluster_var)

        df = estimation_frame(self.data, all_vars)
        n_input_rows = len(df)

        # Drop missing values
        if self.missing == "drop":
            mask = df.notna().all(axis=1)
            df = df[mask]
        else:
            raise ValueError(f"missing='{self.missing}' not supported")

        sample_mask = mask.tolist()

        y = df[self.y].values.astype(np.float64)

        # Extract cluster variable if provided
        cluster_arr = None
        if cluster_var is not None:
            cluster_arr = df[cluster_var].values

        # Build regressor matrix X = [x_endog, x_exog, constant]
        x_names = []
        X_cols = []
        for var in self.x_endog:
            X_cols.append(df[var].values.astype(np.float64))
            x_names.append(var)
        for var in self.x_exog:
            X_cols.append(df[var].values.astype(np.float64))
            x_names.append(var)
        if self.add_constant:
            X_cols.append(np.ones(len(df)))
            x_names.append("_cons")
        X = np.column_stack(X_cols) if X_cols else np.zeros((len(df), 0))

        # Build instrument matrix Z = [instruments, x_exog, constant]
        z_names = []
        Z_cols = []
        for var in excluded:
            Z_cols.append(df[var].values.astype(np.float64))
            z_names.append(var)
        for var in self.x_exog:
            Z_cols.append(df[var].values.astype(np.float64))
            z_names.append(var)
        if self.add_constant:
            Z_cols.append(np.ones(len(df)))
            z_names.append("_cons")
        Z = np.column_stack(Z_cols) if Z_cols else np.zeros((len(df), 0))

        # Detect collinearity in X first, then in the combined [X, instruments] matrix
        # to catch instruments that are collinear with X regressors (IV-04).
        X, dropped_x, kept_x = self._detect_collinearity(X, x_names)
        self._coef_names = [x_names[i] for i in kept_x]

        # Build unique instrument columns (those not already in X)
        inst_only_names = []
        inst_only_cols = []
        for var in excluded:
            if var not in x_names:
                inst_only_names.append(var)
                inst_only_cols.append(df[var].values.astype(np.float64))
        if inst_only_cols:
            inst_only = np.column_stack(inst_only_cols)
            xz = np.column_stack([X, inst_only])
            xz_names = self._coef_names + inst_only_names
            _, dropped_xz, kept_xz = self._detect_collinearity(xz, xz_names)
            # Kept X columns are the ones in kept_xz that are < X.shape[1]
            # Kept instruments are the ones in kept_xz that are >= X.shape[1]
            kept_inst_names = [xz_names[i] for i in kept_xz if i >= X.shape[1]]
        else:
            kept_inst_names = []

        # Z keeps: x_exog (same as X), constant (same as X), and kept instruments
        kept_z = []
        for i, name in enumerate(z_names):
            if name in self._coef_names:
                kept_z.append(i)
            elif name in kept_inst_names:
                kept_z.append(i)

        dropped_z = [z_names[i] for i in range(len(z_names)) if i not in kept_z]
        self._collinear_dropped = dropped_x + dropped_z
        self._inst_names = [z_names[i] for i in kept_z]
        self._excluded_names = [name for name in excluded if name in self._inst_names]

        # Filter Z to remove collinear columns before returning
        Z = Z[:, kept_z]

        self._design_matrix = X
        self._dep_var = y
        self._sample_mask = sample_mask
        self._n_input_rows = n_input_rows

        return X, Z, y, sample_mask, cluster_arr

    def _detect_collinearity(self, X: np.ndarray, names: list[str]) -> tuple[np.ndarray, list[str], list[int]]:
        return detect_collinear_columns(X, names)

    def fit(
        self,
        vce: str = "ols",
        cluster: str | None = None,
        alpha: float = 0.05,
        first: bool = False,
    ) -> ResultSchema:
        """
        Fit 2SLS model.

        Parameters
        ----------
        vce : str
            Variance-covariance estimator type: "ols", "robust", or "cluster".
        cluster : str, optional
            Cluster variable name (required when vce="cluster").
        alpha : float
            Significance level for confidence intervals.
        first : bool
            If True, compute and attach first-stage F-statistics.

        Returns
        -------
        ResultSchema
            Fitted result object.
        """
        if vce not in ("ols", "robust", "cluster"):
            raise ValueError(f"vce='{vce}' not supported. Use 'ols', 'robust', or 'cluster'.")
        if vce == "cluster" and not cluster:
            raise ValueError("cluster variable required when vce='cluster'.")
        if vce != "cluster" and cluster is not None:
            raise ValueError("cluster only used when vce='cluster'.")

        X, Z, y, sample_mask, cluster_arr = self._prepare_data(cluster_var=cluster)
        if len(y) == 0:
            raise ValueError("No observations remain after sample screening (all rows have missing values).")
        if X.shape[1] == 0:
            raise ValueError("Design matrix has 0 columns after sample screening. No regressors available.")
        n = len(y)
        k_x = X.shape[1]
        k_z = Z.shape[1]

        if k_z < k_x:
            raise ValueError(f"Underidentified: need at least {k_x} instruments, have {k_z}")

        X, Z, X_proj, Pi, x_scale, z_scale = iv_projection(X, Z)
        ZtX = Z.T @ X

        # Second stage: OLS of y on X_proj
        XtX_proj = X_proj.T @ X_proj
        Xty_proj = X_proj.T @ y
        beta = np.linalg.solve(XtX_proj, Xty_proj)

        # Structural residuals (using original X, not projected)
        residuals: np.ndarray = y - X @ beta

        # TSS
        if self.add_constant:
            y_mean = np.mean(y)
            tss = float(np.sum((y - y_mean) ** 2))
        else:
            tss = float(np.sum(y**2))

        rss = float(residuals @ residuals)
        mss = tss - rss
        df_model = k_x - int(self.add_constant)

        # Stata omits R-squared for noconstant and for negative structural R-squared.
        r2 = mss / tss if self.add_constant and tss > 0 and mss >= 0 else None
        r2_adj = 1.0 - (1.0 - r2) * (n - 1) / (n - k_x) if r2 is not None and n > k_x else None
        rmse = float(np.sqrt(rss / n))

        # Variance-covariance matrix
        cluster_count = None
        M_inv = np.linalg.inv(XtX_proj)

        if vce == "ols":
            # Stata conventional VCE for 2SLS uses sigma2 = rss / n (no small-sample correction)
            sigma2 = rss / n if n > 0 else 0.0
            cov_beta = sigma2 * M_inv
        elif vce == "robust":
            # ivregress 2sls, vce(robust) does NOT apply HC1 small-sample correction
            e_sq = residuals**2
            XtOmegaX = (X_proj * e_sq[:, np.newaxis]).T @ X_proj
            cov_beta = M_inv @ XtOmegaX @ M_inv
        else:  # cluster
            # Aggregate coefficient influence vectors before taking outer
            # products to retain the rank bound with few clusters.
            assert cluster_arr is not None
            cov_beta, cluster_count = compute_cluster_meat(X_proj @ M_inv, residuals, cluster_arr)
            if cluster_count <= 1:
                raise ValueError(f"cluster-robust VCE requires at least 2 clusters, found {cluster_count}")

        # Restore original units before coefficient reporting and test selection.
        beta = beta / x_scale
        cov_beta = cov_beta / np.outer(x_scale, x_scale)
        # Standard errors
        diag_cov = np.diag(cov_beta)
        diag_cov = np.maximum(diag_cov, 0)
        se = np.sqrt(diag_cov)

        # Without small, ivregress uses z inference and a joint Wald chi2
        # for the structural slopes, regardless of the variance estimator.
        stats = beta / se
        p_values = 2 * norm.sf(np.abs(stats))
        crit = norm.ppf(1 - alpha / 2)
        ci_low = beta - crit * se
        ci_high = beta + crit * se
        wald = None
        if self.add_constant and df_model > 0:
            wald, _ = wald_statistic(beta[:df_model], cov_beta[:df_model, :df_model])

        endog_kept = [name for name in self.x_endog if name in self._coef_names]
        first_stage = {}
        if first:
            first_stage = first_stage_diagnostics(
                X,
                Z,
                X_proj,
                Pi,
                endog_kept,
                constant=self.add_constant,
                vce=vce,
                clusters=[cluster_arr] if cluster_arr is not None else [],
                cluster_count=cluster_count,
                instrument_scales=z_scale,
            )

        # Build result object
        result = ResultSchema()
        result.model = ModelInfo(
            family_metadata={"confidence_level": 100 * (1 - alpha)},
            command="ivregress 2sls",
            estimator_family="iv_2sls",
            dependent_variable=self.y,
            regressors=list(self.x_endog) + list(self.x_exog),
            estimator_name="Two-stage least squares",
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
            df_resid=None,
            rank=len(positive_pivots(cov_beta)),
            rss=rss,
            tss=tss,
            mss=mss,
            rmse=rmse,
            r2=r2,
            r2_adj=r2_adj,
            model_test="Wald chi2" if wald is not None else None,
            model_stat=wald,
            model_df_num=df_model if wald is not None else None,
            model_pvalue=float(chi2.sf(wald, df_model)) if wald is not None else None,
        )
        result.coefficients = [
            CoefficientRow(
                name=name,
                beta=float(beta[i]),
                std_err=float(se[i]),
                t_stat=float(stats[i]),
                p_value=float(p_values[i]),
                ci_low=float(ci_low[i]),
                ci_high=float(ci_high[i]),
            )
            for i, name in enumerate(self._coef_names)
        ]
        result.variance = VarianceInfo(
            row_names=list(self._coef_names),
            values=cov_beta.tolist(),
        )
        result.diagnostics = DiagnosticsInfo(
            cluster_count=cluster_count,
            warnings=[f"Collinear variables dropped: {', '.join(self._collinear_dropped)}"]
            if self._collinear_dropped
            else [],
        )
        excluded = self._excluded_names
        result.iv = IVInfo(
            estimator="2SLS",
            endogenous=endog_kept,
            instruments=excluded,
            excluded_instruments=list(excluded),
            first_stage=[{"name": name, **statistics} for name, statistics in first_stage.items()],
        )
        overidentification_test(result.iv, result.diagnostics.warnings, vce, Z, ZtX, residuals)
        if result.iv.overidentification_label == "Sargan":
            # Preserve the original unstructured Sargan accessors.
            result.sargan = result.iv.overidentification_stat
            result.sargan_df = result.iv.overidentification_df
            result.sargan_p = result.iv.overidentification_pvalue
        result.provenance = ProvenanceInfo(
            source="python",
            stata_version_target="17",
            stata_command=f"ivregress 2sls {self.y} {' '.join(self.x_exog)} ({' '.join(self.x_endog)} = {' '.join(self.instruments)})",
        )
        # Attach first-stage statistics
        if first:
            result.first_stage = first_stage
        result.validate()
        return result


class IVAbsorbingOLS:
    """
    IV with absorbed fixed effects - aligned with Stata's ivreghdfe.

    Parameters
    ----------
    data : pd.DataFrame
        Input data.
    y : str
        Dependent variable name.
    x_exog : list[str]
        Exogenous regressor names.
    x_endog : list[str]
        Endogenous regressor names.
    instruments : list[str]
        Excluded instrument names.
    absorb : str | list[str]
        Categorical variable(s) to absorb. Multiple variables are supported.
    add_constant : bool, default True
        Whether to include a constant term.
    missing : str, default "drop"
        Missing value handling. Only "drop" is supported.
    """

    def __init__(
        self,
        data: pd.DataFrame,
        y: str,
        x_exog: list[str],
        x_endog: list[str],
        instruments: list[str],
        absorb: str | list[str] | list[AbsorbSpec],
        add_constant: bool = True,
        missing: str = "drop",
        drop_singletons: bool = True,
    ):
        self.data = data
        self.y = y
        self.x_exog = list(x_exog)
        self.x_endog = list(x_endog)
        self.instruments = list(instruments)
        self.absorb_vars: list[str] = []
        for spec in [absorb] if isinstance(absorb, str) else absorb:
            if isinstance(spec, AbsorbSpec):
                if spec.slopes:
                    raise NotImplementedError("Absorbed heterogeneous slopes are not supported for IV estimation.")
                self.absorb_vars.append(spec.var)
            else:
                self.absorb_vars.append(spec)
        self.add_constant = add_constant
        self.missing = missing
        self.drop_singletons = drop_singletons
        self._is_fitted = False
        self._design_matrix: np.ndarray
        self._dep_var: np.ndarray
        self._residuals: np.ndarray
        self._beta_reported: np.ndarray
        self._cov_reported: np.ndarray

    def _prepare_data(self, cluster_vars: list[str]) -> tuple[np.ndarray, np.ndarray, np.ndarray, list[bool]]:
        """Screen once and remove categorical effects before building X and Z."""
        if self.missing != "drop":
            raise ValueError(f"missing='{self.missing}' not supported")
        names = self.x_exog + self.x_endog + self.instruments
        all_vars = [self.y, *self.absorb_vars, *names, *cluster_vars]
        # Positional indices preserve sample membership under duplicate labels.
        frame = estimation_frame(self.data, all_vars).reset_index(drop=True)
        df = frame.dropna()
        complete = len(df)
        if self.drop_singletons:
            df = df.iloc[retained_positions(df, self.absorb_vars)]
        self._num_singletons = complete - len(df)
        if not len(df):
            raise ValueError("No observations remain after sample screening and singleton removal.")
        sample_mask = np.zeros(len(frame), dtype=bool)
        sample_mask[df.index.to_numpy()] = True
        self._cluster_arrs = [df[name].to_numpy() for name in cluster_vars]
        self._effective_cluster_names, self._cluster_count = self._effective_clusters(cluster_vars)

        groups = []
        nonnested = []
        for name in self.absorb_vars:
            codes, levels = pd.factorize(df[name], sort=False)
            if len(levels) < 2:
                continue
            groups.append(codes)
            if name in self._effective_cluster_names:
                continue
            if any(
                df.groupby(name, sort=False, observed=True)[c].nunique().max() == 1
                for c in self._effective_cluster_names
            ):
                continue
            nonnested.append(codes)
        self._has_effective_fe = bool(groups)
        self._df_a = float(absorbed_rank(nonnested, nested=len(nonnested) < len(groups)))

        # Transform the outcome, regressors and instruments on the same rows.
        # The raw structural columns suffice to recover all prediction types.
        raw = df[[self.y, *names]].to_numpy(dtype=np.float64)
        self._dep_var = raw[:, 0].copy()
        within = absorb_columns(raw, groups)
        y = within[:, 0]
        design, raw_design = within[:, 1:], raw[:, 1:]
        intercept = self.add_constant and not groups
        if intercept:
            names.insert(0, "_cons")
            design = raw_design = np.column_stack((np.ones(len(df)), raw_design))

        # Drop variables explained entirely by fixed effects before testing
        # collinearity among the surviving controls, endogenous terms and IVs.
        varying = np.flatnonzero(np.any(design != 0, axis=0)).tolist()
        candidates = [names[i] for i in varying]
        _, _, retained = detect_collinear_columns(design[:, varying], candidates)
        keep = [varying[i] for i in retained]
        self._collinear_dropped = [name for i, name in enumerate(names) if i not in keep]
        endog_start = int(intercept) + len(self.x_exog)
        inst_start = endog_start + len(self.x_endog)
        endog = [i for i in keep if endog_start <= i < inst_start]
        instruments = [i for i in keep if i >= inst_start]
        controls = [i for i in keep if int(intercept) <= i < endog_start]
        if intercept:
            controls.append(0)
        if len(instruments) < len(endog):
            raise ValueError(
                f"Underidentified: need at least {len(endog)} excluded instruments, have {len(instruments)}"
            )
        if not endog and self.x_endog:
            raise ValueError("No endogenous regressor has variation after absorption.")
        columns = endog + controls
        if not columns:
            raise ValueError("Design matrix has 0 columns after sample screening.")
        self._coef_names = [names[i] for i in columns]
        self._endog_names = [names[i] for i in endog]
        self._excluded_names = [names[i] for i in instruments]
        self._design_matrix = raw_design[:, columns]
        return design[:, columns], design[:, instruments + controls], y, sample_mask.tolist()

    def _effective_clusters(self, names: list[str]) -> tuple[list[str], int | None]:
        """Use the same cluster dimensions for estimation, first stages and rank tests."""
        clusters = self._cluster_arrs
        if not clusters:
            return [], None
        counts = [len(pd.unique(group)) for group in clusters]
        if len(counts) == 2 and min(counts) < 3:
            # Preserve the existing two-way fallback on every IV path.
            runtime_warnings.warn(
                "A cluster dimension has fewer than 3 clusters. Falling back to the richer one-way cluster dimension.",
                RuntimeWarning,
                stacklevel=3,
            )
            index = int(np.argmax(counts))
            self._cluster_arrs = [clusters[index]]
            names = [names[index]]
            counts = [counts[index]]
        if min(counts) < 2:
            raise ValueError("cluster-robust VCE requires at least 2 clusters.")
        return names, min(counts)

    @staticmethod
    def _estimate(
        X: np.ndarray,
        Z: np.ndarray,
        y: np.ndarray,
        projected: np.ndarray,
        *,
        p: int,
        q: int,
        vce: str,
        clusters: list[np.ndarray],
        estimator: str,
        fuller: float,
        kclass: float | None,
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray, dict]:
        """Estimate on within-transformed data and return unadjusted covariance.

        X and Z start with the endogenous variables and excluded instruments,
        respectively. Included exogenous variables follow in the same order.
        """
        n, k = X.shape
        stats: dict = {}
        lhs = projected.T @ projected
        rhs = projected.T @ y
        if estimator == "liml":
            # Generalized roots of the restricted and unrestricted residual
            # cross-products. Avoid forming either N by N projection matrix.
            if q == p:
                root = 1.0
            else:
                Y = np.column_stack((y, X[:, :p]))
                controls = Z[:, q:]
                restricted = Y
                if controls.shape[1]:
                    restricted = Y - controls @ np.linalg.lstsq(controls, Y, rcond=None)[0]
                full = Y - Z @ np.linalg.lstsq(Z, Y, rcond=None)[0]
                root = float(scipy.linalg.eigvalsh(restricted.T @ restricted, full.T @ full)[0])
            kval = float(kclass) if kclass is not None else root - fuller / (n - Z.shape[1])
            stats.update(liml_lambda=root, liml_k=kval)
            lhs = (1 - kval) * (X.T @ X) + kval * lhs
            rhs = (1 - kval) * (X.T @ y) + kval * rhs

        beta = np.linalg.solve(lhs, rhs)
        residuals: np.ndarray = y - X @ beta
        # GMM uses first-step residuals to construct its efficient weight.
        # ivreg2's robust overidentification statistic uses this same weight.
        weight_errors: np.ndarray = residuals
        over_df = Z.shape[1] - k
        # ivreg2 suppresses J when the full score matrix fails invsym's
        # positive-rank check. A smaller projected block can mask this failure.
        meat = None
        if vce != "ols" and over_df > 0:
            candidate = moment_meat(Z, weight_errors, clusters)
            if len(positive_pivots(candidate)) == Z.shape[1]:
                meat = candidate
        if vce == "ols":
            cov = np.linalg.inv(lhs) * float(residuals @ residuals) / n
        elif estimator == "gmm2s" and over_df > 0:
            if meat is None:
                raise ValueError("Two-step GMM requires a positive definite covariance of the instrument scores.")
            zx = Z.T @ X
            weighted = np.linalg.solve(meat, zx)
            information = zx.T @ weighted
            beta = np.linalg.solve(information, weighted.T @ (Z.T @ y))
            residuals = y - X @ beta
            cov = np.linalg.inv(information)
        else:
            bread = np.linalg.inv(lhs)
            cov = moment_meat(projected @ bread, residuals, clusters)
        cov = (cov + cov.T) / 2

        # e(j) is the Sargan statistic under homoskedasticity. For robust
        # inference, minimizing the weighted moments over the structural
        # coefficients leaves only the directions orthogonal to Z'X.
        j_stat = None
        if over_df > 0:
            if vce == "ols":
                rss = float(residuals @ residuals)
                if rss > 0:
                    fitted = Z @ np.linalg.lstsq(Z, residuals, rcond=None)[0]
                    j_stat = float(n * (fitted @ fitted) / rss)
            elif meat is not None:
                basis = scipy.linalg.null_space(X.T @ Z)
                moment = basis.T @ (Z.T @ residuals)
                variance = basis.T @ meat @ basis
                if basis.shape[1] == over_df and len(positive_pivots(variance)) == over_df:
                    j_stat = float(moment @ np.linalg.solve(variance, moment))
        stats.update(over_stat=j_stat, over_df=over_df)
        if estimator == "gmm2s":
            # Keep the pre-1.5 unstructured GMM slots for existing callers.
            stats.update(hansen_j=j_stat if over_df else 0.0, hansen_j_df=over_df)
        return beta, residuals, cov, stats

    def fit(
        self,
        vce: str = "ols",
        cluster: str | list[str] | None = None,
        alpha: float = 0.05,
        first: bool = False,
        estimator: str = "2sls",
        fuller: float = 0.0,
        kclass: float | None = None,
    ) -> ResultSchema:
        """Fit IV absorbing OLS model."""
        if estimator not in ("2sls", "gmm2s", "liml"):
            raise ValueError(f"estimator='{estimator}' not supported. Use '2sls', 'gmm2s', or 'liml'.")
        if fuller != 0 and estimator != "liml":
            raise ValueError("fuller only valid with estimator='liml'.")
        if kclass is not None and estimator != "liml":
            raise ValueError("kclass only valid with estimator='liml'.")
        if vce not in ("ols", "robust", "cluster"):
            raise ValueError(f"vce='{vce}' not supported. Use 'ols', 'robust', or 'cluster'.")
        if vce == "cluster" and not cluster:
            raise ValueError("cluster variable required when vce='cluster'.")
        if vce != "cluster" and cluster is not None:
            raise ValueError("cluster only used when vce='cluster'.")
        if vce == "cluster" and isinstance(cluster, list) and len(cluster) > 2:
            raise ValueError("Only 1-way and 2-way clustering are supported.")

        cluster_vars = [cluster] if isinstance(cluster, str) else (cluster or [])
        self._is_fitted = False
        X, Z, y_within, sample_mask = self._prepare_data(cluster_vars)
        n = len(y_within)
        n_input_rows = len(sample_mask)
        p, q = len(self._endog_names), len(self._excluded_names)
        k_x_reported = X.shape[1] - int("_cons" in self._coef_names)
        X, Z, projected, pi, x_scale, _ = iv_projection(X, Z)

        clusters, cluster_count = self._cluster_arrs, self._cluster_count
        df_model = float(k_x_reported)
        df_a = self._df_a
        # ivreghdfe counts one absorbed parameter even if all FEs are nested
        # in clusters. The first stage counts excluded instruments in place
        # of endogenous regressors.
        absorbed_df = max(int(df_a), 1) if self._has_effective_fe else 0
        k_eff = X.shape[1] + absorbed_df
        first_k = k_eff - p + q
        if n <= k_eff:
            raise ValueError("Insufficient residual degrees of freedom for absorbed IV estimation.")
        df_resid = float(cluster_count - 1 if cluster_count is not None else n - k_eff)
        beta_reported, residuals, cov_reported, extra_stats = self._estimate(
            X,
            Z,
            y_within,
            projected,
            p=p,
            q=q,
            vce=vce,
            clusters=clusters,
            estimator=estimator,
            fuller=fuller,
            kclass=kclass,
        )
        # ivreghdfe applies the small-sample adjustment to the reported
        # covariance only. It never enters the efficient GMM weight or J.
        if cluster_count is not None:
            cov_reported *= (n - 1) / (n - k_eff) * cluster_count / (cluster_count - 1)
        elif self._has_effective_fe or (vce == "ols" and estimator != "liml"):
            cov_reported *= n / (n - k_eff)
        beta_reported = beta_reported / x_scale
        cov_reported = cov_reported / np.outer(x_scale, x_scale)
        rank = len(positive_pivots(cov_reported))

        rss_struct = float(residuals @ residuals)
        tss_resid = float(np.sum((y_within - y_within.mean()) ** 2))
        r2 = 1 - rss_struct / tss_resid if tss_resid > 0 else 0.0
        rmse_df = n - k_eff if self._has_effective_fe else n
        rmse = float(np.sqrt(rss_struct / rmse_df))
        adj_n = n if self._has_effective_fe else n - int(self.add_constant)
        r2_adj = 1.0 - (1.0 - r2) * adj_n / (n - k_eff) if tss_resid > 0 else 0.0

        endog_names = self._endog_names
        first_stage = {}
        if first:
            first_stage = first_stage_diagnostics(
                X,
                Z,
                projected,
                pi,
                endog_names,
                constant=self.add_constant or self._has_effective_fe,
                vce=vce,
                clusters=clusters,
                effective_k=first_k,
                cluster_count=cluster_count,
            )
        warnings: list[str] = []
        effective_cluster = cluster
        if len(self._effective_cluster_names) < len(cluster_vars):
            effective_cluster = self._effective_cluster_names[0]
            warnings.append(
                f"Requested clustering by {cluster_vars} has a dimension with fewer than three groups. "
                f"Inference uses one-way clustering by {effective_cluster}."
            )
        extra_stats.update(
            weak_instrument_diagnostics(
                X,
                Z,
                p,
                q,
                vce=vce,
                clusters=clusters,
                cluster_count=cluster_count,
                effective_k=first_k,
                estimator=estimator,
                fuller=fuller,
                warnings=warnings,
            )
        )

        self._residuals = residuals
        self._beta_reported = beta_reported
        self._cov_reported = cov_reported

        diag_cov = np.diag(cov_reported)
        se = np.sqrt(np.where(diag_cov > 0, diag_cov, np.nan))

        t_stats = beta_reported / se
        p_values = 2 * t_dist.sf(np.abs(t_stats), df=df_resid)

        t_crit = t_dist.ppf(1 - alpha / 2, df=df_resid)
        ci_low = beta_reported - t_crit * se
        ci_high = beta_reported + t_crit * se

        # ivreg2 tests all reported slopes using the posted covariance.
        f_stat = f_pvalue = None
        if k_x_reported and rss_struct > 0:
            wald, _ = wald_statistic(beta_reported[:k_x_reported], cov_reported[:k_x_reported, :k_x_reported])
            if wald is not None:
                f_stat = wald / df_model
                if not self._has_effective_fe and (vce == "robust" or (vce == "ols" and estimator == "liml")):
                    f_stat *= df_resid / n
                f_pvalue = float(f_dist.sf(f_stat, dfn=df_model, dfd=df_resid))

        result = ResultSchema()
        absorb_var = self.absorb_vars[0] if len(self.absorb_vars) == 1 else None
        estimator_family = f"iv_absorbing_ols_{estimator}"
        result.model = ModelInfo(
            family_metadata={"confidence_level": 100 * (1 - alpha)},
            command="ivreghdfe",
            estimator_family=estimator_family,
            dependent_variable=self.y,
            regressors=list(self.x_endog) + list(self.x_exog),
            estimator_name=estimator.upper(),
            vcetype=vce,
            absorb_var=absorb_var,
            absorb_vars=self.absorb_vars,
            cluster_var=effective_cluster,
            has_constant=self.add_constant,
        )
        if effective_cluster != cluster:
            result.model.family_metadata["requested_cluster"] = list(cluster_vars)
        result.sample = SampleInfo(
            nobs=n,
            n_input_rows=n_input_rows,
            sample_mask=sample_mask,
        )
        result.fit = FitInfo(
            df_model=df_model,
            df_resid=df_resid,
            df_a=df_a,
            rank=rank,
            rss=rss_struct,
            tss=tss_resid,
            mss=tss_resid - rss_struct,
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
        )
        result.coefficients = [
            CoefficientRow(
                name=name,
                beta=float(beta_reported[i]),
                std_err=float(se[i]),
                t_stat=float(t_stats[i]),
                p_value=float(p_values[i]),
                ci_low=float(ci_low[i]),
                ci_high=float(ci_high[i]),
            )
            for i, name in enumerate(self._coef_names)
        ]
        result.variance = VarianceInfo(
            row_names=list(self._coef_names),
            values=cov_reported.tolist(),
        )
        if rank < len(beta_reported):
            warnings.append(
                "Coefficient covariance lacks full positive rank. The model F uses independent restrictions. "
                "Inference is unavailable for coefficients with nonpositive variance."
            )
        if any(row["f_stat"] is None for row in first_stage.values()):
            warnings.append("A first-stage F test is unavailable because its covariance lacks full positive rank.")
        if self._collinear_dropped:
            warnings.append(f"Collinear variables dropped: {', '.join(self._collinear_dropped)}")
        if getattr(self, "_num_singletons", 0) > 0:
            warnings.append(f"Singleton observations dropped: {self._num_singletons}")
        if not self._has_effective_fe and self.absorb_vars:
            warnings.append(
                "The absorb variables have one level. StataFlow retains the ivreg2 intercept convention "
                "for this case, which can differ from ivreghdfe's small-sample inference."
            )
        over_df = extra_stats.pop("over_df")
        over_stat = extra_stats.pop("over_stat")
        over_label = over_p = None
        if over_stat is not None:
            over_label = "Sargan" if vce == "ols" else "Hansen J"
            over_p = float(chi2.sf(over_stat, over_df))
            if estimator == "gmm2s":
                extra_stats["hansen_j_p"] = over_p
            if over_label == "Sargan":
                extra_stats.update(sargan=over_stat, sargan_df=over_df, sargan_p=over_p)
        elif over_df:
            warnings.append(
                "Overidentification test unavailable because the moment covariance is not positive definite."
            )
        widstat = extra_stats.get("widstat", np.nan)
        sy_10pct = extra_stats.get("sy_10pct", np.nan)
        if vce == "ols" and not np.isnan(widstat) and not np.isnan(sy_10pct) and widstat < sy_10pct:
            warnings.append(
                f"Weak instrument test: F = {widstat:.2f} < Stock-Yogo 10% critical value ({sy_10pct:.2f}). "
                f"Instruments may be weak."
            )
        result.diagnostics = DiagnosticsInfo(
            residual_df_correction=None,
            cluster_count=cluster_count,
            widstat=None if np.isnan(widstat) else float(widstat),
            idstat=None if np.isnan(extra_stats.get("idstat", np.nan)) else float(extra_stats["idstat"]),
            iddf=None if np.isnan(extra_stats.get("iddf", np.nan)) else float(extra_stats["iddf"]),
            idp=None if np.isnan(extra_stats.get("idp", np.nan)) else float(extra_stats["idp"]),
            hansen_j=over_stat if over_label == "Hansen J" else None,
            hansen_j_df=over_df if over_label == "Hansen J" else None,
            hansen_j_pvalue=over_p if over_label == "Hansen J" else None,
            warnings=warnings,
        )
        result.iv = IVInfo(
            estimator=estimator.upper(),
            endogenous=endog_names,
            instruments=list(self._excluded_names),
            excluded_instruments=list(self._excluded_names),
            underidentification_stat=result.diagnostics.idstat,
            underidentification_df=result.diagnostics.iddf,
            underidentification_pvalue=result.diagnostics.idp,
            weak_identification_stat=result.diagnostics.widstat,
            weak_identification_label="Cragg-Donald Wald F" if vce == "ols" else "Kleibergen-Paap rk Wald F",
            weak_identification_critical_value=(None if vce != "ols" or np.isnan(sy_10pct) else float(sy_10pct)),
            overidentification_label=over_label,
            overidentification_stat=over_stat,
            overidentification_df=over_df if over_stat is not None else None,
            overidentification_pvalue=over_p,
            first_stage=[{"name": name, **statistics} for name, statistics in first_stage.items()],
        )
        cmd_name = "ivreghdfe"
        endog_str = " ".join(self.x_endog)
        exog_str = " ".join(self.x_exog)
        inst_str = " ".join(self.instruments)
        opt_parts = [f"absorb({' '.join(self.absorb_vars)})"]
        if estimator == "gmm2s":
            opt_parts.append("gmm2s")
        elif estimator == "liml":
            opt_parts.append("liml")
            if fuller > 0:
                opt_parts.append(f"fuller({int(fuller)})")
            if kclass is not None:
                opt_parts.append(f"kclass({kclass})")
        stata_cmd = f"{cmd_name} {self.y} {exog_str} ({endog_str} = {inst_str}), {' '.join(opt_parts)}"
        result.provenance = ProvenanceInfo(
            source="python",
            stata_version_target="17",
            stata_command=stata_cmd,
        )
        if first:
            result.first_stage = first_stage

        # Attach estimator-specific diagnostics without changing ResultSchema
        for key, value in extra_stats.items():
            setattr(result, key, value)
        result.validate()
        self._is_fitted = True
        result._attach_model(self)
        return result

    def predict(self, type: str = "xb", newdata: pd.DataFrame | None = None) -> np.ndarray:
        """Generate predictions after fitting."""
        if newdata is not None:
            raise NotImplementedError("IVAbsorbingOLS.predict does not support out-of-sample newdata.")
        if not self._is_fitted:
            raise ValueError("Model has not been fitted. Call fit() first.")
        if type not in ("xb", "residuals", "d", "xbd", "dresiduals", "stdp"):
            raise ValueError(
                f"type='{type}' not supported for IVAbsorbingOLS. "
                "Use 'xb', 'residuals', 'd', 'xbd', 'dresiduals', or 'stdp'."
            )

        if type == "residuals":
            return self._residuals.copy()
        if type == "xbd":
            return np.asarray(self._dep_var - self._residuals)
        if type == "stdp":
            variance = np.sum((self._design_matrix @ self._cov_reported) * self._design_matrix, axis=1)
            return np.asarray(np.sqrt(np.maximum(variance, 0)))
        xb = np.asarray(self._design_matrix @ self._beta_reported)
        if type == "xb":
            return xb
        if type == "d":
            return np.asarray(self._dep_var - self._residuals - xb)
        return np.asarray(self._dep_var - xb)
