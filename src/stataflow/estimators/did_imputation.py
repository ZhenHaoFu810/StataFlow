"""DID imputation estimator (Borusyak, Jaravel, Spiess)."""

from __future__ import annotations

from numbers import Integral
from typing import Optional

import numpy as np
import pandas as pd
from scipy.stats import f as f_dist
from scipy.stats import norm as norm_dist

from stataflow.results.result import (
    ResultSchema,
    ModelInfo,
    SampleInfo,
    FitInfo,
    CoefficientRow,
    VarianceInfo,
    DiagnosticsInfo,
    DIDInfo,
    ProvenanceInfo,
)


class DIDImputation:
    """
    DID imputation estimator (Borusyak, Jaravel, Spiess 2021).

    Parameters
    ----------
    data : pd.DataFrame
        Input data.
    y : str
        Dependent variable name.
    id : str
        Unit identifier variable name.
    time : str
        Time identifier variable name.
    first_treat : str
        Variable recording the first treatment period for each unit.
        Never-treated units must have a missing value, matching Stata's ado.
    """

    def __init__(
        self,
        data: pd.DataFrame,
        y: str,
        id: str,
        time: str,
        first_treat: str,
    ):
        self.data = data.copy()
        self.y_var = y
        self.id_var = id
        self.time_var = time
        self.first_treat_var = first_treat

    def fit(
        self,
        cluster: Optional[str] = None,
        allhorizons: bool = False,
        autosample: bool = False,
        window: Optional[list[int]] = None,
        minn: Optional[int] = 30,
        alpha: float = 0.05,
        controls: Optional[list[str]] = None,
        unitcontrols: Optional[list[str]] = None,
        timecontrols: Optional[list[str]] = None,
        pretrends: int = 0,
        wtr: Optional[list[str]] = None,
        hetby: Optional[str] = None,
        saveestimates: Optional[str] = None,
        saveweights: bool = False,
        sum: bool = False,
    ) -> ResultSchema:
        """
        Fit DID imputation model.

        Parameters
        ----------
        cluster : str, optional
            Cluster variable name for cluster-robust standard errors.
            Default is the unit identifier.
        allhorizons : bool
            If True, compute all possible event time horizons.
        autosample : bool
            If True, automatically drop observations where FE cannot be imputed.
        window : list[int], optional
            Two-element list [min, max] restricting the relative-time horizons
            to compute. Applied after ``allhorizons`` filtering.
        minn : int, optional
            Minimum effective treated sample per effect (default 30).
            Set to zero to disable the effective-sample filter.
        alpha : float
            Significance level for confidence intervals.

        Returns
        -------
        ResultSchema
            Fitted result object.
        """
        if cluster is None:
            cluster = self.id_var

        if minn is None:
            minn = 30
        if isinstance(minn, bool) or not isinstance(minn, Integral) or minn < 0:
            raise ValueError("minn must be a nonnegative integer")

        if sum and autosample:
            raise ValueError("sum cannot be combined with autosample")

        df = self.data.copy()
        n_input_rows = len(df)
        df["_stataflow_row_id"] = np.arange(n_input_rows)

        # Stata uses missing first_treat to identify never-treated controls, so
        # only outcome and panel identifiers participate in missing screening.
        key_vars = [self.y_var, self.id_var, self.time_var, cluster]
        cov_vars = []
        if controls is not None:
            cov_vars.extend(controls)
        if unitcontrols is not None:
            cov_vars.extend(unitcontrols)
        if timecontrols is not None:
            cov_vars.extend(timecontrols)
        all_vars = key_vars + cov_vars
        mask = df[all_vars].notna().all(axis=1)
        df = df.loc[mask].copy()

        # Wave 14 / AUDIT-015: reject relative first_treat vs calendar time.
        from stataflow.estimators._did_time_contract import (
            validate_treatment_time_units,
        )

        validate_treatment_time_units(
            df[self.time_var],
            df[self.first_treat_var],
            never_is_missing=True,
            command="did_imputation",
        )

        # Stata's did_imputation ado uses missing for never-treated units.
        # Every finite first_treat value, including zero or a negative period,
        # identifies an ever-treated cohort.
        ft = df[self.first_treat_var]
        ever_treated_mask = ft.notna()

        # Compute treatment indicator and relative time
        df["_D"] = 0
        df.loc[ever_treated_mask, "_D"] = (
            df.loc[ever_treated_mask, self.time_var]
            >= df.loc[ever_treated_mask, self.first_treat_var]
        ).astype(int)
        time_numeric = pd.to_numeric(df[self.time_var], errors="coerce")
        first_treat_numeric = pd.to_numeric(df[self.first_treat_var], errors="coerce")
        df["_K"] = (time_numeric - first_treat_numeric).astype(float)

        # Construct pretreatment dummies for pretrends test
        pretrend_cols = []
        if pretrends > 0:
            for h in range(1, pretrends + 1):
                col = f"_pre_{h}"
                df[col] = (df["_K"] == -h).astype(int).fillna(0)
                pretrend_cols.append(col)

        # Control sample: not-yet-treated + never-treated
        control_mask = df["_D"] == 0

        # Fit TWFE on controls (with covariates if provided)
        # When pretrends > 0, we run two regressions:
        # 1. Main regression WITHOUT pretrends for Y0 computation
        # 2. Auxiliary regression WITH pretrends for pretrends coefficients only
        has_covariates = (
            controls is not None or unitcontrols is not None or timecontrols is not None or pretrends > 0
        )
        cov_result_pre = None
        if has_covariates:
            # Main regression: without pretrends for Y0 computation
            cov_result = self._fit_twfe_covariates(
                df, self.y_var, self.id_var, self.time_var, control_mask,
                controls=controls, unitcontrols=unitcontrols, timecontrols=timecontrols,
                pretrend_cols=None,
                cluster=cluster,
            )
            alpha_fe = cov_result.get("alpha_fe")
            gamma_fe = cov_result.get("gamma_fe")
            beta_controls = cov_result.get("beta_controls")
            uc_slopes = cov_result.get("uc_slopes")
            tc_slopes = cov_result.get("tc_slopes")

            # Auxiliary regression: with pretrends for their coefficients
            if pretrends > 0:
                cov_result_pre = self._fit_twfe_covariates(
                    df, self.y_var, self.id_var, self.time_var, control_mask,
                    controls=controls, unitcontrols=unitcontrols, timecontrols=timecontrols,
                    pretrend_cols=pretrend_cols,
                    cluster=cluster,
                )
        else:
            alpha_fe, gamma_fe = self._fit_twfe(
                df, self.y_var, self.id_var, self.time_var, control_mask
            )
            beta_controls = None
            uc_slopes = None
            tc_slopes = None

        # Predict Y0 for all observations
        df["_Y0"] = 0.0

        # Regular FEs
        if alpha_fe is not None:
            df["_Y0"] += df[self.id_var].map(alpha_fe).fillna(0.0)
        if gamma_fe is not None:
            df["_Y0"] += df[self.time_var].map(gamma_fe).fillna(0.0)

        # Unitcontrols: unit-specific intercepts and slopes
        if uc_slopes is not None:
            uc_alphas = uc_slopes.get("_intercepts", {})
            for uid, alpha in uc_alphas.items():
                df.loc[df[self.id_var] == uid, "_Y0"] += alpha
            for z, slopes in uc_slopes.items():
                if z == "_intercepts":
                    continue
                for uid, slope in slopes.items():
                    mask_u = df[self.id_var] == uid
                    df.loc[mask_u, "_Y0"] += df.loc[mask_u, z] * slope

        # Timecontrols: time-specific intercepts and slopes
        if tc_slopes is not None:
            tc_gammas = tc_slopes.get("_intercepts", {})
            for tval, gamma in tc_gammas.items():
                df.loc[df[self.time_var] == tval, "_Y0"] += gamma
            for w, slopes in tc_slopes.items():
                if w == "_intercepts":
                    continue
                for tval, slope in slopes.items():
                    mask_t = df[self.time_var] == tval
                    df.loc[mask_t, "_Y0"] += df.loc[mask_t, w] * slope

        # Global controls
        if beta_controls is not None:
            for c, coefficient in beta_controls.items():
                df["_Y0"] += df[c] * coefficient

        # Determine which observations can be imputed
        # A unit must have at least one control obs for alpha to be valid
        # A time must have at least one control obs for gamma to be valid
        unit_has_control = df.loc[control_mask, self.id_var].unique()
        time_has_control = df.loc[control_mask, self.time_var].unique()
        df["_can_impute"] = (
            df[self.id_var].isin(unit_has_control)
            & df[self.time_var].isin(time_has_control)
        ).astype(int)

        # Compute effect for all ever-treated observations (including pretrends)
        df["_effect"] = np.nan
        effect_mask = df[self.first_treat_var].notna()
        df.loc[effect_mask, "_effect"] = (
            df.loc[effect_mask, self.y_var] - df.loc[effect_mask, "_Y0"]
        )

        # Determine horizons to compute.
        # Without allhorizons: compute a single aggregate tau coefficient.
        # With allhorizons: compute event-study tauh for each non-negative horizon.
        explicit_wtr_list = [wtr] if isinstance(wtr, str) else (list(wtr) if wtr is not None else [])
        if allhorizons and len(explicit_wtr_list) > 1:
            raise ValueError("Multiple wtr variables cannot be combined with allhorizons")
        if allhorizons or wtr is not None or hetby is not None:
            horizon_sample = df["_D"].eq(1)
            if len(explicit_wtr_list) == 1:
                target = df[explicit_wtr_list[0]]
                horizon_sample &= target.notna() & target.ne(0)
            horizons = sorted(df.loc[horizon_sample, "_K"].unique())
        else:
            horizons = [None]  # aggregate mode

        # Apply window restriction (only for event-study mode)
        if window is not None:
            if len(window) != 2:
                raise ValueError("window must be a two-element list or tuple [min, max]")
            horizons = [h for h in horizons if h is not None and window[0] <= h <= window[1]]

        # Build wtr entries
        wtr_entries = []
        if wtr is None and hetby is None:
            wtr_entries = [("tau", "_wtr_default")]
            df["_wtr_default"] = 1.0
        else:
            base_wtrs = []
            if wtr is None:
                base_wtrs = [("tau", None)]
            else:
                for w in explicit_wtr_list:
                    base_wtrs.append((w, w))
            if hetby is not None:
                hetby_values = sorted(
                    df.loc[ever_treated_mask & df[hetby].notna(), hetby].unique()
                )
                for base_name, base_col in base_wtrs:
                    for g in hetby_values:
                        entry_name = f"{base_name}_{g}"
                        entry_col = f"_wtr_{base_name}_{g}"
                        if base_col is None:
                            df[entry_col] = (
                                (df[hetby] == g) & ever_treated_mask
                            ).astype(float)
                        else:
                            df[entry_col] = (
                                df[base_col] * (df[hetby] == g).astype(float)
                            )
                        df.loc[~ever_treated_mask, entry_col] = 0.0
                        wtr_entries.append((entry_name, entry_col))
            else:
                for base_name, base_col in base_wtrs:
                    if base_col is None:
                        entry_col = "_wtr_default"
                        df[entry_col] = 1.0
                    else:
                        entry_col = base_col
                    wtr_entries.append((base_name, entry_col))

        if len(explicit_wtr_list) > 1 and len(horizons) > 1:
            raise ValueError(
                "Multiple wtr variables cannot be combined with multiple horizons"
            )

        # Compute each treatment contrast on its own imputable sample.
        tau_results = []
        suppressed_terms = []
        effective_sample_mask = control_mask.copy()
        for wtr_name, wtr_col in wtr_entries:
            treatment_weights = df[wtr_col]
            for h in horizons:
                h_mask = df["_D"] == 1 if h is None else df["_K"] == h
                wtr_mask = h_mask & treatment_weights.notna() & treatment_weights.ne(0)
                if not sum and (treatment_weights[wtr_mask] < 0).any():
                    raise ValueError("Negative treatment weights require sum=True.")
                if h is None:
                    coeff_name = wtr_name
                elif wtr_name == "tau" and hetby is None:
                    coeff_name = f"tau{int(h)}"
                else:
                    coeff_name = f"{wtr_name}_h{int(h)}"

                effective_mask = wtr_mask & df["_can_impute"].eq(1)
                if (wtr_mask & ~effective_mask).any() and not autosample:
                    raise RuntimeError(
                        f"Could not impute FE for coefficient {coeff_name}. "
                        "Use autosample=True to drop automatically."
                    )

                # The ado sets e(sample) before screening for small effective sizes.
                effective_sample_mask |= effective_mask
                weights = treatment_weights[effective_mask].to_numpy(dtype=float)
                omitted = len(weights) == 0
                if minn > 0 and not omitted:
                    abs_weights = np.abs(weights)
                    scaled = abs_weights / abs_weights.max()
                    effective_n = scaled.sum() ** 2 / np.dot(scaled, scaled)
                    if effective_n < minn:
                        suppressed_terms.append(coeff_name)
                        omitted = True

                beta = 0.0
                if not omitted:
                    if not sum:
                        weights = weights / weights.sum()
                    beta = float(np.dot(df.loc[effective_mask, "_effect"], weights))
                tau_results.append({
                    "name": coeff_name,
                    "beta": beta,
                    "dropped": omitted,
                    "effective_mask": effective_mask,
                    "weight_col": wtr_col,
                })

        if not any(not tr["dropped"] for tr in tau_results):
            if suppressed_terms:
                raise ValueError(
                    f"did_imputation: no coefficients survived minn={minn}. "
                    f"Suppressed treatment effects: {', '.join(suppressed_terms)}. "
                    "Set minn=0 to report effects with small effective samples."
                )
            raise ValueError(
                "did_imputation: no coefficients have imputable, nonzero-weight treated observations."
            )

        # Map the effective sample back to original input rows so that
        # sample_mask has length n_input_rows and sum(sample_mask) == nobs.
        kept_row_ids = set(df.loc[effective_sample_mask, "_stataflow_row_id"].values)
        final_sample_mask = [rid in kept_row_ids for rid in range(n_input_rows)]
        nobs_all = len(kept_row_ids)
        screened_row_ids = df.pop("_stataflow_row_id").to_numpy()

        # The ado combines all treatment and pretrend influence columns by cluster.
        scores = self._treatment_cluster_scores(
            df, tau_results, cluster, control_mask, controls, unitcontrols, timecontrols,
            normalize=not sum,
        )

        # Build coefficient rows for tau horizons
        coefficients = []
        for tr in tau_results:
            beta = tr["beta"]
            se = float(np.linalg.norm(scores[tr["name"]]))
            z_stat = beta / se if se > 0 else 0.0
            p_value = 2 * norm_dist.sf(abs(z_stat)) if se > 0 else 1.0
            ci_low = beta - norm_dist.ppf(1 - alpha / 2) * se if se > 0 else beta
            ci_high = beta + norm_dist.ppf(1 - alpha / 2) * se if se > 0 else beta

            coefficients.append(CoefficientRow(
                name=tr["name"],
                beta=beta,
                std_err=se,
                t_stat=z_stat,
                p_value=p_value,
                ci_low=ci_low,
                ci_high=ci_high,
                is_omitted=tr["dropped"],
            ))

        # Extract pretrends coefficients and compute joint F test
        pretrend_warnings = []
        pretrend_stat = None
        pretrend_df = None
        pretrend_pvalue = None
        if cov_result_pre is not None:
            pre_scores = cov_result_pre["scores"]
            scores = scores.join(pre_scores, how="left").fillna(0.0)
            pre_beta = cov_result_pre["pre_beta"]
            pre_cov = pre_scores.to_numpy().T @ pre_scores.to_numpy()
            pre_se = np.sqrt(np.diag(pre_cov))
            for h, (b, se) in enumerate(zip(pre_beta, pre_se), start=1):
                z = b / se if se > 0 else 0.0
                critical_value = norm_dist.ppf(1 - alpha / 2)
                coefficients.append(CoefficientRow(
                    name=f"pre{h}",
                    beta=float(b),
                    std_err=float(se),
                    t_stat=float(z),
                    p_value=float(2 * norm_dist.sf(abs(z))) if se > 0 else 1.0,
                    ci_low=float(b - critical_value * se),
                    ci_high=float(b + critical_value * se),
                    is_omitted=pretrend_cols[h - 1] not in cov_result_pre["col_names"],
                ))

            # This is a clustered F test even when only one lead is requested.
            restrictions = np.linalg.matrix_rank(pre_cov)
            df_resid_ctrl = cov_result_pre["df_resid"]
            if restrictions and df_resid_ctrl > 0:
                pretrend_stat = float(pre_beta @ np.linalg.pinv(pre_cov) @ pre_beta / restrictions)
                pretrend_df = float(restrictions)
                pretrend_pvalue = float(f_dist.sf(pretrend_stat, restrictions, df_resid_ctrl))
                pretrend_warnings.append(
                    f"Pretrend joint F-test: F={pretrend_stat:.6f}, p={pretrend_pvalue:.6f}, "
                    f"df=({restrictions}, {df_resid_ctrl})"
                )

        # Save estimates and weights if requested
        if saveestimates is not None:
            effects = np.full(n_input_rows, np.nan)
            effects[screened_row_ids] = df["_effect"].to_numpy()
            self.saveestimates_ = pd.Series(effects, index=self.data.index)

        if saveweights:
            saved = np.full((n_input_rows, len(tau_results)), np.nan)
            for j, term in enumerate(tau_results):
                saved[screened_row_ids, j] = 0.0 if term["dropped"] else term["imputation_weights"]
            self.saveweights_ = pd.DataFrame(
                saved, columns=[term["name"] for term in tau_results], index=self.data.index
            )

        # Build minimal result schema
        model_info = ModelInfo(
            command="did_imputation",
            estimator_family="did_imputation",
            dependent_variable=self.y_var,
            estimator_name="Borusyak-Jaravel-Spiess imputation",
            vcetype="cluster" if cluster else "ols",
            cluster_var=cluster if cluster else None,
        )

        sample_info = SampleInfo(
            nobs=nobs_all,
            n_input_rows=n_input_rows,
            sample_mask=final_sample_mask,
            group_count=int(df[self.id_var].nunique()),
        )

        fit_info = FitInfo(
            df_model=float(len([c for c in coefficients if c.name.startswith("tau") and c.std_err > 0])),
            df_resid=float(nobs_all - 1) if cluster else float(nobs_all),
        )

        cov = scores.to_numpy().T @ scores.to_numpy()

        variance_info = VarianceInfo(
            row_names=[c.name for c in coefficients],
            values=cov.tolist(),
        )

        diagnostics = DiagnosticsInfo(warnings=pretrend_warnings)
        if suppressed_terms:
            diagnostics.warnings.append(
                f"Suppressed treatment effects below minn={minn}: {', '.join(suppressed_terms)}."
            )
        numeric_horizons = [float(h) for h in horizons if h is not None]
        did_info = DIDInfo(
            aggregation="event" if allhorizons else "simple",
            id_variable=self.id_var,
            time_variable=self.time_var,
            cohort_variable=self.first_treat_var,
            control_group="never treated",
            event_window=(
                [min(numeric_horizons), max(numeric_horizons)]
                if numeric_horizons
                else None
            ),
            pretrend_stat=pretrend_stat,
            pretrend_df=pretrend_df,
            pretrend_pvalue=pretrend_pvalue,
        )

        options = [f"cluster({cluster})"]
        if allhorizons:
            options.append("allhorizons")
        if autosample:
            options.append("autosample")
        if window is not None:
            options.append(f"window({window[0]} {window[1]})")
        if minn is not None:
            options.append(f"minn({minn})")
        if pretrends > 0:
            options.append(f"pretrends({pretrends})")
        if wtr is not None:
            options.append(f"wtr({wtr})")
        if hetby is not None:
            options.append(f"hetby({hetby})")
        if saveestimates is not None:
            options.append(f"saveestimates({saveestimates})")
        if saveweights:
            options.append("saveweights")
        if sum:
            options.append("sum")
        provenance = ProvenanceInfo(
            stata_command=(
                f"did_imputation {self.y_var} {self.id_var} {self.time_var} "
                f"{self.first_treat_var}, {' '.join(options)}"
            ),
        )

        from stataflow.estimators._did_time_contract import assert_nonempty_did_fit

        assert_nonempty_did_fit(
            nobs=int(nobs_all),
            coefficients=coefficients,
            command="did_imputation",
            require_effects=True,
        )

        return ResultSchema(
            model=model_info,
            sample=sample_info,
            fit=fit_info,
            coefficients=coefficients,
            variance=variance_info,
            diagnostics=diagnostics,
            did=did_info,
            provenance=provenance,
        )

    def _fit_twfe(
        self,
        df: pd.DataFrame,
        y_var: str,
        id_var: str,
        time_var: str,
        control_mask: pd.Series,
        max_iter: int = 100000,
        tol: float = 1e-14,
    ) -> tuple[pd.Series, pd.Series]:
        """Fit TWFE model on control sample using iterative demeaning."""
        controls = df.loc[control_mask].copy()

        # Initialize FE
        alpha_fe = pd.Series(0.0, index=controls[id_var].unique())
        gamma_fe = pd.Series(0.0, index=controls[time_var].unique())

        for _ in range(max_iter):
            # Update alpha_i = mean(y_it - gamma_t) for controls in unit i
            controls["_resid"] = controls[y_var] - controls[time_var].map(gamma_fe)
            alpha_new = controls.groupby(id_var)["_resid"].mean()
            # Reindex to include all possible units
            alpha_new = alpha_new.reindex(alpha_fe.index, fill_value=0.0)

            # Update gamma_t = mean(y_it - alpha_i) for controls in time t
            controls["_resid"] = controls[y_var] - controls[id_var].map(alpha_new)
            gamma_new = controls.groupby(time_var)["_resid"].mean()
            gamma_new = gamma_new.reindex(gamma_fe.index, fill_value=0.0)

            max_diff = max(
                np.max(np.abs(alpha_new - alpha_fe)),
                np.max(np.abs(gamma_new - gamma_fe)),
            )
            alpha_fe = alpha_new
            gamma_fe = gamma_new

            if max_diff < tol:
                break

        return alpha_fe, gamma_fe

    def _fit_twfe_covariates(
        self,
        df: pd.DataFrame,
        y_var: str,
        id_var: str,
        time_var: str,
        control_mask: pd.Series,
        controls: Optional[list[str]] = None,
        unitcontrols: Optional[list[str]] = None,
        timecontrols: Optional[list[str]] = None,
        pretrend_cols: Optional[list[str]] = None,
        cluster: Optional[str] = None,
    ) -> dict:
        """
        Fit TWFE + covariates on control sample via dense LSDV.

        Returns a dict with:
        - alpha_fe: pd.Series of unit FE (None if unitcontrols present)
        - gamma_fe: pd.Series of time FE (None if timecontrols present)
        - beta_controls: mapping of retained global control names to coefficients
        - uc_slopes: dict of unitcontrol slopes by variable (None if no unitcontrols)
        - tc_slopes: dict of timecontrol slopes by variable (None if no timecontrols)
        - beta: full coefficient vector (np.ndarray)
        - col_names: list of design columns corresponding to beta
        - scores, pre_beta, df_resid: auxiliary cluster scores, lead estimates
          and denominator degrees of freedom when pretrends are requested
        """
        ctrl_df = df.loc[control_mask].copy()
        if pretrend_cols:
            # The ado specifies keepsingletons only for the main imputation
            # regression. The auxiliary reghdfe drops singleton FEs recursively.
            while not ctrl_df.empty:
                keep = ctrl_df[id_var].duplicated(keep=False) & ctrl_df[time_var].duplicated(keep=False)
                if keep.all():
                    break
                ctrl_df = ctrl_df.loc[keep]
            if ctrl_df.empty:
                raise ValueError("No untreated observations remain for the pretrend regression after singleton removal.")
        n_ctrl = len(ctrl_df)

        # Collinearity check: controls constant in D==0 subsample
        if controls is not None:
            for c in controls:
                if ctrl_df[c].nunique() <= 1:
                    raise ValueError(
                        f"Control variable '{c}' is collinear in the D==0 subsample. "
                        "Please drop it or adjust the sample."
                    )

        # Build design matrix columns
        cols = []
        col_names = []

        # Unit FEs (if no unitcontrols)
        if unitcontrols is None:
            unit_dummies = pd.get_dummies(ctrl_df[id_var], prefix="_u")
            cols.append(unit_dummies.values)
            col_names.extend(unit_dummies.columns.tolist())
        else:
            # Unit-specific intercepts for unitcontrols
            for uid in ctrl_df[id_var].unique():
                col = (ctrl_df[id_var] == uid).astype(float).values[:, None]
                cols.append(col)
                col_names.append(f"_u_{uid}_int")
            # Unit-specific slopes for each unitcontrol
            for z in unitcontrols:
                for uid in ctrl_df[id_var].unique():
                    col = ((ctrl_df[id_var] == uid).astype(float) * ctrl_df[z]).values[:, None]
                    cols.append(col)
                    col_names.append(f"_u_{uid}_s_{z}")

        # Time FEs (if no timecontrols)
        if timecontrols is None:
            time_dummies = pd.get_dummies(ctrl_df[time_var], prefix="_t")
            cols.append(time_dummies.values)
            col_names.extend(time_dummies.columns.tolist())
        else:
            # Time-specific intercepts for timecontrols
            for tval in ctrl_df[time_var].unique():
                col = (ctrl_df[time_var] == tval).astype(float).values[:, None]
                cols.append(col)
                col_names.append(f"_t_{tval}_int")
            # Time-specific slopes for each timecontrol
            for w in timecontrols:
                for tval in ctrl_df[time_var].unique():
                    col = ((ctrl_df[time_var] == tval).astype(float) * ctrl_df[w]).values[:, None]
                    cols.append(col)
                    col_names.append(f"_t_{tval}_s_{w}")

        # Global controls
        if controls is not None:
            cols.append(ctrl_df[controls].values)
            col_names.extend(controls)

        # Pretreatment dummies
        if pretrend_cols is not None:
            cols.append(ctrl_df[pretrend_cols].values)
            col_names.extend(pretrend_cols)

        X = np.hstack(cols) if cols else np.ones((n_ctrl, 1))
        y = ctrl_df[y_var].values

        # DID-009: rank deficiency detection for user-specified controls
        _controls_list = list(controls) if controls is not None else []
        _pretrend_list = list(pretrend_cols) if pretrend_cols is not None else []
        if X.shape[1] > 1 and (_controls_list or _pretrend_list):
            from stataflow.estimators._vce_utils import detect_collinear_columns
            _, dropped_names, _ = detect_collinear_columns(X, col_names)
            dropped_user = [
                name for name in dropped_names
                if name in _controls_list or name in _pretrend_list
            ]
            if dropped_user:
                import warnings
                warnings.warn(
                    f"Collinear columns detected in did_imputation control subsample "
                    f"and dropped: {dropped_user}. Consider removing these variables.",
                    UserWarning,
                    stacklevel=3,
                )
                keep_mask = [
                    name not in dropped_user for name in col_names
                ]
                X = X[:, keep_mask]
                col_names = [name for name in col_names if name not in dropped_user]
                # Update local controls list so extraction logic stays correct
                _controls_list = [c for c in _controls_list if c not in dropped_user]
                if pretrend_cols is not None:
                    _pretrend_list = [c for c in _pretrend_list if c not in dropped_user]

        # Solve via least squares (handles collinearity via minimum-norm)
        beta, _, rank, _ = np.linalg.lstsq(X, y, rcond=None)

        # Extract coefficients
        idx = 0
        result = {"beta": beta, "col_names": col_names}
        if pretrend_cols:
            # Each row of the pseudoinverse supplies the observation weights
            # behind that coefficient. Only the pretrend scores enter e(V).
            residuals = y - X @ beta
            pre_idx = [col_names.index(name) for name in _pretrend_list]
            inverse = np.linalg.pinv(X)[pre_idx]
            cluster_scores = pd.DataFrame(
                residuals[:, None] * inverse.T, index=ctrl_df.index, columns=_pretrend_list
            ).groupby(ctrl_df[cluster], observed=True).sum()
            n_clusters = len(cluster_scores)
            nested_levels = 0
            for fe in (id_var, time_var):
                groups = ctrl_df.groupby(fe, observed=True)[cluster].nunique()
                if groups.eq(1).all():
                    nested_levels += len(groups)
            # The ado uses e(df_m) + e(df_a) from reghdfe: nested absorbed
            # intercepts are redundant for this clustered correction.
            effective_rank = max(rank - nested_levels, len(_pretrend_list) + len(_controls_list))
            df_resid = max(n_ctrl - effective_rank, 1)
            correction = (n_ctrl - 1) / df_resid
            if n_clusters > 1:
                correction *= n_clusters / (n_clusters - 1)
            cluster_scores *= np.sqrt(correction)
            result.update({
                "scores": cluster_scores.reindex(columns=pretrend_cols, fill_value=0.0),
                "pre_beta": pd.Series(beta[pre_idx], index=_pretrend_list).reindex(
                    pretrend_cols, fill_value=0.0
                ).to_numpy(),
                "df_resid": min(df_resid, n_clusters - 1),
            })

        if unitcontrols is None:
            n_u = unit_dummies.shape[1]
            alpha_fe = pd.Series(beta[idx:idx + n_u], index=unit_dummies.columns)
            # Map dummy column names back to unit IDs
            alpha_fe.index = alpha_fe.index.str.replace("_u_", "").astype(
                ctrl_df[id_var].dtype)
            result["alpha_fe"] = alpha_fe
            idx += n_u
        else:
            uc_slopes = {"_intercepts": {}}
            for z in unitcontrols:
                uc_slopes[z] = {}
            for uid in ctrl_df[id_var].unique():
                uc_slopes["_intercepts"][uid] = beta[idx]
                idx += 1
            for z in unitcontrols:
                for uid in ctrl_df[id_var].unique():
                    uc_slopes[z][uid] = beta[idx]
                    idx += 1
            result["uc_slopes"] = uc_slopes

        if timecontrols is None:
            n_t = time_dummies.shape[1]
            gamma_fe = pd.Series(beta[idx:idx + n_t], index=time_dummies.columns)
            gamma_fe.index = gamma_fe.index.str.replace("_t_", "").astype(
                ctrl_df[time_var].dtype)
            result["gamma_fe"] = gamma_fe
            idx += n_t
        else:
            tc_slopes = {"_intercepts": {}}
            for w in timecontrols:
                tc_slopes[w] = {}
            for tval in ctrl_df[time_var].unique():
                tc_slopes["_intercepts"][tval] = beta[idx]
                idx += 1
            for w in timecontrols:
                for tval in ctrl_df[time_var].unique():
                    tc_slopes[w][tval] = beta[idx]
                    idx += 1
            result["tc_slopes"] = tc_slopes

        if _controls_list:
            result["beta_controls"] = dict(zip(_controls_list, beta[idx:idx + len(_controls_list)]))

        return result

    @staticmethod
    def _project_control_weights(
        df, treated_weights, control_mask, id_var, time_var, controls, unitcontrols, timecontrols
    ):
        """Balance each target's weights against the untreated imputation design."""
        blocks = []
        for fe, slopes in ((id_var, unitcontrols), (time_var, timecontrols)):
            indicators = pd.get_dummies(df[fe], dtype=float).to_numpy()
            blocks.append(indicators)
            for slope in slopes or []:
                blocks.append(indicators * df[slope].to_numpy(dtype=float)[:, None])
        if controls:
            blocks.append(df[controls].to_numpy(dtype=float))

        design = np.column_stack(blocks)
        # X0' w0 = -X1' w1. One least-squares decomposition serves every target.
        rhs = -(design.T @ treated_weights)
        weights = treated_weights.copy()
        weights[control_mask] = np.linalg.lstsq(design[control_mask].T, rhs, rcond=None)[0]
        return weights

    def _compute_imputation_weights(
        self, df, effective_mask, control_mask, id_var, time_var, wtr_values=None, controls=None
    ):
        """Return imputation weights for a single normalized treatment contrast."""
        target = np.zeros((len(df), 1))
        target[effective_mask, 0] = 1.0 if wtr_values is None else wtr_values.loc[effective_mask]
        total = target.sum()
        if total:
            target /= total
        weights = self._project_control_weights(
            df, target, control_mask, id_var, time_var, controls, None, None
        )
        return pd.Series(weights[:, 0], index=df.index)

    def _treatment_cluster_scores(
        self, df, tau_results, cluster_var, control_mask, controls, unitcontrols, timecontrols,
        normalize,
    ):
        """Compute the BJS cluster scores using coefficient-specific cell averages."""
        targets = np.zeros((len(df), len(tau_results)))
        for j, term in enumerate(tau_results):
            if term["dropped"]:
                continue
            active = term["effective_mask"]
            weights = df.loc[active, term["weight_col"]].to_numpy(dtype=float)
            targets[active, j] = weights / weights.sum() if normalize else weights

        weights = self._project_control_weights(
            df, targets, control_mask, self.id_var, self.time_var, controls, unitcontrols, timecontrols
        )
        residuals = (df[self.y_var] - df["_Y0"]).to_numpy(dtype=float)
        influence = weights * residuals[:, None]
        cells = [df[self.first_treat_var], df[self.time_var]]
        for j, term in enumerate(tau_results):
            if term["dropped"]:
                continue
            term["imputation_weights"] = pd.Series(weights[:, j], index=df.index)
            active = term["effective_mask"]
            # Within each cohort and calendar time the ado centers treatment
            # effects using observation weight times its cluster's total weight.
            target = pd.Series(targets[:, j], index=df.index)
            cluster_total = target.groupby([*cells, df[cluster_var]], observed=True).transform("sum")
            smart = target * cluster_total
            numerator = (smart * df["_effect"]).groupby(cells, observed=True).transform("sum")
            denominator = smart.groupby(cells, observed=True).transform("sum")
            cell_mean = numerator.div(denominator.where(denominator.ne(0))).fillna(0.0)
            influence[active, j] -= targets[active, j] * cell_mean[active].to_numpy()

        names = [term["name"] for term in tau_results]
        return pd.DataFrame(influence, index=df.index, columns=names).groupby(
            df[cluster_var], observed=True
        ).sum()
