"""Event Study Interact estimator (Sun & Abraham)."""

from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.stats import t as t_dist

from stataflow.estimators._sample import normalize_aweights, retained_positions
from stataflow.estimators.absorbing_ols import AbsorbingOLS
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


def _interaction_fit(
    outcome: np.ndarray,
    design: np.ndarray,
    groups: list[np.ndarray],
    weights: np.ndarray,
    clusters: np.ndarray | None,
) -> tuple[np.ndarray, np.ndarray, FitInfo, int | None, list[int]]:
    """Fit the underlying reghdfe model and map coefficients to their original cells."""
    names = [f"x{i}" for i in range(design.shape[1])]
    frame = pd.DataFrame(design, columns=names)
    frame["outcome"] = outcome
    frame["unit"], frame["period"] = groups
    if clusters is not None:
        frame["cluster"] = clusters
    model = AbsorbingOLS(
        frame,
        "outcome",
        names,
        absorb=["unit", "period"],
        weights=weights,
        weight_type="aweight",
        drop_singletons=False,
        technique="map",
    )
    result = model.fit(vce="cluster", cluster="cluster") if clusters is not None else model.fit()
    if not result.fit.df_model or not result.fit.df_resid:
        raise ValueError("eventstudyinteract: no independent variation or residual degrees of freedom")
    kept = [int(row.name[1:]) for row in result.coefficients if row.name != "_cons"]
    coefficients = np.zeros(design.shape[1])
    coefficients[kept] = [row.beta for row in result.coefficients if row.name != "_cons"]
    covariance = np.zeros((design.shape[1], design.shape[1]))
    covariance[np.ix_(kept, kept)] = np.asarray(result.variance.values)[:-1, :-1]
    return coefficients, covariance, result.fit, result.diagnostics.cluster_count, kept


class EventStudyInteract:
    """
    Sun & Abraham interaction-weighted event-study estimator.

    Parameters
    ----------
    data : pd.DataFrame
        Input data.
    y : str
        Dependent variable name.
    event_dummies : list[str]
        List of pre-generated relative time dummy variable names.
    cohort : str
        Cohort variable name (first treatment period).
    control_cohort : str
        Binary indicator variable name for control cohort.
    absorb : list[str]
        List of categorical variables to absorb as fixed effects.
    """

    def __init__(
        self,
        data: pd.DataFrame,
        y: str,
        event_dummies: list[str],
        cohort: str,
        control_cohort: str,
        absorb: list[str],
        covariates: list[str] | None = None,
        weights: str | None = None,
    ):
        self.data = data.copy()
        self.y_var = y
        self.event_dummies = list(event_dummies)
        self.cohort_var = cohort
        self.control_cohort_var = control_cohort
        self.absorb_vars = list(absorb)
        self.covariates = list(covariates) if covariates is not None else []
        self.weights_var = weights

    def fit(
        self,
        vce: str | None = None,
        cluster: str | None = None,
        alpha: float = 0.05,
    ) -> ResultSchema:
        """
        Fit interaction-weighted event-study model.

        Parameters
        ----------
        vce : str
            Variance-covariance estimator type. "ols" or "cluster" supported.
        cluster : str, optional
            Cluster variable name (required when vce="cluster").
        alpha : float
            Significance level for confidence intervals.

        Returns
        -------
        ResultSchema
            Fitted result object.
        """
        if vce is None:
            vce = "cluster" if cluster is not None else "ols"
        if vce == "ols" and cluster is not None:
            raise ValueError("cluster conflicts with vce='ols'. Use vce='cluster' or omit vce.")
        if vce not in ("ols", "cluster"):
            raise ValueError(f"vce='{vce}' not supported. Use 'ols' or 'cluster'.")
        if vce == "cluster" and cluster is None:
            raise ValueError("cluster variable required when vce='cluster'.")
        if len(self.absorb_vars) != 2:
            raise ValueError(
                f"EventStudyInteract requires exactly 2 absorb variables (e.g., unit and time), "
                f"got {len(self.absorb_vars)}: {self.absorb_vars}."
            )

        if not self.event_dummies or len(set(self.event_dummies)) != len(self.event_dummies):
            raise ValueError("event_dummies must contain distinct event-time indicators")
        if not 0 < alpha < 1:
            raise ValueError("alpha must be between 0 and 1")
        data = self.data
        control = data[self.control_cohort_var]
        if not control.dropna().isin([0, 1]).all():
            raise ValueError("control_cohort must be a 0/1 indicator")
        keys = [
            self.y_var,
            self.control_cohort_var,
            *self.event_dummies,
            *self.absorb_vars,
            *self.covariates,
        ]
        if cluster is not None:
            keys.append(cluster)
        if self.weights_var is not None:
            keys.append(self.weights_var)
        mask = data[keys].notna().all(axis=1)
        # The cohort date is conventionally missing for never-treated controls.
        mask &= control.eq(1) | data[self.cohort_var].notna()
        if self.weights_var is not None:
            if (data.loc[mask, self.weights_var] < 0).any():
                raise ValueError("aweight requires nonnegative weights")
            mask &= data[self.weights_var] > 0
        n_input_rows = len(data)
        selected = np.flatnonzero(mask.to_numpy(dtype=bool))
        frame = data.iloc[selected]
        non_control = frame[self.control_cohort_var].eq(0).to_numpy(dtype=bool)
        if not non_control.any():
            raise ValueError("eventstudyinteract requires at least one treated cohort")
        events = frame[self.event_dummies].to_numpy(dtype=float, copy=True)
        events[~non_control] = 0
        weights = np.ones(len(frame)) if self.weights_var is None else frame[self.weights_var].to_numpy(dtype=float)
        if not np.isfinite(weights).all():
            raise ValueError("aweight requires finite weights")
        weights = normalize_aweights(weights)

        # The community command estimates cohort shares before reghdfe drops singletons.
        dates = frame[self.cohort_var]
        codes, levels = pd.factorize(dates[non_control], sort=True)
        cohorts = np.eye(len(levels))[codes]
        indicators = events[non_control]
        treated_weights = weights[non_control]
        cross = indicators.T * treated_weights
        if not np.isfinite(indicators).all() or np.linalg.matrix_rank(indicators) < indicators.shape[1]:
            raise ValueError("event_dummies require independent indicators with treated observations at each horizon")
        inverse = np.linalg.inv(cross @ indicators)
        shares = inverse @ (cross @ cohorts)
        share_errors = cohorts - indicators @ shares

        rows = retained_positions(frame, self.absorb_vars)
        if len(rows) == 0:
            raise ValueError("No observations remain after singleton removal")
        sample = np.zeros(n_input_rows, dtype=bool)
        sample[selected[rows]] = True
        sample_mask = sample.tolist()
        df = frame.iloc[rows]
        nobs_all = len(df)
        n_rel, n_cohort = shares.shape
        membership = np.zeros((len(frame), n_cohort))
        membership[non_control] = cohorts
        interactions = (events[rows, :, None] * membership[rows, None, :]).reshape(nobs_all, -1)
        design = np.column_stack([interactions, df[self.covariates].to_numpy(dtype=float)])
        groups = [pd.factorize(df[key], sort=False)[0] for key in self.absorb_vars]
        clusters = None if cluster is None else df[cluster].to_numpy()
        slopes, covariance, fit_info, cluster_count, kept = _interaction_fit(
            df[self.y_var].to_numpy(dtype=float), design, groups, weights[rows], clusters
        )

        # Collapse interaction coefficients by event time. Contract the share
        # influence vectors before taking their cross-product, avoiding the
        # full (cohorts * periods) squared share covariance matrix.
        k = n_rel * n_cohort
        identified = np.zeros(len(slopes), dtype=bool)
        identified[kept] = True
        retained = identified[:k].reshape(n_rel, n_cohort)
        omitted = ~np.any(retained & (shares != 0), axis=1)
        dropped = [name for name, flag in zip(self.event_dummies, omitted, strict=True) if flag]
        warnings = []
        if dropped:
            warnings.append(
                f"Event periods omitted after absorption: {', '.join(dropped)}. Specify an explicit reference period."
            )
        if np.any((~retained) & (shares != 0) & ~omitted[:, None]):
            warnings.append(
                "Some contributing cohort interactions are collinear. Check support and the reference period."
            )
        effects = slopes[:k].reshape(n_rel, n_cohort)
        b_iw = np.sum(shares * effects, axis=1)
        blocks = covariance[:k, :k].reshape(n_rel, n_cohort, n_rel, n_cohort)
        V_iw = np.einsum("ig,igjh,jh->ij", shares, blocks, shares, optimize=True)
        influence = (indicators @ inverse) * (share_errors @ effects.T)
        influence *= treated_weights[:, None]
        V_iw += influence.T @ influence
        se_iw = np.sqrt(np.maximum(np.diag(V_iw), 0.0))
        df_resid = fit_info.df_resid
        assert df_resid is not None
        critical = t_dist.ppf(1 - alpha / 2, df_resid)

        # Build coefficient rows
        coefficients = []
        for idx, name in enumerate(self.event_dummies):
            beta = float(b_iw[idx])
            se = float(se_iw[idx])
            t_stat = beta / se if se > 0 else np.nan
            p_value = 2 * t_dist.sf(abs(t_stat), df_resid)
            ci_low = beta - critical * se
            ci_high = beta + critical * se

            coefficients.append(
                CoefficientRow(
                    name=name,
                    beta=beta,
                    std_err=se,
                    t_stat=t_stat,
                    p_value=p_value,
                    ci_low=ci_low,
                    ci_high=ci_high,
                    is_omitted=bool(omitted[idx]),
                )
            )

        model_info = ModelInfo(
            family_metadata={
                "confidence_level": 100 * (1 - alpha),
                "inference": "t",
                "model_test_scope": "cohort interactions and covariates",
            },
            weight_type="aweight" if self.weights_var else None,
            command="eventstudyinteract",
            estimator_family="eventstudyinteract",
            dependent_variable=self.y_var,
            regressors=list(self.event_dummies),
            estimator_name="Interaction-weighted event study",
            vcetype=vce,
            cluster_var=cluster if cluster else None,
            absorb_vars=list(self.absorb_vars),
        )

        sample_info = SampleInfo(
            nobs=nobs_all,
            n_input_rows=n_input_rows,
            sample_mask=sample_mask,
            group_count=int(df[self.absorb_vars[0]].nunique()),
        )

        variance_info = VarianceInfo(
            row_names=[c.name for c in coefficients],
            values=V_iw.tolist(),
        )

        provenance = ProvenanceInfo(
            stata_command=(
                f"eventstudyinteract {self.y_var} {' '.join(self.event_dummies)}, "
                f"cohort({self.cohort_var}) control_cohort({self.control_cohort_var}) "
                f"absorb({' '.join(self.absorb_vars)}) vce({vce})"
            ),
        )

        result = ResultSchema(
            model=model_info,
            sample=sample_info,
            fit=fit_info,
            coefficients=coefficients,
            variance=variance_info,
            diagnostics=DiagnosticsInfo(cluster_count=cluster_count, warnings=warnings),
            did=DIDInfo(
                aggregation="event",
                id_variable=self.absorb_vars[0],
                time_variable=self.absorb_vars[1],
                cohort_variable=self.cohort_var,
                control_group=self.control_cohort_var,
            ),
            provenance=provenance,
        )
        result.validate()
        return result
