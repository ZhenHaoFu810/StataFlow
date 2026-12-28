"""
AbsorbingOLS estimator - aligned with Stata's areg and reghdfe commands.

Implements linear regression with absorbed categorical fixed effects
using dense dummy regression or alternating projections.
Supports single and multiple absorption variables.
"""

from __future__ import annotations

import re
import warnings as python_warnings
from types import SimpleNamespace

import numpy as np
import pandas as pd
from scipy.stats import f as f_dist
from scipy.stats import t as t_dist

from stataflow.estimators._absorb_spec import AbsorbSpec
from stataflow.estimators._absorption import absorb_columns, absorbed_rank, group_anchors, solve_design
from stataflow.estimators._sample import estimation_frame, normalize_aweights, numeric_weights, retained_positions
from stataflow.estimators._vce_utils import (
    compute_cluster_meat,
    compute_multiway_cluster_vce,
    fix_psd_reghdfe,
    panel_wald,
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


class AbsorbingOLS:
    """
    Absorbing OLS estimator aligned with Stata's areg / reghdfe.

    Parameters
    ----------
    data : pd.DataFrame
        Input data.
    y : str
        Dependent variable name.
    x : list[str]
        Independent variable names.
    absorb : str | list[str]
        Categorical variable(s) to absorb. Multiple variables are supported.
        Note: a bare string selects Stata ``areg`` semantics; a list (even of
        length one) selects ``reghdfe`` semantics. The two modes use different
        cluster small-sample rank rules (see ``_cluster_k_eff``).
    add_constant : bool, default True
        Whether to include a constant term.
    missing : str, default "drop"
        Missing value handling. Only "drop" is supported.
    """

    def __init__(
        self,
        data: pd.DataFrame,
        y: str,
        x: list[str],
        absorb: str | list[str] | list[AbsorbSpec] | AbsorbSpec,
        add_constant: bool = True,
        missing: str = "drop",
        drop_singletons: bool = True,
        technique: str = "auto",
        weights: np.ndarray | None = None,
        weight_type: str | None = None,
    ):
        self.data = data
        self.y = y
        self.x = list(x)

        # Normalise absorb to a list of AbsorbSpec
        if isinstance(absorb, AbsorbSpec):
            absorb_specs = [absorb]
            self._reghdfe_mode = False  # single AbsorbSpec → areg semantics
        elif isinstance(absorb, str):
            # Parse slope syntax if present
            if "#c." in absorb or "##c." in absorb:
                from stataflow.compat.stata.factor_variables import parse_absorb

                absorb_specs = parse_absorb(absorb)
                self._reghdfe_mode = True  # slope syntax → reghdfe semantics
            else:
                absorb_specs = [AbsorbSpec(var=absorb, slopes=[], has_intercept=True)]
                self._reghdfe_mode = False
        else:
            if not absorb:
                raise ValueError("absorb must include at least one fixed effect")
            absorb_specs = [
                spec if isinstance(spec, AbsorbSpec) else AbsorbSpec(var=spec, slopes=[], has_intercept=True)
                for spec in absorb
            ]
            self._reghdfe_mode = True

        self.absorb_specs = absorb_specs
        self.absorb_vars = [spec.var for spec in absorb_specs]
        self.add_constant = add_constant and any(spec.has_intercept for spec in absorb_specs)
        self.missing = missing
        self.drop_singletons = drop_singletons
        if technique not in ("auto", "lsdv", "map"):
            raise ValueError("technique must be 'auto', 'lsdv', or 'map'")
        self.technique = technique
        self._weights_input = weights
        self._weight_type = weight_type
        self._weights: np.ndarray | None = None

        # Internal state
        self._dep_var: np.ndarray
        self._residuals: np.ndarray
        self._effects: dict[str, pd.Series] | None = None
        self._coef_names: list[str] = []
        self._collinear_dropped: list[str] = []
        self._n_input_rows: int = 0
        self._df_a: float = 0.0
        self._cluster_arrs: list[np.ndarray] = []
        self._cluster_vars: list[str] = []

        # FE factor info for MAP
        self._fe_info: list[dict] = []

        # Fitted state
        self._is_fitted: bool = False
        self._beta_reported: np.ndarray | None = None
        self._cov_reported: np.ndarray | None = None
        self._result: ResultSchema | None = None

    def _use_map(self, fe_info: list[dict]) -> bool:
        """Decide whether to use MAP iterative absorption."""
        if self.technique == "map":
            return True
        if self.technique == "lsdv":
            return False
        if any(info["slopes"] for info in fe_info):
            return False
        # QR on thousands of dummy columns is expensive even for short panels.
        total = sum(int(info["num_levels"]) for info in fe_info)
        return total > 128 or self._n_input_rows * total > 1_000_000

    def _detect_collinearity(self, X: np.ndarray, names: list[str]) -> tuple[np.ndarray, list[str], list[int]]:
        from stataflow.estimators._vce_utils import detect_collinear_columns

        return detect_collinear_columns(X, names)

    @staticmethod
    def _compute_dkraay_vce(
        influence: np.ndarray,
        residuals: np.ndarray,
        timevar: np.ndarray,
        bw: int | None,
        k_full: float,
    ) -> tuple[np.ndarray, float, int]:
        """Aggregate coefficient scores by time and apply a Bartlett kernel."""
        n = len(residuals)
        labels, codes = np.unique(timevar, return_inverse=True)
        periods = len(labels)
        if periods < 2:
            raise ValueError("dkraay inference requires at least 2 distinct time periods")
        if bw is None:
            bw = int(np.floor(4 * (periods / 100) ** (2 / 9))) + 1
        width = min(bw, periods)
        scores = np.column_stack([np.bincount(codes, residuals * col, minlength=periods) for col in influence.T])
        cov: np.ndarray = scores.T @ scores
        for lag in range(1, width):
            cross = scores[lag:].T @ scores[:-lag]
            cov += (1 - lag / width) * (cross + cross.T)
        cov *= (n - 1) / (n - k_full) * periods / (periods - 1)
        return cov, min(float(periods - 1), n - k_full), periods

    # _compute_cluster_meat, _fix_psd, _fix_psd_reghdfe, _compute_multiway_cluster_vce
    # are imported from _vce_utils (ADR-0004).

    def _cluster_k_eff(self, k_x: int) -> int:
        """Effective rank for cluster small-sample adjustment.

        Command-owned formulas (must not be shared blindly):

        * **reghdfe**: ``k_eff = k_x + df_a + nested_adj``, where ``nested_adj``
          is 1 if any absorbed FE is nested in a cluster variable. Nested FE
          levels are already excluded from ``df_a`` in reghdfe mode.
        * **areg**: ``k_eff = k_x + 1_{const} + df_a``. Stata ``areg`` keeps
          absorbed rank in ``e(df_a)`` even when FE is nested in cluster and
          counts the reported intercept in the finite-sample factor.
        """
        if not self._reghdfe_mode:
            const_adj = 1 if self.add_constant else 0
            return k_x + const_adj + int(round(self._df_a))

        return k_x + int(round(self._df_a)) + int(self._nested_levels > 0)

    def _fe_is_nested_in_cluster(self, info: dict) -> bool:
        """Return whether each FE level belongs to one cluster level."""
        if not self._cluster_vars:
            return False
        fe_var = info["var"]
        if fe_var in self._cluster_vars:
            return True
        codes = info["levels_int"]
        for values in self._cluster_arrs:
            cluster_codes, _ = pd.factorize(values, sort=False)
            # Each FE level must map to exactly one cluster. The last label
            # seen for a level suffices for an exact, linear-time check.
            last = np.empty(info["num_levels"], dtype=np.intp)
            last[codes] = cluster_codes
            if np.array_equal(last[codes], cluster_codes):
                return True
        return False

    def _reghdfe_coefficient_scales(self, y: np.ndarray) -> np.ndarray:
        """Return reghdfe's coefficient rescaling factors."""
        x_names = [name for name in self._coef_names if name != "_cons"]
        y_sd = max(float(np.std(y, ddof=1)), 1e-3)
        x_sd = np.maximum(
            np.std(self._df[x_names].to_numpy(), axis=0, ddof=1),
            1e-3,
        )
        scales = x_sd / y_sd
        if "_cons" in self._coef_names:
            scales = np.concatenate([scales, [1.0 / y_sd]])
        return np.asarray(scales)

    def _prepare_data(
        self,
        cluster_vars: list[str] | None = None,
        *,
        sample_filter: np.ndarray | None = None,
        timevar: str | None = None,
    ) -> tuple[np.ndarray, np.ndarray, list[bool], int, list[dict]]:
        """Screen once, retain original positions and factorize all absorbed groups."""
        if self.missing != "drop":
            raise ValueError(f"missing='{self.missing}' not supported")
        cluster_var_list = cluster_vars or []
        slope_vars = [name for spec in self.absorb_specs for name in spec.slopes]
        all_vars = [self.y, *self.absorb_vars, *self.x, *slope_vars, *cluster_var_list]
        if timevar is not None:
            all_vars.append(timevar)

        df = estimation_frame(self.data, all_vars)
        self._n_input_rows = len(df)
        mask = df.notna().all(axis=1).to_numpy(dtype=bool, copy=True)
        if sample_filter is not None:
            mask &= sample_filter
        weights = None
        if self._weights_input is not None:
            weights = numeric_weights(self._weights_input, len(df))
            if np.any(weights[mask] < 0):
                raise ValueError("weights must be nonnegative")
            mask &= weights > 0
        if not mask.all():
            df = df.iloc[mask]
        self._num_singletons = 0
        if self.drop_singletons:
            rows = retained_positions(df, self.absorb_vars)
            self._num_singletons = len(df) - len(rows)
            if self._num_singletons:
                # Keep the positional mask separate from the user's columns.
                positions = np.flatnonzero(mask)[rows]
                mask.fill(False)
                mask[positions] = True
                df = df.iloc[rows]
        if df.empty:
            raise ValueError("No observations remain after sample screening and singleton removal.")
        self._weights = normalize_aweights(weights[mask]) if weights is not None else None
        sample_mask = mask.tolist()
        self._df = df
        y = df[self.y].to_numpy(dtype=float)
        self._cluster_vars = list(cluster_var_list)
        self._cluster_arrs = [df[cv].to_numpy() for cv in cluster_var_list]

        # Keep compact codes for all solvers and for PPML's within step.
        X = df[self.x].to_numpy(dtype=float)
        if not np.isfinite(y).all() or not np.isfinite(X).all():
            raise ValueError("Outcome and regressors must be finite after sample screening")
        self._fe_info = []
        for spec in self.absorb_specs:
            codes, levels = pd.factorize(df[spec.var], sort=True)
            slopes = [df[name].to_numpy(dtype=float) for name in spec.slopes]
            if any(not np.isfinite(column).all() for column in slopes):
                raise ValueError("Absorbed slopes must contain only finite values")
            self._fe_info.append(
                {
                    "var": spec.var,
                    "levels": levels,
                    "levels_int": codes,
                    "num_levels": len(levels),
                    "counts": np.bincount(codes),
                    "slopes": spec.slopes,
                    "slope_arrays": slopes,
                    "has_intercept": spec.has_intercept,
                }
            )
        # Screen collinearity in the projected design. Shared locations can
        # otherwise make independently varying regressors appear identical.
        self._collinear_dropped = []
        self._coef_names = list(self.x) + (["_cons"] if self.add_constant else [])
        self._dep_var = y
        self._compute_df_a()
        return X, y, sample_mask, self._n_input_rows, self._fe_info

    def _compute_df_a(self) -> None:
        """Count nonredundant intercepts, heterogeneous slopes and nested effects."""
        active: list[np.ndarray] = []
        self._nested_levels = 0
        slope_rank = 0
        for info in self._fe_info:
            codes = info["levels_int"]
            if info["has_intercept"]:
                if self._reghdfe_mode and self._fe_is_nested_in_cluster(info):
                    self._nested_levels += info["num_levels"]
                else:
                    active.append(codes)
            # reghdfe DoF.mata counts constant slopes as redundant with an
            # intercept. Without one, only zero slopes are redundant.
            for values in info["slope_arrays"]:
                scale = max(float(np.std(values, ddof=1)), 1e-3)
                groups = pd.Series(values / scale).groupby(codes, sort=False)
                low, high = groups.min().to_numpy(), groups.max().to_numpy()
                variation = high - low if info["has_intercept"] else abs(high) + abs(low)
                slope_rank += int(np.count_nonzero(variation > 1e-6))
        df_a = slope_rank + absorbed_rank(active, nested=self._nested_levels > 0)
        if not self._reghdfe_mode and self.add_constant:
            df_a -= 1
        self._df_a = float(max(df_a, 0))

    def _fit_map(
        self,
        X: np.ndarray,
        y: np.ndarray,
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Remove categorical effects and recover the mean intercept's influence."""
        w = self._weights
        within = absorb_columns(np.column_stack([y, X]), [info["levels_int"] for info in self._fe_info], w)
        y_partial, X_partial = within[:, 0], within[:, 1:]
        names = [name for name in self._coef_names if name != "_cons"]
        varying = np.any(X_partial != 0, axis=0)
        self._collinear_dropped.extend(name for name, keep in zip(names, varying, strict=True) if not keep)
        active = [name for name, keep in zip(names, varying, strict=True) if keep]
        X_partial, dropped, retained = self._detect_collinearity(X_partial[:, varying], active)
        self._collinear_dropped.extend(dropped)
        self._coef_names = [active[i] for i in retained]
        beta, residuals, influence = solve_design(X_partial, y_partial, w)
        if self.add_constant:
            xbar = np.average(X[:, varying][:, retained], axis=0, weights=w) if retained else np.empty(0)
            intercept = np.average(y, weights=w) - xbar @ beta
            beta = np.append(beta, intercept)
            influence = np.column_stack([influence, 1.0 / len(y) - influence @ xbar])
            self._coef_names.append("_cons")
        self._effects = None
        return beta, residuals, influence

    def _fit_lsdv(
        self,
        X: np.ndarray,
        y: np.ndarray,
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Fit dummies and transform their estimates to the reported parameterization."""
        n = len(y)
        ncols = sum(info["num_levels"] * (int(info["has_intercept"]) + len(info["slopes"])) for info in self._fe_info)
        if n * ncols * 8 > 2 * 1024**3:
            python_warnings.warn(
                "LSDV design exceeds 2 GiB. For categorical effects consider technique='map'.",
                ResourceWarning,
                stacklevel=2,
            )
        columns = [np.ones(n)] if self.add_constant else []
        names = ["_cons"] if self.add_constant else []
        intercept_spanned = self.add_constant
        positions: dict[str, list[tuple[int, int]]] = {}
        slope_origins: dict[str, list[tuple[int, int, float]]] = {}
        for info in self._fe_info:
            var, codes = info["var"], info["levels_int"]
            positions[var] = []
            slope_origins[var] = []
            # With group intercepts the time origin is arbitrary. Removing
            # it preserves the quadratic term for calendar years such as 2000.
            anchors = group_anchors(codes, info["num_levels"]) if info["has_intercept"] and info["slopes"] else None
            for index in range(info["num_levels"]):
                level = (codes == index).astype(float)
                if info["has_intercept"] and (index or not intercept_spanned):
                    positions[var].append((index, len(names)))
                    names.append(f"__absorb_{var}_{index}")
                    columns.append(level)
                for slope, values in zip(info["slopes"], info["slope_arrays"], strict=True):
                    if anchors is not None:
                        origin = float(values[anchors[index]])
                        slope_origins[var].append((index, len(names), origin))
                        values = values - origin
                    names.append(f"__absorb_{var}_{index}#c.{slope}")
                    columns.append(level * values)
            intercept_spanned |= info["has_intercept"]

        # Give absorbed directions priority over collinear user regressors.
        start = len(names)
        first = next((info for info in self._fe_info if info["has_intercept"]), None)
        target, shifted = y, X
        if first is not None:
            partial = absorb_columns(np.column_stack([y, X]), [first["levels_int"]], self._weights)
            target, shifted = partial[:, 0], partial[:, 1:]
        shifted, redundant, candidates = self._detect_collinearity(shifted, self.x)
        self._collinear_dropped.extend(redundant)
        names.extend(self.x[i] for i in candidates)
        raw = np.column_stack([*columns, shifted])
        scale = np.linalg.norm(raw, axis=0)
        _, dropped, kept = self._detect_collinearity(raw / np.where(scale > 0, scale, 1), names)
        self._collinear_dropped.extend(name for name in dropped if not name.startswith("__absorb_"))
        reduced = {old: new for new, old in enumerate(kept)}
        self._coef_names = [names[i] for i in kept if i >= start]
        x_indices = [reduced[i] for i in kept if i >= start]
        design = raw[:, kept]
        self._lsdv_rank = design.shape[1]
        x_kept = [candidates[i - start] for i in kept if i >= start]
        report = np.zeros((len(x_indices) + int(self.add_constant), len(kept)))
        report[np.arange(len(x_indices)), x_indices] = 1
        if self.add_constant:
            report[-1, :] = np.average(design, axis=0, weights=self._weights)
            if x_kept:
                report[-1, x_indices] -= np.average(X[:, x_kept], axis=0, weights=self._weights)
            self._coef_names.append("_cons")
        beta, residuals, influence = solve_design(design, target, self._weights, report)
        estimates = report @ beta
        if self.add_constant:
            estimates[-1] += np.average(y - target, weights=self._weights)
        self._effects = {}
        for info in self._fe_info:
            var = info["var"]
            effects = np.zeros(info["num_levels"])
            for index, original in positions[var]:
                if original in reduced:
                    effects[index] = beta[reduced[original]]
            for index, original, origin in slope_origins[var]:
                if original in reduced:
                    effects[index] -= origin * beta[reduced[original]]
            if info is first:
                locations = y - target
                if x_kept:
                    locations -= (X[:, x_kept] - design[:, x_indices]) @ beta[x_indices]
                effects += np.bincount(info["levels_int"], locations) / info["counts"]
            if self.add_constant:
                effects -= np.average(effects[info["levels_int"]], weights=self._weights)
            self._effects[var] = pd.Series(effects, index=info["levels"])
        return estimates, residuals, influence

    def _coefficient_covariance(
        self,
        influence: np.ndarray,
        residuals: np.ndarray,
        y: np.ndarray,
        rss: float,
        vce: str,
        k_x: int,
        timevar: str | None,
        bw: int | None,
    ) -> tuple[np.ndarray, float, int | None]:
        """Build the sandwich only for reported coefficients, in either solver."""
        n = len(residuals)
        k_full = k_x + self._df_a + int(self.add_constant and not self._reghdfe_mode)
        df_r = float(n - k_full)
        if df_r == 0 and vce in ("ols", "robust"):
            return np.zeros((influence.shape[1], influence.shape[1])), 0.0, None
        if df_r <= 0:
            raise ValueError("No residual degrees of freedom after absorbing fixed effects")
        w = self._weights
        if vce == "ols":
            left = influence.T if w is None else influence.T * w
            return (rss / df_r) * (left @ influence), df_r, None

        scores = residuals if w is None else w * residuals
        if vce == "robust":
            weighted = influence * scores[:, None]
            return n / df_r * (weighted.T @ weighted), df_r, None
        if vce == "dkraay":
            return self._compute_dkraay_vce(influence, scores, self._df[timevar].to_numpy(), bw, k_full)

        k_eff = self._cluster_k_eff(k_x)
        if n <= k_eff:
            raise ValueError("No residual degrees of freedom for cluster correction")
        if len(self._cluster_arrs) == 1:
            meat, count = compute_cluster_meat(influence, scores, self._cluster_arrs[0])
            cov = (n - 1) / (n - k_eff) * count / (count - 1) * meat
        else:
            cov, count = compute_multiway_cluster_vce(
                influence,
                scores,
                np.eye(influence.shape[1]),
                self._cluster_arrs,
                k_eff,
                n,
            )
            cov = fix_psd_reghdfe(
                cov,
                constant_index=k_x if self.add_constant else None,
                coefficient_scales=self._reghdfe_coefficient_scales(y),
            )
        reference_df = min(df_r, count - 1) if self._reghdfe_mode else count - 1
        return cov, float(reference_df), count

    def fit(
        self,
        vce: str = "ols",
        cluster: str | list[str] | None = None,
        alpha: float = 0.05,
        savefe: bool = False,
        timevar: str | None = None,
    ) -> ResultSchema:
        """
        Fit absorbing OLS model.

        Parameters
        ----------
        vce : str
            Variance-covariance estimator type. "ols", "robust", "cluster",
            or "dkraay" supported.
        cluster : str | list[str], optional
            Cluster variable name(s) (required when vce="cluster").
            Supports 1-way or 2-way clustering.
        alpha : float
            Significance level for confidence intervals.
        timevar : str, optional
            Time variable name (required when vce="dkraay").

        Returns
        -------
        ResultSchema
            Fitted result object.
        """
        if not 0 < alpha < 1:
            raise ValueError("alpha must be between 0 and 1")
        is_dkraay = vce.startswith("dkraay")
        if timevar is not None and not is_dkraay:
            raise ValueError("timevar is only valid for vce='dkraay'")
        vce_core = "dkraay" if is_dkraay else vce
        bw = None
        if is_dkraay and vce != "dkraay":
            match = re.fullmatch(r"dkraay(?:_|\s+)([0-9]+)", vce)
            if not match or int(match[1]) < 1:
                raise ValueError("dkraay bandwidth must be an integer >= 1, e.g. 'dkraay 2'")
            bw = int(match[1])

        if vce_core not in ("ols", "robust", "cluster", "dkraay"):
            raise ValueError(f"vce='{vce}' not supported.")
        if vce_core == "cluster" and cluster is None:
            raise ValueError("cluster variable required when vce='cluster'.")
        if vce_core == "dkraay" and timevar is None:
            raise ValueError("timevar required when vce='dkraay'.")
        if vce_core == "dkraay" and cluster is not None:
            raise ValueError("cluster is not compatible with vce='dkraay'.")
        if vce_core not in ("cluster", "dkraay") and cluster is not None:
            raise ValueError("cluster only used when vce='cluster'.")
        if vce_core == "cluster" and isinstance(cluster, list) and len(cluster) > 2:
            raise ValueError("Only 1-way and 2-way clustering are supported.")

        cluster_vars = [cluster] if isinstance(cluster, str) else cluster
        if is_dkraay and timevar is not None:
            # reghdfe treats the time variable as the cluster dimension when
            # deciding which absorbed effects are redundant for this VCE.
            cluster_vars = [timevar]

        X, y, sample_mask, n_input_rows, fe_info = self._prepare_data(
            cluster_vars=cluster_vars, timevar=timevar if is_dkraay else None
        )
        if any(pd.Series(ca).nunique() < 2 for ca in self._cluster_arrs):
            if is_dkraay:
                raise ValueError("dkraay inference requires at least 2 distinct time periods")
            raise ValueError("cluster-robust VCE requires at least 2 clusters in each dimension")
        use_map = is_dkraay or (self._use_map(fe_info) and not (self.technique == "auto" and savefe))
        if use_map and any(spec.slopes for spec in self.absorb_specs):
            raise NotImplementedError("MAP does not support slope absorption. Use technique='lsdv'.")
        if use_map and savefe:
            raise NotImplementedError("savefe not supported with technique='map'. Use technique='lsdv'.")
        solve = self._fit_map if use_map else self._fit_lsdv
        beta_reported, residuals, influence = solve(X, y)
        if not len(beta_reported):
            raise ValueError("No estimable coefficients remain after fixed-effect absorption")
        n = len(y)
        k_x = len(beta_reported) - int(self.add_constant)
        df_a = self._df_a
        if vce_core in ("cluster", "dkraay"):
            # Nesting changes the small-sample correction but cannot restore
            # residual variation. Count the actual slope columns for LSDV.
            if not use_map:
                saturated = n <= self._lsdv_rank
            elif n <= k_x + df_a + self._nested_levels:
                saturated = n <= k_x + absorbed_rank([info["levels_int"] for info in fe_info])
            else:
                saturated = False
            if saturated:
                raise ValueError("No residual degrees of freedom for clustered fixed-effect inference")
        w = self._weights
        has_intercept = any(group.has_intercept for group in self.absorb_specs)
        centered = y - np.average(y, weights=w) if has_intercept else y
        rss = float(residuals @ residuals if w is None else w @ (residuals**2))
        tss = float(centered @ centered if w is None else w @ (centered**2))
        cov_reported, df_resid, cluster_count = self._coefficient_covariance(
            influence, residuals, y, rss, vce_core, k_x, timevar, bw
        )

        f_stat, slope_rank, _ = panel_wald(
            beta_reported[:k_x], cov_reported[:k_x, :k_x], native_test=not self._reghdfe_mode
        )
        f_pvalue = f_dist.sf(f_stat, k_x, df_resid) if f_stat is not None else None
        df_model = float(k_x)
        rank = k_x
        mss: float | None = tss - rss
        if self._reghdfe_mode:
            rmse_df = n - k_x - df_a - self._nested_levels
        else:
            rank = len(beta_reported)
            rmse_df = n - k_x - df_a - int(self.add_constant)
            if vce_core == "cluster":
                rank = (
                    slope_rank
                    if self._fe_is_nested_in_cluster(fe_info[0])
                    else panel_wald(beta_reported, cov_reported)[1]
                )
                df_model = float(min(k_x, rank))
                if self._cluster_vars != self.absorb_vars:
                    mss = None
        # In areg the RMSE denominator uses the reported model rank. Its
        # adjusted R-squared still uses the rank of the fitted design.
        rmse_denom = rmse_df + k_x - df_model
        rmse = float(np.sqrt(rss / rmse_denom)) if rmse_denom > 0 else float(np.sqrt(rss))
        r2 = 1 - rss / tss if tss > 0 else None
        r2_adj = 1 - rss / rmse_df * (n - int(has_intercept)) / tss if rmse_df > 0 and tss > 0 else None
        se = np.sqrt(np.maximum(np.diag(cov_reported), 0.0))
        if df_resid <= 0:
            se.fill(np.nan)
        t_stats = np.divide(beta_reported, se, out=np.full_like(se, np.nan), where=se > 0)
        p_values = 2 * t_dist.sf(np.abs(t_stats), df=df_resid)
        critical = t_dist.ppf(1 - alpha / 2, df=df_resid)
        ci_low = beta_reported - critical * se
        ci_high = beta_reported + critical * se

        # Build result object
        result = ResultSchema()
        absorb_var = self.absorb_vars[0] if len(self.absorb_vars) == 1 else None
        result.model = ModelInfo(
            family_metadata={"confidence_level": 100 * (1 - alpha)},
            command="reghdfe" if self._reghdfe_mode else "areg",
            estimator_family="absorbing_ols",
            dependent_variable=self.y,
            regressors=list(self.x),
            estimator_name="Absorbing least squares",
            vcetype=vce,
            weight_type=self._weight_type,
            absorb_var=absorb_var,
            absorb_vars=self.absorb_vars,
            cluster_var=cluster if vce_core == "cluster" else None,
            has_constant=self.add_constant,
        )

        result.sample = SampleInfo(
            nobs=n,
            n_input_rows=n_input_rows,
            sample_mask=sample_mask,
            group_count=(int(self._df[self.absorb_vars[0]].nunique()) if len(self.absorb_vars) == 1 else None),
        )
        result.fit = FitInfo(
            df_model=df_model,
            df_resid=df_resid,
            df_a=df_a,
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
        warnings = []
        if df_resid <= 0:
            warnings.append("No residual degrees of freedom. Coefficient inference is unavailable.")
        elif k_x and f_stat is None:
            warnings.append("The joint F test is unavailable because the slope covariance has deficient rank.")
        if self._collinear_dropped:
            warnings.append(f"Collinear variables dropped: {', '.join(self._collinear_dropped)}")
        if getattr(self, "_num_singletons", 0) > 0:
            warnings.append(f"Singleton observations dropped: {self._num_singletons}")
        result.diagnostics = DiagnosticsInfo(
            residual_df_correction=None,
            cluster_count=cluster_count,
            warnings=warnings,
        )
        cmd_name = "reghdfe" if self._reghdfe_mode else "areg"
        result.provenance = ProvenanceInfo(
            source="python",
            stata_version_target="17",
            stata_command=f"{cmd_name} {self.y} {' '.join(self.x)}, absorb({' '.join(self.absorb_vars)})",
        )

        # Store fitted state for postestimation
        self._is_fitted = True
        self._residuals = residuals
        self._beta_reported = beta_reported
        self._cov_reported = cov_reported
        self._result = result
        result._attach_model(self)

        if savefe:
            result.fixed_effects = self.save_fixed_effects()

        result.validate()
        return result

    def predict(self, type: str = "xb", newdata: pd.DataFrame | None = None) -> np.ndarray:
        """Generate predictions after fitting."""
        if not self._is_fitted:
            raise ValueError("Model has not been fitted. Call fit() first.")
        if type not in ("xb", "residuals", "d", "xbd", "dresiduals", "stdp"):
            raise ValueError(
                f"type='{type}' not supported for AbsorbingOLS. "
                "Use 'xb', 'residuals', 'd', 'xbd', 'dresiduals', or 'stdp'."
            )

        if newdata is not None:
            raise NotImplementedError("Out-of-sample prediction for AbsorbingOLS not yet implemented.")

        assert self._beta_reported is not None
        n = len(self._dep_var)
        if type == "residuals":
            return self._residuals.copy()
        if type == "xbd":
            return np.asarray(self._dep_var - self._residuals)

        # xb uses only reported coefficients (x vars + constant, excluding FEs)
        X_reported_cols = []
        for name in self._coef_names:
            if name == "_cons":
                X_reported_cols.append(np.ones(n))
            elif name in self.x:
                X_reported_cols.append(self._df[name].values.astype(np.float64))
        X_reported = np.column_stack(X_reported_cols) if X_reported_cols else np.zeros((n, 0))
        xb_reported: np.ndarray = X_reported @ self._beta_reported

        if type == "stdp":
            if self._cov_reported is None:
                raise ValueError("VCE matrix not available. Call fit() first.")
            var = np.sum((X_reported @ self._cov_reported) * X_reported, axis=1)
            return np.asarray(np.sqrt(np.maximum(var, 0)))
        if type == "xb":
            return xb_reported
        if type == "d":
            return np.asarray(self._dep_var - self._residuals - xb_reported)
        return np.asarray(self._dep_var - xb_reported)

    def margins(self, type: str = "dydx") -> SimpleNamespace:
        """Compute marginal effects."""
        if not self._is_fitted:
            raise ValueError("Model has not been fitted. Call fit() first.")
        from stataflow.postestimation import _linear_margins

        assert self._beta_reported is not None and self._cov_reported is not None and self._result is not None
        return _linear_margins(
            self._df,
            self._coef_names,
            self._beta_reported,
            self._cov_reported,
            None if self._reghdfe_mode else self._result.fit.df_resid,
            weights=self._weights,
            mode=type,
        )

    def save_fixed_effects(self) -> dict[str, pd.Series]:
        """
        Recover and return fixed-effect alpha estimates by absorb variable.

        Returns
        -------
        dict[str, pd.Series]
            Mapping from absorb variable name to a Series indexed by factor level
            with the estimated FE coefficient (alpha) for that level.
        """
        if not self._is_fitted:
            raise ValueError("Model has not been fitted. Call fit() first.")
        if self._effects is None:
            raise NotImplementedError("Saving individual effects requires technique='lsdv'.")
        if any(spec.slopes for spec in self.absorb_specs):
            python_warnings.warn(
                "save_fixed_effects() reports group intercepts only, excluding heterogeneous slopes.",
                UserWarning,
                stacklevel=2,
            )
        result = {name: values.copy() for name, values in self._effects.items()}
        return result
