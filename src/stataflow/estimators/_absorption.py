"""Weighted within transformations and rank accounting for categorical effects."""

from __future__ import annotations

import numpy as np
from scipy.linalg import solve_triangular
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components


def solve_design(
    design: np.ndarray,
    outcome: np.ndarray,
    weights: np.ndarray | None = None,
    report: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Fit a screened, independent design by weighted QR.

    The last return is the slope influence design, before multiplying by
    the residuals and analytic weights. If a linear transformation is
    supplied only its reported columns are constructed.
    """
    n, k = design.shape
    if not k:
        return np.empty(0), outcome.copy(), np.empty((n, 0))
    root = np.sqrt(weights) if weights is not None else None
    weighted = design if root is None else design * root[:, None]
    target = outcome if root is None else outcome * root
    scales = np.linalg.norm(weighted, axis=0)
    if np.any(scales <= 0) or k > n:
        raise ValueError("Fixed-effect regression design has deficient rank")
    q, r = np.linalg.qr(weighted / scales, mode="reduced")
    beta = solve_triangular(r, q.T @ target) / scales
    transform = np.eye(k) if report is None else report
    influence = q @ solve_triangular(r, transform.T / scales[:, None], trans="T")
    if root is not None:
        influence /= root[:, None]
    return beta, outcome - design @ beta, influence


def group_anchors(codes: np.ndarray, count: int) -> np.ndarray:
    """Pick one observed row per contiguous group for a change of origin."""
    indices = np.empty(count, dtype=np.intp)
    indices[codes] = np.arange(len(codes))
    return indices


def absorb_columns(
    values: np.ndarray,
    groups: list[np.ndarray],
    weights: np.ndarray | None = None,
    *,
    max_iter: int = 10_000,
    tol: float = 1e-13,
) -> np.ndarray:
    """Residualize columns on compact, zero-based categorical codes.

    Weights must be positive on the screened sample. A single effect requires
    one projection. With more effects, every group mean must be negligible on
    the scale of its column before the iterations stop.
    """
    residual = np.array(values, dtype=float, copy=True, order="F")
    if not groups:
        return residual
    denominators = [np.bincount(codes, weights) for codes in groups]
    if any(np.any(total <= 0) for total in denominators):
        raise ValueError("Absorbed groups must have positive weight and contiguous codes")
    # Subtract one observed location before accumulating means. This keeps
    # small within-group variation even at large offsets. A group-constant
    # column becomes exactly zero, including under nonuniform weights.
    first = groups[0]
    anchors = group_anchors(first, len(denominators[0]))
    for column in residual.T:
        column -= column[anchors][first]
    tolerance = np.zeros(residual.shape[1], dtype=float)
    if len(groups) > 1:
        scale = np.linalg.norm(residual, axis=0)
    for iteration in range(max_iter):
        converged = True
        for codes, total in zip(groups, denominators, strict=True):
            for j, column in enumerate(residual.T):
                sums = np.bincount(codes, column if weights is None else weights * column)
                means = sums / total
                column -= means[codes]
                if iteration and np.max(np.abs(means)) > tolerance[j]:
                    converged = False
        if len(groups) == 1:
            return residual
        if iteration and converged:
            # Discard rounding noise from exact additive dependencies,
            # measured relative to the variation after the first shift.
            noise = np.linalg.norm(residual, axis=0) <= 32 * np.finfo(float).eps * scale
            residual[:, noise] = 0
            return residual
        if not iteration:
            # Exclude between-group location shifts from the stopping scale.
            tolerance = tol * np.max(np.abs(residual), axis=0)
    raise RuntimeError(f"Fixed-effect absorption did not converge in {max_iter} iterations")


def absorbed_rank(groups: list[np.ndarray], *, nested: bool = False) -> int:
    """Compute reghdfe's pairwise rank for non-nested intercepts.

    For two factors each connected component supplies one dependency. Further
    factors use the largest dependency count across their earlier pairs. A
    cluster-nested effect already accounts for the common intercept.
    """
    if not groups:
        return 0
    sizes = [int(group.max()) + 1 for group in groups]
    rank = sizes[0] - int(nested)
    for j in range(1, len(groups)):
        redundant = 1
        for i in range(j):
            n_nodes = sizes[i] + sizes[j]
            graph = coo_matrix(
                (np.ones(len(groups[i])), (groups[i], groups[j] + sizes[i])),
                shape=(n_nodes, n_nodes),
            )
            count = connected_components(graph, directed=False, return_labels=False)
            redundant = max(redundant, int(count))
        rank += sizes[j] - redundant
    return rank
