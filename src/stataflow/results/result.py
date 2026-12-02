"""
Result schema - unified result object schema for Stata-Python comparison.

Defines the shared contract between estimation layer, Stata export layer,
and testing harness.
"""

from __future__ import annotations

import json
from copy import deepcopy
from dataclasses import asdict, dataclass, field
from typing import Any, Optional

import numpy as np


@dataclass
class ModelInfo:
    """Model metadata."""
    command: str = ""
    estimator_family: str = ""
    dependent_variable: Optional[str] = None
    regressors: list[str] = field(default_factory=list)
    estimator_name: Optional[str] = None
    family_metadata: dict[str, Any] = field(default_factory=dict)
    vcetype: str = "ols"
    weight_type: Optional[str] = None
    fe_vars: list[str] = field(default_factory=list)
    absorb_var: Optional[str] = None
    absorb_vars: list[str] = field(default_factory=list)
    cluster_var: Optional[str | list[str]] = None
    has_constant: bool = True


@dataclass
class SampleInfo:
    """Sample information."""
    nobs: int = 0
    n_input_rows: int = 0
    sample_mask: list[bool] = field(default_factory=list)
    dropped_rows_reason: Optional[list[str]] = None
    group_count: Optional[int] = None


@dataclass
class FitInfo:
    """Fit statistics."""
    df_model: float = 0.0
    df_resid: float = 0.0
    df_a: Optional[float] = None
    rank: int = 0
    rss: float = 0.0
    tss: float = 0.0
    mss: float = 0.0
    rmse: float = 0.0
    r2: float = 0.0
    r2_adj: float = 0.0
    f_stat: Optional[float] = None
    f_pvalue: Optional[float] = None
    ll: Optional[float] = None
    deviance: Optional[float] = None
    pseudo_r2: Optional[float] = None
    model_test: Optional[str] = None
    model_stat: Optional[float] = None
    model_df_num: Optional[float] = None
    model_df_den: Optional[float] = None
    model_pvalue: Optional[float] = None
    iterations: Optional[int] = None
    converged: Optional[bool] = None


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
    residual_df_correction: Optional[str] = None
    cluster_count: Optional[int] = None
    widstat: Optional[float] = None
    idstat: Optional[float] = None
    iddf: Optional[float] = None
    idp: Optional[float] = None
    hansen_j: Optional[float] = None
    hansen_j_df: Optional[float] = None
    hansen_j_pvalue: Optional[float] = None
    warnings: list[str] = field(default_factory=list)


@dataclass
class IVInfo:
    """Instrumental-variable model and diagnostic information."""

    estimator: Optional[str] = None
    endogenous: list[str] = field(default_factory=list)
    instruments: list[str] = field(default_factory=list)
    excluded_instruments: list[str] = field(default_factory=list)
    underidentification_stat: Optional[float] = None
    underidentification_df: Optional[float] = None
    underidentification_pvalue: Optional[float] = None
    weak_identification_stat: Optional[float] = None
    weak_identification_label: Optional[str] = None
    weak_identification_critical_value: Optional[float] = None
    overidentification_stat: Optional[float] = None
    overidentification_df: Optional[float] = None
    overidentification_pvalue: Optional[float] = None
    first_stage: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class DIDInfo:
    """Difference-in-differences display metadata."""

    aggregation: Optional[str] = None
    id_variable: Optional[str] = None
    time_variable: Optional[str] = None
    cohort_variable: Optional[str] = None
    control_group: Optional[str] = None
    event_window: Optional[list[float]] = None
    pretrend_stat: Optional[float] = None
    pretrend_df: Optional[float] = None
    pretrend_pvalue: Optional[float] = None


@dataclass
class RDInfo:
    """Regression-discontinuity display metadata."""

    cutoff: Optional[float] = None
    running_variable: Optional[str] = None
    outcome_variable: Optional[str] = None
    kernel: Optional[str] = None
    bwselect: Optional[str] = None
    p: Optional[int] = None
    q: Optional[int] = None
    n_left: Optional[int] = None
    n_right: Optional[int] = None
    n_eff_left: Optional[int] = None
    n_eff_right: Optional[int] = None
    h_left: Optional[float] = None
    h_right: Optional[float] = None
    b_left: Optional[float] = None
    b_right: Optional[float] = None


@dataclass
class ProvenanceInfo:
    """Source tracking."""
    source: str = "python"  # "python" or "stata"
    stata_version_target: Optional[str] = None
    stata_command: Optional[str] = None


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

    def predict(self, type: str = "xb", newdata=None):
        """Delegate prediction to the underlying fitted model, if available."""
        if self._model is None:
            raise ValueError(
                "predict() is not available for this result. "
                "It may have been deserialized from JSON or the model was not attached."
            )
        return self._model.predict(type=type, newdata=newdata)

    def validate(self) -> None:
        """Validate shape invariants across coefficients, variance matrix, and sample.

        Raises ValueError if dimensions are inconsistent.
        """
        coef_names = [c.name for c in self.coefficients]
        n_coef = len(coef_names)
        v_names = self.variance.row_names
        v_values = self.variance.values

        if coef_names != v_names:
            raise ValueError(
                f"Coefficient names do not match variance row_names in order: "
                f"{coef_names} vs {v_names}."
            )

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
        if len(mask) != self.sample.n_input_rows:
            raise ValueError(
                f"Sample mask length ({len(mask)}) does not match n_input_rows "
                f"({self.sample.n_input_rows})."
            )
        if sum(mask) != self.sample.nobs:
            raise ValueError(
                f"Sample mask sum ({sum(mask)}) does not match nobs "
                f"({self.sample.nobs})."
            )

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
        """Serialize to JSON string."""
        return json.dumps(self.to_dict(), indent=2)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ResultSchema":
        """Deserialize from dictionary."""
        result = cls()
        
        if "model" in data:
            result.model = ModelInfo(**deepcopy(data["model"]))
        if "sample" in data:
            result.sample = SampleInfo(**deepcopy(data["sample"]))
        if "fit" in data:
            result.fit = FitInfo(**deepcopy(data["fit"]))
        if "coefficients" in data:
            result.coefficients = [
                CoefficientRow(**row) for row in data["coefficients"]
            ]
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
    def from_json(cls, json_str: str) -> "ResultSchema":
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

        document = build_document(
            self, style=style, detail=detail, show_ci=show_ci
        )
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

        document = build_document(
            self, style=style, detail=detail, show_ci=show_ci
        )
        return render_html(document)

    def _repr_html_(self) -> str:
        """Return the default rich notebook representation."""
        return self.to_html()

    def __repr__(self) -> str:
        return self.summary()
