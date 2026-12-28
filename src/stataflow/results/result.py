"""
Result schema - unified result object schema for Stata-Python comparison.

Defines the shared contract between estimation layer, Stata export layer,
and testing harness.
"""

from __future__ import annotations

import json
import math
from copy import copy, deepcopy
from dataclasses import asdict, dataclass, field
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import numpy as np

if TYPE_CHECKING:
    import pandas as pd


def _json_value(value: Any) -> Any:
    """Convert NumPy values and missing inference into portable JSON data."""
    if isinstance(value, np.ndarray):
        return _json_value(value.tolist())
    if isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    if isinstance(value, dict):
        return {name: _json_value(item) for name, item in value.items()}
    return value


@dataclass
class ModelInfo:
    """Model metadata."""

    command: str = ""
    estimator_family: str = ""
    dependent_variable: str | None = None
    regressors: list[str] = field(default_factory=list)
    estimator_name: str | None = None
    family_metadata: dict[str, Any] = field(default_factory=dict)
    vcetype: str = "ols"
    weight_type: str | None = None
    fe_vars: list[str] = field(default_factory=list)
    absorb_var: str | None = None
    absorb_vars: list[str] = field(default_factory=list)
    cluster_var: str | list[str] | None = None
    has_constant: bool = True


@dataclass
class SampleInfo:
    """Sample information."""

    nobs: int = 0
    n_input_rows: int = 0
    sample_mask: list[bool] = field(default_factory=list)
    dropped_rows_reason: list[str] | None = None
    group_count: int | None = None


@dataclass
class FitInfo:
    """Fit statistics."""

    df_model: float = 0.0
    df_resid: float | None = 0.0
    df_a: float | None = None
    rank: int = 0
    rss: float = 0.0
    tss: float = 0.0
    mss: float | None = 0.0
    rmse: float = 0.0
    r2: float | None = 0.0
    r2_adj: float | None = 0.0
    f_stat: float | None = None
    f_pvalue: float | None = None
    ll: float | None = None
    deviance: float | None = None
    pseudo_r2: float | None = None
    model_test: str | None = None
    model_stat: float | None = None
    model_df_num: float | None = None
    model_df_den: float | None = None
    model_pvalue: float | None = None
    iterations: int | None = None
    converged: bool | None = None


@dataclass
class CoefficientRow:
    """Single coefficient row."""

    name: str = ""
    beta: float = 0.0
    std_err: float = 0.0
    t_stat: float = 0.0
    p_value: float = 0.0
    ci_low: float = 0.0
    ci_high: float = 0.0
    is_base: bool = False
    is_omitted: bool = False


@dataclass
class VarianceInfo:
    """Variance-covariance matrix."""

    row_names: list[str] = field(default_factory=list)
    values: list[list[float]] = field(default_factory=list)


@dataclass
class DiagnosticsInfo:
    """Diagnostics and warnings."""

    residual_df_correction: str | None = None
    cluster_count: int | None = None
    widstat: float | None = None
    idstat: float | None = None
    iddf: float | None = None
    idp: float | None = None
    hansen_j: float | None = None
    hansen_j_df: float | None = None
    hansen_j_pvalue: float | None = None
    warnings: list[str] = field(default_factory=list)


@dataclass
class IVInfo:
    """Instrumental-variable model and diagnostic information."""

    estimator: str | None = None
    endogenous: list[str] = field(default_factory=list)
    instruments: list[str] = field(default_factory=list)
    excluded_instruments: list[str] = field(default_factory=list)
    underidentification_stat: float | None = None
    underidentification_df: float | None = None
    underidentification_pvalue: float | None = None
    weak_identification_stat: float | None = None
    weak_identification_label: str | None = None
    weak_identification_critical_value: float | None = None
    overidentification_stat: float | None = None
    overidentification_df: float | None = None
    overidentification_pvalue: float | None = None
    first_stage: list[dict[str, Any]] = field(default_factory=list)
    overidentification_label: str | None = None
    basmann_stat: float | None = None
    basmann_pvalue: float | None = None


@dataclass
class DIDInfo:
    """Difference-in-differences display metadata."""

    aggregation: str | None = None
    id_variable: str | None = None
    time_variable: str | None = None
    cohort_variable: str | None = None
    control_group: str | None = None
    event_window: list[float] | None = None
    pretrend_stat: float | None = None
    pretrend_df: float | None = None
    pretrend_pvalue: float | None = None


@dataclass
class RDInfo:
    """Regression-discontinuity display metadata."""

    cutoff: float | None = None
    running_variable: str | None = None
    outcome_variable: str | None = None
    kernel: str | None = None
    bwselect: str | None = None
    p: int | None = None
    q: int | None = None
    n_left: int | None = None
    n_right: int | None = None
    n_eff_left: int | None = None
    n_eff_right: int | None = None
    h_left: float | None = None
    h_right: float | None = None
    b_left: float | None = None
    b_right: float | None = None
    treatment_variable: str | None = None
    first_stage: float | None = None
    first_stage_bc: float | None = None
    first_stage_se: float | None = None
    first_stage_robust_se: float | None = None


@dataclass
class ProvenanceInfo:
    """Source tracking."""

    source: str = "python"  # "python" or "stata"
    stata_version_target: str | None = None
    stata_command: str | None = None


@dataclass
class ResultSchema:
    """
    Unified result object schema.

    Top-level structure:
    - model
    - sample
    - fit
    - coefficients
    - variance
    - diagnostics
    - provenance
    """

    model: ModelInfo = field(default_factory=ModelInfo)
    sample: SampleInfo = field(default_factory=SampleInfo)
    fit: FitInfo = field(default_factory=FitInfo)
    coefficients: list[CoefficientRow] = field(default_factory=list)
    variance: VarianceInfo = field(default_factory=VarianceInfo)
    diagnostics: DiagnosticsInfo = field(default_factory=DiagnosticsInfo)
    iv: IVInfo = field(default_factory=IVInfo)
    did: DIDInfo = field(default_factory=DIDInfo)
    rd: RDInfo = field(default_factory=RDInfo)
    provenance: ProvenanceInfo = field(default_factory=ProvenanceInfo)
    _model: Any = field(default=None, repr=False, compare=False)
    if TYPE_CHECKING:
        # Optional, in-memory attachments outside the serialized result contract.
        _rd_extras: dict[str, Any] = field(init=False)
        fixed_effects: dict[str, pd.Series] = field(init=False)
        sargan: float | None = field(init=False)
        sargan_df: float | None = field(init=False)
        sargan_p: float | None = field(init=False)
        first_stage: dict[str, Any] = field(init=False)

    def _attach_model(self, model: Any) -> None:
        """Keep this fit's arrays when the caller reuses the estimator.

        Fitting replaces the model's arrays. A shallow snapshot keeps the
        fitted state without copying the source data or the design matrix.
        """
        self._model = copy(model)

    def predict(self, type: str = "xb", newdata=None):
        """Delegate prediction to the underlying fitted model, if available."""
        if not hasattr(self._model, "predict"):
            raise ValueError(
                "predict() is not available for this result. "
                "It may have been deserialized from JSON or the model was not attached."
            )
        if newdata is not None and self.model.command in {"regress", "xtreg", "logit", "probit", "poisson"}:
            from stataflow._factor_design import prediction_frame

            newdata = prediction_frame(self._model.data, newdata)
            prediction = self._model.predict(type=type, newdata=newdata)
            # An observed single-level factor has no design columns, yet
            # missing factor values still prevent an out-of-sample prediction.
            for name in self._model.data.attrs.get("stataflow_observed_levels", {}):
                if name in newdata:
                    prediction[newdata[name].isna().to_numpy()] = np.nan
            return prediction
        return self._model.predict(type=type, newdata=newdata)

    def margins(self, type: str = "dydx") -> SimpleNamespace:
        """Compute effects and delta-method standard errors on a supported fitted model.

        Use ``type="dydx"`` for average effects and ``type="atmeans"`` for
        effects at the means, where supported. Saved results exclude the
        estimation data and cannot recompute marginal effects.
        """
        if not hasattr(self._model, "margins"):
            raise ValueError("margins() is only available on supported, in-memory fitted models.")
        estimates: SimpleNamespace = self._model.margins(type=type)
        return estimates

    def validate(self) -> None:
        """Validate shape invariants across coefficients, variance matrix, and sample.

        Raises ValueError if dimensions are inconsistent.
        """
        coef_names = [c.name for c in self.coefficients]
        n_coef = len(coef_names)
        if len(set(coef_names)) != n_coef:
            raise ValueError("Coefficient names must not contain duplicates.")
        v_names = self.variance.row_names
        v_values = self.variance.values

        if coef_names != v_names:
            raise ValueError(f"Coefficient names do not match variance row_names in order: {coef_names} vs {v_names}.")

        if isinstance(v_values, np.ndarray):
            square = v_values.shape == (n_coef, n_coef)
        else:
            square = len(v_values) == n_coef and all(
                isinstance(row, (list, tuple, np.ndarray)) and np.ndim(row) == 1 and len(row) == n_coef
                for row in v_values
            )
        if not square:
            raise ValueError(f"Expected a {n_coef} by {n_coef} variance matrix for the reported coefficients.")

        # Sample invariants.
        mask = self.sample.sample_mask
        if np.ndim(mask) != 1 or (len(mask) and np.asarray(mask).dtype.kind != "b"):
            raise ValueError("Sample mask must contain boolean values.")
        if len(mask) != self.sample.n_input_rows:
            raise ValueError(
                f"Sample mask length ({len(mask)}) does not match n_input_rows ({self.sample.n_input_rows})."
            )
        if sum(mask) != self.sample.nobs:
            raise ValueError(f"Sample mask sum ({sum(mask)}) does not match nobs ({self.sample.nobs}).")

    def to_dict(self) -> dict[str, Any]:
        """Return an independent snapshot of public result data, excluding the fitted model."""
        return {
            "model": asdict(self.model),
            "sample": asdict(self.sample),
            "fit": asdict(self.fit),
            "coefficients": [asdict(row) for row in self.coefficients],
            "variance": asdict(self.variance),
            "diagnostics": asdict(self.diagnostics),
            "iv": asdict(self.iv),
            "did": asdict(self.did),
            "rd": asdict(self.rd),
            "provenance": asdict(self.provenance),
        }

    def to_json(self) -> str:
        """Serialize strict JSON, using null for missing or nonfinite values."""
        return json.dumps(_json_value(self.to_dict()), indent=2, allow_nan=False)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ResultSchema:
        """Deserialize from dictionary."""
        result = cls()

        if "model" in data:
            result.model = ModelInfo(**deepcopy(data["model"]))
        if "sample" in data:
            result.sample = SampleInfo(**deepcopy(data["sample"]))
        if "fit" in data:
            result.fit = FitInfo(**deepcopy(data["fit"]))
        if "coefficients" in data:
            numeric = {"beta", "std_err", "t_stat", "p_value", "ci_low", "ci_high"}
            result.coefficients = []
            for row in data["coefficients"]:
                fields: dict[str, Any] = dict(row)
                for key in numeric.intersection(fields):
                    if fields[key] is None:
                        fields[key] = np.nan
                result.coefficients.append(CoefficientRow(**fields))
        if "variance" in data:
            result.variance = VarianceInfo(**deepcopy(data["variance"]))
        if "diagnostics" in data:
            result.diagnostics = DiagnosticsInfo(**deepcopy(data["diagnostics"]))
        if "iv" in data:
            result.iv = IVInfo(**deepcopy(data["iv"]))
        if "did" in data:
            result.did = DIDInfo(**deepcopy(data["did"]))
        if "rd" in data:
            result.rd = RDInfo(**deepcopy(data["rd"]))
        if "provenance" in data:
            result.provenance = ProvenanceInfo(**deepcopy(data["provenance"]))

        result.validate()
        return result

    @classmethod
    def from_json(cls, json_str: str) -> ResultSchema:
        """Deserialize from JSON string."""
        return cls.from_dict(json.loads(json_str))

    # ── Display ────────────────────────────────────────────────────────

    def summary(
        self,
        width: int = 80,
        show_ci: bool = True,
        *,
        style: str = "stata",
        detail: str = "full",
    ) -> str:
        """Return a command-aware Stata-style result table."""
        from stataflow.display import build_document, render_text

        document = build_document(self, style=style, detail=detail, show_ci=show_ci)
        return render_text(document, width=width)

    def display(
        self,
        width: int = 80,
        show_ci: bool = True,
        *,
        style: str = "stata",
        detail: str = "full",
    ) -> None:
        """Print the command-aware result table to standard output."""
        print(
            self.summary(
                width=width,
                show_ci=show_ci,
                style=style,
                detail=detail,
            )
        )

    def to_html(
        self,
        width: int = 80,
        show_ci: bool = True,
        *,
        style: str = "stata",
        detail: str = "full",
    ) -> str:
        """Return an escaped HTML representation for notebook frontends."""
        from stataflow.display import build_document, render_html

        document = build_document(self, style=style, detail=detail, show_ci=show_ci)
        return render_html(document)

    def _repr_html_(self) -> str:
        """Return the default rich notebook representation."""
        return self.to_html()

    def __repr__(self) -> str:
        return self.summary()
