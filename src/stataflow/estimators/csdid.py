"""Callaway-Sant'Anna panel DID with regression and doubly robust adjustment."""

from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.stats import chi2, norm

from stataflow.estimators._csdid_scores import panel_score
from stataflow.estimators._did_time_contract import assert_nonempty_did_fit, validate_treatment_time_units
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

_Pair = tuple[int, int]
_NOT_FITTED = "Model has not been fitted. Call fit() first."


class CSDID:
    """Callaway-Sant'Anna DID on a panel with staggered treatment.

    Args:
        data: Long panel with one row per unit and period.
        y: Outcome column.
        id: Panel identifier.
        time: Period column.
        first_treat: First treatment period, or zero for never-treated units.
        xvars: Covariates measured at the baseline of each two-period contrast.
    """

    def __init__(
        self, data: pd.DataFrame, y: str, id: str, time: str, first_treat: str, xvars: list[str] | None = None
    ) -> None:
        self.data = data.copy()
        self.y_name = y
        self.id_name = id
        self.time_name = time
        self.first_treat_name = first_treat
        self.xvars = xvars
        self._group_time_att: dict[_Pair, tuple[float, int]] = {}
        self._group_time_se: dict[_Pair, float] = {}
        self._event_est: dict[int | str, float] = {}
        self._event_se: dict[int | str, float] = {}
        self._rifgt: dict[_Pair, pd.Series] = {}
        self._rifwt: dict[_Pair, pd.Series] = {}
        self._nobs = 0
        self._n_clust = 0
        self._n_input_rows = len(data)

    def _screen_panel(self, cluster: str, xvars: list[str]) -> pd.DataFrame:
        """Filter rows once, preserving their input positions even with a nonunique index."""
        uid, time, ft = self.id_name, self.time_name, self.first_treat_name
        columns = list(dict.fromkeys([self.y_name, uid, time, ft, cluster, *xvars]))
        if cluster not in self.data:
            raise ValueError(f"cluster variable '{cluster}' not found in data")
        missing = [key for key in columns if key not in self.data]
        if missing:
            raise ValueError(f"Missing csdid variables (including xvars): {missing}")
        df = self.data[columns].reset_index(drop=True).dropna()
        if not df.columns.is_unique:
            raise ValueError("csdid cannot use duplicate input column labels.")
        numeric = {time, ft, self.y_name, *xvars}
        for name in columns:
            dtype = df[name].dtype
            if name not in numeric and not pd.api.types.is_numeric_dtype(dtype):
                continue  # String and categorical unit/cluster labels are valid.
            if (
                not pd.api.types.is_numeric_dtype(dtype)
                or pd.api.types.is_complex_dtype(dtype)
                or not np.isfinite(df[name].to_numpy(float)).all()
            ):
                raise ValueError(f"csdid requires finite real numeric values in '{name}'")
        if df.duplicated([uid, time]).any():
            raise ValueError("Found duplicate (unit, time) observations. CSDID requires unique panel rows.")
        if df.groupby(uid, observed=True)[ft].nunique().gt(1).any():
            raise ValueError(f"first_treat variable '{ft}' is not constant within unit.")
        if cluster != uid and df.groupby(uid, observed=True)[cluster].nunique().gt(1).any():
            raise ValueError("cluster variable varies within unit")
        for name in [time, ft]:
            if (df[name] % 1 != 0).any():
                raise ValueError(f"csdid requires integer-valued periods in '{name}'")
        if (df[ft] < 0).any():
            raise ValueError("first_treat must be positive or zero for never-treated units")
        validate_treatment_time_units(df[time], df[ft], never_is_missing=False, command="csdid")
        # csdid drops cohorts already treated in the first observed period.
        return df[(df[ft] == 0) | (df[ft] > df[time].min())]

    def _build_sample_mask(self) -> list[bool]:
        """Return a copy of the union of rows used by successful contrasts."""
        mask: list[bool] = self._sample_mask.tolist()
        return mask

    def _did_info(
        self,
        aggregation: str,
        *,
        pretrend_stat: float | None = None,
        pretrend_df: float | None = None,
        pretrend_pvalue: float | None = None,
    ) -> DIDInfo:
        """Build shared CSDID design metadata for result aggregations."""
        numeric_events = [float(key) for key in self._event_est if not isinstance(key, str)]
        return DIDInfo(
            aggregation=aggregation,
            id_variable=self.id_name,
            time_variable=self.time_name,
            cohort_variable=self.first_treat_name,
            control_group=("not yet treated" if getattr(self, "_notyet", False) else "never treated"),
            event_window=([min(numeric_events), max(numeric_events)] if numeric_events else None),
            pretrend_stat=pretrend_stat,
            pretrend_df=pretrend_df,
            pretrend_pvalue=pretrend_pvalue,
        )

    def _set_inference_units(self, df: pd.DataFrame, units: pd.Index) -> None:
        """Cache the fitted unit order and its inference-cluster mapping."""
        # Share one immutable index across every ATT and weight column.
        self._units = units
        cluster_col = self._cluster_var
        if cluster_col == self.id_name:
            self._cluster_codes: np.ndarray | None = None
            return
        unit_clusters = (
            df[[self.id_name, cluster_col]]
            .drop_duplicates(self.id_name)
            .set_index(self.id_name)[cluster_col]
            .reindex(self._units)
        )
        if unit_clusters.isna().any():
            raise ValueError("Missing cluster mapping for units in the estimation sample")
        self._cluster_codes, _ = pd.factorize(unit_clusters, sort=True)

    def _influence_covariance(self, influence) -> np.ndarray:
        """Return covariance from unit-level influence-function columns."""
        values = np.asarray(influence, dtype=float)
        if values.ndim == 1:
            values = values[:, None]
        if values.ndim != 2 or values.shape[0] != len(self._units):
            raise ValueError(
                f"Influence matrix must have one row per fitted unit: expected {len(self._units)}, got {values.shape}."
            )

        cluster_sums = values
        if self._cluster_codes is not None:
            cluster_sums = np.zeros((self._n_clust, values.shape[1]))
            np.add.at(cluster_sums, self._cluster_codes, values)
        return np.asarray(cluster_sums.T @ cluster_sums / (len(self._units) ** 2))

    def _aggregate_pairs(self, pairs: list[_Pair]) -> tuple[float, np.ndarray]:
        """Aggregate ATT pairs and return the estimate with its unit-level IF."""
        if not pairs:
            raise ValueError("No estimable post-treatment group-time ATT cells.")
        ag_rif = np.column_stack([self._rifgt[pair] for pair in pairs])
        ag_wt = np.column_stack([self._rifwt[pair] for pair in pairs])
        estimate, rif = self._aggte(ag_rif, ag_wt)
        return estimate, rif - estimate

    def fit(
        self,
        method: str = "reg",
        vce: str | None = None,
        cluster: str | None = None,
        xvars: list[str] | None = None,
        notyet: bool = False,
    ) -> CSDID:
        """Fit paired group-time contrasts and cache their influence functions.

        Args:
            method: Regression adjustment (reg), logit DR (dripw) or improved DR (drimp).
            vce: Only cluster inference is supported.
            cluster: Inference cluster, defaulting to the panel identifier.
            xvars: Baseline covariates, required for both DR methods.
            notyet: Also use cohorts treated after both the focal cohort and target period.

        Returns:
            This fitted model. Use estat() for a specific aggregation.
        """
        if method not in ("reg", "drimp", "dripw"):
            raise ValueError(f"Only method='reg', 'drimp', or 'dripw' is supported. Got {method!r}")
        if vce not in (None, "cluster"):
            raise ValueError("csdid only supports vce='cluster'")
        if not isinstance(notyet, (bool, np.bool_)):
            raise ValueError("csdid notyet must be a boolean.")
        if xvars is None:
            xvars = self.xvars
        if xvars is None:
            xvars = []
        if not isinstance(xvars, (list, tuple)) or not all(isinstance(name, str) for name in xvars):
            raise ValueError("xvars must be a list of covariate names")
        xvars = list(xvars)
        if len(set(xvars)) != len(xvars):
            raise ValueError("xvars contains duplicate covariate names")
        if method != "reg" and not xvars:
            raise ValueError(f"method='{method}' requires xvars. Pass xvars to CSDID() or fit().")

        uid, time, ft = self.id_name, self.time_name, self.first_treat_name
        cluster_col = uid if cluster is None else cluster
        df = self._screen_panel(cluster_col, xvars)
        unit_codes, units = pd.factorize(df[uid], sort=True)
        period_codes, periods = pd.factorize(df[time], sort=True)
        years = [int(t) for t in periods]
        if len(years) < 2:
            raise ValueError("csdid: no group-time ATT is estimable with fewer than two periods")
        delta = min(t - previous for previous, t in zip(years[:-1], years[1:], strict=True))
        if any((t - years[0]) % delta for t in years):
            raise ValueError(
                "csdid time periods must lie on a common grid defined by their smallest gap. "
                "Recode irregular periods to a regular index and use the same units for first_treat."
            )

        # A single positional index ties both observations, their covariates,
        # the treatment label and the influence contributions to one unit.
        rows = np.full((len(units), len(years)), -1, dtype=int)
        rows[unit_codes, period_codes] = np.arange(len(df))
        cohort = df.drop_duplicates(uid).set_index(uid)[ft].reindex(units).to_numpy(dtype=int)
        use_future = bool(notyet or not np.any(cohort == 0))
        outcome = df[self.y_name].to_numpy(dtype=float)
        x = df[xvars].to_numpy(dtype=float)
        used = np.zeros(len(df), dtype=bool)
        estimates: dict[_Pair, tuple[float, int]] = {}
        scores: dict[_Pair, np.ndarray] = {}
        weights: dict[_Pair, np.ndarray] = {}
        period_index = {t: i for i, t in enumerate(years)}

        for g in sorted(set(cohort.tolist()) - {0}):
            # Pre-treatment changes use adjacent periods. After adoption the
            # baseline stays at the last grid point strictly before treatment.
            last_pre = years[0] + (g - years[0] - 1) // delta * delta
            for t in years[1:]:
                base = t - delta if t < g else last_pre
                if base not in period_index:
                    continue
                start = rows[:, period_index[base]]
                end = rows[:, period_index[t]]
                paired = (start >= 0) & (end >= 0)
                treated = paired & (cohort == g)
                control = paired & ((cohort == 0) | (use_future & (cohort > max(g, t))))
                if not treated.any() or not control.any():
                    continue
                eligible = treated | control
                before, after = start[eligible], end[eligible]
                change = outcome[after] - outcome[before]
                try:
                    att, score = panel_score(change, x[before], treated[eligible], method)
                except (ValueError, np.linalg.LinAlgError) as exc:
                    raise ValueError(f"csdid {method} failed for cohort {g}, period {t}: {exc}") from exc
                if not np.isfinite(att) or not np.isfinite(score).all():
                    raise ValueError(f"csdid {method} produced a non-finite score for cohort {g}, period {t}")
                used[before] = used[after] = True
                estimates[g, t] = (att, int(treated.sum()))
                scores[g, t] = np.zeros(len(units))
                scores[g, t][eligible] = score
                weights[g, t] = treated

        assert_nonempty_did_fit(nobs=int(used.sum()), coefficients=[], command="csdid", att_dict=estimates)
        cluster_count = int(df.loc[used, cluster_col].nunique())
        if cluster_count < 2:
            raise ValueError("csdid requires at least two clusters among paired observations.")
        self._method = method
        self.xvars = xvars
        self._cluster_var = cluster_col
        self._notyet = use_future
        self._nobs = int(used.sum())
        self._sample_mask = np.zeros(self._n_input_rows, dtype=bool)
        self._df_clean = df.loc[used]
        self._sample_mask[self._df_clean.index] = True
        self._used_rows = set(zip(self._df_clean[uid], self._df_clean[time], strict=True))
        self._n_clust = cluster_count
        active = np.unique(unit_codes[used])
        self._set_inference_units(self._df_clean, units[active])
        self._group_time_att = estimates
        self._finalize_fit(scores, weights, active)
        return self

    def _finalize_fit(
        self, scores: dict[_Pair, np.ndarray], weights: dict[_Pair, np.ndarray], active: np.ndarray
    ) -> None:
        """Align paired effects and random cohort shares on a common unit axis."""
        n = len(self._units)
        total_treated = sum(count for _, count in self._group_time_att.values())
        self._rifgt = {}
        self._rifwt = {}
        self._group_time_se = {}
        # csdid_estat 1.6 selects b[k] != 0 at aggregation time, including
        # pretrend tests. Keep the full cell estimates and scores for inspection.
        nonzero = [pair for pair, (att, _) in self._group_time_att.items() if att != 0.0]
        self._aggregate_cells = nonzero or list(self._group_time_att)
        self._aggregation_warnings: list[str] = []
        if not nonzero:
            self._aggregation_warnings.append(
                "The estimated cohort-period effects are all zero. Stata's csdid_estat would "
                "exclude all cells. A Python extension retains every estimable cell."
            )
        elif len(nonzero) < len(self._group_time_att):
            omitted = [str(pair) for pair, (att, _) in self._group_time_att.items() if att == 0.0]
            self._aggregation_warnings.append(
                "Following csdid_estat, aggregation excludes exact-zero effects for "
                f"(cohort, period) pairs {', '.join(omitted)}. The full estimates remain in "
                "model._group_time_att."
            )
        event_map: dict[int, list[_Pair]] = {}
        for pair, (att, _) in self._group_time_att.items():
            # csdid's makerif2 spreads the pair IF across all units, leaving
            # unpaired units at the mean with zero weight in this contrast.
            influence = n * scores[pair][active]
            self._rifgt[pair] = pd.Series(att + influence, index=self._units)
            self._rifwt[pair] = pd.Series(weights[pair][active] * (n / total_treated), index=self._units)
            self._group_time_se[pair] = float(np.sqrt(self._influence_covariance(influence)[0, 0]))
        for pair in self._aggregate_cells:
            event_map.setdefault(pair[1] - pair[0], []).append(pair)

        self._event_est = {}
        self._event_if: dict[int | str, np.ndarray] = {}
        for event, pairs in sorted(event_map.items()):
            self._event_est[event], self._event_if[event] = self._aggregate_pairs(pairs)
        for label, horizons in (
            ("Pre_avg", [e for e in event_map if e < 0]),
            ("Post_avg", [e for e in event_map if e >= 0]),
        ):
            if horizons:
                self._event_est[label] = float(np.mean([self._event_est[e] for e in horizons]))
                self._event_if[label] = np.mean([self._event_if[e] for e in horizons], axis=0)
        self._event_se = {
            key: float(np.sqrt(self._influence_covariance(value)[0, 0])) for key, value in self._event_if.items()
        }

    @property
    def params(self) -> dict[int | str, float]:
        """Event study parameters, indexed by horizon and average name."""
        return dict(self._event_est)

    @property
    def bse(self) -> dict[int | str, float]:
        """Event study standard errors, indexed by horizon and average name."""
        return dict(self._event_se)

    @property
    def nobs(self) -> int:
        """Number of input rows used by at least one estimable contrast."""
        return self._nobs

    @property
    def n_clust(self) -> int:
        """Number of distinct inference clusters in the estimation sample."""
        return self._n_clust

    def estat_event(self) -> ResultSchema:
        """Return event-time effects and equally weighted pre/post averages."""
        if not self._rifgt:
            raise ValueError(_NOT_FITTED)
        keys: list[int | str] = [key for key in ("Pre_avg", "Post_avg") if key in self._event_est]
        keys.extend(key for key in self._event_est if isinstance(key, int))
        names = [key if isinstance(key, str) else f"Tm{-key}" if key < 0 else f"Tp{key}" for key in keys]
        return self._make_result_schema(
            names=names,
            coefs=[self._event_est[key] for key in keys],
            influence=np.column_stack([self._event_if[key] for key in keys]),
            command="csdid_estat event",
        )

    @staticmethod
    def _aggte(ag_rif, ag_wt):
        """Replicate Mata aggte(rifgt, rifwt)."""
        mn_attg = ag_rif.mean(axis=0)
        mn_wgt = ag_wt.mean(axis=0)
        atte = np.sum(mn_attg * mn_wgt) / np.sum(mn_wgt)
        wgtw = mn_wgt / np.sum(mn_wgt)
        attw = mn_attg / np.sum(mn_wgt)
        r1 = wgtw * (ag_rif - mn_attg)
        r2 = attw * (ag_wt - mn_wgt)
        r3 = (ag_wt - mn_wgt) * (atte / np.sum(mn_wgt))
        rif_event = np.sum(r1 + r2 - r3, axis=1) + atte
        return atte, rif_event

    def estat(self, aggtype: str = "event") -> ResultSchema:
        """Aggregate the fitted cohort-period effects or test pre-treatment effects.

        Args:
            aggtype: Use "event" for effects by horizon, "simple" for the overall
                post-treatment ATT, "group" or "calendar" for post-treatment
                effects by cohort or date, or "pretrend" for the joint Wald test.
                Cell weights reflect the number of paired treated units.

        Returns:
            The requested aggregation as a ResultSchema.
        """
        if aggtype == "event":
            return self.estat_event()
        elif aggtype == "simple":
            return self.estat_simple()
        elif aggtype == "group":
            return self.estat_group()
        elif aggtype == "calendar":
            return self.estat_calendar()
        elif aggtype == "pretrend":
            return self.estat_pretrend()
        else:
            raise ValueError(f"Unknown aggtype: {aggtype!r}")

    @property
    def result(self) -> ResultSchema:
        """Default result for the fitted model.

        Returns the ``ResultSchema`` of the default (event) aggregation,
        identical to ``self.estat("event")``. Explicit aggregations remain
        available through :meth:`estat` (ADR-0005).
        """
        return self.estat("event")

    def summary(
        self,
        width: int = 80,
        show_ci: bool = True,
        *,
        style: str = "stata",
        detail: str = "full",
    ) -> str:
        """Return the display text of the default (event) aggregation.

        Delegates to ``self.result.summary()``; no result construction is
        duplicated here (ADR-0005).
        """
        return self.result.summary(
            width=width,
            show_ci=show_ci,
            style=style,
            detail=detail,
        )

    def display(
        self,
        width: int = 80,
        show_ci: bool = True,
        *,
        style: str = "stata",
        detail: str = "full",
    ) -> None:
        """Print the default (event) aggregation table to stdout.

        Delegates to ``self.result.display()``; no result construction is
        duplicated here (ADR-0005).
        """
        self.result.display(
            width=width,
            show_ci=show_ci,
            style=style,
            detail=detail,
        )

    def to_html(
        self,
        width: int = 80,
        show_ci: bool = True,
        *,
        style: str = "stata",
        detail: str = "full",
    ) -> str:
        """Return HTML for the default event aggregation."""
        return self.result.to_html(
            width=width,
            show_ci=show_ci,
            style=style,
            detail=detail,
        )

    def _repr_html_(self) -> str:
        """Return the default rich notebook representation."""
        return self.to_html()

    def estat_simple(self) -> ResultSchema:
        """Average selected post-treatment cells using their paired treated counts."""
        if not self._rifgt:
            raise ValueError(_NOT_FITTED)
        pairs = [p for p in self._aggregate_cells if p[1] >= p[0]]
        estimate, influence = self._aggregate_pairs(pairs)
        return self._make_result_schema(["simple"], [estimate], influence, "csdid_estat simple")

    def _aggregate_by(self, axis: int, prefix: str, command: str) -> ResultSchema:
        if not self._rifgt:
            raise ValueError(_NOT_FITTED)
        grouped: dict[int, list[_Pair]] = {}
        for pair in self._aggregate_cells:
            if pair[1] >= pair[0]:
                grouped.setdefault(pair[axis], []).append(pair)
        if not grouped:
            raise ValueError("No estimable post-treatment group-time ATT cells.")
        names, estimates, scores = [], [], []
        for label, pairs in sorted(grouped.items()):
            estimate, influence = self._aggregate_pairs(pairs)
            names.append(f"{prefix}{label}")
            estimates.append(estimate)
            scores.append(influence)
        return self._make_result_schema(names, estimates, np.column_stack(scores), command)

    def estat_group(self) -> ResultSchema:
        """Average post-treatment effects by cohort."""
        return self._aggregate_by(0, "g", "csdid_estat group")

    def estat_calendar(self) -> ResultSchema:
        """Average post-treatment effects by calendar period."""
        return self._aggregate_by(1, "t", "csdid_estat calendar")

    def estat_pretrend(self) -> ResultSchema:
        """Test all estimable pre-treatment effects jointly.

        Raises:
            ValueError: If the model is unfitted or the test covariance is singular.
        """
        if not self._rifgt:
            raise ValueError(_NOT_FITTED)
        pre_pairs = sorted(pair for pair in self._aggregate_cells if pair[1] < pair[0])
        if not pre_pairs:
            return self._make_pretrend_result(stat=None, p_value=None, df=0)

        pre_est = np.array([self._group_time_att[pair][0] for pair in pre_pairs])
        pre_if = np.column_stack([self._rifgt[pair] for pair in pre_pairs]) - pre_est
        cov = self._influence_covariance(pre_if)

        # With fewer independent cluster scores than restrictions, a direct
        # inverse can return a huge negative Wald statistic without raising.
        df = len(pre_pairs)
        singular = (
            "csdid pretrend covariance is singular. The joint Wald test requires "
            "independent pre-treatment contrasts and more clusters than restrictions."
        )
        if self._n_clust <= df or np.linalg.matrix_rank(cov) < df:
            raise ValueError(singular)
        try:
            standardized = np.linalg.solve(np.linalg.cholesky(cov), pre_est)
        except np.linalg.LinAlgError as exc:
            raise ValueError(singular) from exc
        wald = float(standardized @ standardized)
        p_value = float(chi2.sf(wald, df))

        return self._make_pretrend_result(
            stat=wald,
            p_value=p_value,
            df=df,
        )

    def _make_pretrend_result(self, stat: float | None, p_value: float | None, df: int) -> ResultSchema:
        """Build a ResultSchema for the pretrend joint Wald test."""
        return ResultSchema(
            model=ModelInfo(
                family_metadata={"confidence_level": 95.0},
                command="csdid",
                estimator_family="csdid",
                dependent_variable=self.y_name,
                regressors=list(self.xvars or []),
                estimator_name="Callaway-Sant'Anna",
                vcetype="cluster",
                cluster_var=getattr(self, "_cluster_var", None),
            ),
            sample=SampleInfo(
                nobs=self._nobs,
                n_input_rows=self._n_input_rows,
                sample_mask=self._build_sample_mask(),
                group_count=len(self._units),
            ),
            fit=FitInfo(
                df_model=float(df),
                df_resid=None,
                model_test="Wald chi2" if df else None,
                model_stat=stat,
                model_df_num=float(df) if df else None,
                model_pvalue=p_value,
            ),
            coefficients=[],
            variance=VarianceInfo(row_names=[], values=[]),
            diagnostics=DiagnosticsInfo(
                cluster_count=self._n_clust,
                warnings=self._aggregation_warnings
                + ([] if df else ["No pre-treatment comparisons are available for a joint Wald test."]),
            ),
            did=self._did_info(
                "pretrend",
                pretrend_stat=stat,
                pretrend_df=float(df),
                pretrend_pvalue=p_value,
            ),
            provenance=ProvenanceInfo(
                stata_command="csdid_estat pretrend",
            ),
        )

    def _make_result_schema(
        self, names: list[str], coefs: list[float], influence: np.ndarray, command: str
    ) -> ResultSchema:
        """Build a ResultSchema from coefficient names, values, and SEs."""
        cov = self._influence_covariance(influence)
        aggregation = command.rsplit(" ", 1)[-1]
        if aggregation == "event":
            # csdid_estat 1.6 reports averages and horizons as separate blocks.
            n_avg = sum(name in ("Pre_avg", "Post_avg") for name in names)
            cov[:n_avg, n_avg:] = 0
            cov[n_avg:, :n_avg] = 0
            rhs = " ".join([self.y_name, *(self.xvars or [])])
            command = (
                f"csdid {rhs}, ivar({self.id_name}) time({self.time_name}) "
                f"gvar({self.first_treat_name}) method({self._method})"
            )
            if self._notyet:
                command += " notyet"
            if self._cluster_var != self.id_name:
                command += f" cluster({self._cluster_var})"
        ses = np.sqrt(np.diag(cov))
        critical = norm.ppf(0.975)
        coefficients = []
        for name, beta, se in zip(names, coefs, ses, strict=True):
            t_stat = beta / se if se > 0 else np.nan
            p_value = 2 * norm.sf(abs(t_stat))
            ci_low = beta - critical * se
            ci_high = beta + critical * se
            coefficients.append(
                CoefficientRow(
                    name=name,
                    beta=float(beta),
                    std_err=float(se),
                    t_stat=float(t_stat),
                    p_value=float(p_value),
                    ci_low=float(ci_low),
                    ci_high=float(ci_high),
                )
            )

        n_active = len(names)
        df_model = float(n_active) if n_active > 0 else 0.0
        df_resid = float(self._n_clust - 1)

        result = ResultSchema(
            model=ModelInfo(
                family_metadata={"confidence_level": 95.0},
                command="csdid",
                estimator_family="csdid",
                dependent_variable=self.y_name,
                regressors=list(self.xvars or []),
                estimator_name="Callaway-Sant'Anna",
                vcetype="cluster",
                cluster_var=getattr(self, "_cluster_var", None),
            ),
            sample=SampleInfo(
                nobs=self._nobs,
                n_input_rows=self._n_input_rows,
                sample_mask=self._build_sample_mask(),
                group_count=len(self._units),
            ),
            fit=FitInfo(
                df_model=df_model,
                df_resid=df_resid,
            ),
            coefficients=coefficients,
            variance=VarianceInfo(
                row_names=names,
                values=cov.tolist(),
            ),
            diagnostics=DiagnosticsInfo(
                cluster_count=self._n_clust,
                warnings=list(self._aggregation_warnings),
            ),
            did=self._did_info(aggregation),
            provenance=ProvenanceInfo(
                stata_command=command,
            ),
        )
        result.validate()
        return result
