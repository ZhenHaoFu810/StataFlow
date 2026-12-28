"""Binned means and polynomial curves for regression discontinuity plots.

The variance-mimicking selectors follow Calonico, Cattaneo and Titiunik
(2015). Only occupied bins require storage, even if a smooth response
selects many more bins than there are observations.
"""

from __future__ import annotations

import math
from typing import NamedTuple

import numpy as np
import pandas as pd

from stataflow.estimators.rdrobust import _kernel_weight

# Consecutive integer bin boundaries must remain distinct in float64.
_MAX_BINS = 2**53 - 1
_INTEGER = (int, np.integer)
_NUMBER = (int, float, np.integer, np.floating)


def _pair(value: object, name: str) -> tuple:
    """Normalize a scalar or a pair without silently truncating fractional counts."""
    pair = value if isinstance(value, (tuple, list)) else (value, value)
    if len(pair) != 2:
        raise ValueError(f"{name} must be a scalar or a (left, right) pair")
    if name == "nbins":
        if any(isinstance(v, bool) or not isinstance(v, _INTEGER) or not 1 <= v <= _MAX_BINS for v in pair):
            raise ValueError(f"nbins must contain positive integers no larger than {_MAX_BINS}")
        return int(pair[0]), int(pair[1])
    if any(isinstance(v, bool) or not isinstance(v, _NUMBER) or not math.isfinite(v) or v <= 0 for v in pair):
        raise ValueError("h must contain positive finite bandwidths")
    return float(pair[0]), float(pair[1])


def _bin_count(x: np.ndarray, y: np.ndarray, span: float, total: int, quantile: bool, pilot_order: int | None) -> int:
    """Select a mimicking-variance count on one side of a sorted sample."""
    if len(x) < 2 or np.all(y == y[0]):
        return 1
    # Both variances enter only through their ratio.
    response = y - y[0]
    response /= np.max(np.abs(response))
    variance = np.var(response, ddof=1)
    spacing = np.diff(x) / span
    if pilot_order is None:
        differences = np.diff(response) ** 2
        # Tied neighbors contribute to the quantile selector only.
        noise = differences.sum() / (2 * len(x)) if quantile else spacing @ differences / 2
    else:
        # With mass points, rdplot estimates the first two conditional
        # moments by polynomial regression. The uniform selector evaluates
        # at interval midpoints and the quantile selector at observations.
        u = (x - x[0]) / span
        design = np.vander(u, pilot_order + 1, increasing=True)
        moments = np.column_stack((response, response**2))
        beta = np.linalg.lstsq(design, moments, rcond=None)[0]
        if not quantile:
            design = np.vander((u[1:] + u[:-1]) / 2, pilot_order + 1, increasing=True)
        mean, second = (design @ beta).T
        conditional = second - mean**2
        conditional[conditional < 0] = variance
        noise = conditional.mean() if quantile else spacing @ conditional
    if noise <= 0:
        raise ValueError("The automatic bin selector has zero estimated noise. Supply explicit nbins.")
    count = variance / noise * (total / math.log(total) ** 2)
    if not np.isfinite(count) or count > _MAX_BINS:
        raise ValueError("The selected bin count exceeds numeric precision. Supply smaller explicit nbins.")
    return max(1, math.ceil(float(count)))


class _Occupied(NamedTuple):
    """Sorted nonempty bins on one side, with local indices into the data."""

    starts: np.ndarray
    ids: np.ndarray
    lower: np.ndarray
    upper: np.ndarray


def _percentiles(x: np.ndarray, edges: np.ndarray, count: int, low: float, high: float) -> np.ndarray:
    """Compute only requested Stata pctile cut points on a sorted sample."""
    # Use exact integer ranks. A very large count can make edge*n overflow
    # even though both the edge and the resulting rank fit in int64.
    if count > np.iinfo(np.int64).max // len(x):
        edges = edges.astype(object)
    product = edges * len(x)
    rank = np.asarray(product // count, dtype=np.intp)
    points = x[np.minimum(rank, len(x) - 1)].copy()
    exact = (product % count == 0) & (rank > 0) & (rank < len(x))
    points[exact] = (points[exact] + x[rank[exact] - 1]) / 2
    points[edges == 0] = low
    points[edges == count] = high
    return np.asarray(points)


def _occupied(x: np.ndarray, cutoff: float, count: int, quantile: bool, left: bool) -> _Occupied:
    """Assign sorted values directly, without constructing count + 1 edges."""
    low, high = (float(x[0]), cutoff) if left else (cutoff, float(x[-1]))
    span = high - low
    if quantile:
        # For the final rank r of a tie, the bin is ceil(r*count/n)-1.
        # Split the product to avoid overflow on very fine partitions.
        rank = np.searchsorted(x, x, side="right").astype(np.int64, copy=False)
        whole, rem = divmod(count, len(x))
        indices = rank * whole + (rank * rem - 1) // len(x)
    else:
        distance = np.abs(x - cutoff) / span * count
        # Assign exact inner boundaries toward the cutoff, allowing only
        # rounding in the scaled distance. The cutoff itself belongs right.
        nearest = np.rint(distance)
        distance = np.where(np.abs(distance - nearest) <= 2 * np.spacing(distance), nearest, distance)
        offset = np.clip(np.ceil(distance).astype(np.int64) - 1, 0, count - 1)
        indices = count - 1 - offset if left else offset

    starts = np.r_[0, 1 + np.flatnonzero(np.diff(indices))]
    ids = indices[starts]
    if quantile:
        lower, upper = np.split(_percentiles(x, np.r_[ids, ids + 1], count, low, high), 2)
    else:
        lower = low + (ids / count) * span
        upper = low + ((ids + 1) / count) * span
        upper[ids == count - 1] = high
    return _Occupied(starts, ids, lower, upper)


def _basis(values: np.ndarray) -> np.ndarray:
    """Remove redundant scaled columns, including roundoff after centering."""
    if not values.shape[1]:
        return values
    u, singular, _ = np.linalg.svd(values, full_matrices=False)
    tol = np.finfo(float).eps * max(values.shape) * max(1.0, singular[0])
    return np.asarray(u[:, singular > tol])


def _summaries(
    x: np.ndarray, y: np.ndarray, controls: np.ndarray, split: int, left: _Occupied, right: _Occupied
) -> pd.DataFrame:
    """Reduce each occupied run once and keep zero-based IDs local to a side."""
    starts = np.r_[left.starts, split + right.starts]
    sizes = np.diff(np.r_[starts, len(y)])
    means = np.add.reduceat(y, starts) / sizes
    centered = y - np.repeat(means, sizes)
    if controls.shape[1]:
        # The command summarizes predictions from a regression with bin
        # intercepts. These preserve each bin mean, with within-bin variation
        # given by the common covariate slope fitted after removing bin means.
        z_means = np.add.reduceat(controls, starts, axis=0) / sizes[:, None]
        within = controls - np.repeat(z_means, sizes, axis=0)
        basis = _basis(within)
        centered = basis @ (basis.T @ centered)
    residual_ss = np.add.reduceat(centered**2, starts)
    se = np.full(len(sizes), np.nan)
    enough = sizes > 1
    se[enough] = np.sqrt(residual_ss[enough] / sizes[enough] / (sizes[enough] - 1))
    return pd.DataFrame(
        {
            "bin_id": np.r_[left.ids, right.ids],
            "N": sizes,
            "x_min": np.r_[left.lower, right.lower],
            "x_max": np.r_[left.upper, right.upper],
            "mean_x": np.add.reduceat(x, starts) / sizes,
            "mean_y": means,
            "se_y": se,
        }
    )


def _curves(
    x: np.ndarray,
    y: np.ndarray,
    controls: np.ndarray,
    split: int,
    cutoff: float,
    bandwidths: tuple[float, float],
    order: int,
    kernel: str,
) -> pd.DataFrame:
    """Fit side-specific polynomials with common covariate slopes at mean controls."""
    h_l, h_r = bandwidths
    predictions = []
    residuals = []
    frames = []
    values = np.column_stack((y, controls))
    if controls.shape[1]:
        values[:, 1:] -= controls.mean(axis=0)
    for side, rows, h, low, high in (
        ("left", slice(0, split), h_l, cutoff - h_l, cutoff),
        ("right", slice(split, None), h_r, cutoff, cutoff + h_r),
    ):
        weights = _kernel_weight(x[rows], cutoff, h, kernel)
        positive = weights > 0
        local = x[rows][positive] - cutoff
        if np.count_nonzero(np.diff(local)) < order or not len(local):
            raise ValueError(f"p={order} requires at least {order + 1} distinct positive-weight x values on the {side}")
        radius = float(np.max(np.abs(local))) if order else 1.0
        root = np.sqrt(weights[positive])[:, None]
        design = np.vander(local / radius, order + 1, increasing=True) * root
        responses = values[rows][positive] * root
        beta, _, rank, _ = np.linalg.lstsq(design, responses, rcond=None)
        if rank != order + 1:
            raise ValueError(f"Polynomial design is singular on the {side}. Reduce p or increase h.")
        if controls.shape[1]:
            residuals.append((responses - design @ beta) * math.sqrt(min(bandwidths) / h))
        grid = np.linspace(low, high, 500)
        predictions.append(np.vander((grid - cutoff) / radius, order + 1, increasing=True) @ beta)
        frames.append(pd.DataFrame({"x": grid, "side": side}))

    fitted = np.vstack(predictions)
    curve = fitted[:, 0]
    if controls.shape[1]:
        pooled = np.vstack(residuals)
        gamma, _, rank, singular = np.linalg.lstsq(pooled[:, 1:], pooled[:, 0], rcond=None)
        # The original controls have orthonormal columns. A relative test
        # on residuals alone can mistake pure projection roundoff for signal.
        if rank < controls.shape[1] or singular[-1] <= np.finfo(float).eps * max(pooled.shape):
            raise ValueError("A covariate is collinear with the local polynomial within the chosen bandwidths.")
        curve = curve - fitted[:, 1:] @ gamma
    out = pd.concat(frames, ignore_index=True)
    out.insert(1, "y", curve)
    return out


class RDPlot:
    """Build plot data for a sharp cutoff using the esmv or qsmv selector."""

    def __init__(
        self,
        data: pd.DataFrame,
        y: str,
        x: str,
        c: float = 0.0,
        p: int = 4,
        nbins: tuple[int, int] | int | None = None,
        binselect: str = "esmv",
        kernel: str = "uniform",
        h: float | tuple[float, float] | None = None,
        covs: list[str] | str | None = None,
    ) -> None:
        if isinstance(c, bool) or not isinstance(c, _NUMBER) or not math.isfinite(c):
            raise ValueError("c must be a finite numeric cutoff")
        if isinstance(p, bool) or not isinstance(p, _INTEGER) or p < 0:
            raise ValueError("p must be a nonnegative integer")
        if not isinstance(binselect, str) or binselect.lower() not in ("esmv", "qsmv"):
            raise ValueError("binselect must be 'esmv' or 'qsmv'")
        if not isinstance(kernel, str) or kernel.lower() not in (
            "tri",
            "triangular",
            "epa",
            "epanechnikov",
            "uni",
            "uniform",
        ):
            raise ValueError(f"Unsupported kernel: {kernel}")
        self.c = float(c)
        self.p = int(p)
        self.nbins = _pair(nbins, "nbins") if nbins is not None else None
        self.bandwidths = _pair(h, "h") if h is not None else None
        self.binselect = binselect.lower()
        self.kernel = kernel
        self.y_var = y
        self.x_var = x
        self.covs = [covs] if isinstance(covs, str) else list(covs or [])
        columns = list(dict.fromkeys([y, x, *self.covs]))
        missing = [name for name in columns if name not in data]
        if missing:
            raise ValueError(f"Variables not found in data: {missing}")
        self.data = data[columns].dropna().astype(float).sort_values(x, kind="stable")

    def fit(self) -> dict:
        """Return nonempty bins, 500 fitted points per side and selection metadata."""
        y = self.data[self.y_var].to_numpy(dtype=float)
        x = self.data[self.x_var].to_numpy(dtype=float)
        controls = self.data[self.covs].to_numpy(dtype=float)
        if not (np.isfinite(x).all() and np.isfinite(y).all() and np.isfinite(controls).all()):
            raise ValueError("RD plot inputs must be finite")
        if len(x) < 20:
            raise ValueError("rdplot requires at least 20 complete observations")
        if not x[0] < self.c < x[-1]:
            raise ValueError("The cutoff c must lie strictly inside the observed x range")
        split = int(np.searchsorted(x, self.c))
        spans = (self.c - float(x[0]), float(x[-1]) - self.c)
        bandwidths = self.bandwidths or spans
        if controls.shape[1]:
            controls = controls - controls[0]
            controls -= controls.mean(axis=0)
            scale = np.max(np.abs(controls), axis=0)
            controls /= np.where(scale > 0, scale, 1.0)
        curve = _curves(x, y, _basis(controls), split, self.c, bandwidths, self.p, self.kernel)

        quantile = self.binselect == "qsmv"
        pilot = None
        sides = (slice(0, split), slice(split, None))
        if self.nbins is None:
            distinct = [1 + np.count_nonzero(np.diff(x[rows])) for rows in sides]
            if any(1 - n / len(x[rows]) >= 0.2 for n, rows in zip(distinct, sides, strict=True)):
                pilot = min(4, min(distinct) - 1)
        counts = []
        occupied = []
        for i, rows in enumerate(sides):
            if self.nbins is None:
                count = _bin_count(x[rows], y[rows], spans[i], len(x), quantile, pilot)
            else:
                count = 1 if np.all(y[rows] == y[rows][0]) else self.nbins[i]
            counts.append(count)
            occupied.append(_occupied(x[rows], self.c, count, quantile, left=i == 0))

        return {
            "bins": _summaries(x, y, controls, split, occupied[0], occupied[1]),
            "fit": curve,
            "info": {
                "N_l": split,
                "N_r": len(x) - split,
                "J_star_l": counts[0],
                "J_star_r": counts[1],
                "c": self.c,
                "p": self.p,
                "h_l": bandwidths[0],
                "h_r": bandwidths[1],
                "binselect": self.binselect,
                "kernel": self.kernel,
            },
        }
