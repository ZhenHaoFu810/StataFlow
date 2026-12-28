"""The BJS untreated regression and its dual weight calculation."""

from __future__ import annotations

import warnings
from dataclasses import dataclass

import numpy as np
import pandas as pd
from scipy.linalg import pinv

from stataflow.estimators._absorption import group_anchors


@dataclass
class _Projection:
    """Hold one within design for both counterfactuals and influence weights."""

    sample: np.ndarray
    units: np.ndarray
    counts: np.ndarray
    design: np.ndarray
    inverse: np.ndarray
    residuals: pd.Series
    coefficients: dict[str, float]
    scores: pd.DataFrame
    df_resid: int

    def balance(self, initial: np.ndarray) -> np.ndarray:
        """Add the minimum-norm correction to the untreated entries only.

        The unit means and the within-unit regressors are orthogonal on
        the untreated sample. Their corrections can therefore be summed.
        Any initial component orthogonal to both remains in the weights.
        """
        totals = np.zeros((len(self.counts), initial.shape[1]))
        np.add.at(totals, self.units, initial)
        codes = self.units[self.sample]
        correction = totals[codes] / self.counts[codes, None]
        correction += self.inverse.T @ (self.design.T @ initial)
        result = initial.copy()
        result[self.sample] -= correction
        return result


def _within(values: np.ndarray, codes: np.ndarray, sample: np.ndarray, counts: np.ndarray) -> np.ndarray:
    """Subtract unit averages computed on the untreated sample only."""
    # Subtract an observed untreated location before summing. This gives
    # an exact zero for constant columns, including decimal group effects.
    origins = np.zeros(len(counts), dtype=np.intp)
    origins[codes[sample]] = np.flatnonzero(sample)
    result = np.array(values, dtype=float, order="F", copy=True)
    locations = origins[codes]
    for column in result.T:
        column -= column[locations]
        totals = np.bincount(codes[sample], weights=column[sample], minlength=len(counts))
        column -= (totals / np.maximum(counts, 1))[codes]
    return result


def _columns(
    data: pd.DataFrame, units: np.ndarray, periods: np.ndarray, unit_slopes: list[str], time_slopes: list[str]
) -> np.ndarray:
    """Construct nuisance columns without using user-visible dummy names."""
    blocks = []
    for codes, slopes, intercept in ((units, unit_slopes, False), (periods, time_slopes, True)):
        if not slopes and not intercept:
            continue
        size = int(codes.max()) + 1
        if intercept:
            blocks.append(pd.get_dummies(codes, dtype=float).to_numpy())
        if slopes:
            locations = group_anchors(codes, size)[codes]
            rows = np.arange(len(codes))
            for name in slopes:
                z = data[name].to_numpy(dtype=float)
                block = np.zeros((len(codes), size))
                block[rows, codes] = z - z[locations]
                blocks.append(block)
    return np.column_stack(blocks)


def _retained_columns(matrix: np.ndarray, names: list[str]) -> list[int]:
    """Give absorbed effects priority and preserve the order of the other terms."""
    offset = matrix.shape[1] - len(names)
    selected = list(range(offset))
    if not names:
        return selected
    nuisance = matrix[:, :offset]
    terms = matrix[:, offset:]
    partial = terms - nuisance @ np.linalg.lstsq(nuisance, terms, rcond=None)[0]
    accepted: list[int] = []
    for j in range(len(names)):
        trial = partial[:, [*accepted, j]]
        if np.linalg.matrix_rank(trial, tol=1e-9) > len(accepted):
            accepted.append(j)
    return selected + [offset + j for j in accepted]


def fit_untreated(
    data: pd.DataFrame,
    outcome: str,
    unit: str,
    time: str,
    cluster: str,
    control_mask: pd.Series,
    *,
    required: pd.Series | None = None,
    controls: list[str] | None = None,
    unitcontrols: list[str] | None = None,
    timecontrols: list[str] | None = None,
    leads: list[str] | None = None,
) -> _Projection:
    """Fit a main or pretrend regression with one rank and scaling convention.

    Only main-regression rows requested by a treatment target can expand
    the required row space. The lead regression independently drops fixed
    effect singletons. Neither regression creates a dummy per unit unless
    there are unit-specific slopes.
    """
    sample = control_mask.to_numpy(dtype=bool, copy=True)
    if leads:
        from stataflow.estimators._sample import retained_positions

        rows = np.flatnonzero(sample)
        keep = retained_positions(data.iloc[rows], [unit, time])
        if not len(keep):
            raise ValueError("No untreated observations remain after pretrend singleton removal")
        sample[rows] = False
        sample[rows[keep]] = True
    ctrl = data.loc[sample]
    for name in controls or []:
        if ctrl[name].nunique() <= 1:
            raise ValueError(f"Control variable '{name}' is collinear in the untreated sample")

    units, labels = pd.factorize(data[unit], sort=False)
    periods, _ = pd.factorize(data[time], sort=False)
    counts = np.bincount(units[sample], minlength=len(labels))
    y = _within(data[[outcome]].to_numpy(dtype=float), units, sample, counts)[:, 0]
    nuisance = _columns(data, units, periods, unitcontrols or [], timecontrols or [])
    user = [*(controls or []), *(leads or [])]
    raw = np.column_stack((nuisance, data[user].to_numpy(dtype=float))) if user else nuisance
    design = _within(raw, units, sample, counts)
    needed = sample if required is None else sample | required.to_numpy(dtype=bool)
    scales = np.max(np.abs(design[needed]), axis=0)
    scales[scales == 0] = 1.0
    design /= scales
    if required is not None and (controls or unitcontrols or timecontrols):
        # A pseudoinverse can otherwise silently extrapolate an unidentified
        # group slope, e.g. a linear trend with just one pre-treatment row.
        if np.linalg.matrix_rank(design[needed]) > np.linalg.matrix_rank(design[sample]):
            raise ValueError("Imputation is not identified: slope or control collinear only on untreated rows")

    kept = _retained_columns(design[sample], user)
    offset = nuisance.shape[1]
    dropped = [name for j, name in enumerate(user, offset) if j not in kept]
    if dropped:
        warnings.warn(
            f"Collinear terms dropped in the untreated regression: {dropped}.",
            UserWarning,
            stacklevel=3,
        )
        design = design[:, kept]
    # The same inverse maps untreated outcomes to coefficients and maps
    # target moments back to the weights on untreated observations.
    inverse, rank = pinv(design[sample], return_rank=True)
    beta = inverse @ y[sample]
    residuals = pd.Series(y - design @ beta, index=data.index)
    indexes = {user[k - offset]: i for i, k in enumerate(kept) if k >= offset}
    coefficients = {name: float(beta[i] / scales[kept[i]]) for name, i in indexes.items()}
    scores = pd.DataFrame()
    denominator = 0
    requested = leads or controls
    if requested:
        terms = [name for name in requested if name in indexes]
        positions = [indexes[name] for name in terms]
        influence = inverse[positions].T / scales[[kept[i] for i in positions]]
        scores = pd.DataFrame(influence * residuals.to_numpy()[sample, None], columns=terms, index=ctrl.index)
        scores = scores.groupby(ctrl[cluster], observed=True).sum().reindex(columns=requested, fill_value=0.0)
        nested = 0
        for effect in (unit, time):
            groups = ctrl.groupby(effect, observed=True)[cluster].nunique()
            if groups.eq(1).all():
                nested += len(groups)
        effective_rank = max(int(rank) + int(np.count_nonzero(counts)) - nested, len(indexes))
        df = max(len(ctrl) - effective_rank, 1)
        correction = (len(ctrl) - 1) / df
        if len(scores) > 1:
            correction *= len(scores) / (len(scores) - 1)
        scores *= np.sqrt(correction)
        denominator = min(df, len(scores) - 1)
    return _Projection(sample, units, counts, design, inverse, residuals, coefficients, scores, denominator)
