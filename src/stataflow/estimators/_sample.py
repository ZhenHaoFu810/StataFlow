"""Common sample selection for expanded factor designs."""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np
import pandas as pd


def estimation_frame(data: pd.DataFrame, variables: Sequence[str]) -> pd.DataFrame:
    """Include raw factor inputs in listwise deletion, even for zero-column terms.

    Column names survive sorting or reindexing an expanded frame. A stored
    positional mask would silently refer to different observations.
    """
    sources = data.attrs.get("stataflow_factor_sources", ())
    columns = list(dict.fromkeys([*variables, *sources]))
    return data[columns].copy()


def retained_positions(
    frame: pd.DataFrame,
    absorb: Sequence[str],
    *,
    positive_outcome: str | None = None,
) -> np.ndarray:
    """Return row positions after recursive singleton and optional zero-group drops.

    The frame already excludes missing or zero-weight observations. Removing
    rows from one group can leave a singleton in another group.
    """
    positions = np.arange(len(frame))
    codes = [pd.factorize(frame[key], sort=False)[0] for key in absorb]
    outcome = None if positive_outcome is None else frame[positive_outcome].to_numpy(dtype=float)
    while positions.size:
        previous = positions.size
        for dimension in codes:
            active = dimension[positions]
            keep = np.bincount(active)[active] > 1
            if outcome is not None:
                keep &= np.bincount(active, outcome[positions])[active] > 0
            positions = positions[keep]
        if positions.size == previous:
            break
    return positions


def numeric_weights(weights: object, nobs: int) -> np.ndarray:
    """Convert positional weights to a vector, preserving nullable missing entries."""
    values = np.asarray(weights)
    if values.ndim != 1 or len(values) != nobs:
        raise ValueError(f"weights must be a one-dimensional vector of length {nobs}, got shape {values.shape}")
    if np.iscomplexobj(values):
        raise ValueError("weights must be real numbers")
    try:
        if values.dtype.kind == "O":
            # NumPy object arrays can retain pd.NA on older pandas versions.
            values = pd.to_numeric(pd.Series(values), errors="raise").to_numpy(dtype=np.float64, na_value=np.nan)
        else:
            values = np.asarray(values, dtype=np.float64)
    except (TypeError, ValueError) as exc:
        raise ValueError("weights must contain numeric values or missing entries") from exc
    if np.isinf(values).any():
        raise ValueError("weights must be finite or missing")
    return np.asarray(values, dtype=np.float64)


def normalize_aweights(weights: np.ndarray) -> np.ndarray:
    """Scale positive analytic weights on the retained sample to sum to N."""
    if not weights.size or not np.all(np.isfinite(weights) & (weights > 0)):
        raise ValueError("weights must be positive and finite after sample screening")
    # The absolute units are immaterial. Scale before summing to avoid overflow.
    scaled = weights / weights.max()
    return np.asarray(scaled / scaled.mean())
