"""DID imputation estimator (Borusyak, Jaravel, Spiess)."""

from __future__ import annotations

from numbers import Integral, Real

import numpy as np
import pandas as pd
from scipy.stats import f as f_dist
from scipy.stats import norm as norm_dist

from stataflow.estimators._absorption import absorbed_rank
from stataflow.estimators._did_projection import _Projection, fit_untreated
from stataflow.estimators._sample import numeric_weights
from stataflow.results.result import (
    CoefficientRow,
    DiagnosticsInfo,
    DIDInfo,
    FitInfo,
    ModelInfo,
    ProvenanceInfo,
    ResultSchema,
    SampleInfo,
    VarianceInfo,
)


def _target_groups(df: pd.DataFrame, treated: pd.Series, hetby: str | None) -> list[tuple[str, pd.Series]]:
    """Split weights by the levels observed on treated rows, in Stata order."""
    if hetby is None:
        return [("", pd.Series(True, index=df.index))]
    groups = df[hetby]
    levels = groups[treated].dropna().unique().tolist()
    if all(isinstance(key, str) for key in levels):
        labels = [(key, key) for key in sorted(levels) if key]
    else:
        if any(not isinstance(key, Real) or key < 0 or not float(key).is_integer() for key in levels):
            raise ValueError("hetby requires string groups or finite nonnegative integer codes")
        labels = [(key, str(int(key))) for key in sorted(levels)]
    if not labels or len(labels) > 30:
        raise ValueError("hetby requires 1 to 30 observed groups among treated rows")
    return [(f"_{label}", groups.eq(key).fillna(False).astype(bool)) for key, label in labels]


def _treatment_targets(
    df: pd.DataFrame,
    treated: pd.Series,
    period: pd.Series,
    wtr: list[str],
    hetby: str | None,
    allhorizons: bool,
    window: list[int] | None,
) -> tuple[list[int | None], list[tuple[str, pd.Series, pd.Series]]]:
    """Form the requested means in weight, horizon and subgroup order."""
    if len(set(wtr)) != len(wtr):
        raise ValueError("wtr must contain unique variable names")
    if (allhorizons or window is not None) and len(wtr) > 1:
        raise ValueError("Multiple wtr variables cannot be combined with allhorizons or window")
    if window is not None and len(window) != 2:
        raise ValueError("window must be a two-element list or tuple [min, max]")

    bases = [
        ("tau" if len(wtr) == 1 else f"tau_{key}", pd.Series(numeric_weights(df[key], len(df)), index=df.index))
        for key in wtr
    ]
    if not bases:
        bases = [("tau", pd.Series(1.0, index=df.index))]
    horizons: list[int | None] = [None]
    if allhorizons or window is not None:
        weights = bases[0][1]
        available = period[treated & weights.notna() & weights.ne(0)]
        horizons = [int(h) for h in sorted(available.unique()) if window is None or window[0] <= h <= window[1]]

    groups = _target_groups(df, treated, hetby)
    targets = []
    for base, weights in bases:
        eligible = treated & weights.notna() & weights.ne(0)
        for h in horizons:
            name = base if h is None else f"tau{h}"
            rows = eligible if h is None else (eligible & period.eq(h))
            for suffix, group in groups:
                target = weights.where(group, 0.0) if suffix and h is None else weights
                targets.append((name + suffix, rows & group, target))
    return horizons, targets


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
        cluster: str | None = None,
        allhorizons: bool = False,
        autosample: bool = False,
        window: list[int] | None = None,
        minn: int | None = 30,
        alpha: float = 0.05,
        controls: list[str] | None = None,
        unitcontrols: list[str] | None = None,
        timecontrols: list[str] | None = None,
        pretrends: int = 0,
        wtr: str | list[str] | None = None,
        hetby: str | None = None,
        saveestimates: str | None = None,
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
            Split the treatment target by relative period. The default
            pools eligible treated observations across periods.
        wtr : str or list of str, optional
            One or more treatment-weight variables. Multiple targets require
            pooled estimation. Weights for a mean are normalized per target.
        hetby : str, optional
            Split each target by the groups observed on treated rows.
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
        if not 0 < alpha < 1:
            raise ValueError("alpha must be between 0 and 1")
        if isinstance(pretrends, bool) or not isinstance(pretrends, Integral) or pretrends < 0:
            raise ValueError("pretrends must be a nonnegative integer")

        if minn is None:
            minn = 30
        if isinstance(minn, bool) or not isinstance(minn, Integral) or minn < 0:
            raise ValueError("minn must be a nonnegative integer")

        if sum and autosample:
            raise ValueError("sum cannot be combined with autosample")

        n_input_rows = len(self.data)
        key_vars = [self.y_var, self.id_var, self.time_var, cluster]
        cov_vars = [*(controls or []), *(unitcontrols or []), *(timecontrols or [])]
        explicit_wtr_list = [wtr] if isinstance(wtr, str) else list(wtr or [])
        required = [*key_vars, *cov_vars]
        columns = [*required, self.first_treat_var, *explicit_wtr_list]
        if hetby is not None:
            columns.append(hetby)
        # A missing cohort denotes a never-treated unit. Missing treatment
        # weights can exclude a target row but do not screen out controls.
        mask = self.data[required].notna().all(axis=1).to_numpy()
        screened_row_ids = np.flatnonzero(mask)
        df = self.data.loc[mask, list(dict.fromkeys(columns))].reset_index(drop=True)
        time = pd.to_numeric(df[self.time_var], errors="raise").astype(float)
        cohort = pd.to_numeric(df[self.first_treat_var], errors="raise").astype(float)
        if not np.isfinite(time).all() or np.isinf(cohort).any():
            raise ValueError("Treatment dates and times must be finite, with missing allowed for untreated cohorts")
        if not np.isfinite(df[[self.y_var, *cov_vars]].to_numpy(dtype=float)).all():
            raise ValueError("Outcome and controls must be finite after sample screening")

        from stataflow.estimators._did_time_contract import validate_treatment_time_units

        validate_treatment_time_units(time, cohort, never_is_missing=True, command="did_imputation")
        period = time - cohort
        if period.dropna().mod(1).ne(0).any():
            raise ValueError("Relative treatment times must be integer periods (Stata r(198))")
        treated = period.ge(0)
        horizons, targets = _treatment_targets(df, treated, period, explicit_wtr_list, hetby, allhorizons, window)
        pretrend_cols = []
        for h in range(1, pretrends + 1):
            col = f"_pre_{h}"
            while col in df:
                col = "_" + col
            df[col] = period.eq(-h).astype(float)
            pretrend_cols.append(col)
        control_mask = ~treated

        if not control_mask.any():
            raise ValueError("did_imputation requires untreated observations to estimate Y0")
        # Check support only where an effect was requested. A zero target
        # weight cannot introduce a new control or group-slope direction.
        unit_has_control = df.loc[control_mask, self.id_var].unique()
        time_has_control = df.loc[control_mask, self.time_var].unique()
        can_impute = df[self.id_var].isin(unit_has_control) & df[self.time_var].isin(time_has_control)
        needed = pd.Series(False, index=df.index)
        for _, rows, _ in targets:
            needed |= rows
        regression = fit_untreated(
            df,
            self.y_var,
            self.id_var,
            self.time_var,
            cluster,
            control_mask,
            required=needed & can_impute,
            controls=controls,
            unitcontrols=unitcontrols,
            timecontrols=timecontrols,
        )
        residuals = regression.residuals
        prefit = None
        if pretrends:
            prefit = fit_untreated(
                df,
                self.y_var,
                self.id_var,
                self.time_var,
                cluster,
                control_mask,
                controls=controls,
                unitcontrols=unitcontrols,
                timecontrols=timecontrols,
                leads=pretrend_cols,
            )

        tau_results = []
        suppressed_terms = []
        effective_sample_mask = control_mask.copy()
        pooled_weights = bool(explicit_wtr_list) and horizons == [None]
        for coeff_name, target_rows, treatment_weights in targets:
            if not sum and (treatment_weights[target_rows] < 0).any():
                raise ValueError("Negative treatment weights require sum=True.")
            effective_mask = target_rows & can_impute
            if (target_rows & ~can_impute).any() and not autosample:
                raise RuntimeError(
                    f"Could not impute FE for coefficient {coeff_name}. Use autosample=True to drop automatically."
                )

            # The ado sets e(sample) before screening for small effective sizes.
            effective_sample_mask |= effective_mask
            weights = treatment_weights[effective_mask].to_numpy(dtype=float)
            omitted = len(weights) == 0
            if not omitted:
                # Use the same normalized weights for the effect and scores.
                # Scaling first prevents overflow in a mean or Kish count.
                scaled = weights / np.max(np.abs(weights))
                if minn and np.abs(scaled).sum() ** 2 / (scaled @ scaled) < minn:
                    suppressed_terms.append(coeff_name)
                    omitted = True
                if not sum:
                    weights = scaled / scaled.sum()
            # The ado initializes imputation_weights from the entire pooled
            # wtr variable. Control entries affect the covariance, even though
            # the point estimate uses only treated outcomes. Event indicators
            # set all such entries to zero before the balancing projection.
            initial = None
            if pooled_weights and not omitted:
                candidate = treatment_weights[control_mask].fillna(0).to_numpy(dtype=float)
                if candidate.any():
                    if not sum:
                        raw = treatment_weights[target_rows].to_numpy(dtype=float)
                        scale = np.max(np.abs(raw))
                        candidate = (candidate / scale) / (raw / scale).sum()
                    initial = candidate
            beta = 0.0 if omitted else float(residuals[effective_mask].to_numpy() @ weights)
            tau_results.append(
                {
                    "name": coeff_name,
                    "beta": beta,
                    "dropped": omitted,
                    "effective_mask": effective_mask,
                    "weights": weights,
                    "initial": initial,
                }
            )

        if not any(not tr["dropped"] for tr in tau_results):
            if suppressed_terms:
                raise ValueError(
                    f"did_imputation: no coefficients survived minn={minn}. "
                    f"Suppressed treatment effects: {', '.join(suppressed_terms)}. "
                    "Set minn=0 to report effects with small effective samples."
                )
            raise ValueError("did_imputation: no coefficients have imputable, nonzero-weight treated observations.")

        # An observed unit and an observed period may still belong to different
        # untreated FE components. Adding a treatment that joins components
        # increases the design rank and requires an unidentified FE contrast.
        groups = [
            pd.factorize(df.loc[effective_sample_mask, name], sort=False)[0] for name in (self.id_var, self.time_var)
        ]
        untreated = control_mask.loc[effective_sample_mask].to_numpy(dtype=bool)
        control_rank = absorbed_rank([group[untreated] for group in groups])
        max_rank = len(unit_has_control) + len(time_has_control) - 1
        if control_rank < max_rank and absorbed_rank(groups) > control_rank:
            raise ValueError("Cannot impute across disconnected untreated unit and time fixed effects (Stata r(481)).")

        # Map the effective sample back to original input rows so that
        # sample_mask has length n_input_rows and sum(sample_mask) == nobs.
        final_mask = np.zeros(n_input_rows, dtype=bool)
        final_mask[screened_row_ids] = effective_sample_mask.to_numpy()
        final_sample_mask = final_mask.tolist()
        nobs_all = int(final_mask.sum())

        # The ado combines all treatment and pretrend influence columns by cluster.
        scores = self._treatment_cluster_scores(df, tau_results, cluster, regression)

        # Build coefficient rows for tau horizons
        coefficients = []
        for tr in tau_results:
            beta = tr["beta"]
            se = float(np.linalg.norm(scores[tr["name"]]))
            z_stat = beta / se if se > 0 else 0.0
            p_value = 2 * norm_dist.sf(abs(z_stat)) if se > 0 else 1.0
            ci_low = beta - norm_dist.ppf(1 - alpha / 2) * se if se > 0 else beta
            ci_high = beta + norm_dist.ppf(1 - alpha / 2) * se if se > 0 else beta

            coefficients.append(
                CoefficientRow(
                    name=tr["name"],
                    beta=beta,
                    std_err=se,
                    t_stat=z_stat,
                    p_value=p_value,
                    ci_low=ci_low,
                    ci_high=ci_high,
                    is_omitted=tr["dropped"],
                )
            )

        # Extract pretrends coefficients and compute joint F test
        pretrend_warnings = []
        pretrend_stat = None
        pretrend_df = None
        pretrend_pvalue = None
        if prefit is not None:
            pre_scores = prefit.scores
            scores = scores.join(pre_scores, how="left").fillna(0.0)
            pre_beta = np.array([prefit.coefficients.get(name, 0.0) for name in pretrend_cols])
            pre_cov = pre_scores.to_numpy().T @ pre_scores.to_numpy()
            pre_se = np.sqrt(np.diag(pre_cov))
            for h, (b, se) in enumerate(zip(pre_beta, pre_se, strict=True), start=1):
                z = b / se if se > 0 else 0.0
                critical_value = norm_dist.ppf(1 - alpha / 2)
                coefficients.append(
                    CoefficientRow(
                        name=f"pre{h}",
                        beta=float(b),
                        std_err=float(se),
                        t_stat=float(z),
                        p_value=float(2 * norm_dist.sf(abs(z))) if se > 0 else 1.0,
                        ci_low=float(b - critical_value * se),
                        ci_high=float(b + critical_value * se),
                        is_omitted=pretrend_cols[h - 1] not in prefit.coefficients,
                    )
                )

            # This is a clustered F test even when only one lead is requested.
            restrictions = np.linalg.matrix_rank(pre_cov)
            df_resid_ctrl = prefit.df_resid
            if restrictions and df_resid_ctrl > 0:
                pretrend_stat = float(pre_beta @ np.linalg.pinv(pre_cov) @ pre_beta / restrictions)
                pretrend_df = float(restrictions)
                pretrend_pvalue = float(f_dist.sf(pretrend_stat, restrictions, df_resid_ctrl))
                pretrend_warnings.append(
                    f"Pretrend joint F-test: F={pretrend_stat:.6f}, p={pretrend_pvalue:.6f}, "
                    f"df=({restrictions}, {df_resid_ctrl})"
                )

        # The ado posts global control slopes after the treatment and lead
        # rows. Join their own score contributions before forming the full V.
        if controls:
            control_scores = regression.scores
            scores = scores.join(control_scores, how="left").fillna(0.0)
            critical_value = norm_dist.ppf(1 - alpha / 2)
            for name in controls:
                beta = regression.coefficients.get(name, 0.0)
                se = float(np.linalg.norm(scores[name]))
                statistic = beta / se if se > 0 else 0.0
                coefficients.append(
                    CoefficientRow(
                        name=name,
                        beta=beta,
                        std_err=se,
                        t_stat=statistic,
                        p_value=float(2 * norm_dist.sf(abs(statistic))) if se > 0 else 1.0,
                        ci_low=beta - critical_value * se,
                        ci_high=beta + critical_value * se,
                        is_omitted=name not in regression.coefficients,
                    )
                )

        self.saveestimates_: pd.Series | None = None
        self.saveweights_: pd.DataFrame | None = None
        if saveestimates is not None:
            effects = np.full(n_input_rows, np.nan)
            effects[screened_row_ids] = residuals.where(treated & can_impute).to_numpy()
            self.saveestimates_ = pd.Series(effects, index=self.data.index)

        if saveweights:
            saved = np.full((n_input_rows, len(tau_results)), np.nan)
            for j, term in enumerate(tau_results):
                saved[screened_row_ids, j] = 0.0 if term["dropped"] else term["imputation_weights"]
            saved[~final_mask] = np.nan
            self.saveweights_ = pd.DataFrame(
                saved, columns=[term["name"] for term in tau_results], index=self.data.index
            )

        # Build minimal result schema
        model_info = ModelInfo(
            family_metadata={"confidence_level": 100 * (1 - alpha)},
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
            group_count=int(df.loc[effective_sample_mask, self.id_var].nunique()),
        )

        cov = scores.to_numpy().T @ scores.to_numpy()
        # The ado reports z tests. Only the auxiliary pretrend regression
        # supplies denominator degrees of freedom for its joint F test.
        fit_info = FitInfo(
            df_model=float(len([term for term in tau_results if not term["dropped"]])),
            df_resid=None,
            rank=int(np.linalg.matrix_rank(cov)),
        )

        variance_info = VarianceInfo(
            row_names=[c.name for c in coefficients],
            values=cov.tolist(),
        )

        diagnostics = DiagnosticsInfo(
            cluster_count=int(df.loc[effective_sample_mask, cluster].nunique()), warnings=pretrend_warnings
        )
        if suppressed_terms:
            diagnostics.warnings.append(
                f"Suppressed treatment effects below minn={minn}: {', '.join(suppressed_terms)}."
            )
        if any(term["initial"] is not None for term in tau_results):
            diagnostics.warnings.append(
                "Pooled wtr values on untreated rows initialize the Stata variance weights. "
                "Set them to zero for treated-only initialization."
            )
        numeric_horizons = [float(h) for h in horizons if h is not None]
        did_info = DIDInfo(
            aggregation="event" if numeric_horizons else "simple",
            id_variable=self.id_var,
            time_variable=self.time_var,
            cohort_variable=self.first_treat_var,
            control_group="never and not-yet treated",
            event_window=([min(numeric_horizons), max(numeric_horizons)] if numeric_horizons else None),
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
        for option, variables in (
            ("controls", controls),
            ("unitcontrols", unitcontrols),
            ("timecontrols", timecontrols),
        ):
            if variables:
                options.append(f"{option}({' '.join(variables)})")
        if pretrends > 0:
            options.append(f"pretrends({pretrends})")
        if wtr is not None:
            options.append(f"wtr({' '.join(explicit_wtr_list)})")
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
                f"did_imputation {self.y_var} {self.id_var} {self.time_var} {self.first_treat_var}, {' '.join(options)}"
            ),
        )

        from stataflow.estimators._did_time_contract import assert_nonempty_did_fit

        assert_nonempty_did_fit(
            nobs=int(nobs_all),
            coefficients=coefficients,
            command="did_imputation",
            require_effects=True,
        )

        result = ResultSchema(
            model=model_info,
            sample=sample_info,
            fit=fit_info,
            coefficients=coefficients,
            variance=variance_info,
            diagnostics=diagnostics,
            did=did_info,
            provenance=provenance,
        )
        result.validate()
        return result

    def _treatment_cluster_scores(
        self, df: pd.DataFrame, tau_results: list[dict], cluster_var: str, regression: _Projection
    ) -> pd.DataFrame:
        """Compute BJS cluster scores with coefficient-specific cell means."""
        residuals = regression.residuals
        targets = np.zeros((len(df), len(tau_results)))
        for j, term in enumerate(tau_results):
            if term["dropped"]:
                continue
            active = term["effective_mask"]
            targets[active, j] = term["weights"]
            if term["initial"] is not None:
                targets[regression.sample, j] = term["initial"]

        weights = regression.balance(targets)
        targets[regression.sample] = 0.0
        influence = weights * residuals.to_numpy()[:, None]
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
            numerator = (smart * residuals).groupby(cells, observed=True).transform("sum")
            denominator = smart.groupby(cells, observed=True).transform("sum")
            cell_mean = numerator.div(denominator.where(denominator.ne(0))).fillna(0.0)
            influence[active, j] -= targets[active, j] * cell_mean[active].to_numpy()

        names = [term["name"] for term in tau_results]
        return pd.DataFrame(influence, index=df.index, columns=names).groupby(df[cluster_var], observed=True).sum()
